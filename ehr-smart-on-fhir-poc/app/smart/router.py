import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.smart.fhir import FhirClient, http_client
from app.smart.session import (
    SESSION_COOKIE,
    SESSION_ID_TO_SESSION_MAP,
    Session,
    new_pkce_pair,
    pop_launch_state,
    require_patient,
    require_session,
    save_launch_state,
    save_session,
)

EPIC_CLIENT_ID = os.environ.get("EPIC_CLIENT_ID", "")
APP_BASE_URL = os.environ.get("APP_BASE_URL", "")


@dataclass(frozen=True)
class SmartConfig:
    """The subset of a server's SMART configuration this app acts on."""

    authorization_endpoint: str
    token_endpoint: str


HttpClient = Annotated[httpx.Client, Depends(http_client)]

logger = logging.getLogger(__name__)
router = APIRouter()


_DISCOVERY_CACHE: dict[str, SmartConfig] = {}


def discover(client: httpx.Client, iss: str) -> SmartConfig:
    """Fetch (and cache per `iss`) the server's SMART endpoints."""
    if iss in _DISCOVERY_CACHE:
        return _DISCOVERY_CACHE[iss]
    try:
        response = client.get(f"{iss}/.well-known/smart-configuration")
        config = response.json() if response.is_success else {}
    except (httpx.HTTPError, ValueError):
        logger.exception("SMART discovery failed for %s", iss)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY) from None

    authorize = config.get("authorization_endpoint")
    token = config.get("token_endpoint")
    if not (authorize and token):
        logger.error("SMART discovery for %s lacked endpoints", iss)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY)
    _DISCOVERY_CACHE[iss] = SmartConfig(
        authorization_endpoint=authorize, token_endpoint=token
    )
    return _DISCOVERY_CACHE[iss]


@router.get("/launch")
def launch(iss: str, launch: str, client: HttpClient):
    iss = iss.rstrip("/")
    if iss != os.environ.get("ALLOWED_ISS", "").rstrip("/"):
        raise HTTPException(status_code=400, detail="iss not allowed")

    smart_config = discover(client, iss)
    verifier, challenge = new_pkce_pair()
    state = save_launch_state(
        iss=iss,
        launch=launch,
        code_verifier=verifier,
        token_endpoint=smart_config.token_endpoint,
    )
    params = {
        "response_type": "code",
        "client_id": EPIC_CLIENT_ID,
        "redirect_uri": f"{APP_BASE_URL}/callback",
        "scope": os.environ.get("SMART_SCOPES", ""),
        "state": state,
        "aud": iss,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "launch": launch,
    }

    url = httpx.URL(smart_config.authorization_endpoint).copy_merge_params(params)
    return RedirectResponse(str(url))


@router.get("/callback")
def callback(
    client: HttpClient,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    if error is not None:
        logger.error(
            "Error on callback. error='%s', error description='%s'",
            error,
            error_description,
        )
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"{error}: {error_description or ''}"
        )
    if state is None or code is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST)

    if (launch_state := pop_launch_state(state)) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST)

    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": f"{APP_BASE_URL}/callback",
        "code_verifier": launch_state.code_verifier,
        "client_id": EPIC_CLIENT_ID,
    }
    try:
        response = client.post(launch_state.token_endpoint, data=form)
    except httpx.HTTPError:
        logger.exception("token exchange with %s failed", launch_state.token_endpoint)
        raise HTTPException(502, "token exchange failed") from None
    if not response.is_success:
        logger.error(
            "token exchange with %s failed: HTTP %s %s",
            launch_state.token_endpoint,
            response.status_code,
            response.text,
        )
        raise HTTPException(502, "token exchange failed")

    session = save_session(response.json(), iss=launch_state.iss)
    max_age = max(
        0, int((session.expires_at - datetime.now(timezone.utc)).total_seconds())
    )
    response = RedirectResponse("/")
    response.set_cookie(
        SESSION_COOKIE,
        session.id,
        max_age=max_age,
        path="/",
        httponly=True,
        secure=True,
        samesite="none",
    )
    return response


class PatientBanner(BaseModel):
    id: str
    name: str
    birth_date: str | None = None
    gender: str | None = None


class WhoAmI(BaseModel):
    patient: PatientBanner
    encounter: str | None = None
    scopes: list[str]
    fhir_user: str | None = None
    need_patient_banner: bool


def _display_name(patient: dict) -> str:
    """Pick a printable name from a FHIR Patient resource."""
    names = patient.get("name") or []
    official = next(
        (n for n in names if n.get("use") == "official"),
        names[0] if names else {},
    )
    given = " ".join(official.get("given", []))
    family = official.get("family", "")
    return f"{given} {family}".strip() or official.get("text") or "Unknown"


@router.get("/whoami", response_model=WhoAmI)
def whoami(
    session: Annotated[Session, Depends(require_session)],
    client: HttpClient,
) -> WhoAmI:
    """Launch context for the UI: active patient, encounter, user and grants.

    EHRs expect a SMART app to show who the active patient is, so the clinician
    can notice if the app is out of sync with the chart.
    """
    patient_id = require_patient(session)
    fhir = FhirClient(
        client=client,
        iss=session.iss,
        access_token=session.access_token,
        patient_id=patient_id,
    )
    patient: dict[str, Any] = fhir.read("Patient", patient_id)
    if "error" in patient:
        if fhir.expired:
            SESSION_ID_TO_SESSION_MAP.pop(session.id, None)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED)
        logger.error("Patient/%s read failed: %s", patient_id, patient["error"])
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "FHIR server error")

    return WhoAmI(
        patient=PatientBanner(
            id=patient_id,
            name=_display_name(patient),
            birth_date=patient.get("birthDate"),
            gender=patient.get("gender"),
        ),
        encounter=session.encounter_id,
        scopes=session.scopes,
        fhir_user=session.fhir_user,
        need_patient_banner=session.need_patient_banner,
    )
