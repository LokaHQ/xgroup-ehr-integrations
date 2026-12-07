# SMART on FHIR - EHR Launch Type PoC

This repo is a minimal implementation of the SMART on FHIR standard on top of a simple
Strands-based chatbot that can access FHIR records.

The repo structure is divided between the chatbot and the SMART implementation:

```
ehr-smart-on-fhir-poc
├── app
│   ├── smart
│   │   ├── fhir.py # FHIR connection utilities
│   │   ├── router.py # SMART and auth endpoints
│   │   └── session.py # Basic FHIR in-memory session management
│   ├── static # Chatbot UI
│   │   └── index.html
│   ├── agent.py # Strands chatbot implementation
│   └── main.py
└── ...
```

Session management is done in-memory using plain python dicts. You'll want to switch
those for a proper DB before actually deploying anything from here.

## Running the PoC

Create a `.env` file in the repo root first (compose reads it via `env_file`; see
[Epic Sandbox Setup](#epic-sandbox-setup) for the values). You can `cp .sample.env .env`
and fill the required values.

Then start the app with

```shell
docker compose up --build
docker compose exec ollama ollama pull llama3.2:1b  # first run only
```

which will expose the chatbot UI at [localhost:8080](http://localhost:8080).

Under compose the agent runs on the bundled Ollama container (`llama3.2:1b` by default,
override with `OLLAMA_MODEL`); until the model is pulled, `/chat` returns a 502. Without
`OLLAMA_HOST` set (e.g. running with `uv run uvicorn app.main:app --port 8080`) the agent
uses AWS Bedrock instead, so AWS credentials are required.

This app uses the [EHR launch type](#smart-on-fhir-overview), so in order to run it
properly you need to launch it from within a EHR (you can do so with the
[Epic on FHIR Sandbox](#epic-sandbox-setup)). Once your EHR instance is ready, launch
the service and use the chatbot from the UI.

## SMART on FHIR Overview

SMART on FHIR is a standard for connecting healthcare apps to EHR systems and granting
access to clinical data, and it is based on OAuth 2.0 and OpenID connect. This PoC
implements the EHR launch type, in which a clinician or patient opens the app from
within their existing EHR session, passing along context like patient or encounter.

The core EHR launch SMART sequence starts with the `/launch` endpoint and a series of
redirects (more in depth docs at
[the official spec](https://build.fhir.org/ig/HL7/smart-app-launch/en/app-launch.html)):

```mermaid
sequenceDiagram
	participant E as EHR
	participant B as User's browser
	box App
		participant U as Chatbot UI
		participant launch as /launch
		participant callback as /callback
		participant DB@{ "type" : "database" }
	end
	participant A as Authorization server (IdP)
	participant F as FHIR server

	E->>B: Open the app's launch URL with</br>iss and launch token
	B->>launch: GET /launch?iss&launch
	launch->>F: GET {iss}/.well-known/smart-configuration
	F->>launch: authorization and token endpoints
	Note over launch: Create verifier and</br>challenge pair
	Note over launch: Build URL params</br>(client_id, redirect_uri, challenge, etc.)
	launch->>DB: Store launch state
	launch->>B: 302 to authorization endpoint
	B->>A: GET authorization endpoint
	Note over A: Check client_id and redirect_uri</br>against the app registration.</br>Resolve launch token to EHR context.</br>User is already signed in to the EHR.
	A->>B: 302 to redirect_uri with code and state
	B->>callback: GET /callback?code&state
	callback->>DB: Fetch launch state
	Note over callback: Validate no errors and</br>valid launch state
	callback->>A: POST token endpoint (code + verifier)
	A->>callback: Access token and launch context</br>(patient, encounter, ...)
	callback->>DB: Save session
	callback->>B: 302 to / with session cookie
	B->>U: Load authenticated UI
	U-->>F: Later: FHIR reads and searches</br>with the access token (via the backend)
```

In this PoC the "DB" in the diagram is a set of in-process Python dicts.

### Roles and app registration

SMART separates three server roles, even when one vendor hosts them together:

- **EHR**: starts the launch and issues the opaque `launch` token that identifies the
  clinician's current context (patient, encounter).
- **Authorization server (IdP)**: validates the app, resolves the `launch` token,
  authenticates and authorizes the user, and issues the authorization code and access
  token. The app talks to it twice: the browser is redirected to its authorization
  endpoint (front channel), and the app backend posts to its token endpoint (back
  channel).
- **FHIR server**: the resource server. It validates the bearer token on each API call
  and publishes `/.well-known/smart-configuration`, which is how the app finds the
  authorization and token endpoints from `iss` alone.

Epic serves the authorization and FHIR endpoints from the same deployment, which is why
the PoC never configures a separate IdP URL: the app discovers it from `iss`.

Registration is **manual and out of band**. The EHR launch flow has no registration
step, so the app must be registered with the IdP beforehand. In the Epic sandbox that
means creating the app in the Epic on FHIR portal (see
[Epic Sandbox Setup](#epic-sandbox-setup)). Registration produces the `client_id` and
fixes the exact redirect URI (`{APP_BASE_URL}/callback`), the registered APIs and the
public or confidential client type. If the IdP does not recognize the `client_id` or
the redirect URI does not match, it rejects the authorize request, so the failure
shows up at the "GET authorization endpoint" step.

This PoC uses an opaque session cookie for authenticating the UI against the DB. It can
also be done using a JWT if there are different auth requirements, which would need a
slightly different implementation of the UI-BE contract, but the token exchange and
overall SMART flow would stay the same.

## Epic Sandbox Setup

Epic provides a [sandbox](https://fhir.epic.com/) you can use to test out your
application (reach out to the team for credentials to the account). You will need to
create an app that:

- Has `Clinicians or Administrative Users` as the application audience.
- Has `{APP_BASE_URL}/callback` registered as a redirect URI. It must match exactly,
  since it is the `redirect_uri` the app sends to the authorization endpoint.
- Has permissions to use at least the incoming APIs the chatbot requires (all use R4).
  Tip: enable both `Read` and `Search` for each, since the agent searches first and then
  reads individual resources by id:
  - `Patient.Read` (required: the UI patient banner calls it on load, and the agent
    resolves `Patient` searches to a read of the launch patient)
  - `AllergyIntolerance.Read/Search`
  - `Condition.Read/Search` (Problems)
  - `Observation.Read/Search` (Labs, Vitals and Social History; Epic lists these as
    separate APIs and the agent uses `category` to pick between them)
  - `MedicationRequest.Read/Search`
  - `Procedure.Read/Search`
  - `Immunization.Read/Search`
  - `Encounter.Read/Search`
  - `DiagnosticReport.Read/Search`
  - `CarePlan.Read/Search`

  This list mirrors the resource types named in the agent's system prompt
  (`app/agent.py`). Epic grants access based on the APIs registered on the app, and the
  exact labels in the registration UI may differ slightly (e.g. `(Results)`,
  `(Problems)`). A missing API surfaces as an `{"error": ...}` from the tool (usually a
  403), and a 401/403 also invalidates the user's session, so if the chat suddenly asks
  you to relaunch, check the registered APIs first. Any other resource type the model
  tries will fail the same way.

- The app doesn't need to register dynamic clients nor is it a confidential client.
- Uses SMART v1. The app is a public client and authenticates the token exchange with
  PKCE (S256) only, so no client secret or JWKS/public key is needed.

Once the application is configured (either in sandbox or production mode) set these in
`.env`:

- `EPIC_CLIENT_ID`: the Non-Production (or Production) Client ID Epic shows for your app.
- `APP_BASE_URL`: the public base URL of the app (e.g. the ngrok https URL).

Then launch it from the
[Launching Your App from Epic](https://fhir.epic.com/Documentation?docId=launching)
documentation page, using `{APP_BASE_URL}/launch` as the launch URL. Note that after
creating/updating an app it can take some time (up to several hours) for it to be usable.

Things that are preconfigured in `docker-compose.yaml` and rarely need changing:

- `ALLOWED_ISS` is the Epic sandbox R4 FHIR base URL; `/launch` rejects any other `iss`.
- `SMART_SCOPES` is `launch openid fhirUser`. It does not request `patient/*.read`
  scopes: against Epic, data access is governed by the APIs registered on the app, not
  by the scopes in the authorize request. If you point the app at a non-Epic server,
  you will likely need to add the matching `patient/<Resource>.read` scopes.
