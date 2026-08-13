"""
DTR (Documentation Templates and Rules) -- implements Questionnaire's
$questionnaire-package operation, per the Da Vinci DTR IG:
https://build.fhir.org/ig/HL7/davinci-dtr/en/OperationDefinition-questionnaire-package.html

Real DTR: given a Coverage and the draft order as context, this operation
resolves which Questionnaire documents the payer's prior-authorization
requirement (either named explicitly via the `questionnaire` input
parameter, or looked up from the order's procedure code, same policy table
payer/crd.py's CDS Hooks card uses), and returns a single collection Bundle
containing that Questionnaire, an initial draft QuestionnaireResponse, and
every Library it depends on (found by walking the Questionnaire's top-level
`cqf-library` extension) -- in one round trip, instead of the two separate
GET /Questionnaire/{id} + GET /Library/{id} reads this replaced.

The EHR's DTR client (provider/dtr_client.py) still has to resolve each
Questionnaire item's sdc-questionnaire-initialExpression extension and
evaluate the named CQL define (via a real CQL engine, against the local
chart) to prepopulate the QuestionnaireResponse -- this operation does not
run CQL itself, matching the IG's read/search-only framing of the
operation (see README.md's HealthLake mapping section).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.operationoutcome import OperationOutcome, OperationOutcomeIssue
from fhir.resources.R4B.parameters import Parameters, ParametersParameter
from fhir.resources.R4B.questionnaireresponse import QuestionnaireResponse

from payer.cql_libraries import LIBRARIES
from payer.pa_policy import lookup_policy
from payer.questionnaires import QUESTIONNAIRES, QUESTIONNAIRES_BY_URL
from shared.fhir_utils import fhir_response, make_bundle

router = APIRouter()

CQF_LIBRARY_EXTENSION_URL = "http://hl7.org/fhir/StructureDefinition/cqf-library"
# Marks which Coverage/order the draft QuestionnaireResponse was generated for -- a POC
# stand-in for the IG's fuller context-linking machinery.
QUESTIONNAIRE_RESPONSE_CONTEXT_EXTENSION_URL = (
    "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaireresponse-context"
)


def _params_by_name(parameters: Parameters, name: str) -> list[ParametersParameter]:
    return [p for p in (parameters.parameter or []) if p.name == name]


def _service_request_code(order) -> str | None:
    for coding in (order.code.coding or []) if order.code is not None else []:
        if coding.code:
            return coding.code
    return None


def _resolve_questionnaire(parameters: Parameters):
    """A DTR client may pass an explicit `questionnaire` canonical (typically
    forwarded from a CRD card's link -- see payer/crd.py), or leave it to the
    payer to determine from the order's procedure code, using the same
    policy table the CRD hook itself consults (payer/pa_policy.py)."""
    for param in _params_by_name(parameters, "questionnaire"):
        if param.valueCanonical:
            builder = QUESTIONNAIRES_BY_URL.get(param.valueCanonical.split("|")[0])
            if builder is not None:
                return builder()

    for param in _params_by_name(parameters, "order"):
        order = param.resource
        if order is None or order.resource_type != "ServiceRequest":
            continue
        code = _service_request_code(order)
        policy = lookup_policy(code) if code else None
        if policy is not None:
            builder = QUESTIONNAIRES.get(policy.questionnaire_id)
            if builder is not None:
                return builder()

    return None


def _referenced_library_urls(questionnaire) -> set[str]:
    return {
        ext.valueCanonical.split("|")[0]
        for ext in (questionnaire.extension or [])
        if ext.url == CQF_LIBRARY_EXTENSION_URL and ext.valueCanonical
    }


def _library_by_canonical_url(url: str):
    library_id = url.rstrip("/").rsplit("/", 1)[-1]
    builder = LIBRARIES.get(library_id)
    return builder() if builder is not None else None


def _draft_questionnaire_response(questionnaire, coverage, orders: list) -> QuestionnaireResponse:
    context_extensions = []
    if coverage is not None and coverage.id:
        context_extensions.append(
            Extension(
                url=QUESTIONNAIRE_RESPONSE_CONTEXT_EXTENSION_URL,
                valueReference={"reference": f"Coverage/{coverage.id}"},
            )
        )
    for order in orders:
        if order.id:
            context_extensions.append(
                Extension(
                    url=QUESTIONNAIRE_RESPONSE_CONTEXT_EXTENSION_URL,
                    valueReference={"reference": f"{order.resource_type}/{order.id}"},
                )
            )

    questionnaire_canonical = questionnaire.url
    if questionnaire.version:
        questionnaire_canonical = f"{questionnaire_canonical}|{questionnaire.version}"

    return QuestionnaireResponse(
        id=f"qr-draft-{uuid.uuid4().hex[:8]}",
        questionnaire=questionnaire_canonical,
        status="in-progress",
        subject=coverage.beneficiary if coverage is not None else None,
        extension=context_extensions or None,
    )


def _outcome_parameters(severity: str, code: str, diagnostics: str) -> Parameters:
    outcome = OperationOutcome(
        issue=[OperationOutcomeIssue(severity=severity, code=code, diagnostics=diagnostics)]
    )
    return Parameters(parameter=[ParametersParameter(name="outcome", resource=outcome)])


@router.post("/Questionnaire/$questionnaire-package")
async def questionnaire_package(request: Request):
    body = await request.json()
    try:
        parameters = Parameters.parse_obj(body)
    except Exception as exc:  # noqa: BLE001 - surface parse errors to the caller
        raise HTTPException(status_code=400, detail=f"Invalid Parameters: {exc}") from exc

    coverage_params = _params_by_name(parameters, "coverage")
    if not coverage_params or coverage_params[0].resource is None:
        raise HTTPException(status_code=400, detail="Parameters must include a 'coverage' (1..1) resource")
    coverage = coverage_params[0].resource

    orders = [p.resource for p in _params_by_name(parameters, "order") if p.resource is not None]

    questionnaire = _resolve_questionnaire(parameters)
    if questionnaire is None:
        return fhir_response(
            _outcome_parameters(
                "warning",
                "not-found",
                "No Questionnaire could be determined for the given 'questionnaire' or 'order' context.",
            )
        )

    libraries = [
        library
        for url in _referenced_library_urls(questionnaire)
        if (library := _library_by_canonical_url(url)) is not None
    ]
    draft_response = _draft_questionnaire_response(questionnaire, coverage, orders)

    package_bundle = make_bundle([questionnaire, draft_response, *libraries], bundle_type="collection")
    response_parameters = Parameters(
        parameter=[ParametersParameter(name="packagebundle", resource=package_bundle)]
    )
    return fhir_response(response_parameters)
