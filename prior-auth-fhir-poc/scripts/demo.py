#!/usr/bin/env python3
"""
Drives the full CRD -> DTR -> PAS flow against a running provider service
for each demo patient and prints a human-readable trace of each stage.

Usage:
    python scripts/demo.py
    PROVIDER_BASE_URL=http://localhost:8000 python scripts/demo.py
"""
from __future__ import annotations

import os
import sys
import time

import httpx

PROVIDER_BASE_URL = os.environ.get("PROVIDER_BASE_URL", "http://localhost:8000")

SCENARIOS = [
    ("patient-approved-conservative", "72148", "6+ weeks of conservative treatment documented"),
    ("patient-red-flag", "72148", "Red-flag neurologic symptoms present"),
    ("patient-denied", "72148", "Insufficient conservative treatment documented"),
    ("patient-pended-incomplete-docs", "72148", "Missing documentation -- triggers async peer-to-peer review"),
    ("patient-denied", "99999", "Procedure code with no PA policy on file"),
]


def _rule(char: str = "-", width: int = 72) -> str:
    return char * width


def run_scenario(patient_id: str, procedure_code: str, note: str) -> None:
    print(_rule("="))
    print(f"Patient: {patient_id}  |  Procedure: {procedure_code}  |  {note}")
    print(_rule("="))

    resp = httpx.post(
        f"{PROVIDER_BASE_URL}/orders",
        json={"patient_id": patient_id, "procedure_code": procedure_code},
        timeout=10.0,
    )
    resp.raise_for_status()
    trace = resp.json()

    order = trace["order"]["code"]["coding"][0]
    print(f"1. Order placed        : {order['code']} ({order['display']})")

    cards = trace["crd_cards"]
    if not cards:
        print("2. CRD                 : no policy match -- no card returned")
        print("   -> No prior authorization required. Order can proceed.\n")
        return

    for card in cards:
        print(f"2. CRD card            : [{card['indicator']}] {card['summary']}")

    if not trace["pa_required"]:
        print("   -> No prior authorization required. Order can proceed.\n")
        return

    qr_items = {i["linkId"]: next(iter(i["answer"][0].values())) for i in trace["questionnaire_response"]["item"]}
    print("3. DTR prepopulated answers (evaluated by the real cql-engine):")
    for link_id, value in qr_items.items():
        print(f"     - {link_id}: {value}")

    decision = trace["decision"]
    print("4. PAS decision (returned immediately, whether final or pended):")
    print(f"     - outcome      : {decision['outcome']}")
    print(f"     - disposition  : {decision['disposition']}")
    print(f"     - preAuthRef   : {decision['preAuthRef']}")

    if trace.get("async"):
        claim_id = trace["claim_id"]
        print(
            "5. Pended -> registered a Subscription with the payer; waiting for its "
            "rest-hook push to POST /pas-updates (not polling)..."
        )
        record = _wait_for_resolution(claim_id)
        if record is None:
            print(f"     - still pended after the wait window -- check GET /claims/{claim_id}")
        else:
            print("6. Webhook delivered -- this EHR's own claim record is now updated:")
            print(f"     - disposition  : {record['decision']['disposition']}")

    print()


def _wait_for_resolution(claim_id: str, timeout: float = 75.0) -> dict | None:
    """Demo-only polling of the *provider's own* record -- standing in for
    however a real EHR would notice its data changed (a UI refresh, a
    background job reading its own database). This is not the async
    mechanism itself: that's the payer's rest-hook push to POST
    /pas-updates, which has already happened (or not) by the time this
    checks; nothing here talks to the payer or blocks the original order."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = httpx.get(f"{PROVIDER_BASE_URL}/claims/{claim_id}", timeout=5.0)
        resp.raise_for_status()
        record = resp.json()
        if record["status"] == "resolved":
            return record
        time.sleep(0.5)
    return None


def main() -> int:
    try:
        httpx.get(f"{PROVIDER_BASE_URL}/health", timeout=3.0).raise_for_status()
    except httpx.HTTPError as exc:
        print(f"Provider service not reachable at {PROVIDER_BASE_URL}: {exc}", file=sys.stderr)
        print(
            "Start all three services first (payer, cql-engine, provider), e.g.: "
            "docker compose up  (or run them locally -- see README.md)",
            file=sys.stderr,
        )
        return 1

    for patient_id, procedure_code, note in SCENARIOS:
        run_scenario(patient_id, procedure_code, note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
