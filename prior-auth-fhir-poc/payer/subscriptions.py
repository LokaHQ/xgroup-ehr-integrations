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

import re
from dataclasses import dataclass

from fhir.resources.R4B.claimresponse import ClaimResponse
from fhir.resources.R4B.subscription import Subscription

ASYNC_REVIEW_DELAY_SECONDS = 60.0

_CRITERIA_RE = re.compile(r"Claim\?_id=(?P<claim_id>.+)")


@dataclass
class ClaimRecord:
    claim_id: str
    status: str  # "pended" | "resolved"
    claim_response: ClaimResponse


_CLAIM_RECORDS: dict[str, ClaimRecord] = {}
_SUBSCRIPTIONS: dict[str, Subscription] = {}


def save_claim_response(claim_id: str, claim_response: ClaimResponse, status: str) -> None:
    _CLAIM_RECORDS[claim_id] = ClaimRecord(claim_id, status, claim_response)


def get_claim_record(claim_id: str) -> ClaimRecord | None:
    return _CLAIM_RECORDS.get(claim_id)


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
