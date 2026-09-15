"""
PAS (Prior Authorization Support) $submit, $inquire, and Subscription
operations.

Reference: Da Vinci PAS IG (http://hl7.org/fhir/us/davinci-pas/). Per the
IG's specification.md, `$submit` **SHOULD** respond synchronously within
15 seconds with a ClaimResponse -- there is no Task/202 branch in the real
operation definition, even for a claim that needs peer-to-peer review: that
case still gets a ClaimResponse back immediately, just a pended one (see
`PENDED_EXTENSION_URL`). The IG then **SHALL**s a subscription-based
mechanism for the client to learn when it resolves; `$inquire` exists for
out-of-band status checks but the IG explicitly says it **SHOULD NOT** be
polled while waiting for a result.

This POC implements that shape: pended claims get a synchronous pended
ClaimResponse, a background job "reviews" them after a short delay, and if
the client registered a Subscription (`POST /Subscription`), the resolved
ClaimResponse is pushed to it via a rest-hook POST. Task resolution here is
simulated in-process (not a real review queue), not durable across
restarts, and always resolves to the same outcome.
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fhir.resources.R4B.claim import Claim
from fhir.resources.R4B.claimresponse import (
    ClaimResponse,
    ClaimResponseItem,
    ClaimResponseItemAdjudication,
)
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.parameters import Parameters
from fhir.resources.R4B.subscription import Subscription

from payer.rules import AdjudicationResult, adjudicate
from payer.subscriptions import (
    ASYNC_REVIEW_DELAY_SECONDS,
    get_claim_record,
    get_subscription,
    register_subscription,
    save_claim_response,
)
from shared.fhir_utils import (
    PENDED_EXTENSION_URL,
    bundle_resources_of_type,
    fhir_response,
    make_bundle,
    unwrap_bundle_from_parameters,
    wrap_bundle_in_parameters,
)

router = APIRouter()

_OUTCOME_TO_FHIR_OUTCOME = {
    "approved": "complete",
    "denied": "complete",
    # A pended decision is still a *complete* response to the $submit call
    # itself -- "complete" / "error" / "partial" are the only valid
    # ClaimResponse.outcome codes -- it's just not a final adjudication yet.
    "pended": "complete",
}


def _build_claim_response(claim: Claim, result: AdjudicationResult) -> ClaimResponse:
    pre_auth_ref = f"PA-{uuid.uuid4().hex[:8].upper()}" if result.outcome == "approved" else None
    return ClaimResponse(
        id=str(uuid.uuid4()),
        status="active",
        type=claim.type,
        use="preauthorization",
        patient=claim.patient,
        created=claim.created,
        insurer=claim.insurer,
        request={"reference": f"Claim/{claim.id}"} if claim.id else None,
        outcome=_OUTCOME_TO_FHIR_OUTCOME[result.outcome],
        disposition=result.disposition,
        preAuthRef=pre_auth_ref,
        extension=[{"url": PENDED_EXTENSION_URL, "valueBoolean": True}] if result.outcome == "pended" else None,
        item=[
            ClaimResponseItem(
                itemSequence=item.sequence,
                adjudication=[
                    ClaimResponseItemAdjudication(
                        category=CodeableConcept(text="Prior Authorization Decision"),
                        reason=CodeableConcept(text=result.reason),
                    )
                ],
            )
            for item in (claim.item or [])
        ]
        or None,
    )


async def _notify_subscriber(claim_id: str, claim_response: ClaimResponse) -> None:
    subscription = get_subscription(claim_id)
    if subscription is None:
        return  # client never registered for updates -- nothing to push
    notification_bundle = make_bundle([claim_response], bundle_type="collection")
    payload = wrap_bundle_in_parameters(notification_bundle)
    async with httpx.AsyncClient() as client:
        await client.post(
            subscription.channel.endpoint,
            content=payload.json(exclude_none=True),
            headers={"Content-Type": "application/fhir+json"},
        )


async def _run_peer_to_peer_review(claim: Claim, original_reason: str) -> None:
    """Simulates a peer-to-peer review queue: waits a fixed delay, then
    finalizes the claim and pushes the result to any registered
    Subscription. In this POC nothing ever supplies the missing
    documentation mid-review, so it always resolves to a denial explaining
    what was missing -- a real reviewer might instead reach the provider,
    get the missing data, and approve."""
    await asyncio.sleep(ASYNC_REVIEW_DELAY_SECONDS)
    final_result = AdjudicationResult(
        outcome="denied",
        disposition="Denied (after peer-to-peer review)",
        reason=(
            f"Peer-to-peer review completed without receiving updated documentation. "
            f"Original issue: {original_reason}"
        ),
    )
    claim_response = _build_claim_response(claim, final_result)
    await save_claim_response(claim.id, claim_response, status="resolved", claim=claim)
    await _notify_subscriber(claim.id, claim_response)


@router.post("/Claim/$submit")
async def claim_submit(request: Request, background_tasks: BackgroundTasks):
    body = await request.json()
    try:
        parameters = Parameters.parse_obj(body)
        submitted_bundle = unwrap_bundle_from_parameters(parameters)
    except Exception as exc:  # noqa: BLE001 - surface parse errors to the caller
        raise HTTPException(status_code=400, detail=f"Invalid PAS submission: {exc}") from exc

    claims = bundle_resources_of_type(submitted_bundle, "Claim")
    questionnaire_responses = bundle_resources_of_type(submitted_bundle, "QuestionnaireResponse")

    if not claims:
        raise HTTPException(status_code=400, detail="Submitted Bundle contains no Claim resource")
    if not questionnaire_responses:
        raise HTTPException(
            status_code=400, detail="Submitted Bundle contains no QuestionnaireResponse resource"
        )

    claim = claims[0]
    qr = questionnaire_responses[0]

    result = adjudicate(qr)
    claim_response = _build_claim_response(claim, result)

    if result.outcome == "pended":
        await save_claim_response(
            claim.id, claim_response, status="pended", claim=claim, questionnaire_response=qr
        )
        background_tasks.add_task(_run_peer_to_peer_review, claim, result.reason)
    else:
        await save_claim_response(
            claim.id, claim_response, status="resolved", claim=claim, questionnaire_response=qr
        )

    response_bundle = make_bundle([claim_response], bundle_type="collection")
    return fhir_response(wrap_bundle_in_parameters(response_bundle))


@router.post("/Claim/$inquire")
async def claim_inquire(request: Request):
    """Out-of-band status lookup for a previously-submitted claim. Per the
    IG this exists for a client (or another interested system) to check on
    an old request -- it is not the mechanism for learning that a pended
    claim just resolved; that's what the Subscription push below is for."""
    body = await request.json()
    claim_id = next(
        (p.get("valueString") for p in body.get("parameter", []) if p.get("name") == "claimId"),
        None,
    )
    if not claim_id:
        raise HTTPException(status_code=400, detail="Parameters must include a 'claimId' valueString")

    record = await get_claim_record(claim_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"No claim on file with id '{claim_id}'")

    response_bundle = make_bundle([record.claim_response], bundle_type="collection")
    return fhir_response(wrap_bundle_in_parameters(response_bundle))


@router.post("/Subscription")
async def create_subscription(request: Request):
    """Registers a rest-hook Subscription for updates to a pended claim --
    a simplified stand-in for the IG's PASSubscription profile (backed by
    the R5 subscriptions-backport). Criteria matching here is an exact
    'Claim?_id=<id>' string match rather than real FHIR search evaluation."""
    body = await request.json()
    try:
        subscription = Subscription.parse_obj(body)
    except Exception as exc:  # noqa: BLE001 - surface parse errors to the caller
        raise HTTPException(status_code=400, detail=f"Invalid Subscription: {exc}") from exc

    claim_id = register_subscription(subscription)
    if claim_id is None:
        raise HTTPException(
            status_code=400,
            detail="Subscription.criteria must be of the form 'Claim?_id=<claim-id>'",
        )

    subscription.id = f"sub-{uuid.uuid4().hex[:8]}"
    subscription.status = "active"
    return fhir_response(subscription, status_code=201)
