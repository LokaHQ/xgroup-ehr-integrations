"""
EHR-side DTR client.

Fetches the payer-hosted Questionnaire named by the CRD card's link, then
prepopulates a QuestionnaireResponse by evaluating the payer's CQL Library
against the patient's chart, for real: each auto-populatable
Questionnaire.item carries an SDC `initialExpression` extension naming a
CQL `define` (in a Library, referenced by canonical URL). This client
resolves that extension, fetches the referenced Library from the payer,
and hands its CQL source + the patient's chart (as a FHIR Bundle) to the
cql-engine sidecar (see cql-engine/) for evaluation -- no Python business
logic re-implements the measures; the CQL text is the single source of
truth for how each answer is computed.
"""
from __future__ import annotations

import base64
import json
import uuid

import httpx
from fhir.resources.R4B.library import Library
from fhir.resources.R4B.questionnaire import Questionnaire
from fhir.resources.R4B.questionnaireresponse import (
    QuestionnaireResponse,
    QuestionnaireResponseItem,
    QuestionnaireResponseItemAnswer,
)

from provider.chart_data import ANCHOR_DATE, PatientChart
from provider.config import CQL_ENGINE_BASE_URL, PAYER_BASE_URL
from shared.fhir_utils import make_bundle

INITIAL_EXPRESSION_EXTENSION_URL = (
    "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaire-initialExpression"
)


async def fetch_questionnaire(questionnaire_url: str) -> Questionnaire:
    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.get(questionnaire_url)
        resp.raise_for_status()
        return Questionnaire.parse_obj(resp.json())


def _initial_expressions(questionnaire: Questionnaire) -> dict[str, tuple[str, str]]:
    """linkId -> (library canonical reference, CQL expression name) for every
    item carrying an sdc-questionnaire-initialExpression extension."""
    mapping: dict[str, tuple[str, str]] = {}
    for item in questionnaire.item or []:
        for ext in item.extension or []:
            if ext.url == INITIAL_EXPRESSION_EXTENSION_URL and ext.valueExpression:
                mapping[item.linkId] = (ext.valueExpression.reference, ext.valueExpression.expression)
    return mapping


async def fetch_library(library_reference: str) -> Library:
    """Resolve a Library's canonical `url` to a fetchable resource. Real
    deployments typically resolve canonical URLs via a known server base
    rather than dereferencing the canonical string itself (it may not even
    be network-reachable) -- here that means looking the Library up by id
    on the payer we already know about."""
    library_id = library_reference.rstrip("/").rsplit("/", 1)[-1]
    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.get(f"/Library/{library_id}")
        resp.raise_for_status()
        return Library.parse_obj(resp.json())


def _decode_cql(library: Library) -> str:
    content = next(c for c in library.content if c.contentType == "text/cql")
    return base64.b64decode(content.data).decode("utf-8")


def _build_patient_bundle(chart: PatientChart) -> dict:
    resources = [chart.patient, *chart.conditions, *chart.procedures, *chart.observations]
    bundle = make_bundle(resources, bundle_type="collection")
    return json.loads(bundle.json(exclude_none=True))


async def evaluate_cql(cql_text: str, chart: PatientChart) -> dict:
    async with httpx.AsyncClient(base_url=CQL_ENGINE_BASE_URL) as client:
        resp = await client.post(
            "/evaluate",
            json={
                "library": cql_text,
                "parameters": {"Evaluation Date": ANCHOR_DATE.isoformat()},
                "patientBundle": _build_patient_bundle(chart),
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        return resp.json()["results"]


async def prepopulate_answers(chart: PatientChart, questionnaire: Questionnaire) -> dict[str, bool | int]:
    """Resolve each item's initialExpression, evaluate the referenced CQL
    Library via the cql-engine sidecar, and return linkId -> answer."""
    expressions = _initial_expressions(questionnaire)
    if not expressions:
        return {}

    # All items in this Questionnaire happen to share one Library; fetch it once.
    library_references = {ref for ref, _ in expressions.values()}
    libraries = {ref: _decode_cql(await fetch_library(ref)) for ref in library_references}

    results_by_library = {ref: await evaluate_cql(cql_text, chart) for ref, cql_text in libraries.items()}

    answers: dict[str, bool | int] = {}
    for link_id, (library_reference, expression_name) in expressions.items():
        value = results_by_library[library_reference].get(expression_name)
        if value is not None:
            answers[link_id] = value
    return answers


def build_questionnaire_response(
    questionnaire: Questionnaire, patient_id: str, answers: dict[str, bool | int]
) -> QuestionnaireResponse:
    items = []
    for link_id, value in answers.items():
        if isinstance(value, bool):
            answer = QuestionnaireResponseItemAnswer(valueBoolean=value)
        else:
            answer = QuestionnaireResponseItemAnswer(valueInteger=value)
        items.append(QuestionnaireResponseItem(linkId=link_id, answer=[answer]))

    return QuestionnaireResponse(
        id=f"qr-{uuid.uuid4().hex[:8]}",
        questionnaire=f"Questionnaire/{questionnaire.id}",
        status="completed",
        subject={"reference": f"Patient/{patient_id}"},
        authored=ANCHOR_DATE.isoformat(),
        item=items,
    )
