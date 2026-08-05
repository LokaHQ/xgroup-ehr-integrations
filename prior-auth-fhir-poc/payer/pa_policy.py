"""
Payer's prior-authorization policy table.

Rules-lite by design: a POC stand-in for what a real payer would drive off
a medical policy engine. Keyed by CPT/HCPCS code so the CRD hook can decide,
for a given draft order, whether PA is required and which DTR Questionnaire
documents the requirement.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyEntry:
    code: str
    display: str
    pa_required: bool
    questionnaire_id: str
    policy_summary: str


POLICY_TABLE: dict[str, PolicyEntry] = {
    "72148": PolicyEntry(
        code="72148",
        display="MRI lumbar spine without contrast",
        pa_required=True,
        questionnaire_id="lumbar-mri-pa",
        policy_summary=(
            "Advanced imaging of the lumbar spine requires prior authorization "
            "unless red-flag symptoms are present. Absent red flags, at least "
            "6 weeks of documented conservative treatment is required."
        ),
    ),
}


def lookup_policy(code: str) -> PolicyEntry | None:
    return POLICY_TABLE.get(code)
