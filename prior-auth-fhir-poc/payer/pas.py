"""
PAS (Prior Authorization Support) $submit and $inquire operations.

Reference: Da Vinci PAS IG (http://hl7.org/fhir/us/davinci-pas/). Claims
the payer can adjudicate immediately (approved/denied) get a synchronous
ClaimResponse, same as before. Claims that need peer-to-peer review
(missing required documentation) instead get an async Task: `$submit`
returns that Task right away (HTTP 202), a background job "reviews" the
claim after a short delay, and the client polls `$inquire` until a final
ClaimResponse is available. This POC implements the happy path only --
Task resolution here is simulated in-process (not a real review queue),
not durable across restarts, and always resolves to the same outcome.
"""
from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fhir.resources.R4B.claim import Claim
from fhir.resources.R4B.claimresponse import (
    ClaimResponse,
    ClaimResponseItem,
    ClaimResponseItemAdjudication,
)
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.parameters import Parameters

from payer.rules import AdjudicationResult, adjudicate
from payer.tasks import (
    ASYNC_REVIEW_DELAY_SECONDS,
    build_task_resource,
    create_task,
    get_task_by_claim_id,
    resolve_task,
)
from shared.fhir_utils import (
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
    "pended": "queued",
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


async def _run_peer_to_peer_review(task_id: str, claim: Claim, original_reason: str) -> None:
    """Simulates a peer-to-peer review queue: waits a fixed delay, then
    finalizes the claim. In this POC nothing ever supplies the missing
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
    resolve_task(task_id, claim_response)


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

    if result.outcome == "pended":
        task = create_task(claim.id)
        background_tasks.add_task(_run_peer_to_peer_review, task.id, claim, result.reason)
        response_bundle = make_bundle([build_task_resource(task)], bundle_type="collection")
        return fhir_response(wrap_bundle_in_parameters(response_bundle), status_code=202)

    claim_response = _build_claim_response(claim, result)
    response_bundle = make_bundle([claim_response], bundle_type="collection")
    return fhir_response(wrap_bundle_in_parameters(response_bundle))


@router.post("/Claim/$inquire")
async def claim_inquire(request: Request):
    body = await request.json()
    claim_id = next(
        (p.get("valueString") for p in body.get("parameter", []) if p.get("name") == "claimId"),
        None,
    )
    if not claim_id:
        raise HTTPException(status_code=400, detail="Parameters must include a 'claimId' valueString")

    task = get_task_by_claim_id(claim_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"No pending or completed task for claim '{claim_id}'")

    if task.status == "completed":
        response_bundle = make_bundle([task.claim_response], bundle_type="collection")
        return fhir_response(wrap_bundle_in_parameters(response_bundle))

    response_bundle = make_bundle([build_task_resource(task)], bundle_type="collection")
    return fhir_response(wrap_bundle_in_parameters(response_bundle), status_code=202)
