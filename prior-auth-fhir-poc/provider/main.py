"""
Mock provider (EHR) service.

Orchestrates the end-to-end prior-auth workflow when a provider places an
order: CRD coverage check -> DTR documentation -> PAS submission -> payer
decision. See README.md for the full sequence diagram.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from provider.chart_data import CHARTS, get_chart
from provider.crd_client import build_draft_service_request, fire_order_select
from provider.dtr_client import build_questionnaire_response, fetch_questionnaire, prepopulate_answers
from provider.pas_client import submit_pas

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
    return {"patients": list(CHARTS.keys())}


@app.get("/patients/{patient_id}/chart")
def get_patient_chart(patient_id: str):
    chart = get_chart(patient_id)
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
    chart = get_chart(order.patient_id)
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
    questionnaire_url = pa_card.extension["coverage-information"][0]["questionnaireUrl"]

    # 3. DTR: fetch the documentation Questionnaire and prepopulate it by evaluating
    #    the payer's CQL Library (via the initialExpression extension) against the chart.
    questionnaire = await fetch_questionnaire(questionnaire_url)
    trace["questionnaire"] = _to_dict(questionnaire)

    answers = await prepopulate_answers(chart, questionnaire)
    questionnaire_response = build_questionnaire_response(questionnaire, order.patient_id, answers)
    trace["questionnaire_response"] = _to_dict(questionnaire_response)

    # 4. PAS: submit Claim + QuestionnaireResponse Bundle to the payer. If the payer can't
    #    decide immediately, this transparently polls Claim/$inquire until it resolves.
    claim_response, async_info = await submit_pas(
        chart, order.patient_id, service_request, questionnaire_response
    )
    trace["claim_response"] = _to_dict(claim_response)
    trace["async"] = bool(async_info)
    if async_info:
        trace["async_review"] = async_info
    trace["decision"] = {
        "outcome": claim_response.outcome,
        "disposition": claim_response.disposition,
        "preAuthRef": claim_response.preAuthRef,
    }

    return trace
