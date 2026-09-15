"""
Mock EHR chart data.

Three patients, each shaped to exercise a different PAS adjudication
outcome once a lumbar MRI order is placed for them:

- patient-approved-conservative: enough documented conservative treatment
- patient-red-flag: red-flag neuro finding, PA approved on an expedited basis
- patient-denied: insufficient conservative treatment, no red flags

Dates are anchored to a fixed reference date (rather than "today") so demo
runs are reproducible regardless of when they're executed -- the CQL
"Evaluation Date" parameter passed to cql-engine (see provider/dtr_client.py)
uses this same anchor instead of the real current date.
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

ANCHOR_DATE = date(2026, 8, 1)


@dataclass
class PatientChart:
    patient: Patient
    coverage: Coverage
    conditions: list[Condition] = field(default_factory=list)
    procedures: list[Procedure] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)


def _patient(pid: str, family: str, given: str, birth_date: str, gender: str) -> Patient:
    return Patient(
        id=pid,
        name=[{"family": family, "given": [given]}],
        birthDate=birth_date,
        gender=gender,
    )


def _coverage(pid: str, member_id: str) -> Coverage:
    return Coverage(
        id=f"coverage-{pid}",
        status="active",
        beneficiary={"reference": f"Patient/{pid}"},
        payor=[{"display": "Acme Payer"}],
        subscriberId=member_id,
    )


def _low_back_pain_condition(pid: str, onset_weeks_ago: int) -> Condition:
    onset = ANCHOR_DATE - timedelta(weeks=onset_weeks_ago)
    return Condition(
        id=f"condition-lbp-{pid}",
        clinicalStatus={"coding": [{"code": "active"}]},
        code={
            "coding": [{"system": "http://snomed.info/sct", "code": "279039007", "display": "Low back pain"}]
        },
        subject={"reference": f"Patient/{pid}"},
        onsetDateTime=onset.isoformat(),
    )


def _pt_procedure(pid: str, idx: int, weeks_ago: int) -> Procedure:
    performed = ANCHOR_DATE - timedelta(weeks=weeks_ago)
    return Procedure(
        id=f"procedure-pt-{pid}-{idx}",
        status="completed",
        code={
            "coding": [{"system": "http://snomed.info/sct", "code": "91251008", "display": "Physical therapy"}]
        },
        subject={"reference": f"Patient/{pid}"},
        performedDateTime=performed.isoformat(),
    )


def _red_flag_observation(pid: str, weeks_ago: int) -> Observation:
    observed = ANCHOR_DATE - timedelta(weeks=weeks_ago)
    return Observation(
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
        effectiveDateTime=observed.isoformat(),
        valueBoolean=True,
    )


def _build_charts() -> dict[str, PatientChart]:
    charts: dict[str, PatientChart] = {}

    pid = "patient-approved-conservative"
    charts[pid] = PatientChart(
        patient=_patient(pid, "Alvarez", "Maria", "1975-03-14", "female"),
        coverage=_coverage(pid, "MBR-1001"),
        conditions=[_low_back_pain_condition(pid, onset_weeks_ago=10)],
        procedures=[_pt_procedure(pid, i, weeks_ago=w) for i, w in enumerate([8, 6, 4, 2], start=1)],
    )

    pid = "patient-red-flag"
    charts[pid] = PatientChart(
        patient=_patient(pid, "Chen", "David", "1988-11-02", "male"),
        coverage=_coverage(pid, "MBR-1002"),
        conditions=[_low_back_pain_condition(pid, onset_weeks_ago=2)],
        observations=[_red_flag_observation(pid, weeks_ago=1)],
    )

    pid = "patient-denied"
    charts[pid] = PatientChart(
        patient=_patient(pid, "Okafor", "Grace", "1990-07-22", "female"),
        coverage=_coverage(pid, "MBR-1003"),
        conditions=[_low_back_pain_condition(pid, onset_weeks_ago=3)],
        procedures=[_pt_procedure(pid, 1, weeks_ago=1)],
    )

    pid = "patient-pended-incomplete-docs"
    charts[pid] = PatientChart(
        # No Condition on file at all -- the low back pain diagnosis itself hasn't been
        # coded into the chart yet, so CQL can't compute symptom-duration-weeks (it comes
        # back null, not 0), which is what makes this hit the "missing required
        # documentation" -> pended branch in payer/rules.py.
        patient=_patient(pid, "Nguyen", "Linh", "1982-01-30", "female"),
        coverage=_coverage(pid, "MBR-1004"),
    )

    return charts


CHARTS: dict[str, PatientChart] = _build_charts()

# This POC's own fixed roster of demo patient ids -- needed regardless of DATA_BACKEND,
# since a real HealthLake datastore may hold many other, unrelated patients (this project's
# shared dev datastore already does: pre-loaded Synthea synthetic data). GET /patients should
# only ever list *this* POC's demo patients, not everything in the store.
KNOWN_PATIENT_IDS: list[str] = list(CHARTS.keys())


async def _get_chart_from_healthlake(patient_id: str) -> PatientChart | None:
    patient = await healthlake_client.read("Patient", patient_id)
    if patient is None:
        return None
    coverages = await healthlake_client.search_all("Coverage", {"beneficiary": f"Patient/{patient_id}"})
    conditions = await healthlake_client.search_all("Condition", {"subject": f"Patient/{patient_id}"})
    procedures = await healthlake_client.search_all("Procedure", {"subject": f"Patient/{patient_id}"})
    observations = await healthlake_client.search_all("Observation", {"subject": f"Patient/{patient_id}"})
    return PatientChart(
        patient=Patient.parse_obj(patient),
        coverage=Coverage.parse_obj(coverages[0]),
        conditions=[Condition.parse_obj(c) for c in conditions],
        procedures=[Procedure.parse_obj(p) for p in procedures],
        observations=[Observation.parse_obj(o) for o in observations],
    )


async def get_chart(patient_id: str) -> PatientChart | None:
    if DATA_BACKEND == "healthlake":
        return await _get_chart_from_healthlake(patient_id)
    return CHARTS.get(patient_id)
