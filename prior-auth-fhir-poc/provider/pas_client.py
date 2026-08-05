"""
EHR-side PAS client: assembles the Claim + QuestionnaireResponse Bundle and
submits it to the payer's Claim/$submit operation.
"""
from __future__ import annotations

import uuid

import httpx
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


async def submit_pas(
    chart: PatientChart,
    patient_id: str,
    service_request: ServiceRequest,
    questionnaire_response: QuestionnaireResponse,
) -> ClaimResponse:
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
    if not claim_responses:
        raise ValueError("Payer response Bundle did not contain a ClaimResponse")
    return claim_responses[0]
