"""
CRD (Coverage Requirements Discovery) -- the CDS Hooks service the payer
exposes so an EHR can ask, at order-select/order-sign time, "does this order
need prior auth, and if so where's the documentation questionnaire?", and at
patient-view time, "does this patient have anything on file worth surfacing?"

Reference: https://cds-hooks.org/ and the Da Vinci CRD IG. This is a
rules-lite implementation: it looks a procedure/drug code up in pa_policy and
returns a single card, rather than the full coverage-information extension
the real IG defines.
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from payer.config import DTR_APP_PUBLIC_BASE_URL
from payer.pa_policy import lookup_policy
from payer.questionnaires import QUESTIONNAIRE_CANONICAL_URLS
from shared.cds_hooks import (
    Card,
    CDSHooksResponse,
    CoverageInformation,
    DiscoveryResponse,
    Link,
    ServiceDescriptor,
    Source,
)

router = APIRouter()

_SOURCE = Source(label="Acme Payer Coverage Requirements Discovery")
# The real, launchable DTR SMART app -- its own container (see dtr-app/), not served by
# this payer -- what the card's `type: "smart"` link should actually open, as opposed to
# the Questionnaire's own canonical url (which a DTR client uses separately, as the
# `questionnaire` input to Questionnaire/$questionnaire-package -- see
# CoverageInformation.questionnaireUrl below).
DTR_APP_URL = f"{DTR_APP_PUBLIC_BASE_URL}/"

# Resource types a draft/signed order can arrive as, and where each carries its code --
# ServiceRequest for imaging/procedure orders (PAMA Imaging), MedicationRequest for
# medication orders (Rx View, Rx Sign).
_ORDER_CODE_PATHS = {
    "ServiceRequest": ("code", "coding"),
    "MedicationRequest": ("medicationCodeableConcept", "coding"),
}


@router.get("/cds-services")
def discovery() -> DiscoveryResponse:
    return DiscoveryResponse(
        services=[
            ServiceDescriptor(
                hook="order-select",
                id="crd-order-select",
                title="Coverage Requirements Discovery (order-select)",
                description=(
                    "Checks draft orders (imaging or medication) against payer "
                    "prior-authorization policy and returns documentation requirements."
                ),
            ),
            ServiceDescriptor(
                hook="order-sign",
                id="crd-order-sign",
                title="Coverage Requirements Discovery (order-sign)",
                description=(
                    "Final check at order-sign time -- same policy lookup as "
                    "order-select, surfaced again before the order is committed."
                ),
            ),
            ServiceDescriptor(
                hook="patient-view",
                id="crd-patient-view",
                title="Coverage Requirements Discovery (patient-view)",
                description="Surfaces the patient's coverage status when their chart opens.",
            ),
        ]
    )


def _selected_order_ids(context: dict) -> set[str] | None:
    """Per the CDS Hooks spec, `context.selections` (when present) names which
    draftOrders entries the user actually selected, e.g. ["ServiceRequest/abc"] or
    ["MedicationRequest/abc"] -- real CDS Clients (e.g. the public sandbox at
    sandbox.cds-hooks.org) can send more draft orders than are currently selected.
    Returns None if no selections were given, meaning: consider every order in
    draftOrders."""
    selections = context.get("selections")
    if not selections:
        return None
    return {s.split("/", 1)[1] for s in selections if "/" in s}


def _extract_order_codes(draft_orders: dict, selected_ids: set[str] | None) -> list[str]:
    codes: list[str] = []
    for entry in draft_orders.get("entry", []):
        resource = entry.get("resource", {})
        code_path = _ORDER_CODE_PATHS.get(resource.get("resourceType"))
        if code_path is None:
            continue
        if selected_ids is not None and resource.get("id") not in selected_ids:
            continue
        code_field, coding_field = code_path
        for coding in resource.get(code_field, {}).get(coding_field, []):
            code = coding.get("code")
            if code:
                codes.append(code)
    return codes


def _pa_required_cards(codes: list[str]) -> list[Card]:
    cards: list[Card] = []
    for code in codes:
        policy = lookup_policy(code)
        if policy is None:
            continue
        if not policy.pa_required:
            cards.append(
                Card(
                    summary=f"No prior authorization required for {policy.display}",
                    indicator="info",
                    source=_SOURCE,
                )
            )
            continue

        # A canonical Questionnaire url, not a fetchable REST path -- the DTR client passes
        # this straight through as the `questionnaire` input to Questionnaire/$questionnaire-package
        # (payer/dtr.py), which is how it actually resolves the Questionnaire (+ its Library
        # dependencies) rather than dereferencing this URL itself.
        questionnaire_url = QUESTIONNAIRE_CANONICAL_URLS[policy.questionnaire_id]
        coverage_info = CoverageInformation(
            covered=True,
            pa_needed="required",
            questionnaireUrl=questionnaire_url,
            reason=policy.policy_summary,
        )
        cards.append(
            Card(
                summary=f"Prior authorization required: {policy.display}",
                indicator="warning",
                detail=policy.policy_summary,
                source=_SOURCE,
                links=[
                    Link(
                        label="Start DTR documentation",
                        url=DTR_APP_URL,
                        type="smart",
                        appContext=policy.questionnaire_id,
                    )
                ],
                extension={"coverage-information": [coverage_info.model_dump(by_alias=True)]},
            )
        )
    return cards


async def _crd_order_hook(request: Request) -> CDSHooksResponse:
    """Shared by order-select and order-sign: same policy lookup, fired at two
    different points in the ordering workflow (drafting vs. about to commit)."""
    body = await request.json()
    context = body.get("context", {})
    draft_orders = context.get("draftOrders", {})
    codes = _extract_order_codes(draft_orders, _selected_order_ids(context))
    return CDSHooksResponse(cards=_pa_required_cards(codes))


@router.post("/cds-services/crd-order-select")
async def crd_order_select(request: Request) -> CDSHooksResponse:
    return await _crd_order_hook(request)


@router.post("/cds-services/crd-order-sign")
async def crd_order_sign(request: Request) -> CDSHooksResponse:
    return await _crd_order_hook(request)


@router.post("/cds-services/crd-patient-view")
async def crd_patient_view(request: Request) -> CDSHooksResponse:
    """No order context at patient-view time -- just an informational card
    confirming coverage is on file. Real CRD patient-view implementations
    typically surface things like open prior-authorization requirements from
    the payer's own systems; this POC doesn't track that kind of state, so it
    keeps to a simple, always-present coverage summary."""
    return CDSHooksResponse(
        cards=[
            Card(
                summary="Coverage on file with Acme Payer",
                indicator="info",
                detail="No prior-authorization actions are currently pending for this patient.",
                source=_SOURCE,
            )
        ]
    )
