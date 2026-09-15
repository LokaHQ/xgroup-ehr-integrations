"""
Mock provider (EHR) service.

Orchestrates the end-to-end prior-auth workflow when a provider places an
order: CRD coverage check -> DTR documentation -> PAS submission -> payer
decision. See README.md for the full sequence diagram.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fhir.resources.R4B.parameters import Parameters
from pydantic import BaseModel

from provider import claim_records
from provider.chart_data import KNOWN_PATIENT_IDS, get_chart
from provider.crd_client import build_draft_service_request, fire_order_select
from provider.dtr_client import (
    build_questionnaire_response,
    fetch_questionnaire_package,
    prepopulate_answers,
)
from provider.pas_client import submit_pas
from shared.fhir_utils import bundle_resources_of_type, unwrap_bundle_from_parameters

app = FastAPI(title="Mock Provider (EHR)", version="0.1.0")

PROCEDURE_CATALOG = {
    "72148": "MRI Lumbar Spine without contrast",
}


class PlaceOrderRequest(BaseModel):
    patient_id: str
    procedure_code: str = "72148"


def _to_dict(resource: Any) -> dict:
    return json.loads(resource.json(exclude_none=True))


@app.get("/health")
def health():
    return {"status": "ok", "service": "provider"}


@app.get("/patients")
def list_patients():
    return {"patients": KNOWN_PATIENT_IDS}


@app.get("/patients/{patient_id}/chart")
async def get_patient_chart(patient_id: str):
    chart = await get_chart(patient_id)
    if chart is None:
        raise HTTPException(status_code=404, detail=f"Unknown patient '{patient_id}'")
    return {
        "patient": _to_dict(chart.patient),
        "coverage": _to_dict(chart.coverage),
        "conditions": [_to_dict(c) for c in chart.conditions],
        "procedures": [_to_dict(p) for p in chart.procedures],
        "observations": [_to_dict(o) for o in chart.observations],
    }


@app.post("/orders")
async def place_order(order: PlaceOrderRequest):
    chart = await get_chart(order.patient_id)
    if chart is None:
        raise HTTPException(status_code=404, detail=f"Unknown patient '{order.patient_id}'")

    display = PROCEDURE_CATALOG.get(order.procedure_code, order.procedure_code)
    trace: dict[str, Any] = {}

    # 1. Provider places the order.
    service_request = build_draft_service_request(order.patient_id, order.procedure_code, display)
    trace["order"] = _to_dict(service_request)

    # 2. CRD: coverage check via CDS Hooks order-select.
    crd_response = await fire_order_select(order.patient_id, service_request)
    trace["crd_cards"] = [card.model_dump(exclude_none=True) for card in crd_response.cards]

    pa_card = next(
        (
            card
            for card in crd_response.cards
            if card.extension.get("coverage-information", [{}])[0].get("pa-needed") == "required"
        ),
        None,
    )
    if pa_card is None:
        trace["pa_required"] = False
        return trace

    trace["pa_required"] = True
    questionnaire_canonical_url = pa_card.extension["coverage-information"][0]["questionnaireUrl"]

    # 3. DTR: call Questionnaire/$questionnaire-package with the patient's Coverage and the
    #    draft order as context, getting back the documentation Questionnaire plus every
    #    Library it depends on in one round trip, then prepopulate it by evaluating that
    #    CQL (via the initialExpression extension) against the chart.
    questionnaire, libraries = await fetch_questionnaire_package(
        chart.coverage, service_request, questionnaire_canonical_url
    )
    trace["questionnaire"] = _to_dict(questionnaire)

    answers = await prepopulate_answers(chart, questionnaire, libraries)
    questionnaire_response = build_questionnaire_response(questionnaire, order.patient_id, answers)
    trace["questionnaire_response"] = _to_dict(questionnaire_response)

    # 4. PAS: submit Claim + QuestionnaireResponse Bundle to the payer. If the payer can't
    #    decide immediately, it comes back pended -- this returns right away rather than
    #    blocking; the final decision (if any) arrives later via POST /pas-updates.
    claim_response, async_info = await submit_pas(
        chart, order.patient_id, service_request, questionnaire_response
    )
    trace["claim_response"] = _to_dict(claim_response)
    trace["async"] = async_info.get("pended", False)
    if trace["async"]:
        trace["claim_id"] = async_info["claim_id"]
    trace["decision"] = {
        "outcome": claim_response.outcome,
        "disposition": claim_response.disposition,
        "preAuthRef": claim_response.preAuthRef,
    }

    return trace


@app.post("/pas-updates")
async def receive_pas_update(request: Request):
    """Rest-hook Subscription receiver: the payer POSTs here (see
    payer/pas.py's `_notify_subscriber`) when a pended claim's peer-to-peer
    review resolves. Updates this EHR's own claim record -- nothing in
    `/orders` is waiting on this; it's a separate, later delivery."""
    body = await request.json()
    parameters = Parameters.parse_obj(body)
    bundle = unwrap_bundle_from_parameters(parameters)
    claim_responses = bundle_resources_of_type(bundle, "ClaimResponse")
    if not claim_responses:
        raise HTTPException(status_code=400, detail="Notification Bundle contained no ClaimResponse")

    claim_response = claim_responses[0]
    claim_id = (claim_response.request.reference or "").removeprefix("Claim/")
    if not claim_id:
        raise HTTPException(status_code=400, detail="ClaimResponse.request.reference missing or unexpected")

    claim_records.save(claim_id, claim_response, status="resolved")
    return {"status": "ok"}


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str):
    """What this EHR currently knows about a submitted claim -- 'pended'
    until the payer's Subscription push above updates it to 'resolved'."""
    record = claim_records.get(claim_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Unknown claim '{claim_id}'")
    return {
        "claim_id": record.claim_id,
        "status": record.status,
        "decision": {
            "outcome": record.claim_response.outcome,
            "disposition": record.claim_response.disposition,
            "preAuthRef": record.claim_response.preAuthRef,
        },
    }
