"""
Rules-lite adjudication for the PAS $submit operation.

Stands in for a real payer's medical-necessity/adjudication engine. Reads
the answers a real DTR CQL library would have prepopulated and applies a
small, explicit rule set matching the policy summary in payer/pa_policy.py
for whichever Questionnaire the submitted QuestionnaireResponse answers --
each policy scenario (lumbar MRI imaging, Busulfan) gets its own rule
function below, dispatched by the Questionnaire id parsed out of
QuestionnaireResponse.questionnaire (a relative "Questionnaire/{id}"
reference from the Python provider flow, or a "{canonical-url}|{version}"
reference from the DTR SMART app -- both end in the same "/{id}" segment).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Literal

from fhir.resources.R4B.questionnaireresponse import QuestionnaireResponse

Outcome = Literal["approved", "denied", "pended"]

CONSERVATIVE_TREATMENT_THRESHOLD_WEEKS = 6
BASELINE_FEV1_THRESHOLD_PERCENT = 50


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


def _questionnaire_id(qr: QuestionnaireResponse) -> str | None:
    reference = qr.questionnaire
    if not reference:
        return None
    return reference.split("|")[0].rstrip("/").rsplit("/", 1)[-1]


def _missing_required(answers: dict[str, Any], required_link_ids: list[str]) -> list[str]:
    return [link_id for link_id in required_link_ids if link_id not in answers]


def _pended(missing: list[str]) -> AdjudicationResult:
    return AdjudicationResult(
        outcome="pended",
        disposition="Pended for peer-to-peer review",
        reason=f"Missing required documentation: {', '.join(missing)}",
    )


def _adjudicate_lumbar_mri(answers: dict[str, Any]) -> AdjudicationResult:
    required = ["symptom-duration-weeks", "conservative-treatment-weeks", "red-flag-symptoms"]
    missing = _missing_required(answers, required)
    if missing:
        return _pended(missing)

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


def _adjudicate_busulfan(answers: dict[str, Any]) -> AdjudicationResult:
    required = ["confirmed-diagnosis", "baseline-fev1-percent", "hepatic-function-adequate"]
    missing = _missing_required(answers, required)
    if missing:
        return _pended(missing)

    if not answers["confirmed-diagnosis"]:
        return AdjudicationResult(
            outcome="denied",
            disposition="Denied",
            reason="No confirmed diagnosis indicating myeloablative conditioning is documented.",
        )

    if not answers["hepatic-function-adequate"]:
        return AdjudicationResult(
            outcome="denied",
            disposition="Denied",
            reason="Hepatic function is not documented as adequate for treatment.",
        )

    fev1_percent = answers["baseline-fev1-percent"]
    if fev1_percent >= BASELINE_FEV1_THRESHOLD_PERCENT:
        return AdjudicationResult(
            outcome="approved",
            disposition="Approved",
            reason=(
                f"Baseline FEV1 ({fev1_percent}% predicted) meets the "
                f"{BASELINE_FEV1_THRESHOLD_PERCENT}% policy threshold, with confirmed "
                "diagnosis and adequate hepatic function."
            ),
        )

    return AdjudicationResult(
        outcome="denied",
        disposition="Denied",
        reason=(
            f"Baseline FEV1 ({fev1_percent}% predicted) is below the "
            f"{BASELINE_FEV1_THRESHOLD_PERCENT}% policy threshold; treatment risk "
            "requires additional review."
        ),
    )


_ADJUDICATORS: dict[str, Callable[[dict[str, Any]], AdjudicationResult]] = {
    "lumbar-mri-pa": _adjudicate_lumbar_mri,
    "busulfan-pa": _adjudicate_busulfan,
}


def adjudicate(qr: QuestionnaireResponse) -> AdjudicationResult:
    answers = extract_answers(qr)
    questionnaire_id = _questionnaire_id(qr)
    adjudicator = _ADJUDICATORS.get(questionnaire_id) if questionnaire_id else None
    if adjudicator is None:
        return AdjudicationResult(
            outcome="pended",
            disposition="Pended for peer-to-peer review",
            reason=f"No adjudication policy configured for questionnaire '{questionnaire_id}'.",
        )
    return adjudicator(answers)
