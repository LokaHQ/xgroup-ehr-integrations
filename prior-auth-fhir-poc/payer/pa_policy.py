"""
Payer's prior-authorization policy table.

Rules-lite by design: a POC stand-in for what a real payer would drive off
a medical policy engine. Keyed by procedure/drug code (CPT/HCPCS for orders,
RxNorm for medications) so the CRD hook can decide, for a given draft order,
whether PA is required and which DTR Questionnaire documents the requirement.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyEntry:
    code: str
    code_system: str
    display: str
    pa_required: bool
    questionnaire_id: str
    policy_summary: str


POLICY_TABLE: dict[str, PolicyEntry] = {
    "72148": PolicyEntry(
        code="72148",
        code_system="http://www.ama-assn.org/go/cpt",
        display="MRI lumbar spine without contrast",
        pa_required=True,
        questionnaire_id="lumbar-mri-pa",
        policy_summary=(
            "Advanced imaging of the lumbar spine requires prior authorization "
            "unless red-flag symptoms are present. Absent red flags, at least "
            "6 weeks of documented conservative treatment is required."
        ),
    ),
    "197422": PolicyEntry(
        code="197422",
        code_system="http://www.nlm.nih.gov/research/umls/rxnorm",
        display="Busulfan 2 MG Oral Tablet",
        pa_required=True,
        questionnaire_id="busulfan-pa",
        policy_summary=(
            "Busulfan requires prior authorization to confirm a diagnosis "
            "indicating myeloablative conditioning (e.g. prior to hematopoietic "
            "stem cell transplant) and adequate baseline pulmonary and hepatic "
            "function before dispensing."
        ),
    ),
}


def lookup_policy(code: str) -> PolicyEntry | None:
    return POLICY_TABLE.get(code)


def lookup_policy_by_questionnaire_id(questionnaire_id: str) -> PolicyEntry | None:
    return next((p for p in POLICY_TABLE.values() if p.questionnaire_id == questionnaire_id), None)
