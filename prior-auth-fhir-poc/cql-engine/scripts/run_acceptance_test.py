#!/usr/bin/env python3
"""
HTTP-level acceptance check for the cql-engine sidecar's POST /evaluate endpoint.

Evaluates the sample "LumbarMriPA" CQL library from the task spec against each of the three
sample patient bundles under testdata/, and asserts the exact required result values. Invoked by
run_acceptance_test.sh once the service is up on localhost:8082; can also be run standalone
against an already-running instance.
"""
import json
import sys
import urllib.request
import urllib.error
from pathlib import Path

CQL_ENGINE_DIR = Path(__file__).resolve().parent.parent
TESTDATA = CQL_ENGINE_DIR / "testdata"

LIBRARY_TEXT = """library LumbarMriPA version '1.0.0'

using FHIR version '4.0.1'

include FHIRHelpers version '4.0.1' called FHIRHelpers

parameter "Evaluation Date" Date default Today()

context Patient

define "LowBackPainCondition":
  First([Condition])

define "symptom-duration-weeks":
  case
    when "LowBackPainCondition" is null then 0
    else weeks between date from FHIRHelpers.ToDateTime("LowBackPainCondition".onset as FHIR.dateTime) and "Evaluation Date"
  end

define "PhysicalTherapyProcedures":
  [Procedure] P
    where exists ( P.code.coding K where K.code = '91251008' )

define "EarliestPTDate":
  Min("PhysicalTherapyProcedures" PT return date from FHIRHelpers.ToDateTime(PT.performed as FHIR.dateTime))

define "conservative-treatment-weeks":
  case
    when "EarliestPTDate" is null then 0
    else weeks between "EarliestPTDate" and "Evaluation Date"
  end

define "RedFlagObservation":
  First([Observation] O
    where exists ( O.code.coding K where K.code = '298180004' ))

define "red-flag-symptoms":
  case
    when "RedFlagObservation" is null then false
    else "RedFlagObservation".value as FHIR.boolean
  end
"""

CASES = [
    ("patient-approved-conservative.json", {
        "symptom-duration-weeks": 10,
        "conservative-treatment-weeks": 8,
        "red-flag-symptoms": False,
    }),
    ("patient-red-flag.json", {
        "symptom-duration-weeks": 2,
        "conservative-treatment-weeks": 0,
        "red-flag-symptoms": True,
    }),
    ("patient-denied.json", {
        "symptom-duration-weeks": 3,
        "conservative-treatment-weeks": 1,
        "red-flag-symptoms": False,
    }),
]


def main() -> int:
    all_passed = True

    for filename, expected in CASES:
        bundle = json.loads((TESTDATA / filename).read_text())

        request_body = {
            "library": LIBRARY_TEXT,
            "parameters": {"Evaluation Date": "2026-08-01"},
            "patientBundle": bundle,
        }

        req = urllib.request.Request(
            "http://localhost:8082/evaluate",
            data=json.dumps(request_body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                response_body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            status = e.code
            response_body = json.loads(e.read().decode("utf-8"))

        print(f"=== {filename} (HTTP {status}) ===")

        if status != 200:
            print(f"FAIL: expected HTTP 200, got {status}: {response_body}")
            all_passed = False
            continue

        results = response_body.get("results", {})
        for key, expected_value in expected.items():
            actual_value = results.get(key)
            ok = actual_value == expected_value
            print(f"  [{'OK' if ok else 'MISMATCH'}] {key}: expected={expected_value!r} actual={actual_value!r}")
            if not ok:
                all_passed = False

    print()
    if all_passed:
        print("ALL ACCEPTANCE CHECKS PASSED")
        return 0
    print("ACCEPTANCE CHECKS FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
