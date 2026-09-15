# Prior Authorization FHIR POC

A mock provider (EHR) and payer implementing the Da Vinci prior-authorization
workflow end to end:

```
Provider places an order
        |
        v
CRD  (CDS Hooks order-select) -- payer returns a PA-required card
        |
        v
DTR  (Documentation)          -- Questionnaire + CQL Library fetched via
                                  $questionnaire-package, evaluated by a
                                  real CQL engine to prepopulate answers
        |
        v
PAS  (Claim $submit)          -- Claim + QuestionnaireResponse Bundle submitted
        |
        v
Payer decision                -- ClaimResponse: approved / denied / pended
```

This is a **POC**, not a fully spec-conformant implementation of the Da
Vinci CRD / DTR / PAS Implementation Guides -- but the DTR prepopulation
step runs on a **real CQL engine** (see below), not a mock:

- CDS Hooks cards use a simplified `coverage-information` extension (a
  couple of fields) rather than the full CRD IG extension.
- DTR prepopulation is real: the payer hosts an actual CQL `Library`
  ([`payer/cql_libraries.py`](payer/cql_libraries.py)) linked from the
  Questionnaire via both a top-level `cqf-library` extension and each
  item's SDC `initialExpression` extension
  ([`payer/questionnaires.py`](payer/questionnaires.py)), served together
  via the Da Vinci DTR IG's `Questionnaire/$questionnaire-package`
  operation ([`payer/dtr.py`](payer/dtr.py)). The provider
  ([`provider/dtr_client.py`](provider/dtr_client.py)) calls that
  operation, resolves each item's `initialExpression` against the Library
  CQL text it got back, and evaluates it against the patient's chart using
  [`cql-engine/`](cql-engine/) -- a Java sidecar built on `cqframework`'s
  CQL-to-ELM translator and `cql-engine` evaluator. No Python
  re-implements the measures; the CQL text is the single source of truth
  for how each answer is computed.
- PAS adjudication in [`payer/rules.py`](payer/rules.py) is still a
  small, explicit rule set standing in for a real payer's
  utilization-management engine (adjudication isn't a CQL concern). Every
  claim gets a synchronous `ClaimResponse` -- per the PAS IG's 15-second
  synchronous-response requirement, even claims needing peer-to-peer review
  (missing required documentation): those come back immediately too, just
  flagged pended, and the client learns the final decision later via a
  rest-hook `Subscription` push ([`payer/subscriptions.py`](payer/subscriptions.py),
  [`provider/pas_client.py`](provider/pas_client.py)) rather than polling --
  simulated in-process (a fixed delay, not a real review queue, not
  durable across restarts), but a genuine async round trip, not a fake
  status string and not a blocking poll loop.

FHIR resources are modeled with [`fhir.resources`](https://pypi.org/project/fhir.resources/)
(R4B module -- functionally equivalent to R4 for the resources used here;
R4B was picked because it's the newest `fhir.resources` line compatible
with Pydantic v2, which FastAPI 0.115 requires).

## The clinical scenario

Every demo run is the same order: an **MRI lumbar spine without contrast**
(CPT `72148`). The payer's policy (`payer/pa_policy.py`) requires prior
authorization for this procedure, documented via a Questionnaire
(`payer/questionnaires.py`) covering:

- `symptom-duration-weeks`
- `conservative-treatment-weeks` (PT, NSAIDs, etc.)
- `red-flag-symptoms` (progressive neuro deficit, cauda equina, etc.)
- `prior-imaging` (optional)

Adjudication rule (`payer/rules.py`):

1. Missing required answers -> **pended** for peer-to-peer review (async,
   see below).
2. Red-flag symptoms present -> **approved**, expedited (conservative
   treatment requirement waived).
3. >= 6 weeks of documented conservative treatment -> **approved**.
4. Otherwise -> **denied**.

Four mock patients in `provider/chart_data.py` exercise all four outcomes:

| Patient ID                             | Chart facts                                    | Outcome                          |
|-----------------------------------------|-------------------------------------------------|------------------------------------|
| `patient-approved-conservative`        | 8 weeks of PT documented, no red flags          | Approved                          |
| `patient-red-flag`                     | Red-flag neuro finding, minimal PT              | Approved (expedited)              |
| `patient-denied`                       | Only 1 week of PT, no red flags                 | Denied                            |
| `patient-pended-incomplete-docs`       | No Condition on file at all (undocumented diagnosis) | Pended -> async peer-to-peer review -> Denied |

Chart dates are anchored to a fixed reference date (`ANCHOR_DATE` in
`provider/chart_data.py`) rather than "today", so demo output doesn't drift
as the calendar advances.

## Architecture

```
provider/            mock EHR (port 8000)
  chart_data.py         patient chart fixtures (Condition/Procedure/Observation)
  crd_client.py          fires the CDS Hooks order-select hook
  dtr_client.py           calls Questionnaire/$questionnaire-package, evaluates CQL via cql-engine
  pas_client.py           builds the Claim Bundle, calls payer $submit, registers a
                            Subscription (never polls) if the response is pended
  claim_records.py        this EHR's own record of each claim's current status
  main.py                /orders orchestrates the whole flow; also hosts the
                            POST /pas-updates rest-hook receiver + GET /claims/{id}

payer/                mock payer (port 8001)
  pa_policy.py           which procedure/drug codes require PA
  questionnaires.py      DTR Questionnaire definitions (with initialExpression extensions)
  cql_libraries.py       DTR CQL Library content (the actual clinical logic)
  crd.py                 CDS Hooks discovery + order-select/order-sign/patient-view services
  dtr.py                 Questionnaire/$questionnaire-package operation (Da Vinci DTR IG)
  smart_fhir.py          mock SMART-on-FHIR server + launch support for dtr-app/
  rules.py               adjudication logic (dispatches per-questionnaire)
  subscriptions.py       in-memory claim-status + Subscription registry (simulated
                            peer-to-peer review queue + rest-hook notification)
  pas.py                 Claim $submit + $inquire + Subscription operations
  main.py

dtr-app/              real, launchable DTR SMART app -- its own container (React +
                        Vite, built and served via nginx, port 8003). Does the EHR
                        launch + OAuth2 code exchange against payer/smart_fhir.py,
                        calls Questionnaire/$questionnaire-package, evaluates CQL
                        (proxied through the payer to cql-engine), renders the form,
                        and submits Claim/$submit -- see dtr-app/src/.

cql-engine/           generic CQL evaluation microservice (Java, port 8082)
  translates CQL -> ELM and evaluates it against a FHIR Bundle supplied
  inline in the request -- no live FHIR server, no domain-specific logic
  baked in. See cql-engine/ for build/run details.

shared/
  cds_hooks.py           CDS Hooks wire-format Pydantic models
  fhir_utils.py          Bundle/Parameters helpers, FHIR JSON response helper
```

The provider always calls the payer, and the payer's questionnaire logic
always runs through the cql-engine sidecar, over real HTTP -- there's no
in-process shortcut anywhere, so all three services genuinely exercise the
wire format between them. The payer also calls back into the provider
(the rest-hook Subscription push described below), so the dependency isn't
one-directional. Default base URLs: `PAYER_BASE_URL`
(`http://localhost:8001`), `CQL_ENGINE_BASE_URL` (`http://localhost:8082`),
and `PROVIDER_BASE_URL` (`http://localhost:8000`, used by the provider to
tell the payer where to push pended-claim notifications). The DTR SMART app
(`dtr-app/`, port 8003) is a separate container the payer only knows about
via `DTR_APP_PUBLIC_BASE_URL` (`http://localhost:8003`), used solely to build
the CRD card's `type: "smart"` link -- the app itself talks directly to the
payer at runtime (browser-side), not through any build-time coupling.

### A note on `fhir.resources` + FastAPI

`fhir.resources` models are Pydantic v1 (via Pydantic v2's `pydantic.v1`
compat shim), while FastAPI/Pydantic v2 don't understand them as
`response_model`s. Endpoints that return FHIR resources build them with
`fhir.resources` classes and serialize with `shared.fhir_utils.fhir_response()`,
which calls the resource's own `.json()` (so FHIR choice-type fields like
`value[x]` serialize correctly) and wraps it in a Starlette `JSONResponse`
with `application/fhir+json`. CDS Hooks payloads (cards, discovery) are
plain Pydantic v2 models and go through FastAPI's normal response handling.

## What happens on `POST /orders`

Hitting `POST /orders` on the provider (port 8000) triggers the full
orchestration in `provider/main.py`'s `place_order()`. For a request like:

```bash
curl -X POST localhost:8000/orders -H "Content-Type: application/json" \
  -d '{"patient_id": "patient-approved-conservative", "procedure_code": "72148"}'
```

```mermaid
sequenceDiagram
    actor Client
    participant Provider as Provider (EHR)<br/>:8000
    participant Payer as Payer<br/>:8001
    participant CQL as cql-engine<br/>:8082

    Client->>Provider: POST /orders<br/>{patient_id, procedure_code}
    Provider->>Provider: look up chart<br/>build draft ServiceRequest

    Provider->>Payer: POST /cds-services/crd-order-select<br/>(CDS Hooks, draftOrders Bundle)
    Payer->>Payer: look up procedure code<br/>in PA policy table
    Payer-->>Provider: CDS Hooks response (cards)

    alt No PA required (no policy match)
        Provider-->>Client: trace { pa_required: false }
    else PA required
        Provider->>Payer: POST /Questionnaire/$questionnaire-package<br/>Parameters{ coverage, order, questionnaire: canonical url }
        Payer-->>Provider: Parameters{ packagebundle: Bundle[Questionnaire, QuestionnaireResponse(draft), Library...] }

        Provider->>Provider: resolve each item's initialExpression -><br/>Library canonical url + CQL expression name (Library CQL already in hand)
        Provider->>CQL: POST /evaluate<br/>{ library: cql text, parameters: { Evaluation Date }, patientBundle: chart }
        CQL->>CQL: translate CQL -> ELM<br/>evaluate against patientBundle
        CQL-->>Provider: { results: { symptom-duration-weeks, conservative-treatment-weeks, red-flag-symptoms } }

        Provider->>Provider: build QuestionnaireResponse from CQL results

        Provider->>Payer: POST /Claim/$submit<br/>Parameters{ Bundle[Claim, QuestionnaireResponse, ...] }
        Payer->>Payer: adjudicate(QuestionnaireResponse)<br/>approved / approved-expedited / denied / pended
        Payer-->>Provider: 200 Parameters{ Bundle[ClaimResponse] }<br/>(always synchronous -- pended ones carry the PENDED_EXTENSION_URL flag)

        alt Immediate decision (approved / approved-expedited / denied)
            Provider-->>Client: trace { decision, async: false }
        else Pended (missing required documentation)
            Provider->>Provider: save claim as "pended" (provider/claim_records.py)
            Provider->>Payer: POST /Subscription<br/>{ criteria: "Claim?_id=...", channel: { rest-hook, endpoint: provider:8000/pas-updates } }
            Payer-->>Provider: 201 Subscription (status: active)
            Provider-->>Client: trace { decision (pended), async: true, claim_id }
            Note over Client,Provider: original call returns here -- nothing is blocked or polling

            Payer->>Payer: background job:<br/>wait ASYNC_REVIEW_DELAY_SECONDS, then finalize (simulated review, no update received -> denied)
            Payer->>Provider: POST /pas-updates<br/>Parameters{ Bundle[ClaimResponse] } (rest-hook push)
            Provider->>Provider: update claim record to "resolved" (provider/claim_records.py)
            Note over Client: Client later calls GET /claims/{claim_id}<br/>to see the resolved decision
        end
    end
```

Step by step:

1. **Chart lookup** -- looks up `patient_id` in the mock chart data
   (`provider/chart_data.py`). 404s if unknown.

2. **Order placed** -- builds a draft FHIR `ServiceRequest` for the
   procedure code (`provider/crd_client.py`'s `build_draft_service_request`).

3. **CRD check** -- wraps that `ServiceRequest` in a Bundle and POSTs a CDS
   Hooks `order-select` request to the payer at
   `http://localhost:8001/cds-services/crd-order-select`. The payer looks
   the code up in its policy table (`payer/pa_policy.py`) and returns a
   card. If the code isn't in the policy table (e.g. `99999`), no card
   comes back and the flow **stops here** -- `pa_required: false`, order
   can proceed with no PA needed.

4. **DTR** -- if a card says PA is required, the provider calls the payer's
   `Questionnaire/$questionnaire-package` operation (Da Vinci DTR IG) with
   the patient's `Coverage`, the draft `ServiceRequest`, and the canonical
   Questionnaire url the CRD card handed back, all wrapped in a `Parameters`
   resource (`payer/dtr.py`). One call returns a single collection `Bundle`
   containing the `Questionnaire`, a draft `QuestionnaireResponse`, and
   every `Library` it depends on (found via the Questionnaire's top-level
   `cqf-library` extension) -- replacing what used to be two separate
   `GET /Questionnaire/{id}` + `GET /Library/{id}` reads. Each
   auto-populatable item still carries an SDC `initialExpression` extension
   naming a CQL `define` and a `Library` canonical reference
   (`provider/dtr_client.py`); the provider resolves that against the
   Library CQL text already in the bundle (base64-decoded), and POSTs it --
   along with the patient's `Condition`/`Procedure`/`Observation` history as
   a FHIR Bundle -- to the `cql-engine` sidecar's `POST /evaluate`.
   `cql-engine` translates the CQL to ELM and evaluates it for real (symptom
   duration, weeks of PT, red-flag findings), returning the computed values
   used to build the `QuestionnaireResponse`.

5. **PAS submit** -- assembles a `Claim` + the `QuestionnaireResponse`
   (+ `Patient`/`Coverage`) into a Bundle, wraps it in a `Parameters`
   resource, and POSTs it to the payer's `POST /Claim/$submit`.

6. **Payer adjudicates -- always synchronously** -- the payer runs the
   rules in `payer/rules.py` against the answers (approved /
   approved-expedited / denied / pended) and **always** returns a
   `ClaimResponse` wrapped in `Parameters` (HTTP 200) within the same
   request, per the Da Vinci PAS IG's 15-second synchronous-response
   requirement -- there's no separate "still processing" resource or 202
   status. If required documentation is missing, the `ClaimResponse` is
   still returned immediately, just flagged as pended (see
   `PENDED_EXTENSION_URL` in `shared/fhir_utils.py` -- a simplified stand-in
   for the IG's item-level X12 review-action code) while a background
   "peer-to-peer review" job is scheduled (`payer/subscriptions.py`).

7. **Subscribe, don't poll (only when pended)** -- `provider/pas_client.py`
   sees the `PENDED_EXTENSION_URL` flag, saves the claim as `"pended"`
   (`provider/claim_records.py`), and registers a rest-hook `Subscription`
   with the payer (`POST /Subscription`) whose `channel.endpoint` is this
   provider's own `POST /pas-updates`. It then returns immediately --
   **nothing blocks waiting for the review to finish.** `/orders`' response
   already reflects the pended decision at this point.

8. **Response** -- `/orders` returns a single JSON trace with every
   intermediate artifact: `order`, `crd_cards`, `pa_required`,
   `questionnaire`, `questionnaire_response`, `claim_response`, whether the
   claim came back pended (`async`, `claim_id`), and a summarized
   `decision` (`outcome`, `disposition`, `preAuthRef`) reflecting whatever
   is known *right now* -- final or pended.

9. **Async resolution, out of band (only when pended)** -- the payer's
   background job resolves after a fixed delay (`ASYNC_REVIEW_DELAY_SECONDS`
   in `payer/subscriptions.py`) to a final `ClaimResponse` -- in this POC,
   always a denial explaining that no updated documentation was received
   during the review window -- and POSTs it to the registered Subscription's
   endpoint (`payer/pas.py`'s `_notify_subscriber`). The provider's
   `POST /pas-updates` receives that push and updates the claim record to
   `"resolved"` (`provider/claim_records.py`). This happens well after the
   original `/orders` call already returned; a caller (or `GET
   /claims/{claim_id}`) that wants the final answer checks back later, the
   way a real EHR UI would re-read its own updated record. `Claim/$inquire`
   still exists for an out-of-band check against the payer directly, but
   per the IG isn't meant to be polled while waiting.

So one call to `/orders` walks the entire CRD -> DTR -> PAS round trip
against the real payer service and returns immediately with whatever
decision is available -- final or pended -- never blocking on a pended
review. `scripts/demo.py` runs every scenario this way, and for the pended
one also waits on the provider's own record to flip to `"resolved"` so you
can see the webhook-delivered result.

### The pended-claim async lifecycle, in detail

Steps 6-9 above collapse into a single `alt` branch in the diagram at the
top of this section. Zooming into just that branch: `/orders` returns as
soon as the payer's `$submit` responds and the `Subscription` is
registered -- the entire right-hand side of this diagram, from the
background review onward, happens with no one waiting on it.

```mermaid
sequenceDiagram
    actor Client
    participant Provider as Provider (EHR)<br/>:8000
    participant Payer as Payer<br/>:8001

    Client->>Provider: POST /orders
    Provider->>Payer: POST /Claim/$submit<br/>Parameters{ Bundle[Claim, QuestionnaireResponse, ...] }
    Payer->>Payer: adjudicate() -> pended<br/>(missing required documentation)
    Payer->>Payer: save_claim_response(claim_id, status="pended")
    Payer->>Payer: background_tasks.add_task(_run_peer_to_peer_review)
    Payer-->>Provider: 200 Parameters{ Bundle[ClaimResponse] }<br/>(disposition: Pended, PENDED_EXTENSION_URL: true)

    Provider->>Provider: claim_records.save(claim_id, status="pended")
    Provider->>Payer: POST /Subscription<br/>{ criteria: "Claim?_id=<id>",<br/>channel: rest-hook -> provider:8000/pas-updates }
    Payer->>Payer: register_subscription(claim_id -> endpoint)
    Payer-->>Provider: 201 Subscription (status: active)

    Provider-->>Client: 200 trace { decision: Pended, async: true, claim_id }
    note over Client,Payer: /orders has already returned here --<br/>nothing below this line is blocking it

    par Client goes on to do other things
        Note over Client: ...
    and Payer's background job runs its delay
        Note over Payer: asyncio.sleep(ASYNC_REVIEW_DELAY_SECONDS)
    end

    Payer->>Payer: _run_peer_to_peer_review finalizes:<br/>build denied ClaimResponse<br/>save_claim_response(claim_id, status="resolved")
    Payer->>Provider: POST /pas-updates<br/>Parameters{ Bundle[ClaimResponse] }<br/>(rest-hook push, not a response to anything Provider called)
    Provider->>Provider: claim_records.save(claim_id, status="resolved")
    Provider-->>Payer: 200 { status: ok }

    Note over Client: sometime later, Client checks back
    Client->>Provider: GET /claims/{claim_id}
    Provider-->>Client: { status: resolved,<br/>decision: { disposition: "Denied (after peer-to-peer review)" } }
```

The two `par` lanes above are the crux of the fix: the client and the
payer's background job proceed independently after `/orders` returns --
neither is waiting on the other. The only thing that later connects them
is the payer-initiated `POST /pas-updates` push and the client's own choice
to call `GET /claims/{claim_id}` whenever it wants to check.

### Example: the step 5 `Claim/$submit` payload

This is a real payload generated by the actual code (not hand-written) for
`patient-approved-conservative` -- exactly what `provider/pas_client.py`
POSTs to `payer:8001/Claim/$submit`:

```json
{
  "resourceType": "Parameters",
  "parameter": [
    {
      "name": "resource",
      "resource": {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
          {
            "fullUrl": "urn:uuid:862144d2-eafb-482f-bca5-6c8db783f792",
            "resource": {
              "resourceType": "Claim",
              "id": "claim-e2e652da",
              "status": "active",
              "type": {
                "coding": [
                  { "system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "professional" }
                ]
              },
              "use": "preauthorization",
              "patient": { "reference": "Patient/patient-approved-conservative" },
              "created": "2026-08-01",
              "insurer": { "display": "Acme Payer" },
              "provider": { "display": "Acme Medical Group" },
              "priority": {
                "coding": [
                  { "system": "http://terminology.hl7.org/CodeSystem/processpriority", "code": "normal" }
                ]
              },
              "insurance": [
                {
                  "sequence": 1,
                  "focal": true,
                  "coverage": { "reference": "Coverage/coverage-patient-approved-conservative" }
                }
              ],
              "item": [
                {
                  "sequence": 1,
                  "productOrService": {
                    "coding": [
                      { "system": "http://www.ama-assn.org/go/cpt", "code": "72148", "display": "MRI Lumbar Spine without contrast" }
                    ]
                  }
                }
              ]
            }
          },
          {
            "fullUrl": "urn:uuid:9db9ad32-3ddf-4375-91a3-5ad61fa3f530",
            "resource": {
              "resourceType": "QuestionnaireResponse",
              "id": "qr-d06bf91d",
              "questionnaire": "Questionnaire/lumbar-mri-pa",
              "status": "completed",
              "subject": { "reference": "Patient/patient-approved-conservative" },
              "authored": "2026-08-01",
              "item": [
                { "linkId": "symptom-duration-weeks", "answer": [{ "valueInteger": 10 }] },
                { "linkId": "conservative-treatment-weeks", "answer": [{ "valueInteger": 8 }] },
                { "linkId": "red-flag-symptoms", "answer": [{ "valueBoolean": false }] }
              ]
            }
          },
          {
            "fullUrl": "urn:uuid:d40bc8f4-f665-4dac-a3a1-02482bc13c7b",
            "resource": {
              "resourceType": "Patient",
              "id": "patient-approved-conservative",
              "name": [{ "family": "Alvarez", "given": ["Maria"] }],
              "gender": "female",
              "birthDate": "1975-03-14"
            }
          },
          {
            "fullUrl": "urn:uuid:83b94e46-f90b-4e9a-b599-2d10bf10ec08",
            "resource": {
              "resourceType": "Coverage",
              "id": "coverage-patient-approved-conservative",
              "status": "active",
              "subscriberId": "MBR-1001",
              "beneficiary": { "reference": "Patient/patient-approved-conservative" },
              "payor": [{ "display": "Acme Payer" }]
            }
          }
        ]
      }
    }
  ]
}
```

A few things worth noting about the shape:

- It's a `Parameters` resource with a single `resource` parameter carrying
  the `Bundle` -- that's the PAS `$submit` operation calling convention,
  not a bare Bundle POST.
- The `Bundle` is `type: collection` with four entries: `Claim`,
  `QuestionnaireResponse`, `Patient`, `Coverage` -- the questionnaire
  answers are exactly what the real CQL evaluation in `cql-engine`
  computed from this patient's chart (10 weeks of symptoms, 8 weeks of
  conservative treatment, no red flags), which is why `payer/rules.py`
  approves this one.
- Try it yourself against the running payer:
  ```bash
  curl -X POST localhost:8001/Claim/\$submit \
    -H "Content-Type: application/fhir+json" \
    -d @payload.json
  ```
  which returns a matching `Parameters{ Bundle[ClaimResponse] }` with
  `disposition: "Approved"`.

## Running it

`cql-engine` needs **JDK 17+** to build and run (its `cqf-fhir-cql`/`cqf-fhir-utility`
dependencies ship class files that require it) -- if your default `java`/`mvn` resolve to
an older JDK, point `JAVA_HOME` at a 17+ install for the commands below (macOS + Homebrew:
`brew install openjdk`, then `JAVA_HOME="$(brew --prefix openjdk)/libexec/openjdk.jdk/Contents/Home"`).
Docker Compose doesn't need this -- it builds `cql-engine` in its own `maven:3.9-eclipse-temurin-17`
container regardless of your host JDK.

### Option 1: Docker Compose

```bash
aws sso login --profile loka-health-dev   # or your own profile -- see below
docker compose up --build
```

Payer on `:8001`, `cql-engine` on `:8082`, provider on `:8000`, DTR SMART app
(`dtr-app/`) on `:8003`.

**Note:** `docker-compose.yml` is currently configured with
`DATA_BACKEND=healthlake` enabled by default for the `payer` and `provider`
services, mounting your host's `~/.aws/config` + cached SSO token
(`~/.aws/sso/cache`) read-only into each container so they can reuse your
local `aws sso login` session -- no credentials are baked into the images.
This means `docker compose up` now needs a live AWS SSO session (`aws sso
login --profile loka-health-dev`) and network access to the HealthLake
datastore referenced in the compose file; see "Running against real AWS
HealthLake" below for the full picture, and comment the `DATA_BACKEND`/
`HEALTHLAKE_*`/`AWS_PROFILE`/`volumes` lines back out in `docker-compose.yml`
if you'd rather default back to the zero-AWS-dependency in-memory fixtures.

### Option 2: Locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# terminal 1
uvicorn payer.main:app --port 8001

# terminal 2 (JDK 17+ on PATH/JAVA_HOME -- see note above)
cd cql-engine && mvn clean package && java -jar target/cql-engine.jar

# terminal 3
uvicorn provider.main:app --port 8000
```

### Run the demo

With all three services up:

```bash
python3 scripts/demo.py
```

Prints each stage (order -> CRD card -> DTR prepopulated answers, evaluated
by the real CQL engine -> PAS decision) for all four patients -- including
the pended patient, where `/orders` returns immediately and the script
separately waits on the provider's own record to show the payer's later
Subscription push landing -- plus a "no PA required" case.

### Drive it by hand

```bash
curl -s -X POST localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"patient_id": "patient-approved-conservative"}' | python3 -m json.tool
```

Submit `patient-pended-incomplete-docs` and the call above still returns
immediately -- `decision.disposition` will read "Pended for peer-to-peer
review" and the trace will include `"async": true` and a `claim_id`. Check
back on it later (after `ASYNC_REVIEW_DELAY_SECONDS`, 60s by default) via the
provider's own record, which the payer's Subscription rest-hook push
updates once its background review resolves:

```bash
curl -s localhost:8000/claims/<claim_id from the /orders response> | python3 -m json.tool
```

To see the payer side of that async mechanism directly instead of through
the provider: submit a Claim yourself with `curl -X POST
localhost:8001/Claim/\$submit`, register a `Subscription` for it (`POST
localhost:8001/Subscription`, `criteria: "Claim?_id=<claim-id>"`,
`channel.endpoint` pointing at some receiver you control), and watch that
endpoint receive the rest-hook POST a few seconds later. `Claim/$inquire`
is also still available for an out-of-band check (`POST
localhost:8001/Claim/\$inquire` with `{"claimId": "<claim-id>"}`) -- per the
IG this is for looking up an old request, not for polling while waiting.

Other useful endpoints:

```bash
curl localhost:8000/patients                                  # list demo patient IDs
curl localhost:8000/patients/patient-red-flag/chart            # inspect chart data
curl localhost:8000/claims/<claim-id>                           # this EHR's current record for a claim
curl localhost:8001/cds-services                               # CDS Hooks discovery
curl localhost:8082/health                                      # cql-engine health check
```

`Questionnaire/$questionnaire-package` (the DTR operation) needs a `Coverage` + `order` in its
request body, so it's not a bare GET -- try it with:

```bash
curl -X POST localhost:8001/Questionnaire/\$questionnaire-package \
  -H "Content-Type: application/fhir+json" \
  -d '{
    "resourceType": "Parameters",
    "parameter": [
      {"name": "coverage", "resource": {"resourceType": "Coverage", "id": "coverage-demo", "status": "active", "beneficiary": {"reference": "Patient/patient-red-flag"}}},
      {"name": "order", "resource": {"resourceType": "ServiceRequest", "id": "sr-demo", "status": "draft", "intent": "order", "code": {"coding": [{"system": "http://www.ama-assn.org/go/cpt", "code": "72148"}]}, "subject": {"reference": "Patient/patient-red-flag"}}},
      {"name": "questionnaire", "valueCanonical": "http://localhost:8001/Questionnaire/lumbar-mri-pa"}
    ]
  }'
# -> Parameters{ packagebundle: Bundle[Questionnaire, QuestionnaireResponse(draft), Library] }
```

`cql-engine/` also has its own standalone acceptance test (translates + evaluates the real
CQL library against all three patient fixtures and checks the exact expected values) that
doesn't require the other two services running: `cd cql-engine && ./scripts/run_acceptance_test.sh`.

### Tests

```bash
python3 -m pytest tests/ -v
```

Spins up all three services as real subprocesses on dedicated test ports
(building `cql-engine/target/cql-engine.jar` first via `mvn` if it doesn't
already exist -- requires JDK 17+ findable via `/usr/libexec/java_home -v 17+`,
`brew --prefix openjdk`, or plain `java` on PATH) and runs the full flow for
each scenario -- a real integration test of the HTTP + CQL evaluation
contract between services, not mocks.

## Running against real AWS HealthLake

By default this POC keeps every patient chart and submitted claim in Python
memory (`provider/chart_data.py`, `payer/smart_patient_data.py`,
`payer/subscriptions.py`) -- no AWS dependency, which is what
`docker compose up`, the walkthrough above, and the test suite all use.
Setting `DATA_BACKEND=healthlake` switches the provider and payer to instead
pull chart data from, and submit claims to, a **real AWS HealthLake FHIR R4
data store** over SigV4-signed REST calls
([`shared/healthlake_client.py`](shared/healthlake_client.py)) -- genuine
reads and writes, verified against a live datastore, not a second mock.

This is a **data-store-only** integration: [`payer/crd.py`](payer/crd.py),
[`payer/dtr.py`](payer/dtr.py), and [`payer/pas.py`](payer/pas.py) keep doing
their own CRD/DTR/PAS operation logic exactly as before (policy lookup, real
CQL evaluation, adjudication) -- HealthLake replaces the Python dicts those
modules used to read/write, not the operations themselves. See "Mapping this
POC onto AWS HealthLake" below for why this doesn't call HealthLake's own
native `$submit`/`$inquire`/`$questionnaire-package` operations instead.

| Resource | Direction | Where |
|---|---|---|
| `Patient`, `Coverage`, `Condition`, `Procedure`, `Observation` | pulled | `provider/chart_data.py` (EHR's 4 demo patients), `payer/smart_patient_data.py` (2 CDS Hooks sandbox patients) |
| `Claim`, `QuestionnaireResponse` | pushed, on `Claim/$submit` | `payer/subscriptions.py`'s `save_claim_response` |
| `ClaimResponse` | pushed on every decision, pulled back on `Claim/$inquire` | `payer/subscriptions.py`'s `get_claim_record` |

`Questionnaire`/`Library` definitions stay code-defined (payer-authored
documentation-requirement configuration, not member data), and the
pended-claim `Subscription` registry (`payer/subscriptions.py`'s
`_SUBSCRIPTIONS`) stays in-memory (ephemeral notification routing, not
clinical data) regardless of `DATA_BACKEND`.

### Setup

1. Create (or reuse) a HealthLake FHIR R4 data store with the `AWS_AUTH`
   (SigV4) authorization strategy:
   ```bash
   aws healthlake create-fhir-datastore --datastore-type-version R4 \
     --datastore-name my-poc-datastore \
     --identity-provider-configuration AuthorizationStrategy=AWS_AUTH \
     --profile <your-profile> --region us-east-1
   aws healthlake describe-fhir-datastore --datastore-id <id> --profile <your-profile> --region us-east-1
   ```
   Note the `DatastoreEndpoint` from the output, e.g.
   `https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/`.

2. Grant the identity you'll run this POC as (an IAM user, role, or SSO
   profile) at minimum:
   ```json
   {
     "Effect": "Allow",
     "Action": [
       "healthlake:CreateResource",
       "healthlake:ReadResource",
       "healthlake:UpdateResource",
       "healthlake:SearchWithGet",
       "healthlake:SearchWithPost"
     ],
     "Resource": "arn:aws:healthlake:us-east-1:<account-id>:datastore/fhir/<datastore-id>"
   }
   ```

3. Install dependencies (`boto3` was added for SigV4 signing) and seed the
   datastore with this POC's fixture patients:
   ```bash
   pip install -r requirements.txt
   export AWS_PROFILE=<your-profile>          # or run where an instance/task role is attached
   export HEALTHLAKE_DATASTORE_ENDPOINT="https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/"
   export HEALTHLAKE_REGION=us-east-1
   python3 scripts/seed_healthlake.py
   ```
   Safe to re-run ([`scripts/seed_healthlake.py`](scripts/seed_healthlake.py)
   submits every resource as a `PUT` against its existing fixture id) and
   only ever touches *this POC's own* resource ids -- it won't disturb any
   other data already in a shared datastore.

4. Start the services with `DATA_BACKEND=healthlake` and the same
   `HEALTHLAKE_*` variables on **both** the payer and the provider. Easiest:
   `docker compose up --build` (see "Option 1" above) -- `docker-compose.yml`
   already has this enabled by default, mounting your host's
   `~/.aws/config` + cached SSO token into each container read-only, so it
   just needs a live `aws sso login --profile loka-health-dev` session.
   Running locally instead ("Option 2" above) works the same way and also
   inherits your `~/.aws` credentials/profile automatically:
   ```bash
   # terminal 1
   DATA_BACKEND=healthlake \
   HEALTHLAKE_DATASTORE_ENDPOINT="https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/" \
   HEALTHLAKE_REGION=us-east-1 \
     uvicorn payer.main:app --port 8001

   # terminal 2 (JDK 17+ -- see "Running it" above; untouched by this integration)
   cd cql-engine && mvn clean package && java -jar target/cql-engine.jar

   # terminal 3
   DATA_BACKEND=healthlake \
   HEALTHLAKE_DATASTORE_ENDPOINT="https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/" \
   HEALTHLAKE_REGION=us-east-1 \
     uvicorn provider.main:app --port 8000
   ```
   If `docker compose up` is already running, stop it first
   (`docker compose stop`) -- both setups bind the same ports (8000/8001/8082),
   and `localhost` can silently resolve to whichever one bound first.

5. Run `python3 scripts/demo.py` as usual -- same output as the
   memory-backed run (same fixture data -> same CQL results -> same
   adjudication outcomes), except the chart data really came from HealthLake
   and the submitted `Claim`/`QuestionnaireResponse`/`ClaimResponse` are now
   real resources there too. Verify directly:
   ```bash
   curl --request GET \
     "https://healthlake.us-east-1.amazonaws.com/datastore/<datastore-id>/r4/ClaimResponse?patient=Patient/patient-approved-conservative" \
     --aws-sigv4 "aws:amz:us-east-1:healthlake" \
     --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" \
     --header "x-amz-security-token:$AWS_SESSION_TOKEN" \
     --header "Accept: application/fhir+json"
   ```

**Note:** HealthLake's search index lags writes by roughly 10 seconds --
wait a beat after the seed script (or a `$submit`) before *searching* for
what it just wrote; direct `GET {ResourceType}/{id}` reads by id are
immediately consistent.

## Testing with the public CDS Hooks sandbox

The payer's CRD service (`payer/crd.py`), mock SMART-on-FHIR server
(`payer/smart_fhir.py`), and the DTR SMART app (`dtr-app/`, its own React
container) are real enough to plug into the community-run
[CDS Hooks sandbox](https://sandbox.cds-hooks.org/) -- no code on your end,
just the payer (`:8001`) and dtr-app (`:8003`) containers running and
reachable (Docker Compose or locally, see above).

### One-time setup

1. Open <https://sandbox.cds-hooks.org/>.
2. Gear icon (top right) -> **Add CDS Services** -> enter
   `http://localhost:8001/cds-services` -> **Save**. This registers all three
   of the payer's CDS services (`order-select`, `order-sign`, `patient-view`)
   at once -- discovery returns all three from one call.
3. Gear icon -> **Change FHIR Server** -> enter `http://localhost:8001/fhir`
   -> **Next**. This is required for the "Start DTR documentation" link to
   actually launch (it stays disabled, "Cannot launch SMART link without a
   SMART-enabled FHIR server", against the sandbox's own default FHIR
   server) -- see `payer/smart_fhir.py`'s module docstring for why.

With `DATA_BACKEND=memory` (the default) the payer only knows two demo
patients (`payer/smart_patient_data.py`), and which one you need depends on
the view:

| Patient (gear icon -> **Change Patient**) | ID | Scenario |
|---|---|---|
| Daniel X Adams *(sandbox default)* | `smart-1288992` | Lumbar MRI (imaging) |
| Maria Reyes | `smart-2288992` | Busulfan (medication) |

With `DATA_BACKEND=healthlake` (see "Running against real AWS HealthLake"
above), the payer's SMART-on-FHIR server also serves `provider/chart_data.py`'s
4 EHR patients from the same HealthLake data store, so the sandbox's **Change
Patient** picker offers all six -- letting you drive all four PAMA Imaging
outcomes through the actual sandbox UI, not just the one `smart-1288992`
covers:

| Patient (gear icon -> **Change Patient**) | ID | Scenario | Outcome |
|---|---|---|---|
| Daniel X Adams *(sandbox default)* | `smart-1288992` | Lumbar MRI (imaging) | Approved (expedited) |
| Maria Reyes | `smart-2288992` | Busulfan (medication) | Approved |
| Maria Alvarez | `patient-approved-conservative` | Lumbar MRI (imaging) | Approved |
| David Chen | `patient-red-flag` | Lumbar MRI (imaging) | Approved (expedited) |
| Grace Okafor | `patient-denied` | Lumbar MRI (imaging) | Denied |
| Linh Nguyen | `patient-pended-incomplete-docs` | Lumbar MRI (imaging) | Pended -> async peer-to-peer review -> Denied |

Only try the PAMA Imaging flow (`72148`) with those last four -- they don't
have Busulfan-relevant chart data, so selecting Rx View/Rx Sign for any of
them will come back "Pended" for missing documentation instead of a
meaningful Busulfan test (use Maria Reyes for that).

### Patient View

No input needed -- the `patient-view` hook fires as soon as the tab loads.
With either demo patient selected you'll see an info card: **"Coverage on
file with Acme Payer."**

### PAMA Imaging (imaging order, `order-select`)

Works with the default patient (Daniel X Adams). In **Search orders**, type
`MRI lumbar without` and select *"Magnetic resonance (eg, proton) imaging,
spinal canal and contents, lumbar; without contrast material"* (CPT `72148`
-- the only imaging code `payer/pa_policy.py` knows about). A card appears
immediately: **"Prior authorization required: MRI lumbar spine without
contrast."** Click **Start DTR documentation** to launch the real SMART app --
it prepopulates `symptom-duration-weeks: 2`, `conservative-treatment-weeks: 0`,
`red-flag-symptoms: true` from the real CQL engine, and submitting produces
**Approved (expedited)**.

### Rx View / Rx Sign (medication order, `order-select` / `order-sign`)

Switch the patient to **Maria Reyes** first (`smart-2288992`) -- the Busulfan
chart data is keyed to her, not the default patient. In **Medication**, type
`busulfan` and select *"Busulfan 2 MG Oral Tablet"* (RxNorm `197422` -- the
only medication code `payer/pa_policy.py` knows about). A card appears: **"Prior
authorization required: Busulfan 2 MG Oral Tablet."** On the **Rx Sign** tab
the same medication carries over from Rx View; click **Sign Order** to fire
`order-sign` and see the same card again. Click **Start DTR documentation** to
launch the SMART app -- it prepopulates `confirmed-diagnosis: true`,
`baseline-fev1-percent: 82`, `hepatic-function-adequate: true`, and submitting
produces **Approved**.

Searching for any other order/medication won't produce a card -- only the two
codes above are in the policy table.

## How close is this to production?

**Not close.** The workflow *mechanism* is correct, but there's an entire
security/compliance/async layer real implementations require that this POC
doesn't have -- grounded against the actual [Da Vinci PAS
IG](https://build.fhir.org/ig/HL7/davinci-pas/en/), the [CMS-0057-F
Interoperability and Prior Authorization Final
Rule](https://www.cms.gov/newsroom/fact-sheets/cms-interoperability-prior-authorization-final-rule-cms-0057-f)
(which mandates a Prior Authorization FHIR API from impacted payers by
**January 1, 2027**, with decisions required within 72 hours for urgent
requests and 7 calendar days for standard ones), and HL7's own official
[reference implementation](https://github.com/HL7-DaVinci/prior-auth) (Java/
Spring Boot) -- which already has OAuth2 client-credentials + JWT auth, TLS,
`AuditEvent` audit trails, and async `Task`/`Subscription` support, and
*still* documents itself as a conformance-testing reference, not
production-ready.

| Concern | Real production requirement | This POC |
|---|---|---|
| Auth | OAuth2/SMART Backend Services on every call | **None** -- plain unauthenticated HTTP |
| Transport security | TLS/mTLS | **None** -- plain HTTP |
| Async workflow | Synchronous `ClaimResponse` (even pended) + `Subscription` push for eventual resolution | **Implemented the IG's actual shape** (`payer/pas.py`, `payer/subscriptions.py`, `provider/pas_client.py`'s `POST /Subscription` registration, `provider/main.py`'s `POST /pas-updates` rest-hook receiver) -- but it's an in-memory simulation with a fixed delay, no real review queue, no persistence across restarts, simplified exact-string `Subscription.criteria` matching instead of real FHIR search evaluation, and it always resolves to the same outcome regardless of what a real reviewer would decide |
| Regulatory timing | 72h/7-day SLAs (CMS-0057-F) | Not modeled at all |
| Profile conformance | Official PAS/CRD/DTR StructureDefinitions, Touchstone-tested | Bare FHIR resources, hand-built, never validated against the real IG artifacts |
| Terminology | Real, governed value sets | Hardcoded SNOMED codes picked for narrative plausibility |
| CQL execution | Pre-registered, versioned, signed Libraries only | `cql-engine`'s `/evaluate` executes arbitrary CQL text from any caller with **zero sandboxing** -- a genuine security hole if ever exposed beyond localhost, not just a missing feature |
| Adjudication | Real utilization-management/medical-necessity engine, often with human review | A 4-line Python `if` chain in `payer/rules.py` |
| Persistence/audit | Durable storage, `AuditEvent` trails | Fully in-memory, nothing survives a restart, no audit log |
| Observability | Logging, metrics, tracing, rate limiting | None |

What it does get genuinely right: the DTR step really executes CQL through
a real CQL engine, wired via the actual `sdc-questionnaire-initialExpression`
extension pointing at a real `Library` resource -- most "prior auth demos"
hardcode the answers and skip this entirely. Pended claims really do go
through the IG's actual async shape -- a synchronous pended `ClaimResponse`
followed by a `Subscription` rest-hook push once review resolves -- instead
of either a fake status string or (an earlier version of this POC) a
Task/202/polling loop that isn't what the IG specifies and that would have
kept the original caller blocked regardless. The `$submit` wire format
(`Parameters` wrapping a `Bundle`) and the CRD CDS Hooks card shape are
directionally correct, and the three-service split (provider / payer / CQL
engine) mirrors the real architectural separation between EHR, payer, and
clinical-logic execution.

So: correct shape, missing everything around the shape. Treat this as an
architecture/mechanism teaching tool, not a starting point for a real
payer or EHR integration without substantial additional work.

## Mapping this POC onto AWS HealthLake

**Update, verified against the live dev guide and a real datastore:** the
native CMS-0057-F Prior Authorization API described below is genuinely real
-- confirmed against the HealthLake dev guide's ["HealthLake for
Payers"](https://docs.aws.amazon.com/healthlake/latest/devguide/reference-industry-payers.html)
page and the [May 2026 announcement](https://aws.amazon.com/about-aws/whats-new/2026/05/aws-healthlake-cms-cms-0057-f/),
not this POC's own speculation. But it lives behind a separate REST path
(`/priorauthservice/v2/r4/`) that requires a data store provisioned with the
**`SMART_ON_FHIR`** authorization strategy plus a Cognito/OIDC identity
provider and a Lambda token decoder -- infra a plain `AWS_AUTH` datastore
(SigV4 only, the kind you'd spin up quickest) doesn't have. **What's actually
implemented in this repo is the narrower, immediately-achievable slice: using
a plain `AWS_AUTH` HealthLake datastore purely as the FHIR R4 data store**
(`Patient`/`Coverage`/`Condition`/`Procedure`/`Observation`/`Claim`/
`QuestionnaireResponse`/`ClaimResponse`, over plain SigV4-signed REST) behind
this POC's own CRD/DTR/PAS logic -- see "Running against real AWS
HealthLake" above. The rest of this section is the road not (yet) taken:
what calling HealthLake's *native* Prior Auth operations directly would
additionally require and replace, verified against the same dev guide pages
(`$submit`, `$inquire`, `$questionnaire-package`) and an AWS
reference-architecture blog post for CRD/CDS Hooks:

```mermaid
sequenceDiagram
    actor Client
    participant Provider as Provider (EHR)<br/>:8000
    participant Payer as Payer<br/>:8001
    participant CQL as cql-engine<br/>:8082

    Client->>Provider: POST /orders<br/>{patient_id, procedure_code}
    Provider->>Provider: look up chart<br/>build draft ServiceRequest

    Provider->>Payer: POST /cds-services/crd-order-select<br/>(CDS Hooks, draftOrders Bundle)
    Note over Provider,Payer: HealthLake does NOT host this hook itself. AWS's own CRD/CDS-Hooks<br/>reference architecture runs the hook as a separate Lambda + API Gateway<br/>service that *queries* HealthLake for Patient/Coverage/claims history and<br/>runs the coverage-requirement CQL rules itself -- HealthLake is the FHIR<br/>data store here, payer/crd.py's job doesn't disappear, it moves to Lambda.
    Payer->>Payer: look up procedure code<br/>in PA policy table
    Payer-->>Provider: CDS Hooks response (cards)

    alt No PA required (no policy match)
        Provider-->>Client: trace { pa_required: false }
    else PA required
        Provider->>Payer: POST /Questionnaire/$questionnaire-package<br/>Parameters{ coverage, order, questionnaire: canonical url }
        Payer-->>Provider: Parameters{ packagebundle: Bundle[Questionnaire, QuestionnaireResponse(draft), Library...] }
        Provider->>CQL: POST /evaluate<br/>{ library, parameters, patientBundle }
        CQL-->>Provider: { symptom-duration-weeks, ... }
        Note over Provider,CQL: This POC's payer/dtr.py already implements this operation itself (this<br/>session's change) -- HealthLake's real Questionnaire/$questionnaire-package<br/>is a closer match to the IG than the POC's, not a new capability: it also<br/>expands external ValueSets with &lt;40 entries (this POC has none to expand)<br/>and, per its own docs, will include an ALREADY-PERSISTED QuestionnaireResponse<br/>if one exists in the data store (a search this POC's draft-response-only<br/>implementation doesn't do). Neither implementation runs the CQL itself --<br/>HealthLake's required IAM actions/SMART scopes are read/search-only -- so<br/>something still has to evaluate it and write the result back; that's still<br/>the cql-engine sidecar's job in both cases.
        Provider->>Provider: build QuestionnaireResponse from results

        Provider->>Payer: POST /Claim/$submit<br/>Parameters{ Bundle[Claim, QuestionnaireResponse, ...] }
        Note over Payer: HealthLake's real Claim/$submit implements this exact IG operation --<br/>but per its own docs it ALWAYS returns outcome="queued" (every submission<br/>is deferred, never an immediate approve/deny in the same call), unlike<br/>payer/rules.py here, which decides immediately whenever it genuinely can.<br/>The medical-necessity decision logic itself (payer/rules.py) is still<br/>entirely yours to build -- HealthLake stores and routes the Claim, it<br/>doesn't adjudicate it.
        Payer->>Payer: adjudicate(QuestionnaireResponse)
        Payer-->>Provider: 200 Parameters{ Bundle[ClaimResponse] }

        alt Immediate decision
            Provider-->>Client: trace { decision, async: false }
        else Pended
            Provider->>Payer: POST /Subscription (rest-hook)
            Payer-->>Provider: 201 Subscription
            Provider-->>Client: trace { pended, claim_id }
            Note over Client,Provider: nothing blocked or polling here
            Payer->>Payer: background review (simulated)
            Payer->>Provider: POST /pas-updates (rest-hook push)
            Note over Payer,Provider: This is exactly the gap this POC's fix closed earlier this session --<br/>and it's still a gap on HealthLake as documented: HealthLake's own<br/>Claim/$inquire reference describes only a polling workflow ("submit -&gt;<br/>poll $inquire -&gt; poll $inquire..."), with no FHIR Subscription/webhook<br/>push documented for PAS. A production build on HealthLake would need to<br/>add this push layer itself -- via EventBridge on resource changes, say --<br/>exactly like provider/pas_client.py and payer/pas.py do here.
            Provider->>Provider: update claim record to "resolved"
        end
    end
```

| Step | What HealthLake genuinely replaces | What's still yours to build |
|---|---|---|
| CRD | The FHIR data store the coverage-check hook queries (`Patient`, `Coverage`, claims history) | The CDS Hooks server itself (Lambda + API Gateway in AWS's own reference architecture), the coverage-requirement rules, the card content -- all of `payer/crd.py`, `payer/pa_policy.py` |
| DTR | Little beyond what `payer/dtr.py` already implements (this session's change): both fetch and bundle the `Questionnaire` + `Library` (raw CQL text) in one call. HealthLake additionally expands external `ValueSet`s with <40 entries (this POC has none), and will include an already-*persisted* `QuestionnaireResponse` if one exists in the data store, which `payer/dtr.py` doesn't search for -- it only returns a fresh draft | Running the CQL itself: its required IAM actions/SMART scopes are read/search-only (no write scope for `QuestionnaireResponse`), and it documents *finding* an existing response, not computing one -- the `cql-engine` sidecar's job (or an equivalent DTR SMART app) still has to exist somewhere and write the result back, exactly as it does in this POC |
| PAS | `Claim/$submit` and `Claim/$inquire` -- real IG-conformant operations, request validation against PAS profiles, resource persistence/versioning, idempotency (`412` on duplicate submission) | The adjudication decision itself (`payer/rules.py`), and -- notably -- the Subscription/webhook push this POC just added, since HealthLake's own documented PAS workflow is submit-then-poll, the exact pattern the IG's own spec text (and this POC, after this session's fix) argues against |

Net: HealthLake is a genuinely real, current (GA as of this writing) option for
the *data-store-and-transport* layer of this same architecture -- calling its
native Prior Auth operations directly would let `payer/pas.py` and
`payer/dtr.py` mostly disappear -- but it requires provisioning a
`SMART_ON_FHIR` datastore plus a Cognito/OIDC identity provider first (a
bigger infra lift than the `AWS_AUTH` datastore this repo actually uses), and
even then does not replace `payer/rules.py`'s adjudication logic,
`payer/crd.py`'s coverage rules, or (per its own docs) the async-notification
gap this POC's Subscription push closes. Verify all of this against
HealthLake's current docs before treating it as a checklist -- managed-service
capabilities change faster than any POC's README can track.

## Extending this POC

- Add another policy entry to `payer/pa_policy.py` + a matching
  `Questionnaire`/`Library` pair (`payer/questionnaires.py`,
  `payer/cql_libraries.py`) to model a second procedure.
- Swap the fixed-delay simulated review in `payer/subscriptions.py` for
  something that can actually resolve differently -- e.g. a `POST` endpoint
  a human reviewer calls to supply the missing answer and approve/deny for
  real, instead of always denying after the delay.
- Replace `payer/subscriptions.py`'s exact-string `Subscription.criteria`
  matching with real FHIR search evaluation, so subscriptions can express
  richer criteria than "this one claim id."
- Swap the rules-lite adjudication in `payer/rules.py` for a real
  utilization-management/medical-policy engine to move further toward IG
  conformance (DTR prepopulation already runs on a real CQL engine --
  see `cql-engine/`).
- Go from "HealthLake as data store" (implemented, see "Running against real
  AWS HealthLake" above) to "HealthLake as the Prior Auth API itself" --
  provision a `SMART_ON_FHIR` datastore + Cognito/OIDC identity provider and
  call its native `$submit`/`$inquire`/`$questionnaire-package` directly,
  retiring most of `payer/pas.py`/`payer/dtr.py` (see "Mapping this POC onto
  AWS HealthLake" above for what that would and wouldn't replace).
