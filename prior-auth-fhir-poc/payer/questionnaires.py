"""
DTR Questionnaires hosted by the payer.

Each auto-populatable item carries an SDC `initialExpression` extension
naming a CQL `define` in the paired Library (payer/cql_libraries.py). The
Questionnaire itself also carries a top-level `cqf-library` extension
naming that same Library by canonical URL -- this is what the payer's
Questionnaire/$questionnaire-package operation (payer/dtr.py) walks to
decide which Library resources belong in the package bundle it returns,
per the Da Vinci DTR IG:
https://build.fhir.org/ig/HL7/davinci-dtr/en/OperationDefinition-questionnaire-package.html

The EHR's DTR client (provider/dtr_client.py) then resolves each item's
initialExpression extension against the Library CQL text it already
received in that same bundle, and evaluates it against the patient's
chart via a real CQL engine (cql-engine/) -- no Python logic here
re-implements the measures.
"""
from __future__ import annotations

from fhir.resources.R4B.expression import Expression
from fhir.resources.R4B.extension import Extension
from fhir.resources.R4B.questionnaire import Questionnaire, QuestionnaireItem

from payer.config import PAYER_PUBLIC_BASE_URL
from payer.cql_libraries import BUSULFAN_PA_LIBRARY_URL, LUMBAR_MRI_PA_LIBRARY_URL

LUMBAR_MRI_PA_QUESTIONNAIRE_ID = "lumbar-mri-pa"
LUMBAR_MRI_PA_QUESTIONNAIRE_URL = f"{PAYER_PUBLIC_BASE_URL}/Questionnaire/{LUMBAR_MRI_PA_QUESTIONNAIRE_ID}"
LUMBAR_MRI_PA_QUESTIONNAIRE_VERSION = "1.0.0"

BUSULFAN_PA_QUESTIONNAIRE_ID = "busulfan-pa"
BUSULFAN_PA_QUESTIONNAIRE_URL = f"{PAYER_PUBLIC_BASE_URL}/Questionnaire/{BUSULFAN_PA_QUESTIONNAIRE_ID}"
BUSULFAN_PA_QUESTIONNAIRE_VERSION = "1.0.0"

INITIAL_EXPRESSION_EXTENSION_URL = (
    "http://hl7.org/fhir/uv/sdc/StructureDefinition/sdc-questionnaire-initialExpression"
)
CQF_LIBRARY_EXTENSION_URL = "http://hl7.org/fhir/StructureDefinition/cqf-library"


def _initial_expression(cql_expression_name: str, library_url: str) -> Extension:
    """SDC initialExpression extension: tells a DTR client which named CQL
    `define` (in which Library) to evaluate to prepopulate this item."""
    return Extension(
        url=INITIAL_EXPRESSION_EXTENSION_URL,
        valueExpression=Expression(
            language="text/cql",
            expression=cql_expression_name,
            reference=library_url,
        ),
    )


_LUMBAR_MRI_ITEMS = [
    QuestionnaireItem(
        linkId="symptom-duration-weeks",
        text="Duration of current low back / radicular symptoms (weeks)",
        type="integer",
        required=True,
        extension=[_initial_expression("symptom-duration-weeks", LUMBAR_MRI_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="conservative-treatment-weeks",
        text="Weeks of documented conservative treatment completed (PT, NSAIDs, activity modification)",
        type="integer",
        required=True,
        extension=[_initial_expression("conservative-treatment-weeks", LUMBAR_MRI_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="red-flag-symptoms",
        text=(
            "Red-flag symptoms present (progressive neurologic deficit, cauda "
            "equina signs, suspected malignancy or infection)"
        ),
        type="boolean",
        required=True,
        extension=[_initial_expression("red-flag-symptoms", LUMBAR_MRI_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="prior-imaging",
        text="Prior plain-film (X-ray) imaging obtained for this condition",
        type="boolean",
        required=False,
    ),
]

_BUSULFAN_ITEMS = [
    QuestionnaireItem(
        linkId="confirmed-diagnosis",
        text=(
            "Confirmed diagnosis requiring myeloablative conditioning (e.g. prior to "
            "hematopoietic stem cell transplant)"
        ),
        type="boolean",
        required=True,
        extension=[_initial_expression("confirmed-diagnosis", BUSULFAN_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="baseline-fev1-percent",
        text="Baseline pulmonary function (FEV1, % predicted)",
        type="integer",
        required=True,
        extension=[_initial_expression("baseline-fev1-percent", BUSULFAN_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="hepatic-function-adequate",
        text="Hepatic function adequate for treatment (no dose-limiting hepatic impairment)",
        type="boolean",
        required=True,
        extension=[_initial_expression("hepatic-function-adequate", BUSULFAN_PA_LIBRARY_URL)],
    ),
    QuestionnaireItem(
        linkId="transplant-consult-completed",
        text="Transplant/oncology consult completed and documented",
        type="boolean",
        required=False,
    ),
]


def build_lumbar_mri_pa_questionnaire() -> Questionnaire:
    return Questionnaire(
        id=LUMBAR_MRI_PA_QUESTIONNAIRE_ID,
        url=LUMBAR_MRI_PA_QUESTIONNAIRE_URL,
        version=LUMBAR_MRI_PA_QUESTIONNAIRE_VERSION,
        status="active",
        title="Lumbar MRI Prior Authorization Documentation",
        subjectType=["Patient"],
        extension=[
            Extension(
                url=CQF_LIBRARY_EXTENSION_URL,
                valueCanonical=LUMBAR_MRI_PA_LIBRARY_URL,
            )
        ],
        item=_LUMBAR_MRI_ITEMS,
    )


def build_busulfan_pa_questionnaire() -> Questionnaire:
    return Questionnaire(
        id=BUSULFAN_PA_QUESTIONNAIRE_ID,
        url=BUSULFAN_PA_QUESTIONNAIRE_URL,
        version=BUSULFAN_PA_QUESTIONNAIRE_VERSION,
        status="active",
        title="Busulfan Prior Authorization Documentation",
        subjectType=["Patient"],
        extension=[
            Extension(
                url=CQF_LIBRARY_EXTENSION_URL,
                valueCanonical=BUSULFAN_PA_LIBRARY_URL,
            )
        ],
        item=_BUSULFAN_ITEMS,
    )


QUESTIONNAIRES = {
    LUMBAR_MRI_PA_QUESTIONNAIRE_ID: build_lumbar_mri_pa_questionnaire,
    BUSULFAN_PA_QUESTIONNAIRE_ID: build_busulfan_pa_questionnaire,
}
QUESTIONNAIRES_BY_URL = {
    LUMBAR_MRI_PA_QUESTIONNAIRE_URL: build_lumbar_mri_pa_questionnaire,
    BUSULFAN_PA_QUESTIONNAIRE_URL: build_busulfan_pa_questionnaire,
}
# Questionnaire id -> canonical url, for the CRD card (payer/crd.py) to hand back as the
# `questionnaire` context a DTR client passes to Questionnaire/$questionnaire-package.
QUESTIONNAIRE_CANONICAL_URLS = {
    LUMBAR_MRI_PA_QUESTIONNAIRE_ID: LUMBAR_MRI_PA_QUESTIONNAIRE_URL,
    BUSULFAN_PA_QUESTIONNAIRE_ID: BUSULFAN_PA_QUESTIONNAIRE_URL,
}
