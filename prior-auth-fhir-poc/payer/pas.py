"""
PAS (Prior Authorization Support) $submit operation.

Reference: Da Vinci PAS IG (http://hl7.org/fhir/us/davinci-pas/). The real
IG profiles Claim/ClaimResponse heavily and supports async processing;
this POC implements the synchronous happy path only -- accept a Bundle of
Claim + QuestionnaireResponse (+ supporting resources) wrapped in
Parameters, adjudicate with rules-lite logic, and return a Parameters-
wrapped Bundle containing a ClaimResponse.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request
from fhir.resources.R4B.claimresponse import (
    ClaimResponse,
    ClaimResponseItem,
    ClaimResponseItemAdjudication,
)
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.parameters import Parameters

from payer.rules import adjudicate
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


@router.post("/Claim/$submit")
async def claim_submit(request: Request):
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

    pre_auth_ref = f"PA-{uuid.uuid4().hex[:8].upper()}" if result.outcome == "approved" else None

    claim_response = ClaimResponse(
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

    response_bundle = make_bundle([claim_response], bundle_type="collection")
    response_parameters = wrap_bundle_in_parameters(response_bundle)
    return fhir_response(response_parameters)
