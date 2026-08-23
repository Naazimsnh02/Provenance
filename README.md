# Provenance

**A governed fleet of AI agents that owns the ITAM reconciliation residual — the
records deterministic matching engines cannot resolve — and acts on the
resulting trustworthy data under an explicit, auditable risk policy.**

Built for the All Things Agentic Hackathon, *Fortified Enterprise Fleet* track.

---

## The claim

Every ITAM tool on the market stops at flag-or-suggest. ServiceNow's
Identification and Reconciliation Engine settles source conflicts by static
numeric precedence regardless of plausibility, and commits to no timeline for
normalizing unrecognized software. The residual — the pile neither the CMDB nor
the catalogue will commit to — is worked by hand, at a documented 16+ hours per
month across three people.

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

## Status

| Phase | Scope | State |
|---|---|---|
| 1A | Models, store, fact resolution, Firestore rules and indexes | ✅ built |
| 1B | Action Broker, tier policy, executors, rollback sweeper | ✅ built |
| 1C | Seed data (PRD §11) | ✅ built |
| 1D–1F | Resolver, Normalizer, Custody | ✅ built |
| 1G | API + demo UI | ✅ built |
| 1H | GEAP wiring, Cloud Run deploy, submission artifacts | ✅ built |

**Phase 1 fleet scope:** Resolver, Normalizer and Custody, plus the broker, the
ledger, the API and the UI.

**Specified but deliberately not built:** Position, Lifecycle, Steward, Renewal,
Attestor. Their models, config and Firestore indexes ship — the seed data
populates them and their registry entries are published as stubs, so the fleet's
shape is discoverable — but the agents themselves are not implemented. Said
plainly here and in the demo video rather than implied otherwise.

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
refuse to start on anything older). `make test` against the in-memory backend is
the fallback when no JDK is available.

Run both. The in-memory backend keys documents off a path tuple and never walks
the path, so it cannot catch a malformed Firestore reference — the emulator run
has already caught one that the in-memory suite passed clean.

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
make seed       # phase 1C
make run        # http://localhost:8080  (phase 1G)
```

**`GOOGLE_CLOUD_LOCATION=global` is not a typo.** The Gemini 3.x models are
served from the global Vertex endpoint only — `gemini-3.7-flash` returns 404 in
`us-central1`. This knob feeds the `genai` client alone; the Cloud Run region
and `MODEL_ARMOR_LOCATION` are set separately, and Model Armor *is* regional
with no global endpoint. The two must not be collapsed into one setting.

Open `http://localhost:8080/` for the demo UI (the fleet, the proposal queue by
tier, the ledger with expandable reasoning traces) or `http://localhost:8080/docs`
for the generated OpenAPI explorer. See **API and demo UI** below for the two
auth headers the UI's top bar asks for.

### Deploy to Cloud Run

One-time project setup, then deploy:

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

# The API key the service checks, stored where the revision can read it.
printf '%s' "$(python -c 'import secrets;print(secrets.token_urlsafe(32))')" \
  | gcloud secrets create provenance-api-key --data-file=- --project $PROJECT

# Model Armor is regional and needs an endpoint override on the CLI.
gcloud config set api_endpoint_overrides/modelarmor \
  https://modelarmor.us-central1.rep.googleapis.com/
gcloud model-armor templates create provenance-untrusted-content \
  --location=us-central1 --project $PROJECT \
  --pi-and-jailbreak-filter-settings-enforcement=enabled \
  --pi-and-jailbreak-filter-settings-confidence-level=LOW_AND_ABOVE \
  --malicious-uri-filter-settings-enforcement=enabled

make rules indexes    # Firestore security rules + the eleven composite indexes
make deploy           # Cloud Build -> infra/Dockerfile -> Cloud Run
make scheduler        # */15 grace sweeper + the (paused) ingest jobs
make smoke            # a signed request against the deployed URL
```

`make deploy` builds `infra/Dockerfile` through `infra/cloudbuild.yaml` rather
than using `gcloud run deploy --source .`, which only finds a Dockerfile at the
repository root. `infra/cloudrun.yaml` is the same service shape stated
declaratively, for diffing against `gcloud run services describe`.

**The service is deployed `--no-allow-unauthenticated`,** so every request needs
both a Google identity token *and* the `X-API-Key` header. The two gates answer
different questions — IAM says the caller may reach the service, the key says
the caller knows this deployment's secret — and the Cloud Scheduler jobs carry
both rather than either gate acquiring an exception.

> **`/healthz` is not reachable on Cloud Run.** The Google Front End answers it
> before the request reaches the container (verified against the deployed
> service: `/healthz/`, `/readyz` and every other path arrive and log;
> `/healthz` alone does not). The route still exists because PRD §9 names it and
> it works locally. Point probes and uptime checks at **`/livez`**.

`DRY_RUN=true` is the default and must stay on for any deployment pointed at
production data: the broker classifies, routes and logs, and no executor writes
anything. It is the switch that makes a read-only pilot safe, and every executor
honours it by construction — `BaseExecutor.execute()` is not overridden, so a
subclass never sees the flag and cannot forget to check it.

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
  agents/          base + eight agent packages (resolver, normalizer, custody
                   built; position, lifecycle, steward, renewal, attestor stub)
  api/             main · deps (auth) · routes_proposals · routes_ledger ·
                   routes_agents · routes_attestor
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
the proposal. The broker looks the agent up in `agents/registry.py`, so a buggy
or compromised agent cannot widen its own scope by asserting a wider one.

A refusal is an outcome, not an exception: every rejected proposal gets a status
and a ledger entry naming which check failed. Nothing is dropped, and the
refusals are as demonstrable as the executions.

## API and demo UI

`src/provenance/api/main.py` runs the full PRD §9 surface on FastAPI, and
mounts `web/index.html` — a single page, no build step — at the root URL.

| Route | Purpose |
|---|---|
| `GET /healthz` · `GET /livez` | liveness. Use `/livez` behind Cloud Run — the GFE answers `/healthz` itself |
| `GET /api/agents` · `POST /api/agents/{agent_id}/run` | the published registry · manual trigger (built agents only; stubs answer 501 by name) |
| `GET /api/proposals` · `GET /api/proposals/{id}` | the queue, filterable by `status`/`tier`/`agent_id` |
| `POST /api/proposals/{id}/approve` \| `/reject` \| `/object` | the T2 gate and the T1 rollback trigger |
| `GET /api/ledger` | the decision ledger, filterable by `agent_id`/`action_kind`/`since`/`until` |
| `GET /api/assets/{id}` · `/facts` · `/custody` · `GET /api/elp` | resolved asset state, its fact provenance, its custody chain, ELP (empty until Position ships) |
| `POST /internal/sweep/grace` | the 15-minute rollback sweeper (Cloud Scheduler in prod) |
| `POST /internal/ingest/{source}` · `POST\|GET /api/attestor/packs...` | registered per PRD §9, answer 501 by name — connectors and Attestor are Phase 2 |

**Two headers, and why they exist rather than being read from a body:**

- `X-API-Key` — gates the whole surface when `API_KEY` is set in `.env` (the
  1G cut-line: "secure the public Cloud Run URL... so stray traffic cannot
  drain credits"). Empty by default for local dev.
- `X-Principal` — the authenticated human approving/rejecting/objecting to a
  proposal. This build sits behind no IAP/OIDC identity provider, so the
  header stands in for "the authenticated request context" PRD §9 requires;
  a production deployment behind Cloud Run IAM or Identity-Aware Proxy would
  swap `api/deps.py::require_principal` for one reading the platform-verified
  identity instead. Either way, no request body schema declares an
  `approver_principal` field — see `test_sod_enforcement.py`.

The demo UI's top bar asks for both and remembers them in `localStorage`.

## How a fact resolves

```
score = confidence × source_weight[source] × 0.5 ** (age_days / half_life_days)
```

The current value of an attribute is the highest-scoring non-superseded fact.
Precedence is one term of three, which is the departure from IRE: a
high-precedence source that last saw a device 400 days ago loses to a
lower-precedence source that saw it this morning. That is the ghost-asset case,
and it is decided arithmetically rather than by a model.

Corrections **supersede**; nothing is destructively updated. The fact a source
got wrong stays readable, still naming the source.

## Tests

```bash
make test                       # in-memory backend, no cloud dependency
make test-emulator              # same suite against the Firestore emulator
pytest tests/test_config.py -q  # a single file
```

| Suite | Gates | Asserts |
|---|---|---|
| `test_config.py` | 1A | tier table matches Appendix A · hard blocks are exactly the two self-dealing actions · DRY_RUN defaults on |
| `test_store_roundtrip.py` | 1A | every model round-trips · naive datetimes rejected · MAC punctuation normalized |
| `test_fact_resolution.py` | 1A | recency beats stale precedence · superseded facts excluded but preserved · resolution is deterministic |
| `test_ledger_append_only.py` | 1A | `LedgerStore` exposes no mutating method · replayed append raises · Firestore rules deny update/delete |
| `test_deregistration_invariant.py` | 1A | `DISPOSED → DEREGISTERED` refused without a certificate, allowed with one |
| `test_broker_policy.py` | 1B | tier from the table · escalation composes, caps at T3, never de-escalates · hard blocks always refused · the broker re-validates the agent · action plane blocked on contested identity · DRY_RUN writes nothing |
| `test_rollback.py` | 1B | T1 rollback within the window restores state · settles after the deadline · an objection beats the clock · the sweep is idempotent |
| `test_resolver_matching.py` | 1D | exact serial bypasses the LLM · blocking reduces the candidate set · four-source variants resolve to one asset · similar hostnames stay separate · reimaged devices merge on serial |
| `test_normalizer.py` | 1E | exact alias and normalized-string hits never reach the model · sub-0.75 confidence always carries a review flag · OS components excluded from entitlement scope |
| `test_custody_invariants.py` | 1F | deregistration refused without a certificate, allowed with one · a broken chain is detected and reported |
| `test_agent_identity.py` | 1H | write scope enforced on every write verb · no agent may write `ledger` or `agent_registry` · an out-of-scope write is *recorded*, not dropped · reads are never scoped |
| `test_model_armor.py` | 1H | untrusted content screened and blocked · trusted transport **refused** rather than scanned · verdicts land in the ledger · the ledger never stores the untrusted text · all eight agents publish, five as stubs |
| `test_sod_enforcement.py` | 1G | an agent cannot approve its own proposal, at the API layer · the approver principal comes from `X-Principal`, never the body · `LedgerStore` exposes no mutating method |

## GEAP boundaries — in code, not on a slide

The track scores boundaries that exist in the codebase. These are configured
for real against the synthetic estate, and each one is enforced somewhere a
mistake becomes impossible rather than merely discouraged.

| Boundary | Enforced in | What it makes impossible |
|---|---|---|
| **Agent Registry** | `agents/registry.py`, published to `agent_registry/{agent_id}` on startup | An agent widening its own scope. The broker reads the registry; a proposal's self-declaration is never consulted. |
| **Agent Identity** | `gateway/identity.py` — `ScopedBackend` wraps the document backend per agent | Normalizer writing `entitlements`; **any** agent writing `ledger` or `agent_registry`. No agent's scope contains either. |
| **Agent Gateway** | `gateway/gateway.py` — agents are constructed with a gateway, not a broker or a raw `Stores` | Bypassing the broker. There is no unscoped write path in an agent's object graph to reach for. |
| **Model Armor** | `gateway/model_armor.py` | Untrusted text reaching a prompt — *and* a latency tax on structured API responses, which `screen()` **refuses** rather than scanning. |
| **Agent Observability** | `observability/tracing.py` | A decision whose reasoning chain cannot be joined back to Cloud Trace later. One span per proposal; `otel_trace_id` on every ledger entry. |

**Model Armor screens untrusted content only** — vendor email bodies, contract
PDFs, HRIS free text, ticket text. Structured Intune/Jamf/Entra/SCCM responses
are trusted transport: schema'd, machine-generated, fetched over an
authenticated channel. Screening them buys nothing and costs a round trip on the
fleet's highest-volume path, so `screen()` raises `TrustedTransportError` on
them. The split is asserted in `test_model_armor.py`, because "screen
everything" always sounds safer in review and would quietly erode it.

Screening verdicts are themselves ledger entries (`LedgerOutcome.SCREENED`) —
and the ledger stores the *reference* (`contract-2291`, `INC-4410`), never the
untrusted text, so the audit record does not itself become an injection surface.

The write-scope map, straight from the registry:

```
resolver    → assets, assets/*/facts       position ⬚  → elp
normalizer  → raw_installs, software_titles lifecycle ⬚ → seats, assets
custody     → custody_events, assets        steward ⬚   → seats
                                            renewal ⬚   → contracts
                                            attestor ⬚  → (reads only)
```

See `docs/ARCHITECTURE.md` for the diagrams.

## Documentation

- `docs/ARCHITECTURE.md` — the architecture diagrams: the whole system, the
  six-step proposal decision, the deterministic-before-inference funnel, the
  GEAP boundary map, and the deployed shape.
- `docs/provenanceprd.md` — the implementation contract (models, signatures,
  collections, routes, seed spec, build order, test plan).
- `docs/DESIGN_SPECIFICATION.md` — rationale, evidence base, honest limits,
  demo script.
- `implementation_plan.md` — phase breakdown, sequencing and cut-lines.

## Licence

Apache-2.0.
