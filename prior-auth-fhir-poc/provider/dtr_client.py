"""
EHR-side DTR client.

Calls the payer's Questionnaire/$questionnaire-package operation (Da Vinci
DTR IG) with the patient's Coverage and the draft order as context, and
gets back one collection Bundle containing the documentation Questionnaire,
a draft QuestionnaireResponse, and every Library it depends on -- in one
round trip, replacing what used to be a GET /Questionnaire/{id} followed
by a separate GET /Library/{id} per referenced Library.

This client still does the real prepopulation work: each auto-populatable
Questionnaire.item carries an SDC `initialExpression` extension naming a
CQL `define` (in one of the bundled Libraries, referenced by canonical
URL). This client resolves that extension against the Library CQL text
already in hand and hands it + the patient's chart (as a FHIR Bundle) to
the cql-engine sidecar (see cql-engine/) for evaluation -- no Python
business logic re-implements the measures; the CQL text is the single
source of truth for how each answer is computed.
"""
from __future__ import annotations

import base64
import json
import uuid

import httpx
from fhir.resources.R4B.coverage import Coverage
from fhir.resources.R4B.library import Library
from fhir.resources.R4B.parameters import Parameters, ParametersParameter
from fhir.resources.R4B.questionnaire import Questionnaire
from fhir.resources.R4B.questionnaireresponse import (
    QuestionnaireResponse,
    QuestionnaireResponseItem,
    QuestionnaireResponseItemAnswer,
)
from fhir.resources.R4B.servicerequest import ServiceRequest

from provider.chart_data import ANCHOR_DATE, PatientChart
from provider.config import CQL_ENGINE_BASE_URL, PAYER_BASE_URL
from shared.fhir_utils import bundle_resources_of_type, make_bundle

INITIAL_EXPRESSION_EXTENSION_URL = (
    "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaire-initialExpression"
)


def _decode_cql(library: Library) -> str:
    content = next(c for c in library.content if c.contentType == "text/cql")
    return base64.b64decode(content.data).decode("utf-8")


async def fetch_questionnaire_package(
    coverage: Coverage, order: ServiceRequest, questionnaire_canonical_url: str
) -> tuple[Questionnaire, dict[str, str]]:
    """Returns (questionnaire, libraries), where libraries maps each bundled
    Library's canonical url -> its decoded CQL text."""
    request_parameters = Parameters(
        parameter=[
            ParametersParameter(name="coverage", resource=coverage),
            ParametersParameter(name="order", resource=order),
            ParametersParameter(name="questionnaire", valueCanonical=questionnaire_canonical_url),
        ]
    )
    async with httpx.AsyncClient(base_url=PAYER_BASE_URL) as client:
        resp = await client.post(
            "/Questionnaire/$questionnaire-package",
            content=request_parameters.json(exclude_none=True),
            headers={"Content-Type": "application/fhir+json"},
        )
        resp.raise_for_status()
        response_parameters = Parameters.parse_obj(resp.json())

    package_bundle = next(
        (p.resource for p in response_parameters.parameter or [] if p.name == "packagebundle" and p.resource),
        None,
    )
    if package_bundle is None:
        outcome = next(
            (p.resource for p in response_parameters.parameter or [] if p.name == "outcome" and p.resource),
            None,
        )
        diagnostics = outcome.issue[0].diagnostics if outcome and outcome.issue else "no packagebundle returned"
        raise ValueError(f"Questionnaire/$questionnaire-package returned no package: {diagnostics}")

    questionnaires = bundle_resources_of_type(package_bundle, "Questionnaire")
    if not questionnaires:
        raise ValueError("Questionnaire/$questionnaire-package packagebundle contained no Questionnaire")

    libraries = {
        library.url: _decode_cql(library)
        for library in bundle_resources_of_type(package_bundle, "Library")
        if library.url
    }
    return questionnaires[0], libraries


def _initial_expressions(questionnaire: Questionnaire) -> dict[str, tuple[str, str]]:
    """linkId -> (library canonical url, CQL expression name) for every item
    carrying an sdc-questionnaire-initialExpression extension."""
    mapping: dict[str, tuple[str, str]] = {}
    for item in questionnaire.item or []:
        for ext in item.extension or []:
            if ext.url == INITIAL_EXPRESSION_EXTENSION_URL and ext.valueExpression:
                mapping[item.linkId] = (ext.valueExpression.reference, ext.valueExpression.expression)
    return mapping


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


async def prepopulate_answers(
    chart: PatientChart, questionnaire: Questionnaire, libraries: dict[str, str]
) -> dict[str, bool | int]:
    """Resolve each item's initialExpression against the Library CQL text
    already fetched by fetch_questionnaire_package, evaluate it via the
    cql-engine sidecar, and return linkId -> answer."""
    expressions = _initial_expressions(questionnaire)
    if not expressions:
        return {}

    # All items in this Questionnaire happen to share one Library; evaluate each referenced one once.
    referenced_urls = {url for url, _ in expressions.values()}
    results_by_library = {
        url: await evaluate_cql(libraries[url], chart) for url in referenced_urls if url in libraries
    }

    answers: dict[str, bool | int] = {}
    for link_id, (library_url, expression_name) in expressions.items():
        results = results_by_library.get(library_url)
        if results is None:
            continue
        value = results.get(expression_name)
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
