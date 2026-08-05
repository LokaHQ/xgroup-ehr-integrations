"""End-to-end tests over the real CRD -> DTR -> PAS flow for each demo patient."""
import time

import httpx

from payer.subscriptions import ASYNC_REVIEW_DELAY_SECONDS


def _place_order(provider_url: str, patient_id: str, procedure_code: str = "72148") -> dict:
    resp = httpx.post(
        f"{provider_url}/orders",
        json={"patient_id": patient_id, "procedure_code": procedure_code},
        timeout=10.0,
    )
    resp.raise_for_status()
    return resp.json()


def _wait_for_resolution(
    provider_url: str, claim_id: str, timeout: float = ASYNC_REVIEW_DELAY_SECONDS + 15.0
) -> dict:
    """Polling here is test-only -- standing in for whatever a human or a
    real EHR UI would do to notice its own record changed. It is not part
    of the async mechanism under test: that's the payer's Subscription
    rest-hook push to provider/main.py's POST /pas-updates, which already
    ran (or didn't) by the time this polls."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = httpx.get(f"{provider_url}/claims/{claim_id}", timeout=5.0)
        resp.raise_for_status()
        record = resp.json()
        if record["status"] == "resolved":
            return record
        time.sleep(0.2)
    raise TimeoutError(f"Claim {claim_id} was not resolved within {timeout}s")


def test_conservative_treatment_met_is_approved(services):
    trace = _place_order(services["provider"], "patient-approved-conservative")
    assert trace["pa_required"] is True
    assert trace["decision"]["outcome"] == "complete"
    assert trace["decision"]["disposition"] == "Approved"
    assert trace["decision"]["preAuthRef"] is not None


def test_red_flag_symptoms_approved_expedited(services):
    trace = _place_order(services["provider"], "patient-red-flag")
    assert trace["pa_required"] is True
    assert trace["decision"]["outcome"] == "complete"
    assert trace["decision"]["disposition"] == "Approved (expedited)"
    assert trace["decision"]["preAuthRef"] is not None


def test_insufficient_conservative_treatment_is_denied(services):
    trace = _place_order(services["provider"], "patient-denied")
    assert trace["pa_required"] is True
    assert trace["decision"]["outcome"] == "complete"
    assert trace["decision"]["disposition"] == "Denied"
    assert trace["decision"]["preAuthRef"] is None


def test_missing_documentation_returns_pended_immediately_then_resolves_via_webhook(services):
    start = time.monotonic()
    trace = _place_order(services["provider"], "patient-pended-incomplete-docs")
    elapsed = time.monotonic() - start

    # The whole point of the fix: /orders does not block for the review delay.
    assert elapsed < ASYNC_REVIEW_DELAY_SECONDS
    assert trace["pa_required"] is True
    assert trace["async"] is True
    assert trace["decision"]["outcome"] == "complete"
    assert trace["decision"]["disposition"] == "Pended for peer-to-peer review"
    assert "symptom-duration-weeks" not in {
        item["linkId"] for item in trace["questionnaire_response"]["item"]
    }

    # The payer's background review resolves later and pushes the result via a
    # rest-hook Subscription to the provider's POST /pas-updates -- not polling.
    record = _wait_for_resolution(services["provider"], trace["claim_id"])
    assert record["decision"]["disposition"] == "Denied (after peer-to-peer review)"


def test_unlisted_procedure_code_requires_no_pa(services):
    trace = _place_order(services["provider"], "patient-denied", procedure_code="99999")
    assert trace["pa_required"] is False
    assert trace["crd_cards"] == []


def test_unknown_patient_returns_404(services):
    resp = httpx.post(
        f"{services['provider']}/orders",
        json={"patient_id": "does-not-exist"},
        timeout=10.0,
    )
    assert resp.status_code == 404
