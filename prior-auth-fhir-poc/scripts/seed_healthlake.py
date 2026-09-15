#!/usr/bin/env python3
"""
Seeds AWS HealthLake with this POC's fixture patients -- the exact same
charts already defined in provider/chart_data.py (the EHR's 4 demo patients)
and payer/smart_patient_data.py (the 2 CDS Hooks sandbox patients), reused
directly rather than duplicated here -- so the provider/payer services can
pull real chart data from HealthLake instead of their in-memory fixtures when
run with DATA_BACKEND=healthlake (see README.md's "Running against real AWS
HealthLake" section).

Usage:
    cd prior-auth-fhir-poc
    python3 -m venv .venv && source .venv/bin/activate   # if not already set up
    pip install -r requirements.txt
    export AWS_PROFILE=loka-health-dev                     # or your own profile
    export HEALTHLAKE_DATASTORE_ENDPOINT="https://healthlake.<region>.amazonaws.com/datastore/<datastore-id>/r4/"
    export HEALTHLAKE_REGION=us-east-1                      # defaults to us-east-1
    python3 scripts/seed_healthlake.py

Safe to re-run: every resource is submitted as a PUT against its existing
fixture id (create-as-update), so this only ever creates-or-updates *this
POC's own* resources in one atomic transaction Bundle -- it never touches or
deletes anything else already in the data store (a shared dev datastore may
well have unrelated data in it already).

Note: HealthLake's search index lags writes by a few seconds. Wait ~10s after
this script finishes before exercising DATA_BACKEND=healthlake against the
provider/payer, or the first request or two may come back empty.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from payer.smart_patient_data import PATIENTS as SMART_PATIENTS  # noqa: E402
from provider.chart_data import CHARTS  # noqa: E402
from shared import healthlake_client  # noqa: E402
from shared.healthlake_config import HEALTHLAKE_DATASTORE_ENDPOINT  # noqa: E402


def _bundle_entry(resource) -> dict:
    resource_dict = json.loads(resource.json(exclude_none=True))
    resource_type = resource_dict["resourceType"]
    resource_id = resource_dict["id"]
    return {
        "resource": resource_dict,
        "request": {"method": "PUT", "url": f"{resource_type}/{resource_id}"},
    }


def _build_transaction_bundle() -> dict:
    entries: list[dict] = []
    for chart in CHARTS.values():
        entries.append(_bundle_entry(chart.patient))
        entries.append(_bundle_entry(chart.coverage))
        entries.extend(_bundle_entry(c) for c in chart.conditions)
        entries.extend(_bundle_entry(p) for p in chart.procedures)
        entries.extend(_bundle_entry(o) for o in chart.observations)
    for chart in SMART_PATIENTS.values():
        entries.append(_bundle_entry(chart.patient))
        entries.append(_bundle_entry(chart.coverage))
        entries.extend(_bundle_entry(c) for c in chart.conditions)
        entries.extend(_bundle_entry(o) for o in chart.observations)
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}


async def main() -> None:
    if not HEALTHLAKE_DATASTORE_ENDPOINT:
        raise SystemExit(
            "HEALTHLAKE_DATASTORE_ENDPOINT is not set, e.g.\n"
            '  export HEALTHLAKE_DATASTORE_ENDPOINT='
            '"https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/"'
        )

    bundle = _build_transaction_bundle()
    print(f"Submitting {len(bundle['entry'])} resources to {HEALTHLAKE_DATASTORE_ENDPOINT} ...\n")
    response = await healthlake_client.transaction(bundle)

    for entry, result in zip(bundle["entry"], response.get("entry", [])):
        outcome = result.get("response", {})
        print(f"  {entry['request']['url']:55s} -> {outcome.get('status', '?')}")

    print(
        "\nDone. HealthLake's search index can lag writes by a few seconds -- "
        "wait ~10s before running the provider/payer with DATA_BACKEND=healthlake."
    )


if __name__ == "__main__":
    asyncio.run(main())
