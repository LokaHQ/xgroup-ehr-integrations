# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

PoC of a SMART on FHIR **EHR launch** app (targeting the Epic sandbox) that, once authorized, exposes a patient-scoped LLM chatbot. Stack: FastAPI + httpx + Strands Agents (Bedrock by default, Ollama when `OLLAMA_HOST` is set). Python 3.14 (`.python-version`), managed with uv.

## Commands

```bash
uv sync                                                # install deps (incl. dev group)
uv run uvicorn app.main:app --reload --port 8080       # run locally
docker compose up --build                              # app + ollama on :8080 / :11434
docker compose exec ollama ollama pull llama3.2:1b     # first run: pull the model compose points at
uv run pre-commit run --all-files                      # ruff-format, ruff-check --fix, mypy, file hygiene
```

- ruff and mypy are not project dependencies; they run through pre-commit (or ad hoc via `uvx ruff check .`). Ruff config is in `ruff.toml` (`B008` is ignored for FastAPI `Depends()`).
- There is no test suite yet.
- Under compose, `./app` is bind-mounted and uvicorn runs with `--reload --reload-dir app`, so code edits reload without a rebuild. Dependency changes still need `--build`.

## Configuration

| Var | Read | Purpose |
| --- | --- | --- |
| `EPIC_CLIENT_ID`, `APP_BASE_URL` | `.env`, at import of `app/smart/router.py` | OAuth client id; public base URL (redirect URI is `{APP_BASE_URL}/callback`) |
| `ALLOWED_ISS` | per request | Only `iss` accepted on `/launch` (exact match, trailing `/` stripped) |
| `SMART_SCOPES` | per request | `scope` sent to the authorize endpoint |
| `OLLAMA_HOST`, `OLLAMA_MODEL` | per `/chat` | Switch the agent from Bedrock to Ollama (model default `llama3.1`; compose sets `llama3.2:1b`) |

The session cookie is `Secure; SameSite=None` (the app runs inside the EHR iframe), so the browser flow needs HTTPS and an `APP_BASE_URL` that matches the redirect URI registered with Epic.

## Architecture

Request flow across `app/smart/router.py`, `app/smart/session.py`, `app/smart/fhir.py`, `app/agent.py`, `app/main.py`:

1. **`GET /launch?iss&launch`** — `iss` checked against `ALLOWED_ISS`; SMART discovery (`/.well-known/smart-configuration`, cached per `iss` in-process); PKCE S256 pair generated; launch context stored under a random `state`; redirect to the authorize endpoint with `aud=iss` and the `launch` token.
2. **`GET /callback`** — `state` is consumed (single use); authorization-code exchange as a **public client** (`client_id` + PKCE verifier, no client authentication); token response becomes a `Session`; opaque session id set in cookie `smart_sid`.
3. **`GET /whoami`** — patient banner + launch context for the UI.
4. **`POST /chat`** — one-shot, **no conversation history**: a fresh Strands agent is built per request.
5. **`GET /`** — `app/static/index.html`, a single-file UI that calls `/whoami` and `/chat`.

Invariants worth preserving:

- **All state is in-process dicts** (`_LAUNCH_STATES`, `SESSION_ID_TO_SESSION_MAP`, `_DISCOVERY_CACHE`). Single worker only; a restart logs everyone out. Session expiry is token `expires_in` minus a 60s margin.
- **Patient identity comes only from the launch context** (`require_patient(session)`), never from the request body or the model. `FhirClient.search` always adds `patient={id}`; `FhirClient.read` re-checks ownership via `_belongs_to_patient` since a read-by-id bypasses search scoping. Searching `Patient` short-circuits to reading the session's own patient.
- **Tools get the FHIR client through Strands invocation state**, not closures or globals: `/chat` passes `invocation_state={FHIR_STATE_KEY: FhirClient(...)}` and the `@tool(context=True)` functions read it from `ToolContext`.
- **`FhirClient` never raises to the agent.** Failures (bad type/id syntax, HTTP errors, wrong patient) return `{"error": ...}` so the model can retry. On 401/403 it sets `fhir.expired = True`; callers (`/chat`, `/whoami`) check it afterwards, drop the session and return 401.
- Search results are compacted by `summarize()` to `{resourceType, id, date, display}` and return the server `total` so the model can detect truncation; `limit` is clamped to 1–50. Full reads strip the `text` narrative.
- `id_token` claims are decoded **without signature verification** and used for display only (`fhir_user`).
- `FhirClient` uses a synchronous `httpx.Client` (created per request by the `http_client` dependency, 10s timeout).
