"""End-to-end tests over the real CRD -> DTR -> PAS flow for each demo patient."""
import httpx


def _place_order(provider_url: str, patient_id: str, procedure_code: str = "72148") -> dict:
    resp = httpx.post(
        f"{provider_url}/orders",
        json={"patient_id": patient_id, "procedure_code": procedure_code},
        timeout=30.0,  # generous -- the async/pended scenario polls for a few seconds
    )
    resp.raise_for_status()
    return resp.json()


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


def test_missing_documentation_goes_async_then_resolves(services):
    trace = _place_order(services["provider"], "patient-pended-incomplete-docs")
    assert trace["pa_required"] is True
    assert trace["async"] is True
    assert trace["async_review"]["polls"] >= 1
    assert trace["decision"]["outcome"] == "complete"
    assert trace["decision"]["disposition"] == "Denied (after peer-to-peer review)"
    assert "symptom-duration-weeks" not in {
        item["linkId"] for item in trace["questionnaire_response"]["item"]
    }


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
