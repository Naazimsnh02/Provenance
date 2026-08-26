# Provenance

<p align="center">
  <img src="docs/images/logo.png" alt="Provenance Logo" width="120" />
</p>

<p>
  <img alt="Track" src="https://img.shields.io/badge/track-Fortified%20Enterprise%20Fleet-6a4c93?style=flat-square" />
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" />
  <img alt="Gemini" src="https://img.shields.io/badge/model-Gemini%203.7%20Flash-4285F4?style=flat-square&logo=googlegemini&logoColor=white" />
  <img alt="Google ADK" src="https://img.shields.io/badge/framework-Google%20ADK%20%2B%20GenAI%20SDK-4285F4?style=flat-square&logo=google&logoColor=white" />
  <img alt="Cloud Run" src="https://img.shields.io/badge/deployed-Cloud%20Run-4285F4?style=flat-square&logo=googlecloud&logoColor=white" />
  <img alt="Firestore" src="https://img.shields.io/badge/store-Firestore-FFA000?style=flat-square&logo=firebase&logoColor=white" />
  <img alt="Tests" src="https://img.shields.io/badge/tests-280%20passing-3ecf8e?style=flat-square" />
  <img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square" />
</p>

**A governed fleet of eight AI agents that owns the ITAM reconciliation
residual — the records deterministic matching engines cannot resolve — and
acts on the resulting trustworthy data under an explicit, auditable risk
policy.**

Built for the **All Things Agentic Hackathon** — *Fortified Enterprise Fleet*
track.

🔗 **Live deployment:** https://provenance-fwmjcbzr2a-uc.a.run.app/

🎥 **Demo video:** _[placeholder — link to the ~4 minute demo video]_

---

## The claim

Every ITAM tool on the market stops at flag-or-suggest. ServiceNow's
Identification and Reconciliation Engine settles source conflicts by static
numeric precedence regardless of plausibility, and commits to no timeline for
normalizing unrecognized software. The residual — the pile neither the CMDB
nor the catalogue will commit to — is worked by hand, at a documented 16+
hours per month across three people.

Provenance owns that residual, and then *acts* on it:

- **Agents emit proposals, never direct writes.** A deterministic **Action
  Broker** classifies each proposal into one of four risk tiers and routes it.
- **T0** executes immediately · **T1** executes with a grace window and
  auto-rolls-back on objection · **T2** blocks until a named human approves ·
  **T3** is refused, with no execution path in the codebase at all.
- Every proposal and outcome lands in an **append-only Decision Ledger** with
  its evidence, its reasoning trace and its OpenTelemetry trace id.

Tier classification is configuration, not model output. Metric mathematics and
invariants are code. The model reasons about the residual; it does not
adjudicate.

---

## Features and functionality

- **An eight-agent fleet spanning three planes:**
  - **Data plane** — Resolver (entity resolution), Normalizer (software
    catalogue), Position (ELP/PVU licensing math)
  - **Action plane** — Custody (chain-of-custody / disposal), Lifecycle
    (joiner/mover/leaver), Steward (seat reclamation), Renewal (contract
    negotiation memory)
  - **Governance plane** — Attestor (audit evidence packs)
- **Deterministic-first entity resolution.** Exact-key blocking (serial,
  hardware UUID, MAC, Azure AD device id) and Fellegi-Sunter scoring resolve
  the overwhelming majority of candidate pairs before any model call; only the
  mid-confidence residual (an NFR-budgeted ≤15%) reaches Gemini.
- **A deterministic Action Broker** that independently re-validates every
  agent's declared `risk_ceiling` and `allowed_action_kinds` — an agent's
  self-declaration is never trusted — and classifies proposals against
  `config/risk_policy.yaml`, never against model output.
- **Segregation of duties enforced structurally**, not by convention: the
  approving principal is read only from the authenticated request context,
  403s if it equals the proposing agent, and the ledger repository exposes
  `append()` only — no update/delete path exists in code or in Firestore
  security rules.
- **Append-only, source-attributed data model.** Every fact carries its
  `value`, `source`, `observed_at`, `confidence`, `asserted_by` and
  `rationale_id`; corrections supersede, nothing is destructively updated.
- **Model Armor guardrails on untrusted content only** (vendor email, contract
  PDFs, HRIS free text, ticket text) — structured Intune/Jamf/Entra/SCCM API
  responses are trusted transport and are never screened, avoiding a latency
  tax on the fleet's highest-volume path. Screening verdicts are themselves
  ledger entries, and the ledger stores only a reference to the source
  document, never the untrusted text.
- **Per-agent write scoping (Agent Identity)** via a `ScopedBackend` gateway —
  Normalizer cannot write entitlements, and no agent's scope contains `ledger`
  or `agent_registry`.
- **An Agent Registry published at startup** (`GET /api/agents`) — every
  agent's scope, risk ceiling and build state are discoverable, not just
  documented.
- **One OpenTelemetry span per proposal**, with `otel_trace_id` carried on the
  ledger entry and exported to Cloud Trace — the reasoning chain is the audit
  deliverable, not debug telemetry.
- **A 15-minute rollback sweeper** for T1 actions: idempotent, auto-restores
  `before_state` on an objection inside the grace window, settles cleanly
  after it.
- **A live demo UI** (`web/index.html`, no build step) — the fleet roster, the
  proposal queue scoped per agent, and an expandable decision ledger with the
  full reasoning trace per entry.
- **Read-only connectors for six real enterprise sources** — ServiceNow,
  Microsoft Entra ID, Intune, Jamf Pro, SCCM, Okta — plus a fixture-backed demo
  mode (`connectors/demo.py`) that runs the same connector classes against
  mock transports, so the full pipeline demos with zero live credentials.
- **`DRY_RUN` honoured by every executor by construction**: `BaseExecutor`
  owns `execute()`, subclasses only implement `_apply()`, so a subclass cannot
  forget to check the flag. This is the switch that makes a pilot against
  production data safe.

---

## Architecture

Three planes, eight agents, one broker, one append-only ledger.

![Provenance architecture diagram](docs/images/architecture.png)

**The load-bearing claim.** There is exactly one arrow from the fleet to the
executors, and it goes through the broker. An agent is constructed with an
`AgentGateway`, which exposes `submit()` and a *scoped* store view — there is
no unscoped backend in an agent's object graph to reach for, so "the agent
wrote directly" is not a mistake that can be made without adding a constructor
argument that does not exist.

### GEAP boundaries — in code, not on a slide

| Boundary | Enforced in | What it makes impossible |
|---|---|---|
| **Agent Registry** | `agents/registry.py`, published to `agent_registry/{agent_id}` on startup | An agent widening its own scope. The broker reads the registry; a proposal's self-declaration is never consulted. |
| **Agent Identity** | `gateway/identity.py` — `ScopedBackend` wraps the document backend per agent | Normalizer writing `entitlements`; **any** agent writing `ledger` or `agent_registry`. |
| **Agent Gateway** | `gateway/gateway.py` — agents are constructed with a gateway, not a broker or a raw store | Bypassing the broker. There is no unscoped write path in an agent's object graph to reach for. |
| **Model Armor** | `gateway/model_armor.py` | Untrusted text reaching a prompt — *and* a latency tax on structured API responses, which `screen()` refuses rather than scanning. |
| **Agent Observability** | `observability/tracing.py` | A decision whose reasoning chain cannot be joined back to Cloud Trace later. One span per proposal; `otel_trace_id` on every ledger entry. |

---

## Technologies used

| Layer | Technology |
|---|---|
| Model | Gemini 3.7 Flash (residual reasoning), Gemini 2.5 Pro (escalated/contested pass) |
| Agent framework | Google ADK, Google GenAI SDK |
| API | FastAPI, Uvicorn, async throughout |
| Data model | Pydantic v2 |
| Store | Firestore (native mode), in-memory backend for cloud-free dev/test |
| Guardrails | Model Armor (prompt-injection / jailbreak / malicious-URI filtering on untrusted content) |
| Observability | OpenTelemetry, Cloud Trace |
| Compute | Cloud Run (`min 0 · max 4 · --no-allow-unauthenticated`) |
| Scheduling | Cloud Scheduler (15-minute T1 rollback sweep) |
| Secrets | Secret Manager |
| CI-free reproducibility | Firebase emulator suite (Firestore rules + indexes) |

## Data sources

- **ServiceNow** — live instance; read *and* write-back (Table API, `cmdb_ci`
  corrections with `work_notes` rationale), proven end-to-end including
  rollback against a real record.
- **Microsoft Entra ID + Intune** — Graph API connectors, built and
  unit-tested against fixtures.
- **Jamf Pro** — JPAPI connector (OAuth2 client-credentials), built and
  unit-tested against fixtures.
- **SCCM** — read-only ODBC connector against the site database, built and
  unit-tested against fixtures.
- **Okta** — `/api/v1/logs` connector, built and unit-tested against fixtures.
- **Synthetic estate** (`make seed`) — a generated ITAM estate (devices,
  source records, software installs, seats, contracts, people) shaped to
  exercise every governance path without touching a real tenant.
- **Demo mode** (`connectors/demo.py`) — the real connector classes run
  against mocked HTTP transports shaped like each vendor API, so the full
  five-source pipeline is demonstrable with zero live credentials.

## Findings and learnings

- Measured on the live estate: **124 candidate pairs → 66 deterministic
  merges → 1 Gemini call** — a 0.8% residual against the 15% NFR budget the
  architecture was designed around.
- Fact resolution scores `confidence × source_weight × recency_decay` rather
  than static source precedence. That third term is the departure from
  ServiceNow's IRE, and it is what catches the *ghost asset* case: a
  high-precedence source that last saw a device 400 days ago correctly loses
  to a lower-precedence source that saw it this morning.
- Custody-chain verification against the seed estate correctly flagged 3
  broken chains, each missing an `in_transit` or `received_by_vendor` event.
- Segregation-of-duties is enforced at the API layer, not just documented: an
  agent proposing a T2 action and then attempting to approve it as itself
  gets a 403; approving with no principal at all gets a 401.
- A real detection gap, found and left honestly documented rather than
  silently patched: `block_candidates()` never blocks on
  `azure_ad_device_id`, and Entra's `/devices` API exposes no serial number —
  so a live Entra record with no serial anywhere in its cluster would never
  even become a candidate pair with its Intune counterpart. Documented as work
  for the precision harness once Entra has live credentials.
- Lifecycle's leaver classification correctly holds on rehires and
  contractor-to-FTE conversions via one detection signal on `Person`, but an
  internal transfer misfiled as a termination has **no queryable signal** in
  the model at all — handled with an explicit override list rather than a
  false sense of automatic coverage.
- `purchase.order.place` is jointly declared by three agents in
  `allowed_action_kinds` and deliberately left **governed but unimplemented**
  — proving the broker's policy surface is independent of which executors
  happen to exist yet.

---

## Spin-up

### Local, with no Google Cloud account

The whole stack runs against an in-memory document store, so the models, the
broker, the ledger and the tests need no cloud project at all.

```bash
git clone <repo-url> && cd Provenance
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
make install                                        # pip install -e ".[dev]"
cp .env.example .env
make test                                           # STORE_BACKEND=memory
```

Requires **Python 3.11+**.

### Local, against the Firestore emulator

Exercises the real Firestore client, the real query surface and the real
security rules.

```bash
make emulator          # firebase emulators:start --only firestore, on :8085
make test-emulator     # the same suite, FIRESTORE_EMULATOR_HOST=localhost:8085
```

Requires a **JDK 21+** on `PATH` (both the Firebase and `gcloud` emulators
refuse to start on anything older). `make test` against the in-memory backend
is the fallback when no JDK is available.

### Against a real Google Cloud project

```bash
gcloud auth application-default login
gcloud config set project <your-project>

# in .env
GOOGLE_CLOUD_PROJECT=<your-project>
GOOGLE_CLOUD_LOCATION=global          # not us-central1 — see below
GOOGLE_GENAI_USE_VERTEXAI=true
STORE_BACKEND=firestore
DRY_RUN=true

make rules      # firebase deploy --only firestore:rules
make indexes    # firebase deploy --only firestore:indexes
make seed       # synthetic estate
make run        # http://localhost:8080
```

**`GOOGLE_CLOUD_LOCATION=global` is not a typo.** The Gemini 3.x models are
served from the global Vertex endpoint only — `gemini-3.7-flash` returns 404 in
`us-central1`. This knob feeds the `genai` client alone; the Cloud Run region
and `MODEL_ARMOR_LOCATION` are set separately, and Model Armor *is* regional
with no global endpoint.

Open `http://localhost:8080/` for the demo UI, or `http://localhost:8080/docs`
for the generated OpenAPI explorer. See [API and demo UI](#api-and-demo-ui)
below for the two auth headers the UI's top bar asks for.

### Deploy to Cloud Run

```bash
PROJECT=<your-project>
gcloud services enable firestore.googleapis.com aiplatform.googleapis.com \
  run.googleapis.com cloudbuild.googleapis.com cloudscheduler.googleapis.com \
  artifactregistry.googleapis.com cloudtrace.googleapis.com \
  modelarmor.googleapis.com secretmanager.googleapis.com --project $PROJECT

gcloud firestore databases create --database='(default)' --location=nam5 \
  --type=firestore-native --project $PROJECT
gcloud artifacts repositories create provenance --repository-format=docker \
  --location=us-central1 --project $PROJECT
gcloud iam service-accounts create provenance-run --project $PROJECT
# provenance-run needs: datastore.user, aiplatform.user, cloudtrace.agent,
# logging.logWriter, modelarmor.user, secretmanager.secretAccessor

printf '%s' "$(python -c 'import secrets;print(secrets.token_urlsafe(32))')" \
  | gcloud secrets create provenance-api-key --data-file=- --project $PROJECT

gcloud config set api_endpoint_overrides/modelarmor \
  https://modelarmor.us-central1.rep.googleapis.com/
gcloud model-armor templates create provenance-untrusted-content \
  --location=us-central1 --project $PROJECT \
  --pi-and-jailbreak-filter-settings-enforcement=enabled \
  --pi-and-jailbreak-filter-settings-confidence-level=LOW_AND_ABOVE \
  --malicious-uri-filter-settings-enforcement=enabled

make rules indexes    # Firestore security rules + composite indexes
make deploy           # Cloud Build -> infra/Dockerfile -> Cloud Run
make scheduler        # */15 grace sweeper + the (paused) ingest jobs
make smoke            # a signed request against the deployed URL
```

**The service is deployed `--no-allow-unauthenticated`,** so every request
needs both a Google identity token *and* the `X-API-Key` header. The two gates
answer different questions — IAM says the caller may reach the service, the
key says the caller knows this deployment's secret.

> **`/healthz` is not reachable on Cloud Run.** The Google Front End answers it
> before the request reaches the container. Point probes and uptime checks at
> **`/livez`** instead.

`DRY_RUN=true` is the default and must stay on for any deployment pointed at
production data: the broker classifies, routes and logs, and no executor
writes anything. Every executor honours it by construction —
`BaseExecutor.execute()` is not overridden, so a subclass never sees the flag
and cannot forget to check it.

---

## Layout

```
config/            risk_policy.yaml · source_weights.yaml · protected_titles.yaml
infra/             firestore.rules (ledger deny update/delete) · indexes · Dockerfile
src/provenance/
  config.py        typed settings over .env + config/*.yaml
  models/          facts · assets · software · entitlements · proposals ·
                   ledger · people · contracts · custody
  store/           backend protocol · Firestore + in-memory impls ·
                   repositories · ledger_store (append only) · resolution
  broker/          policy · broker · executor · executors/ · rollback
  agents/          base + eight agent packages: resolver, normalizer, position,
                   custody, lifecycle, steward, renewal, attestor
  connectors/      ServiceNow, Entra, Intune, Jamf, SCCM, Okta, demo fixtures
  gateway/         AgentGateway · ScopedBackend (Agent Identity) · Model Armor
  observability/   OpenTelemetry tracing, Cloud Trace export
  api/             main · deps (auth) · routes_proposals · routes_ledger ·
                   routes_agents · routes_attestor
  pilot/           precision harness for the read-only connector pilot
  seed/            synthetic estate generator
tests/
web/               single-page demo UI (fleet, proposal queue, ledger)
```

## Configuration

`.env` holds environment-scoped knobs. `config/*.yaml` holds **governance**
configuration — the tier table, fact resolution weights, Steward's guardrails.
The split is deliberate: changing a risk tier is a reviewed governance change,
not a deployment setting.

| Knob | Default | Meaning |
|---|---|---|
| `DRY_RUN` | `true` | No executor may write to an external system |
| `ACTION_PLANE_MIN_IDENTITY_CONFIDENCE` | `0.70` | Below this, action-plane proposals are blocked at the broker |
| `RESOLVER_AUTO_MERGE_THRESHOLD` | `0.92` | At or above, merge without a model call |
| `RESOLVER_DISCARD_THRESHOLD` | `0.45` | Below, discard. Only the band between reaches Gemini |
| `NORMALIZER_MIN_CONFIDENCE` | `0.75` | Below, propose *with* a review flag — never assert silently |
| `FACT_RECENCY_HALF_LIFE_DAYS` | `30` | Halving period in the fact resolution score |

## How a proposal is decided

```
agent ──emit──▶ ActionBroker.submit()
                  1. is the action kind in the tier table?      else REFUSED
                  2. does the REGISTRY scope this agent for it? else REFUSED
                  3. action plane: identity above the floor?    else REFUSED
                  4. classify: base tier + escalation rules
                  5. append a `proposed` ledger entry
                  6. route ──┬── T0  execute now
                             ├── T1  execute + grace window + rollback token
                             ├── T2  AWAITING_APPROVAL + decision package
                             └── T3  REFUSED — no execution path exists
```

The agent's own `risk_ceiling` and `allowed_action_kinds` are never read from
the proposal. The broker looks the agent up in `agents/registry.py`, so a
buggy or compromised agent cannot widen its own scope by asserting a wider
one.

A refusal is an outcome, not an exception: every rejected proposal gets a
status and a ledger entry naming which check failed.

## API and demo UI

`src/provenance/api/main.py` runs the full API surface on FastAPI, and mounts
`web/index.html` — a single page, no build step — at the root URL.

| Route | Purpose |
|---|---|
| `GET /healthz` · `GET /livez` | liveness. Use `/livez` behind Cloud Run — the GFE answers `/healthz` itself |
| `GET /api/agents` · `POST /api/agents/{agent_id}/run` | the published registry · manual trigger |
| `GET /api/proposals` · `GET /api/proposals/{id}` | the queue, filterable by `status`/`tier`/`agent_id` |
| `POST /api/proposals/{id}/approve` \| `/reject` \| `/object` | the T2 gate and the T1 rollback trigger |
| `GET /api/ledger` | the decision ledger, filterable by `agent_id`/`action_kind`/`since`/`until` |
| `GET /api/assets/{id}` · `/facts` · `/custody` · `GET /api/elp` | resolved asset state, its fact provenance, its custody chain, effective license position |
| `POST /internal/sweep/grace` | the 15-minute rollback sweeper (Cloud Scheduler in prod) |
| `POST /internal/ingest/{source}` · `/api/attestor/packs...` | connector ingestion and evidence-pack endpoints |

**Two headers, and why they exist rather than being read from a body:**

- `X-API-Key` — gates the whole surface when `API_KEY` is set in `.env`, so
  stray traffic cannot drain credits on a public Cloud Run URL. Empty by
  default for local dev.
- `X-Principal` — the authenticated human approving/rejecting/objecting to a
  proposal. This build sits behind no IAP/OIDC identity provider, so the
  header stands in for the authenticated request context; a production
  deployment behind Cloud Run IAM or Identity-Aware Proxy would swap
  `api/deps.py::require_principal` for one reading the platform-verified
  identity instead. No request body schema declares an `approver_principal`
  field.

The demo UI's top bar asks for both and remembers them in `localStorage`.

## How a fact resolves

```
score = confidence × source_weight[source] × 0.5 ** (age_days / half_life_days)
```

The current value of an attribute is the highest-scoring non-superseded fact.
Precedence is one term of three, which is the departure from static IRE
precedence: a high-precedence source that last saw a device 400 days ago
loses to a lower-precedence source that saw it this morning.

Corrections **supersede**; nothing is destructively updated. The fact a
source got wrong stays readable, still naming the source.

## Tests

```bash
make test                       # in-memory backend, no cloud dependency
make test-emulator               # same suite against the Firestore emulator
pytest tests/test_config.py -q   # a single file
```

280 tests across the model layer, the broker's tier policy and rollback
mechanics, the Resolver/Normalizer/Custody agents, agent identity scoping,
Model Armor's trusted/untrusted split, and structural segregation-of-duties
enforcement at the API layer.

---

## Licence

Apache-2.0.
