import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Cookie, HTTPException


@dataclass(frozen=True)
class LaunchState:
    """Everything a callback needs that cannot ride along in the redirect."""

    iss: str
    launch: str | None
    code_verifier: str
    token_endpoint: str


_LAUNCH_STATES: dict[str, LaunchState] = {}


def save_launch_state(
    *,
    iss: str,
    launch: str | None,
    code_verifier: str,
    token_endpoint: str,
) -> str:
    """Persist launch context and return the opaque `state` naming it."""
    state = secrets.token_urlsafe(32)
    _LAUNCH_STATES[state] = LaunchState(
        iss=iss,
        launch=launch,
        code_verifier=code_verifier,
        token_endpoint=token_endpoint,
    )
    return state


def pop_launch_state(state: str) -> LaunchState | None:
    """Consume the context for `state`, or None if unknown or already used."""
    return _LAUNCH_STATES.pop(state, None)


@dataclass
class Session:
    id: str
    iss: str
    access_token: str
    scopes: list[str]
    expires_at: datetime
    need_patient_banner: bool = False
    patient_id: str | None = None
    encounter_id: str | None = None

    fhir_user: str | None = None
    id_token: str | None = None


SESSION_ID_TO_SESSION_MAP: dict[str, Session] = {}


SESSION_COOKIE = "smart_sid"
_EXPIRY_MARGIN = timedelta(seconds=60)


def require_session(
    smart_sid: Annotated[str | None, Cookie()] = None,
) -> Session:
    session = SESSION_ID_TO_SESSION_MAP.get(smart_sid) if smart_sid else None
    if session is None:
        raise HTTPException(status_code=401)
    if session.expires_at <= datetime.now(timezone.utc):
        SESSION_ID_TO_SESSION_MAP.pop(session.id, None)
        raise HTTPException(status_code=401)
    return session


def save_session(payload: dict, *, iss: str) -> Session:
    """Record a token response as a session.

    Args:
        payload: Decoded JSON body from the token endpoint.
        iss: FHIR server the tokens are good against.

    Returns:
        The stored session; its `id` is the opaque value for the cookie.
    """
    id_token = payload.get("id_token")
    fhir_user = None
    if id_token:
        # Display only: the signature is NOT verified (see roadmap §10).
        try:
            body = id_token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            fhir_user = claims.get("fhirUser")
        except (IndexError, ValueError):
            pass

    session = Session(
        id=secrets.token_urlsafe(32),
        iss=iss,
        access_token=payload["access_token"],
        scopes=payload.get("scope", "").split(),
        expires_at=datetime.now(timezone.utc)
        + timedelta(seconds=int(payload.get("expires_in", 0)))
        - _EXPIRY_MARGIN,
        need_patient_banner=bool(payload.get("need_patient_banner", False)),
        patient_id=payload.get("patient"),
        encounter_id=payload.get("encounter"),
        fhir_user=fhir_user,
        id_token=id_token,
    )
    SESSION_ID_TO_SESSION_MAP[session.id] = session
    return session


def new_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE `code_verifier` and its S256 `code_challenge`.

    Returns:
        The verifier to keep server-side and the challenge to send to the
        authorization endpoint, both base64url-encoded without padding.
    """
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def require_patient(session: Session) -> str:
    """The patient comes from the SMART launch context, never from the request."""
    if not session.patient_id:
        raise HTTPException(
            status_code=409,
            detail="No patient in launch context. Launch the app from a patient chart.",
        )
    return session.patient_id
