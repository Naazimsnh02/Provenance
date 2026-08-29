# Provenance

<p align="center">
  <img src="docs/images/logo.png" alt="Provenance Logo" width="120" />
</p>

<p>
  <img alt="Track" src="https://img.shields.io/badge/Track-Fortified%20Enterprise%20Fleet-6a4c93?style=flat-square" />
  <a href="https://github.com/Naazimsnh02/Provenance"><img alt="GitHub" src="https://img.shields.io/badge/GitHub-Naazimsnh02%2FProvenance-181717?style=flat-square&logo=github&logoColor=white" /></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" />
  <img alt="Gemini" src="https://img.shields.io/badge/Model-Gemini%203.7%20Flash-4285F4?style=flat-square&logo=googlegemini&logoColor=white" />
  <img alt="Google ADK" src="https://img.shields.io/badge/Framework-Google%20ADK%20%2B%20GenAI%20SDK-4285F4?style=flat-square&logo=google&logoColor=white" />
  <img alt="Cloud Run" src="https://img.shields.io/badge/Deployed-Cloud%20Run-4285F4?style=flat-square&logo=googlecloud&logoColor=white" />
  <img alt="Firestore" src="https://img.shields.io/badge/Store-Firestore-FFA000?style=flat-square&logo=firebase&logoColor=white" />
  <img alt="Tests" src="https://img.shields.io/badge/Tests-280%20passing-3ecf8e?style=flat-square" />
  <img alt="License" src="https://img.shields.io/badge/License-Apache--2.0-blue?style=flat-square" />
</p>

**Eight governed AI agents that clean up messy enterprise IT asset data and
act on it safely — with deterministic risk controls, human approvals,
rollback, and an audit trail that can't be edited or deleted.**

Built for the **All Things Agentic Hackathon** — *Fortified Enterprise Fleet*
track.

🔗 **Live deployment:** https://provenance-fwmjcbzr2a-uc.a.run.app/

📦 **GitHub repository:** https://github.com/Naazimsnh02/Provenance

🎥 **Demo video:** https://youtu.be/iauc3yFp-Xs

<p align="center">
  <img src="docs/screenshots/Hero.png" alt="Provenance Dashboard" width="100%" />
</p>

---

## The claim

Every IT asset management (ITAM) tool on the market can flag a problem or
suggest a fix — but stops there. ServiceNow's Identification and
Reconciliation Engine, for example, resolves conflicting data by a fixed
numeric ranking of sources, regardless of whether that ranking still makes
sense, and it has no real plan for cleaning up software it doesn't recognize.
Whatever's left over — the records neither the CMDB nor the software
catalogue will commit to — gets worked by hand. At one org, that's a
documented 16+ hours a month across three people.

Provenance takes ownership of that leftover work, and then actually *acts*
on it:

- **Agents only ever propose an action — they never write directly.** A
  deterministic **Action Broker** looks at every proposal, sorts it into one
  of four risk tiers, and decides what happens next.
- **T0** happens immediately · **T1** happens now but with a grace window and
  automatic rollback if someone objects · **T2** waits for a named human to
  approve it · **T3** is refused outright — there's no code path that lets it
  execute at all.
- Every proposal and its outcome is written to an **append-only Decision
  Ledger**, along with the evidence behind it, the reasoning trail, and a
  trace id you can follow in OpenTelemetry.

Which risk tier an action gets is decided by configuration, not by the model.
The math and the rules are ordinary code. The model's job is to reason about
the messy leftover cases — it never gets the final say.

---

## Features and functionality

- **An eight-agent fleet spanning three planes:**
  - **Data plane** — Resolver (figures out which records are the same
    device), Normalizer (cleans up the software catalogue), Position
    (license math — ELP/PVU)
  - **Action plane** — Custody (chain-of-custody / disposal), Lifecycle
    (joiner/mover/leaver), Steward (reclaims unused seats), Renewal (contract
    negotiation memory)
  - **Governance plane** — Attestor (builds audit evidence packs)
- **Deterministic matching comes first.** Exact identifiers (serial number,
  hardware UUID, MAC address, Azure AD device id) and statistical scoring
  resolve almost every pair of records before a model is ever called. Only
  the genuinely ambiguous middle ground (budgeted at ≤15% of pairs) gets
  sent to Gemini.
- **A deterministic Action Broker** that double-checks every agent's claimed
  `risk_ceiling` and `allowed_action_kinds` itself — it never just trusts
  what an agent says about its own permissions — and decides the risk tier
  from `config/risk_policy.yaml`, never from anything the model outputs.
- **Segregation of duties is built into the structure, not just a rule
  someone has to remember.** The approving human is read only from the
  authenticated request, not from anything in the request body; if that
  person is the same agent that proposed the action, the request is
  rejected with a 403. The ledger's storage layer only exposes an `append()`
  method — there is no way to update or delete an entry, in the code or in
  Firestore's own security rules.
- **An append-only, fully-sourced data model.** Every fact records its
  `value`, `source`, `observed_at`, `confidence`, `asserted_by`, and
  `rationale_id`. Corrections don't overwrite anything — they supersede the
  old fact, which stays on the record.
- **Model Armor screens only content it doesn't already trust** — vendor
  emails, contract PDFs, HR free text, ticket text. Structured API responses
  from Intune, Jamf, Entra, and SCCM are trusted transport and are never
  screened, so the fleet's busiest path doesn't pay a latency tax it doesn't
  need. Every screening decision is itself written to the ledger, which
  stores only a reference to the source document — never the untrusted text
  itself.
- **Each agent can only write what it's scoped to write (Agent Identity)**,
  enforced through a `ScopedBackend` gateway — Normalizer, for instance,
  cannot write to entitlements, and no agent can write to `ledger` or
  `agent_registry`.
- **An Agent Registry published at startup** (`GET /api/agents`) — every
  agent's scope, risk ceiling, and build status are something you can query,
  not just something written down in a doc.
- **One OpenTelemetry trace per proposal**, with the trace id carried onto
  the ledger entry and exported to Cloud Trace — so the reasoning behind a
  decision is part of the audit record, not just debug output nobody looks
  at again.
- **A rollback sweeper that runs every 15 minutes** for T1 actions. It's
  idempotent, restores the prior state automatically if someone objects
  inside the grace window, and simply does nothing once the window has
  closed cleanly.
- **A live demo UI** (`web/index.html`, no build step needed) — shows the
  fleet roster, each agent's proposal queue, and a decision ledger you can
  expand to see the full reasoning behind any entry.
- **Read-only connectors for six real enterprise systems** — ServiceNow,
  Microsoft Entra ID, Intune, Jamf Pro, SCCM, Okta — plus a fixture-backed
  demo mode (`connectors/demo.py`) that runs the exact same connector code
  against mock data, so the whole pipeline can be demoed with zero live
  credentials.
- **Every executor honours `DRY_RUN` by construction, not by convention.**
  `BaseExecutor` owns the `execute()` method; a subclass only implements
  `_apply()`, so there's no way to write a new executor that forgets to
  check the flag. This is what makes a pilot run against real production
  data safe.

---

## Screenshots & agent fleet in action

Provenance features a responsive, single-page enterprise operations dashboard (`web/index.html`) allowing operators to inspect agent health, review proposed actions, manage human-in-the-loop approvals, and audit the immutable decision ledger.

### Fleet roster & agent registry

The fleet view provides real-time visibility across all eight specialized agents, displaying their operational planes, active risk ceilings, allowed action kinds, and live proposal queues.

<p align="center">
  <img src="docs/screenshots/All%20Agents.png" alt="Fleet Roster and Agent Registry" width="100%" />
</p>

### Data plane agents

#### Resolver — Entity resolution & record matching
Computes deterministic multi-source match scores using hardware UUIDs, serial numbers, MAC addresses, and Azure AD device IDs. Ambiguous borderline pairs (≤15%) are escalated to Gemini with deterministic fallback.

<p align="center">
  <img src="docs/screenshots/Resolver.png" alt="Resolver Agent" width="100%" />
</p>

#### Normalizer — Software catalogue normalization
Scans unclassified and noisy discovery records, canonicalizes publisher and product names, and generates structured catalogue proposals with review confidence thresholds.

<p align="center">
  <img src="docs/screenshots/Normalizer.png" alt="Normalizer Agent" width="100%" />
</p>

#### Position — Effective License Position (ELP) & PVU math
Evaluates software installation inventory against purchased license entitlements, calculating compliance balances, license shortages, and exposure under complex metrics (PVU, per-core, named user).

<p align="center">
  <img src="docs/screenshots/Position.png" alt="Position Agent" width="100%" />
</p>

### Action plane agents

#### Custody — Chain of custody & disposal verification
Monitors hardware lifecycle transitions from procurement to disposal, identifying broken custody chains and missing logistics milestones before assets are decommissioned.

<p align="center">
  <img src="docs/screenshots/Custody.png" alt="Custody Agent" width="100%" />
</p>

#### Lifecycle — Joiner, mover & leaver automation
Correlates HR directory status with device assignments, flagging departed employees with active unreturned hardware and orchestrating automated reclamation workflows.

<p align="center">
  <img src="docs/screenshots/Lifecycle.png" alt="Lifecycle Agent" width="100%" />
</p>

#### Steward — Unused seat & license reclamation
Identifies dormant and inactive SaaS and software seat allocations across users, applying confidence scoring, activity thresholds, and batch rate limits before issuing automated reclamation actions.

<p align="center">
  <img src="docs/screenshots/Steward.png" alt="Steward Agent" width="100%" />
</p>

#### Renewal — Contract negotiation memory & optimization
Analyzes upcoming renewal windows, historical contract terms, utilization trends, and license positions to generate rightsizing recommendations and draft vendor renewal agreements.

<p align="center">
  <img src="docs/screenshots/Renewal.png" alt="Renewal Agent" width="100%" />
</p>

### Governance plane agents

#### Attestor — Audit evidence packs & governance verification
Compiles verifiable, signed audit evidence packs linking immutable ledger records, rationale documents, and OpenTelemetry trace IDs for compliance auditors.

<p align="center">
  <img src="docs/screenshots/Attestor.png" alt="Attestor Agent" width="100%" />
</p>

---

## Architecture

Three planes, eight agents, one broker, one ledger that only ever grows.

![Provenance architecture diagram](docs/images/architecture.png)

**The one claim that matters most.** There is exactly one path from the
agent fleet to anything that actually executes, and it runs through the
broker. Every agent is built with an `AgentGateway`, which only exposes
`submit()` and a *scoped* view of the data store — there is no unscoped
backend anywhere in an agent's object graph to fall back on. "The agent
wrote directly to the system" isn't a mistake you could make by accident;
you'd have to add a constructor argument that doesn't exist.

### Governance boundaries — enforced in code, not just described in a slide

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
| Model | Gemini 3.7 Flash (residual reasoning), Gemini 3.1 Pro (escalated/contested pass) |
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

- **ServiceNow** — a live instance; both reads *and* write-backs (Table API,
  `cmdb_ci` corrections with `work_notes` explaining why), proven end-to-end
  including rollback against a real record.
- **Microsoft Entra ID + Intune** — Graph API connectors, built and tested
  against fixtures.
- **Jamf Pro** — JPAPI connector (OAuth2 client-credentials), built and
  tested against fixtures.
- **SCCM** — a read-only ODBC connector against the site database, built and
  tested against fixtures.
- **Okta** — a connector against `/api/v1/logs`, built and tested against
  fixtures.
- **Synthetic estate** (`make seed`) — a generated ITAM estate (devices,
  source records, software installs, seats, contracts, people), shaped to
  exercise every governance path without touching a real tenant.
- **Demo mode** (`connectors/demo.py`) — the real connector classes, run
  against mocked HTTP responses shaped like each vendor's API, so the full
  five-source pipeline can be shown off with zero live credentials.

## Findings and learnings

- On the live estate: **124 candidate pairs → 66 resolved deterministically
  → only 1 call to Gemini** — a 0.8% residual, well inside the 15% budget the
  architecture was designed around.
- Facts are scored as `confidence × source_weight × recency_decay`, rather
  than by a fixed source ranking. That recency term is the key difference
  from ServiceNow's IRE, and it's what catches the *ghost asset* case: a
  normally-trusted source that hasn't seen a device in 400 days correctly
  loses out to a less-trusted source that saw it this morning.
- Checking custody chains against the seed estate correctly caught 3 broken
  chains, each missing an `in_transit` or `received_by_vendor` event.
- Segregation of duties is enforced at the API layer, not just documented:
  an agent that proposes a T2 action and then tries to approve it as itself
  gets a 403; approving with no identity at all gets a 401.
- One real gap, found and left honestly documented rather than quietly
  patched over: `block_candidates()` never blocks on `azure_ad_device_id`,
  and Entra's `/devices` API doesn't expose a serial number — so a live
  Entra record with no serial anywhere in its cluster would never even be
  considered against its Intune counterpart. Left as follow-up work for the
  precision harness once Entra has live credentials.
- Lifecycle's leaver detection correctly holds off on rehires and
  contractor-to-FTE conversions using one signal on `Person`, but an
  internal transfer that got misfiled as a termination has **no signal in
  the data at all** to catch it — handled today with an explicit override
  list rather than pretending it's fully automatic.
- `purchase.order.place` is claimed by three different agents in
  `allowed_action_kinds` and deliberately left **governed but not yet
  implemented** — proof that the broker's policy surface doesn't depend on
  which executors happen to exist yet.

---

## Spin-up

### Local, with no Google Cloud account

The whole stack runs against an in-memory document store, so the models, the
broker, the ledger, and the tests don't need a cloud project at all.

```bash
git clone https://github.com/Naazimsnh02/Provenance.git && cd Provenance
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
make install                                        # pip install -e ".[dev]"
cp .env.example .env
make test                                           # STORE_BACKEND=memory
```

Requires **Python 3.11+**.

### Local, against the Firestore emulator

Exercises the real Firestore client, the real query surface, and the real
security rules.

```bash
make emulator          # firebase emulators:start --only firestore, on :8085
make test-emulator     # the same suite, FIRESTORE_EMULATOR_HOST=localhost:8085
```

Requires a **JDK 21+** on `PATH` (both the Firebase and `gcloud` emulators
refuse to start on anything older). If you don't have a JDK handy,
`make test` against the in-memory backend still works.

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

**`GOOGLE_CLOUD_LOCATION=global` is not a typo.** Gemini 3.x models are only
served from the global Vertex endpoint — `gemini-3.7-flash` returns a 404 in
`us-central1`. This setting only affects the `genai` client; the Cloud Run
region and `MODEL_ARMOR_LOCATION` are set separately, since Model Armor *is*
regional and has no global endpoint.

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
needs both a Google identity token *and* the `X-API-Key` header. These
answer two different questions — IAM says the caller is allowed to reach the
service at all; the key says the caller actually knows this deployment's
secret.

> **`/healthz` doesn't work on Cloud Run.** Google's front end answers it
> before the request ever reaches the container. Point health checks at
> **`/livez`** instead.

`DRY_RUN=true` is the default, and it must stay on for any deployment
pointed at real production data: the broker still classifies, routes, and
logs everything — it just doesn't let any executor actually write anything.
Every executor honours this by construction: `BaseExecutor.execute()` can't
be overridden, so a subclass never even sees the flag and can't forget to
check it.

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

`.env` holds environment-level settings. `config/*.yaml` holds the
**governance** settings — the risk tier table, fact-resolution weights,
Steward's guardrails. That split is deliberate: changing a risk tier is a
reviewed governance decision, not just a deployment tweak.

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

The broker never reads an agent's own claimed `risk_ceiling` or
`allowed_action_kinds` off the proposal itself. It looks the agent up in
`agents/registry.py` instead, so a buggy or compromised agent can't just
claim a wider scope than it actually has.

A refusal is a normal outcome, not an error: every rejected proposal gets a
status and a ledger entry naming exactly which check failed it.

## API and demo UI

`src/provenance/api/main.py` runs the full API on FastAPI, and serves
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

**Two headers, and why they aren't just read from the request body:**

- `X-API-Key` — locks down the whole API when `API_KEY` is set in `.env`, so
  stray traffic can't run up a bill against a public Cloud Run URL. Empty by
  default for local dev.
- `X-Principal` — identifies the human approving, rejecting, or objecting to
  a proposal. This build doesn't sit behind an IAP/OIDC identity provider,
  so this header stands in for that; a production deployment behind Cloud
  Run IAM or Identity-Aware Proxy would swap `api/deps.py::require_principal`
  for something that reads the platform-verified identity instead. No
  request body ever declares an `approver_principal` field — it's not a
  value the caller gets to supply.

The demo UI's top bar asks for both and remembers them in `localStorage`.

## How a fact resolves

```
score = confidence × source_weight[source] × 0.5 ** (age_days / half_life_days)
```

Whichever fact scores highest, among the ones not yet superseded, is treated
as the current value of that attribute. Source ranking is only one of three
factors — that's the key difference from ServiceNow's static IRE precedence:
a normally high-precedence source that hasn't seen a device in 400 days
loses out to a lower-precedence source that saw it this morning.

Corrections **supersede** old facts; nothing is ever destructively
overwritten. Whatever a source got wrong stays on the record, still
attributed to that source.

## Tests

```bash
make test                       # in-memory backend, no cloud dependency
make test-emulator               # same suite against the Firestore emulator
pytest tests/test_config.py -q   # a single file
```

280 tests, covering the model layer, the broker's tier policy and rollback
mechanics, the Resolver/Normalizer/Custody agents, per-agent write scoping,
Model Armor's trusted/untrusted split, and segregation-of-duties enforcement
at the API layer.

---

## Licence

Apache-2.0.
