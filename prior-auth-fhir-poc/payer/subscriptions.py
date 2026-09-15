"""
In-memory payer-side state for the async pended-claim workflow.

Per the Da Vinci PAS IG, `$submit` always responds synchronously with a
ClaimResponse -- even a pended one -- and clients wanting to know when a
pended claim resolves are expected to register a rest-hook Subscription
rather than poll. This module tracks the two things that requires:

- The current ClaimResponse for every submitted claim (`ClaimRecord`),
  so `Claim/$inquire` (payer/pas.py) can answer out-of-band status checks.
- Any Subscription registered against a claim (`POST /Subscription`,
  payer/pas.py), so the background review job knows where to push the
  final ClaimResponse once it resolves.

This is a POC simulation: in-process dicts (not durable, not shared across
payer replicas), a fixed review delay, and Subscription.criteria matching
is a simplified exact "Claim?_id=<id>" string match rather than the real
FHIR search evaluation a Subscriptions server would perform.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from fhir.resources.R4B.claim import Claim
from fhir.resources.R4B.claimresponse import ClaimResponse
from fhir.resources.R4B.questionnaireresponse import QuestionnaireResponse
from fhir.resources.R4B.subscription import Subscription

from shared import healthlake_client
from shared.healthlake_config import DATA_BACKEND

ASYNC_REVIEW_DELAY_SECONDS = 60.0

_CRITERIA_RE = re.compile(r"Claim\?_id=(?P<claim_id>.+)")


@dataclass
class ClaimRecord:
    claim_id: str
    status: str  # "pended" | "resolved"
    claim_response: ClaimResponse


_CLAIM_RECORDS: dict[str, ClaimRecord] = {}
_SUBSCRIPTIONS: dict[str, Subscription] = {}


async def save_claim_response(
    claim_id: str,
    claim_response: ClaimResponse,
    status: str,
    claim: Claim | None = None,
    questionnaire_response: QuestionnaireResponse | None = None,
) -> None:
    _CLAIM_RECORDS[claim_id] = ClaimRecord(claim_id, status, claim_response)
    if DATA_BACKEND != "healthlake":
        return
    # Submit the claim data to HealthLake -- the Claim/QuestionnaireResponse are only
    # written once (the initial $submit call passes them; the later resolved-decision
    # save from _run_peer_to_peer_review doesn't need to re-send them), the ClaimResponse
    # is (re-)written every time the decision changes.
    if claim is not None:
        await healthlake_client.put("Claim", claim.id, json.loads(claim.json(exclude_none=True)))
    if questionnaire_response is not None and questionnaire_response.id:
        await healthlake_client.put(
            "QuestionnaireResponse",
            questionnaire_response.id,
            json.loads(questionnaire_response.json(exclude_none=True)),
        )
    await healthlake_client.put(
        "ClaimResponse", claim_response.id, json.loads(claim_response.json(exclude_none=True))
    )


async def get_claim_record(claim_id: str) -> ClaimRecord | None:
    record = _CLAIM_RECORDS.get(claim_id)
    if record is None or DATA_BACKEND != "healthlake":
        return record
    # Pull the ClaimResponse back from HealthLake by id -- a real read of what
    # save_claim_response wrote above, not just this process's own copy of it.
    persisted = await healthlake_client.read("ClaimResponse", record.claim_response.id)
    if persisted is None:
        return record
    return ClaimRecord(claim_id, record.status, ClaimResponse.parse_obj(persisted))


def register_subscription(subscription: Subscription) -> str | None:
    """Stores the subscription keyed by the claim id parsed from its
    criteria. Returns that claim id, or None if criteria didn't match the
    one supported form."""
    match = _CRITERIA_RE.fullmatch(subscription.criteria)
    if not match:
        return None
    claim_id = match.group("claim_id")
    _SUBSCRIPTIONS[claim_id] = subscription
    return claim_id


def get_subscription(claim_id: str) -> Subscription | None:
    return _SUBSCRIPTIONS.get(claim_id)
