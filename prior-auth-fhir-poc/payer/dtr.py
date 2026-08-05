"""
DTR (Documentation Templates and Rules) -- hosts the Questionnaire and the
CQL Library that document a payer's prior-authorization requirements for a
given service.

Real DTR: the EHR's DTR SMART app fetches the Questionnaire, resolves each
item's sdc-questionnaire-initialExpression extension to find the Library it
references and the named CQL expression to evaluate, fetches that Library,
and evaluates it (via a real CQL engine, against the local chart) to
prepopulate the QuestionnaireResponse -- see provider/dtr_client.py and
cql-engine/.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from payer.cql_libraries import LIBRARIES
from payer.questionnaires import QUESTIONNAIRES
from shared.fhir_utils import fhir_response

router = APIRouter()


@router.get("/Questionnaire/{questionnaire_id}")
def get_questionnaire(questionnaire_id: str):
    builder = QUESTIONNAIRES.get(questionnaire_id)
    if builder is None:
        raise HTTPException(status_code=404, detail=f"Unknown questionnaire '{questionnaire_id}'")
    return fhir_response(builder())


@router.get("/Library/{library_id}")
def get_library(library_id: str):
    builder = LIBRARIES.get(library_id)
    if builder is None:
        raise HTTPException(status_code=404, detail=f"Unknown library '{library_id}'")
    return fhir_response(builder())
