"""
CRD (Coverage Requirements Discovery) -- the CDS Hooks service the payer
exposes so an EHR can ask, at order-select time, "does this order need
prior auth, and if so where's the documentation questionnaire?"

Reference: https://cds-hooks.org/ and the Da Vinci CRD IG. This is a
rules-lite implementation: it looks a procedure code up in pa_policy and
returns a single card, rather than the full coverage-information extension
the real IG defines.
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from payer.pa_policy import lookup_policy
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


@router.get("/cds-services")
def discovery() -> DiscoveryResponse:
    return DiscoveryResponse(
        services=[
            ServiceDescriptor(
                hook="order-select",
                id="crd-order-select",
                title="Coverage Requirements Discovery",
                description=(
                    "Checks draft orders against payer prior-authorization "
                    "policy and returns documentation requirements."
                ),
            )
        ]
    )


def _extract_service_request_codes(draft_orders: dict) -> list[str]:
    codes: list[str] = []
    for entry in draft_orders.get("entry", []):
        resource = entry.get("resource", {})
        if resource.get("resourceType") != "ServiceRequest":
            continue
        for coding in resource.get("code", {}).get("coding", []):
            code = coding.get("code")
            if code:
                codes.append(code)
    return codes


@router.post("/cds-services/crd-order-select")
async def crd_order_select(request: Request) -> CDSHooksResponse:
    body = await request.json()
    draft_orders = body.get("context", {}).get("draftOrders", {})
    codes = _extract_service_request_codes(draft_orders)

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

        questionnaire_url = f"/Questionnaire/{policy.questionnaire_id}"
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
                        url=questionnaire_url,
                        type="smart",
                        appContext=policy.questionnaire_id,
                    )
                ],
                extension={"coverage-information": [coverage_info.model_dump(by_alias=True)]},
            )
        )

    return CDSHooksResponse(cards=cards)
