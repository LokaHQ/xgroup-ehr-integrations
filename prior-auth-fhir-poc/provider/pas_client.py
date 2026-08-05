"""
EHR-side PAS client: assembles the Claim + QuestionnaireResponse Bundle and
submits it to the payer's Claim/$submit operation.

Claims the payer can't adjudicate immediately come back as a Task instead of
a ClaimResponse (HTTP 202) -- this client polls the payer's Claim/$inquire
operation until a final ClaimResponse is available. See payer/pas.py and
payer/tasks.py for the payer side of this.
"""
from __future__ import annotations

import asyncio
import time
import uuid

import httpx
from fhir.resources.R4B.bundle import Bundle
from fhir.resources.R4B.claim import Claim, ClaimInsurance, ClaimItem
from fhir.resources.R4B.claimresponse import ClaimResponse
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.parameters import Parameters
from fhir.resources.R4B.questionnaireresponse import QuestionnaireResponse
from fhir.resources.R4B.servicerequest import ServiceRequest

from provider.chart_data import ANCHOR_DATE, PatientChart
from provider.config import PAYER_BASE_URL
from shared.fhir_utils import (
    bundle_resources_of_type,
    make_bundle,
    unwrap_bundle_from_parameters,
    wrap_bundle_in_parameters,
)

POLL_INTERVAL_SECONDS = 0.5
POLL_TIMEOUT_SECONDS = 15.0


def build_claim(chart: PatientChart, patient_id: str, service_request: ServiceRequest) -> Claim:
    procedure_code = service_request.code.coding[0]
    return Claim(
        id=f"claim-{uuid.uuid4().hex[:8]}",
        status="active",
        type=CodeableConcept(
            coding=[{"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "professional"}]
        ),
        use="preauthorization",
        priority=CodeableConcept(
            coding=[{"system": "http://terminology.hl7.org/CodeSystem/processpriority", "code": "normal"}]
        ),
        patient={"reference": f"Patient/{patient_id}"},
        provider={"display": "Acme Medical Group"},
        insurer={"display": "Acme Payer"},
        created=ANCHOR_DATE.isoformat(),
        insurance=[
            ClaimInsurance(
                sequence=1,
                focal=True,
                coverage={"reference": f"Coverage/{chart.coverage.id}"},
            )
        ],
        item=[
            ClaimItem(
                sequence=1,
                productOrService=CodeableConcept(
                    coding=[
                        {
                            "system": "http://www.ama-assn.org/go/cpt",
                            "code": procedure_code.code,
                            "display": procedure_code.display,
                        }
                    ]
                ),
            )
        ],
    )


async def _inquire(claim_id: str) -> Bundle:
    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.post(
            "/Claim/$inquire",
            json={"resourceType": "Parameters", "parameter": [{"name": "claimId", "valueString": claim_id}]},
        )
        resp.raise_for_status()
        response_parameters = Parameters.parse_obj(resp.json())
    return unwrap_bundle_from_parameters(response_parameters)


async def _poll_until_resolved(claim_id: str) -> tuple[ClaimResponse, int, float]:
    """Poll Claim/$inquire until the payer's async peer-to-peer review
    resolves. Returns (claim_response, poll_count, elapsed_seconds)."""
    start = time.monotonic()
    poll_count = 0
    deadline = start + POLL_TIMEOUT_SECONDS
    while True:
        poll_count += 1
        bundle = await _inquire(claim_id)
        claim_responses = bundle_resources_of_type(bundle, "ClaimResponse")
        if claim_responses:
            return claim_responses[0], poll_count, time.monotonic() - start
        if time.monotonic() > deadline:
            raise TimeoutError(f"Claim {claim_id} did not resolve within {POLL_TIMEOUT_SECONDS}s")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def submit_pas(
    chart: PatientChart,
    patient_id: str,
    service_request: ServiceRequest,
    questionnaire_response: QuestionnaireResponse,
) -> tuple[ClaimResponse, dict]:
    """Returns (claim_response, async_info). async_info is {} for a
    synchronous decision, or {"polls": N, "waited_seconds": T} if the
    request went through the payer's async Task/$inquire review path."""
    claim = build_claim(chart, patient_id, service_request)
    submission_bundle = make_bundle(
        [claim, questionnaire_response, chart.patient, chart.coverage],
        bundle_type="collection",
    )
    submission_parameters = wrap_bundle_in_parameters(submission_bundle)

    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.post(
            "/Claim/$submit",
            content=submission_parameters.json(exclude_none=True),
            headers={"Content-Type": "application/fhir+json"},
        )
        resp.raise_for_status()
        response_parameters = Parameters.parse_obj(resp.json())

    response_bundle = unwrap_bundle_from_parameters(response_parameters)

    claim_responses = bundle_resources_of_type(response_bundle, "ClaimResponse")
    if claim_responses:
        return claim_responses[0], {}

    tasks = bundle_resources_of_type(response_bundle, "Task")
    if tasks:
        claim_response, poll_count, elapsed = await _poll_until_resolved(claim.id)
        return claim_response, {"polls": poll_count, "waited_seconds": round(elapsed, 1)}

    raise ValueError("Payer response Bundle contained neither a ClaimResponse nor a Task")
