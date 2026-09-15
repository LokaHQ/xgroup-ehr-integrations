"""
Chart data for the mock SMART-on-FHIR server (payer/smart_fhir.py).

Two demo patients, one per PA scenario (payer/pa_policy.py):

- "smart-1288992" ("Daniel X. Adams") -- the CDS Hooks public sandbox's
  default demo patient, so a real SMART launch from that sandbox resolves
  to a chart a DTR SMART app can actually prepopulate against. Shaped like
  provider/chart_data.py's "patient-red-flag" fixture (a just-documented
  Condition plus a red-flag Observation) so the lumbar-mri-pa CQL
  (payer/cql_libraries.py) evaluates a clean "approved, expedited" outcome.
- "smart-2288992" ("Maria Reyes") -- a confirmed AML diagnosis plus normal
  baseline pulmonary/hepatic function, so the busulfan-pa CQL evaluates a
  clean "approved" outcome.

Kept as two *separate* patients rather than adding a second Condition to
the same patient: payer/cql_libraries.py's LumbarMriPA library resolves
"LowBackPainCondition" via `First([Condition])` with no code filter, so a
second, differently-coded Condition on the same patient would risk being
picked up ahead of the low-back-pain one depending on resource order.

This is a separate, independent fixture from provider/chart_data.py on
purpose: in this scenario the *payer* is the FHIR server the SMART app
reads from (real DTR clients read the patient's chart from the EHR's own
FHIR server, not the payer's), so the two mock services intentionally
don't share chart data, same as elsewhere in this POC.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from fhir.resources.R4B.condition import Condition
from fhir.resources.R4B.coverage import Coverage
from fhir.resources.R4B.observation import Observation
from fhir.resources.R4B.patient import Patient
from fhir.resources.R4B.procedure import Procedure

from shared import healthlake_client
from shared.healthlake_config import DATA_BACKEND

LUMBAR_MRI_PATIENT_ID = "smart-1288992"
BUSULFAN_PATIENT_ID = "smart-2288992"
ANCHOR_DATE = date(2026, 8, 1)


@dataclass
class SmartPatientChart:
    patient: Patient
    coverage: Coverage
    conditions: list[Condition] = field(default_factory=list)
    procedures: list[Procedure] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)


def _coverage(patient_id: str, member_id: str) -> Coverage:
    return Coverage(
        id=f"coverage-{patient_id}",
        status="active",
        beneficiary={"reference": f"Patient/{patient_id}"},
        payor=[{"display": "Acme Payer"}],
        subscriberId=member_id,
    )


def _build_lumbar_mri_patient_chart() -> SmartPatientChart:
    pid = LUMBAR_MRI_PATIENT_ID
    patient = Patient(
        id=pid,
        name=[{"family": "Adams", "given": ["Daniel", "X"]}],
        birthDate="1958-04-12",
        gender="male",
    )
    condition = Condition(
        id=f"condition-lbp-{pid}",
        clinicalStatus={"coding": [{"code": "active"}]},
        code={
            "coding": [{"system": "http://snomed.info/sct", "code": "279039007", "display": "Low back pain"}]
        },
        subject={"reference": f"Patient/{pid}"},
        onsetDateTime=(ANCHOR_DATE - timedelta(weeks=2)).isoformat(),
    )
    red_flag = Observation(
        id=f"observation-redflag-{pid}",
        status="final",
        code={
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "298180004",
                    "display": "Progressive neurologic deficit",
                }
            ]
        },
        subject={"reference": f"Patient/{pid}"},
        effectiveDateTime=(ANCHOR_DATE - timedelta(weeks=1)).isoformat(),
        valueBoolean=True,
    )
    return SmartPatientChart(
        patient=patient,
        coverage=_coverage(pid, "MBR-9001"),
        conditions=[condition],
        observations=[red_flag],
    )


def _build_busulfan_patient_chart() -> SmartPatientChart:
    pid = BUSULFAN_PATIENT_ID
    patient = Patient(
        id=pid,
        name=[{"family": "Reyes", "given": ["Maria"]}],
        birthDate="1979-09-03",
        gender="female",
    )
    condition = Condition(
        id=f"condition-aml-{pid}",
        clinicalStatus={"coding": [{"code": "active"}]},
        code={
            "coding": [
                {
                    "system": "http://snomed.info/sct",
                    "code": "91861009",
                    "display": "Acute myeloid leukemia, disease",
                }
            ]
        },
        subject={"reference": f"Patient/{pid}"},
        onsetDateTime=(ANCHOR_DATE - timedelta(weeks=12)).isoformat(),
    )
    fev1 = Observation(
        id=f"observation-fev1-{pid}",
        status="final",
        code={"coding": [{"system": "http://loinc.org", "code": "20150-9", "display": "FEV1/FVC"}]},
        subject={"reference": f"Patient/{pid}"},
        effectiveDateTime=(ANCHOR_DATE - timedelta(weeks=2)).isoformat(),
        valueInteger=82,
    )
    hepatic_function = Observation(
        id=f"observation-hepatic-{pid}",
        status="final",
        code={
            "coding": [
                {
                    "system": "http://loinc.org",
                    "code": "1975-2",
                    "display": "Bilirubin.total [Mass/volume] in Serum or Plasma",
                }
            ]
        },
        subject={"reference": f"Patient/{pid}"},
        effectiveDateTime=(ANCHOR_DATE - timedelta(weeks=2)).isoformat(),
        valueBoolean=True,
    )
    return SmartPatientChart(
        patient=patient,
        coverage=_coverage(pid, "MBR-9002"),
        conditions=[condition],
        observations=[fev1, hepatic_function],
    )


PATIENTS: dict[str, SmartPatientChart] = {
    LUMBAR_MRI_PATIENT_ID: _build_lumbar_mri_patient_chart(),
    BUSULFAN_PATIENT_ID: _build_busulfan_patient_chart(),
}

# provider/chart_data.py's 4 EHR demo patients -- a separate, independent fixture set by
# design (see module docstring), but all four use the same lumbar-mri-pa scenario as
# LUMBAR_MRI_PATIENT_ID above, so once DATA_BACKEND=healthlake unifies both services
# against the same real HealthLake data, they're worth exposing here too so the CDS Hooks
# sandbox's "Change Patient" picker can drive all four PAMA Imaging outcomes (approved /
# approved-expedited / denied / pended), not just the one LUMBAR_MRI_PATIENT_ID covers.
# Listed by id only -- no chart data is duplicated here. Not resolvable under the "memory"
# backend, since these ids only exist in provider/chart_data.py's in-memory fixtures, not
# this module's PATIENTS dict; get_chart(...) below returns None for them in that case.
PROVIDER_PATIENT_IDS: list[str] = [
    "patient-approved-conservative",
    "patient-red-flag",
    "patient-denied",
    "patient-pended-incomplete-docs",
]

# Every patient id this mock SMART-on-FHIR server can be asked about -- used by
# search_patient's no-filter branch (payer/smart_fhir.py) to populate the sandbox's
# "Change Patient" list.
ALL_KNOWN_PATIENT_IDS: list[str] = [*PATIENTS.keys(), *PROVIDER_PATIENT_IDS]


async def _get_chart_from_healthlake(patient_id: str) -> SmartPatientChart | None:
    patient = await healthlake_client.read("Patient", patient_id)
    if patient is None:
        return None
    coverages = await healthlake_client.search_all("Coverage", {"beneficiary": f"Patient/{patient_id}"})
    conditions = await healthlake_client.search_all("Condition", {"subject": f"Patient/{patient_id}"})
    procedures = await healthlake_client.search_all("Procedure", {"subject": f"Patient/{patient_id}"})
    observations = await healthlake_client.search_all("Observation", {"subject": f"Patient/{patient_id}"})
    return SmartPatientChart(
        patient=Patient.parse_obj(patient),
        coverage=Coverage.parse_obj(coverages[0]),
        conditions=[Condition.parse_obj(c) for c in conditions],
        procedures=[Procedure.parse_obj(p) for p in procedures],
        observations=[Observation.parse_obj(o) for o in observations],
    )


async def get_chart(patient_id: str) -> SmartPatientChart | None:
    if DATA_BACKEND == "healthlake":
        return await _get_chart_from_healthlake(patient_id)
    return PATIENTS.get(patient_id)
