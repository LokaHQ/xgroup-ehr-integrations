"""
Mock SMART-on-FHIR server + DTR SMART app launch support.

Backs the "Start DTR documentation" card link (payer/crd.py) with a real,
launchable SMART app -- its own container (see dtr-app/), not served here --
instead of a placeholder URL. Implements just enough of the SMART App Launch
Framework to work end to end from the public CDS Hooks sandbox
(sandbox.cds-hooks.org), plus that sandbox's own launch convenience:

- `POST {fhirServer}/_services/smart/Launch` -- not part of the FHIR or SMART
  spec; it's the SMART Health IT Launcher's own convention for handing a CDS
  Client a `launch_id` bound to a patient/appContext. The CDS Hooks sandbox
  calls this itself, relative to whatever FHIR server it has configured,
  right before opening a card's `type: "smart"` link -- reverse-engineered
  from the sandbox's own bundled JS (`sn` in app.bundle.js), since there's no
  public spec page for it: it POSTs `{launchUrl, parameters: {patient,
  appContext, smart_messaging_origin}}` and expects `{launch_id}` back, then
  opens `{launchUrl}?launch={launch_id}&iss={fhirServer}`.
- `GET /fhir/metadata` + `GET /fhir/.well-known/smart-configuration` -- SMART
  discovery, advertising this server's authorize/token endpoints.
- `GET /fhir/oauth/authorize` + `POST /fhir/oauth/token` -- a minimal OAuth2
  authorization-code exchange. No real login or consent screen -- this POC
  doesn't model security anywhere else either (see shared/fhir_utils.py) --
  it auto-approves whatever launch context `_services/smart/Launch` already
  registered.
- `GET /fhir/Patient`, `/fhir/Coverage`, `/fhir/Condition`, `/fhir/Procedure`,
  `/fhir/Observation` -- the chart data (payer/smart_patient_data.py) the DTR
  SMART app reads to prepopulate the Questionnaire it gets back from
  Questionnaire/$questionnaire-package (payer/dtr.py).
- `POST /_services/cql/evaluate` -- proxies to the cql-engine sidecar so the
  browser-based SMART app can evaluate CQL without its own CORS setup; this
  payer API already has open CORS (payer/main.py) for browser callers.

State (launch contexts, auth codes) is in-memory and single-use -- same POC
simulation caveat as payer/subscriptions.py: not durable, not shared across
replicas.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from payer.config import CQL_ENGINE_BASE_URL, PAYER_PUBLIC_BASE_URL
from payer.pa_policy import lookup_policy_by_questionnaire_id
from payer.questionnaires import QUESTIONNAIRE_CANONICAL_URLS
from payer.smart_patient_data import ALL_KNOWN_PATIENT_IDS, LUMBAR_MRI_PATIENT_ID, get_chart
from shared.fhir_utils import fhir_response, make_bundle

router = APIRouter()

FHIR_BASE_URL = f"{PAYER_PUBLIC_BASE_URL}/fhir"
AUTHORIZE_URL = f"{FHIR_BASE_URL}/oauth/authorize"
TOKEN_URL = f"{FHIR_BASE_URL}/oauth/token"


@dataclass
class LaunchContext:
    patient_id: str
    app_context: str | None
    launch_url: str


@dataclass
class AuthCode:
    launch_id: str
    redirect_uri: str


_LAUNCH_CONTEXTS: dict[str, LaunchContext] = {}
_AUTH_CODES: dict[str, AuthCode] = {}


@router.get("/fhir/metadata")
def capability_statement():
    """Hand-rolled and minimal -- just enough for a SMART discovery client
    (and the CDS Hooks sandbox's own "is this endpoint reachable" check) to
    find this server's OAuth endpoints. Not a conformance-checked
    CapabilityStatement."""
    return JSONResponse(
        {
            "resourceType": "CapabilityStatement",
            "status": "active",
            "date": "2026-01-01",
            "kind": "instance",
            "fhirVersion": "4.0.1",
            "format": ["json"],
            "rest": [
                {
                    "mode": "server",
                    "security": {
                        "extension": [
                            {
                                "url": "http://fhir-registry.smarthealthit.org/StructureDefinition/oauth-uris",
                                "extension": [
                                    {"url": "authorize", "valueUri": AUTHORIZE_URL},
                                    {"url": "token", "valueUri": TOKEN_URL},
                                ],
                            }
                        ]
                    },
                }
            ],
        }
    )


@router.get("/fhir/.well-known/smart-configuration")
def smart_configuration():
    return JSONResponse(
        {
            "authorization_endpoint": AUTHORIZE_URL,
            "token_endpoint": TOKEN_URL,
            "capabilities": ["launch-ehr", "client-public", "context-ehr-patient"],
            "grant_types_supported": ["authorization_code"],
        }
    )


@router.post("/fhir/_services/smart/Launch")
async def smart_launch(request: Request):
    """The CDS Hooks sandbox calls this itself, relative to the `fhirServer`
    it has configured (hence the `/fhir` prefix), right before opening a
    card's `type: "smart"` link, to obtain a `launch_id` it appends to that
    link as `?launch=...&iss=...`."""
    body = await request.json()
    parameters = body.get("parameters", {})
    launch_id = uuid.uuid4().hex
    _LAUNCH_CONTEXTS[launch_id] = LaunchContext(
        patient_id=parameters.get("patient", LUMBAR_MRI_PATIENT_ID),
        app_context=parameters.get("appContext"),
        launch_url=body.get("launchUrl"),
    )
    return JSONResponse({"launch_id": launch_id})


@router.get("/fhir/oauth/authorize")
def authorize(response_type: str, client_id: str, redirect_uri: str, scope: str, state: str, launch: str):
    """No real login/consent -- auto-approves whatever `_services/smart/Launch`
    already registered against `launch`, matching this POC's lack of a real
    security model anywhere else (see shared/fhir_utils.py)."""
    if launch not in _LAUNCH_CONTEXTS:
        raise HTTPException(status_code=400, detail=f"Unknown launch context '{launch}'")

    code = uuid.uuid4().hex
    _AUTH_CODES[code] = AuthCode(launch_id=launch, redirect_uri=redirect_uri)
    return RedirectResponse(url=f"{redirect_uri}?{urlencode({'code': code, 'state': state})}")


@router.post("/fhir/oauth/token")
async def token(request: Request):
    # Parsed by hand rather than via Request.form() -- Starlette's form parser requires
    # python-multipart even for plain x-www-form-urlencoded bodies, an extra dependency
    # this single field doesn't warrant.
    form = parse_qs((await request.body()).decode())
    code = form.get("code", [None])[0]
    auth_code = _AUTH_CODES.pop(code, None) if code else None
    if auth_code is None:
        raise HTTPException(status_code=400, detail="Unknown or already-used authorization code")

    launch_context = _LAUNCH_CONTEXTS.pop(auth_code.launch_id, None)
    if launch_context is None:
        raise HTTPException(status_code=400, detail="Launch context expired or already consumed")

    questionnaire_canonical = (
        QUESTIONNAIRE_CANONICAL_URLS.get(launch_context.app_context) if launch_context.app_context else None
    )
    policy = (
        lookup_policy_by_questionnaire_id(launch_context.app_context) if launch_context.app_context else None
    )
    return JSONResponse(
        {
            "access_token": uuid.uuid4().hex,
            "token_type": "bearer",
            "expires_in": 3600,
            "scope": "patient/*.read launch",
            "patient": launch_context.patient_id,
            # Not standard SMART token response fields -- POC conveniences so the DTR app
            # doesn't have to guess which Questionnaire canonical the appContext maps to, or
            # which procedure code/display to put on the Claim it submits at the end.
            "questionnaireCanonical": questionnaire_canonical,
            "procedureCode": policy.code if policy else None,
            "procedureCodeSystem": policy.code_system if policy else None,
            "procedureDisplay": policy.display if policy else None,
        }
    )


@router.get("/fhir/Patient/{patient_id}")
async def read_patient(patient_id: str):
    chart = await get_chart(patient_id)
    if chart is None:
        raise HTTPException(status_code=404, detail=f"Unknown patient '{patient_id}'")
    return fhir_response(chart.patient)


@router.get("/fhir/Patient")
async def search_patient(patient: str | None = None):
    """No `patient` param means the caller wants every known demo patient -- either just
    confirming this looks like a working FHIR server (e.g. the CDS Hooks sandbox's own
    "Change FHIR Server" check, which GETs /Patient with no filter), or, notably, the
    sandbox's "Change Patient" picker itself, which populates its dropdown from exactly
    this search. Returns every id in ALL_KNOWN_PATIENT_IDS that resolves under the current
    DATA_BACKEND -- under "memory" that's just the 2 original SMART patients; under
    "healthlake" it's those 2 plus provider/chart_data.py's 4 EHR patients too, since
    HealthLake unifies both services' data (see payer/smart_patient_data.py)."""
    if patient:
        chart = await get_chart(patient)
        patients = [chart.patient] if chart else []
    else:
        charts = await asyncio.gather(*(get_chart(pid) for pid in ALL_KNOWN_PATIENT_IDS))
        patients = [chart.patient for chart in charts if chart is not None]
    return fhir_response(make_bundle(patients, bundle_type="searchset"))


@router.get("/fhir/Coverage")
async def search_coverage(patient: str | None = None):
    chart = await get_chart(patient) if patient else None
    return fhir_response(make_bundle([chart.coverage] if chart else [], bundle_type="searchset"))


@router.get("/fhir/Condition")
async def search_condition(patient: str | None = None):
    chart = await get_chart(patient) if patient else None
    return fhir_response(make_bundle(chart.conditions if chart else [], bundle_type="searchset"))


@router.get("/fhir/Procedure")
async def search_procedure(patient: str | None = None):
    chart = await get_chart(patient) if patient else None
    return fhir_response(make_bundle(chart.procedures if chart else [], bundle_type="searchset"))


@router.get("/fhir/Observation")
async def search_observation(patient: str | None = None):
    chart = await get_chart(patient) if patient else None
    return fhir_response(make_bundle(chart.observations if chart else [], bundle_type="searchset"))


@router.post("/_services/cql/evaluate")
async def cql_evaluate_proxy(request: Request):
    body = await request.json()
    async with httpx.AsyncClient(base_url=CQL_ENGINE_BASE_URL) as client:
        resp = await client.post("/evaluate", json=body, timeout=30.0)
        resp.raise_for_status()
        return JSONResponse(resp.json())
