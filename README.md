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
| 1C | Seed data (PRD §11) | ⏳ next |
| 1D–1F | Resolver, Normalizer, Custody | ⏳ |
| 1G | API + demo UI | ⏳ |
| 1H | GEAP wiring, Cloud Run deploy, submission artifacts | ⏳ |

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
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_GENAI_USE_VERTEXAI=true
STORE_BACKEND=firestore
DRY_RUN=true

make rules      # firebase deploy --only firestore:rules
make indexes    # firebase deploy --only firestore:indexes
make seed       # phase 1C
make run        # http://localhost:8080  (phase 1G)
```

### Deploy to Cloud Run

```bash
make deploy     # min-instances 0, max-instances 4, authenticated
```

`DRY_RUN=true` is the default and must stay on for any deployment pointed at
production data: the broker classifies, routes and logs, and no executor writes
anything. It is the switch that makes a read-only pilot safe, and every executor
honours it.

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
  agents/          base + eight agent packages
  api/             FastAPI routes
  seed/            synthetic estate generator
tests/
web/               single-page demo UI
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

## Documentation

- `docs/provenanceprd.md` — the implementation contract (models, signatures,
  collections, routes, seed spec, build order, test plan).
- `docs/DESIGN_SPECIFICATION.md` — rationale, evidence base, honest limits,
  demo script.
- `implementation_plan.md` — phase breakdown, sequencing and cut-lines.

## Licence

Apache-2.0.
