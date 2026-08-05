"""
EHR-side PAS client: assembles the Claim + QuestionnaireResponse Bundle and
submits it to the payer's Claim/$submit operation.

Per the Da Vinci PAS IG, `$submit` always responds synchronously (<=15s)
with a ClaimResponse -- even when the payer can't reach a final decision
yet, in which case it's a *pended* ClaimResponse (flagged here via
`PENDED_EXTENSION_URL`, a POC stand-in for the IG's item-level X12
review-action code). The IG's fix for "how does the caller learn the real
answer" is a Subscription, not polling: on a pended response, this client
registers a rest-hook Subscription with the payer (`POST /Subscription`,
see payer/pas.py) whose channel.endpoint is this provider's own
`POST /pas-updates` -- and returns immediately. provider/main.py's
`POST /pas-updates` receives the payer's later push and updates
provider/claim_records.py; nothing in this call, or in `/orders`, blocks
waiting for it. `Claim/$inquire` (payer/pas.py) is still available for an
out-of-band status check, but per the IG isn't meant to be polled while
waiting.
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
from fhir.resources.R4B.subscription import Subscription, SubscriptionChannel

from provider import claim_records
from provider.chart_data import ANCHOR_DATE, PatientChart
from provider.config import PAYER_BASE_URL, PROVIDER_BASE_URL
from shared.fhir_utils import (
    PENDED_EXTENSION_URL,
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


def _is_pended(claim_response: ClaimResponse) -> bool:
    return any(
        ext.url == PENDED_EXTENSION_URL and ext.valueBoolean
        for ext in (claim_response.extension or [])
    )


async def _register_subscription(claim_id: str) -> None:
    subscription = Subscription(
        status="requested",
        reason=f"Notify on resolution of pended prior authorization Claim/{claim_id}",
        criteria=f"Claim?_id={claim_id}",
        channel=SubscriptionChannel(
            type="rest-hook",
            endpoint=f"{PROVIDER_BASE_URL}/pas-updates",
            payload="application/fhir+json",
        ),
    )
    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.post(
            "/Subscription",
            content=subscription.json(exclude_none=True),
            headers={"Content-Type": "application/fhir+json"},
        )
        resp.raise_for_status()


async def submit_pas(
    chart: PatientChart,
    patient_id: str,
    service_request: ServiceRequest,
    questionnaire_response: QuestionnaireResponse,
) -> tuple[ClaimResponse, dict]:
    """Returns (claim_response, async_info). async_info is {} for a final
    decision, or {"pended": True, "claim_id": ...} if the payer's response
    is pended -- the caller is not blocked; the final decision arrives later
    via POST /pas-updates once the payer's Subscription push fires."""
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
    claim_response = claim_responses[0]

    if _is_pended(claim_response):
        claim_records.save(claim.id, claim_response, status="pended")
        await _register_subscription(claim.id)
        return claim_response, {"pended": True, "claim_id": claim.id}

    claim_records.save(claim.id, claim_response, status="resolved")
    return claim_response, {}
