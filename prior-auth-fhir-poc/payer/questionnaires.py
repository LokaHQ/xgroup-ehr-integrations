"""
DTR Questionnaires hosted by the payer.

Each auto-populatable item carries an SDC `initialExpression` extension
naming a CQL `define` in the paired Library (payer/cql_libraries.py). The
EHR's DTR client (provider/dtr_client.py) resolves that extension, fetches
the Library, and evaluates its CQL against the patient's chart via a real
CQL engine (cql-engine/) -- no Python logic here re-implements the measures.
"""
from __future__ import annotations

from fhir.resources.R4B.expression import Expression
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.questionnaire import Questionnaire, QuestionnaireItem

from payer.cql_libraries import LUMBAR_MRI_PA_LIBRARY_URL

LUMBAR_MRI_PA_QUESTIONNAIRE_ID = "lumbar-mri-pa"

INITIAL_EXPRESSION_EXTENSION_URL = (
    "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaire-initialExpression"
)


def _initial_expression(cql_expression_name: str) -> Extension:
    """SDC initialExpression extension: tells a DTR client which named CQL
    `define` (in which Library) to evaluate to prepopulate this item."""
    return Extension(
        url=INITIAL_EXPRESSION_EXTENSION_URL,
        valueExpression=Expression(
            language="text/cql",
            expression=cql_expression_name,
            reference=LUMBAR_MRI_PA_LIBRARY_URL,
        ),
    )


_ITEMS = [
    QuestionnaireItem(
        linkId="symptom-duration-weeks",
        text="Duration of current low back / radicular symptoms (weeks)",
        type="integer",
        required=True,
        extension=[_initial_expression("symptom-duration-weeks")],
    ),
    QuestionnaireItem(
        linkId="conservative-treatment-weeks",
        text="Weeks of documented conservative treatment completed (PT, NSAIDs, activity modification)",
        type="integer",
        required=True,
        extension=[_initial_expression("conservative-treatment-weeks")],
    ),
    QuestionnaireItem(
        linkId="red-flag-symptoms",
        text=(
            "Red-flag symptoms present (progressive neurologic deficit, cauda "
            "equina signs, suspected malignancy or infection)"
        ),
        type="boolean",
        required=True,
        extension=[_initial_expression("red-flag-symptoms")],
    ),
    QuestionnaireItem(
        linkId="prior-imaging",
        text="Prior plain-film (X-ray) imaging obtained for this condition",
        type="boolean",
        required=False,
    ),
]


def build_lumbar_mri_pa_questionnaire() -> Questionnaire:
    return Questionnaire(
        id=LUMBAR_MRI_PA_QUESTIONNAIRE_ID,
        status="active",
        title="Lumbar MRI Prior Authorization Documentation",
        subjectType=["Patient"],
        item=_ITEMS,
    )


QUESTIONNAIRES = {
    LUMBAR_MRI_PA_QUESTIONNAIRE_ID: build_lumbar_mri_pa_questionnaire,
}
