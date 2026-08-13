"""
DTR CQL Libraries hosted by the payer.

Real DTR pairs each Questionnaire with a Library of CQL logic: each
Questionnaire.item that can be auto-populated carries an
sdc-questionnaire-initialExpression extension pointing at a named `define`
in one of these libraries. The EHR's DTR client (provider/dtr_client.py)
resolves that extension, fetches the Library, and hands the CQL text + the
patient's chart data to a CQL engine for evaluation -- see cql-engine/.

The `define` names below are named to match the Questionnaire linkIds they
populate (payer/questionnaires.py) purely for legibility in this POC; the
provider does NOT assume that equivalence -- it reads the linkage from the
initialExpression extension itself, same as a real DTR client would.
"""
from __future__ import annotations

import base64

from fhir.resources.R4B.attachment import Attachment
from fhir.resources.R4B.codeableconcept import CodeableConcept
from fhir.resources.R4B.library import Library

from payer.config import PAYER_PUBLIC_BASE_URL

LUMBAR_MRI_PA_LIBRARY_ID = "lumbar-mri-pa-cql"
LUMBAR_MRI_PA_LIBRARY_URL = f"{PAYER_PUBLIC_BASE_URL}/Library/{LUMBAR_MRI_PA_LIBRARY_ID}"
LUMBAR_MRI_PA_LIBRARY_VERSION = "1.0.0"

LUMBAR_MRI_PA_CQL = """\
library LumbarMriPA version '1.0.0'

using FHIR version '4.0.1'

include FHIRHelpers version '4.0.1' called FHIRHelpers

parameter "Evaluation Date" Date default Today()

context Patient

define "LowBackPainCondition":
  First([Condition])

define "symptom-duration-weeks":
  case
    // No Condition on file at all means the diagnosis itself isn't documented yet --
    // genuinely unknown, not a measured zero -- so this is null, not 0. That distinction
    // is what makes "missing required documentation" (payer/rules.py) reachable at all.
    when "LowBackPainCondition" is null then null
    else weeks between date from FHIRHelpers.ToDateTime("LowBackPainCondition".onset as FHIR.dateTime) and "Evaluation Date"
  end

define "PhysicalTherapyProcedures":
  [Procedure] P
    where exists ( P.code.coding K where K.code = '91251008' )

define "EarliestPTDate":
  Min("PhysicalTherapyProcedures" PT return date from FHIRHelpers.ToDateTime(PT.performed as FHIR.dateTime))

define "conservative-treatment-weeks":
  case
    when "EarliestPTDate" is null then 0
    else weeks between "EarliestPTDate" and "Evaluation Date"
  end

define "RedFlagObservation":
  First([Observation] O
    where exists ( O.code.coding K where K.code = '298180004' ))

define "red-flag-symptoms":
  case
    when "RedFlagObservation" is null then false
    else "RedFlagObservation".value as FHIR.boolean
  end
"""


def build_lumbar_mri_pa_library() -> Library:
    return Library(
        id=LUMBAR_MRI_PA_LIBRARY_ID,
        url=LUMBAR_MRI_PA_LIBRARY_URL,
        version=LUMBAR_MRI_PA_LIBRARY_VERSION,
        status="active",
        type=CodeableConcept(
            coding=[
                {
                    "system": "http://terminology.hl7.org/CodeSystem/library-type",
                    "code": "logic-library",
                }
            ]
        ),
        content=[
            Attachment(
                contentType="text/cql",
                data=base64.b64encode(LUMBAR_MRI_PA_CQL.encode("utf-8")).decode("ascii"),
            )
        ],
    )


BUSULFAN_PA_LIBRARY_ID = "busulfan-pa-cql"
BUSULFAN_PA_LIBRARY_URL = f"{PAYER_PUBLIC_BASE_URL}/Library/{BUSULFAN_PA_LIBRARY_ID}"
BUSULFAN_PA_LIBRARY_VERSION = "1.0.0"

BUSULFAN_PA_CQL = """\
library BusulfanPA version '1.0.0'

using FHIR version '4.0.1'

include FHIRHelpers version '4.0.1' called FHIRHelpers

parameter "Evaluation Date" Date default Today()

context Patient

define "MyeloablativeConditioningCondition":
  First([Condition] C where exists ( C.code.coding K where K.code = '91861009' ))

define "confirmed-diagnosis":
  not ("MyeloablativeConditioningCondition" is null)

define "BaselineFEV1Observation":
  First([Observation] O where exists ( O.code.coding K where K.code = '20150-9' ))

define "baseline-fev1-percent":
  case
    when "BaselineFEV1Observation" is null then null
    else "BaselineFEV1Observation".value as FHIR.integer
  end

// Modeled as a boolean adequate/not-adequate flag rather than a raw lab value + CQL
// threshold comparison (unlike baseline-fev1-percent above) -- keeps this second
// library's patterns limited to the boolean/integer casts already proven in
// LumbarMriPA above, rather than introducing FHIRHelpers.ToQuantity unit conversion.
define "HepaticFunctionObservation":
  First([Observation] O where exists ( O.code.coding K where K.code = '1975-2' ))

define "hepatic-function-adequate":
  case
    when "HepaticFunctionObservation" is null then false
    else "HepaticFunctionObservation".value as FHIR.boolean
  end
"""


def build_busulfan_pa_library() -> Library:
    return Library(
        id=BUSULFAN_PA_LIBRARY_ID,
        url=BUSULFAN_PA_LIBRARY_URL,
        version=BUSULFAN_PA_LIBRARY_VERSION,
        status="active",
        type=CodeableConcept(
            coding=[
                {
                    "system": "http://terminology.hl7.org/CodeSystem/library-type",
                    "code": "logic-library",
                }
            ]
        ),
        content=[
            Attachment(
                contentType="text/cql",
                data=base64.b64encode(BUSULFAN_PA_CQL.encode("utf-8")).decode("ascii"),
            )
        ],
    )


LIBRARIES = {
    LUMBAR_MRI_PA_LIBRARY_ID: build_lumbar_mri_pa_library,
    BUSULFAN_PA_LIBRARY_ID: build_busulfan_pa_library,
}
