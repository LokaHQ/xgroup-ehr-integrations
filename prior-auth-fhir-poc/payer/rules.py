"""
Rules-lite adjudication for the PAS $submit operation.

Stands in for a real payer's medical-necessity/adjudication engine. Reads
the answers a real DTR CQL library would have prepopulated (here,
prepopulated by provider/dtr_client.py) and applies a small, explicit rule
set matching the policy summary in payer/pa_policy.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from fhir.resources.R4B.questionnaireresponse import QuestionnaireResponse

Outcome = Literal["approved", "denied", "pended"]

REQUIRED_LINK_IDS = ["symptom-duration-weeks", "conservative-treatment-weeks", "red-flag-symptoms"]
CONSERVATIVE_TREATMENT_THRESHOLD_WEEKS = 6


@dataclass(frozen=True)
class AdjudicationResult:
    outcome: Outcome
    disposition: str
    reason: str


def extract_answers(qr: QuestionnaireResponse) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for item in qr.item or []:
        if not item.answer:
            continue
        value_fields = ("valueBoolean", "valueInteger", "valueString", "valueDecimal")
        for field in value_fields:
            value = getattr(item.answer[0], field, None)
            if value is not None:
                answers[item.linkId] = value
                break
    return answers


def adjudicate(qr: QuestionnaireResponse) -> AdjudicationResult:
    answers = extract_answers(qr)

    missing = [link_id for link_id in REQUIRED_LINK_IDS if link_id not in answers]
    if missing:
        return AdjudicationResult(
            outcome="pended",
            disposition="Pended for peer-to-peer review",
            reason=f"Missing required documentation: {', '.join(missing)}",
        )

    if answers["red-flag-symptoms"] is True:
        return AdjudicationResult(
            outcome="approved",
            disposition="Approved (expedited)",
            reason="Red-flag symptoms present; conservative treatment requirement waived.",
        )

    conservative_weeks = answers["conservative-treatment-weeks"]
    if conservative_weeks >= CONSERVATIVE_TREATMENT_THRESHOLD_WEEKS:
        return AdjudicationResult(
            outcome="approved",
            disposition="Approved",
            reason=(
                f"{conservative_weeks} weeks of documented conservative treatment "
                f"meets the {CONSERVATIVE_TREATMENT_THRESHOLD_WEEKS}-week policy threshold."
            ),
        )

    return AdjudicationResult(
        outcome="denied",
        disposition="Denied",
        reason=(
            f"Only {conservative_weeks} weeks of documented conservative treatment; "
            f"policy requires {CONSERVATIVE_TREATMENT_THRESHOLD_WEEKS} weeks absent "
            "red-flag symptoms."
        ),
    )
