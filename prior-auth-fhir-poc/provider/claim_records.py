"""
In-memory mirror of what the provider's own EHR system-of-record would hold
for each submitted claim -- written right after `$submit` returns (see
provider/pas_client.py), and again whenever the payer's Subscription
rest-hook push (provider/main.py's `POST /pas-updates`) delivers the final
decision for a claim that was pended. Not durable; a real EHR would persist
this instead of holding it in a process dict.
"""
from __future__ import annotations

from dataclasses import dataclass

from fhir.resources.R4B.claimresponse import ClaimResponse


@dataclass
class ClaimRecord:
    claim_id: str
    status: str  # "pended" | "resolved"
    claim_response: ClaimResponse


_RECORDS: dict[str, ClaimRecord] = {}


def save(claim_id: str, claim_response: ClaimResponse, status: str) -> None:
    _RECORDS[claim_id] = ClaimRecord(claim_id, status, claim_response)


def get(claim_id: str) -> ClaimRecord | None:
    return _RECORDS.get(claim_id)
