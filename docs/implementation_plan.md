# Provenance — Implementation Plan

Derived from `docs/provenanceprd.md` (implementation contract), `docs/DESIGN_SPECIFICATION.md` (rationale + demo), and `docs/HACKATHON.md` (submission requirements).

Phase numbering follows the PRD: **Phase 1** is the hackathon submission, split here into eight sub-phases (1A–1H) in dependency order; **Phase 2** is the read-only pilot; **Phase 3** is graduated autonomy. Timings are relative, since the docs give no absolute deadline.

---

## Current status (as of 2026-08-26)

**Phase 1 is complete, and beyond its original scope.** All eight agents —
Resolver, Normalizer, Custody, Position, Lifecycle, Steward, Renewal,
Attestor — are `build_state="built"` in `agents/registry.py::FLEET`, each
with a real agent, tools, prompts and (where it emits actions) a broker
executor. 280 tests pass. Deployed and publicly reachable on Cloud Run. The
Phase 1 sub-phase notes below (1A–1H) are left as written for the historical
build order; where a note says an agent is "unbuilt" or "stubbed," that was
true at the time the note was written and is not true now.

**Phase 2 (read-only pilot) is partially built**, ahead of its own
sequencing: real connectors exist for all six named sources (Entra, Intune,
Jamf, SCCM, Okta, ServiceNow), plus the precision harness and demo-mode
fixtures. Only ServiceNow has live credentials in this environment; the rest
are unit-tested against fakes, not run live. The ServiceNow write-back
mechanism question is resolved (Table API). Attestor — originally slated to
be *built* in Phase 2 — shipped early as part of the Phase 1 fleet
completion. Remaining Phase 2 open questions (per-class recency half-life,
Steward's no-usage-API policy, multi-tenancy partitioning) are still open,
and a real blocking gap remains in `agents/resolver/matching.py::block_candidates()`
(never blocks on `azure_ad_device_id`) — see `connectors/entra.py`'s
docstring.

**Phase 3 (graduated autonomy) has not started.** It is gated on Phase 2's
real-data precision measurement, which hasn't happened outside ServiceNow.

---

## Guiding constraints (apply to every phase)

These are the invariants the whole submission rests on. A phase is not done if it breaks one.

1. **Agents emit proposals; only executors write.** No agent code touches an external system directly.
2. **Tier classification is deterministic.** Base tier from `config/risk_policy.yaml`, then escalation rules. The broker never asks a model what tier something is.
3. **The ledger is append-only.** `LedgerStore` exposes `append()` and nothing else; Firestore rules deny `update`/`delete` on `ledger` for all principals, service accounts included.
4. **The broker re-validates the agent.** `allowed_action_kinds` and `risk_ceiling` are re-checked broker-side; agent self-declaration is never trusted.
5. **Deterministic before inference.** Exact-key/rule matching first; the model sees only the residual. NFR budget: at most 15% of blocked pairs reach any model.
6. **`DRY_RUN=true` is honoured by every executor** — it is the switch that makes Phase 2 safe, so it must be wired in from 1B, not retrofitted.
7. **Facts are append-only and provenanced.** Corrections supersede via `superseded_by`; nothing is destructively updated.

---

## Phase 1 — Hackathon build

Original scope: **Resolver, Normalizer, Custody**, plus broker, ledger, API, UI and GEAP wiring, with Position, Lifecycle, Steward, Renewal and Attestor registry-stubbed only. That scope shipped first (1A–1H below); **all five of the deferred agents were subsequently built out for real** — see "Current status" above.

### 1A · Foundation — models, store, rules

**Goal:** a typed, persisted, append-only substrate. Everything else depends on this; nothing else can start in parallel.

**Deliverables**
- `pyproject.toml` (Python 3.11+, Pydantic v2, FastAPI, `google-cloud-firestore`, ADK, `pytest`/`pytest-asyncio`, OpenTelemetry), `Makefile` (`seed`, `run`, `test`, `deploy`), `.env.example` per PRD §13, `README.md` skeleton.
- `src/provenance/config.py` — typed settings loader over `.env` + `config/*.yaml`.
- `config/risk_policy.yaml`, `config/source_weights.yaml`, `config/protected_titles.yaml` — transcribe PRD §3.2 verbatim.
- `src/provenance/models/` — `facts.py`, `assets.py`, `software.py`, `entitlements.py`, `proposals.py`, `ledger.py`, `people.py`, `contracts.py`, `custody.py` (PRD §4.1–4.6, exactly as specified).
- `src/provenance/store/` — `firestore_client.py`, `repositories.py`, `ledger_store.py` (append-only).
- Fact resolution: `score = confidence × source_weight[source] × 0.5 ** (age_days / 30)`.
- Deregistration invariant in the **repository**: `DISPOSED → DEREGISTERED` requires a `CustodyEvent` of kind `destruction_certified` with non-null `certificate_ref`.
- `infra/firestore.rules` (ledger deny update/delete), `infra/firestore.indexes.json` (all seven indexes from PRD §5).

**Exit criteria:** models round-trip through the Firestore emulator; `test_ledger_has_no_update_or_delete_path` passes; the deregistration invariant raises without a certificate.

**Est.** ~4h. **Blocking for:** everything.

---

### 1B · The Action Broker

**Goal:** the load-bearing, judge-facing component. Build it before any agent so agents have somewhere to emit to.

**Deliverables**
- `broker/policy.py` — load the tier table; `classify()` applying base tier then the four escalation rules (monetary > $1000, blast radius > 25 subjects, contested identity < 0.80, stale evidence > 30d). Escalation **composes, caps at T3, never de-escalates**; `hard_block: true` is unreachable by any path.
- `broker/broker.py` — `submit()` doing the six steps in PRD §7 order: validate action kind → validate the agent may emit it → enforce the action-plane identity floor (`ACTION_PLANE_MIN_IDENTITY_CONFIDENCE=0.70`) → classify → append a `proposed` ledger entry → route.
- Routing: T0 execute now · T1 execute + `grace_deadline` + `rollback_token` + notify · T2 `AWAITING_APPROVAL` + decision package · T3 `REFUSED` with a ledger entry and **no code path to execution**.
- `broker/executor.py` (`ActionExecutor` protocol), `broker/executors/` registry map, `broker/rollback.py` — the 15-minute sweeper: settle T1s past deadline with no objection; roll back T1s with an objection and append `rolled_back`.
- Every executor captures `before_state`/`after_state` and is idempotent; failure marks the proposal failed **and** appends a ledger entry — never a silent drop.

**Exit criteria:** all of `test_broker_policy.py` and `test_rollback.py` green.

**Est.** ~5h. **Risk:** the rollback sweeper is the most-demoed and least-obvious code — write `test_t1_rollback_within_window_restores_state` before the sweeper itself.

---

### 1C · Seed data

**Goal:** a deliberately messy synthetic estate. The demo's credibility is downstream of the mess being realistic, so this is a first-class deliverable, not a fixture.

**Deliverables:** `src/provenance/seed/generate.py` + `make seed`, producing PRD §11 exactly:
- **2,000 devices** across four sources — 30% in only 2 of 4 sources; 15% with three hostname conventions; 8% hybrid-Entra duplicates; 5% ghost assets (>400d unseen); 3% reimaged (hostname changed, serial constant); 2% RMA (new serial, same asset tag); 1% cloned VMs sharing a hardware UUID.
- **40 titles / ~28,000 raw installs** — 60% exact alias, 25% rule-normalisable, 15% genuine long tail; plus OS components, drivers and freeware that must be excluded from entitlement scope.
- **Entitlements** covering every metric, including a seeded ILMT sub-capacity gap, a downgrade-rights case and a bundled-CAL case.
- **500 people** — 20 clean leavers, 3 rehires, 2 contractor-to-FTE conversions, 1 transfer misfiled as termination, 5 on-leave holding dormant seats.
- **15 contracts** (3 in a renewal window, 1 auto-renewing within 30d); **40 assets awaiting disposal** (3 broken chains, 5 valid certificates).

> Seed the entitlement/people/contract data even though Position, Lifecycle, Steward and Renewal are unbuilt — Phase 3 needs it, and the ghost/on-leave records make the *refusals* demonstrable.

**Exit criteria:** `make seed` is idempotent and re-runnable; a counts report matches the spec percentages.

**Est.** ~4h. **Parallelisable with 1B** once 1A lands.

---

### 1D · Resolver

**Goal:** the highest-volume agent, and half of the "no competitor" claim.

**Deliverables**
- `agents/base.py` — `BaseAgent` with `agent_id`, `agent_version`, `plane`, `risk_ceiling`, `allowed_action_kinds`, `run()`, `emit()`.
- `agents/resolver/matching.py` — `block_candidates()` (serial | hardware_uuid | any MAC | (manufacturer, model, 30d purchase window)); `deterministic_match()` (exact hit on serial / hardware_uuid / azureADDeviceId → confidence 1.0, no LLM); `score_pair()` (Fellegi-Sunter weights: serial .40, uuid .25, MAC overlap .15, Jaro-Winkler hostname .08, assigned user .07, purchase proximity .05).
- Routing: `>= 0.92` auto-merge · `< 0.45` discard · **only `0.45–0.92` reaches Gemini**.
- `agents/resolver/agent.py`, `tools.py`, `prompts.py` — the seven tools from PRD §6.1, and the system prompt that forces the model to consider mundane explanations (reimage, NIC swap, cost-centre move, RMA, cloned VM template) before declaring a mismatch. `flag_contested()` is a *correct* answer and must block downstream agents.
- Instrument the funnel counters (candidate pairs → blocked → deterministic → residual → human queue) — this is the 0:30 demo beat.

**Exit criteria:** `test_resolver_matching.py` green; four-source variants collapse to one asset; similar-hostname distinct devices stay separate with a recorded reason; at most 15% of blocked pairs reach the LLM; every merge carries 2+ evidence items.

**Est.** ~6h.

---

### 1E · Normalizer

**Goal:** the other half of the novelty claim — the bucket ServiceNow commits no timeline to.

**Deliverables**
- `agents/normalizer/rules.py` — alias exact match, then normalised-string match (lowercase, strip version numerals, strip `x64`/`en-us`-style architecture and locale markers, collapse whitespace). Hits map at confidence 1.0 and never reach the model.
- `agents/normalizer/agent.py`, `tools.py`, `prompts.py` — residual only. Publisher rebrand/acquisition awareness; commercial vs OS-component/driver/runtime/freeware discrimination; below `NORMALIZER_MIN_CONFIDENCE=0.75` propose **with** a review flag, never assert silently.
- Risk ceiling T0, single action kind `software.normalize.map`.

**Exit criteria:** 90%+ of the seeded long tail mapped; every mapping's rationale names evidence in the raw string; seeded OS components excluded from entitlement scope; zero sub-0.75 assertions without a review flag.

**Est.** ~4h. **Parallelisable with 1D.**

---

### 1F · Custody

**Goal:** the cleanest governance demo — a structural refusal, not a policy note.

**Deliverables**
- `agents/custody/invariants.py` — `assert_deregistration_allowed()`; `find_chain_gaps()` detecting e.g. a missing `in_transit` between collection and vendor receipt.
- `agents/custody/agent.py`, `tools.py`, `prompts.py` — the six tools from PRD §6.7; tracks custodian, NIST SP 800-88 method (`clear`/`purge`/`destroy`), vendor certification (R2v3 / e-Stewards / NAID AAA), recovered value, weight.
- `custody.record_event` T0; `disposal.authorize` T2.

**Exit criteria:** `test_custody_invariants.py` green — deregistration refused without a certificate **and the refusal logged**, allowed once attached, broken chain detected.

**Est.** ~3h.

---

### 1G · API + demo UI

**Goal:** make the ledger visible. The reasoning trace surfaced in the UI is the demo's centrepiece.

**Deliverables**
- `api/` — every route in PRD §9 (`main.py`, `routes_proposals.py`, `routes_ledger.py`, `routes_agents.py`, `routes_attestor.py`, `deps.py`).
- **Approval rules enforced at the API layer, not the UI:** `approver_principal` read from the authenticated request context only, never the body; 403 if it equals the proposing agent identity; 409 if the proposal is not `AWAITING_APPROVAL`; a ledger entry appended before any response returns.
- `web/` — single page, no framework needed: proposal queue by tier, live T1 rollback countdown, an object button, a T2 approve/reject gate, ledger stream with expandable reasoning traces, Resolver funnel counters.
- Secure the public Cloud Run URL (API key or IAM) so stray traffic cannot drain credits.

**Exit criteria:** `test_sod_enforcement.py` green; the four-tier story is walkable end to end in the browser without a terminal.

**Est.** ~5h. **Cut-line:** if time is short, cut UI polish, never the ledger trace view.

---

### 1H · GEAP wiring, deploy, submission artifacts

**Goal:** the track's actual scoring surface. Boundaries must exist in code, not slides — configured **for real even against synthetic data**.

**Deliverables**
- **Agent Registry** — all eight agents published with version and declared scope; the five unbuilt ones registered as stubs so the fleet shape is discoverable and honest.
- **Agent Identity** — per-agent read/write scoping: Normalizer writes normalization tables and nothing else; Custody authorizes pickups but never touches entitlements.
- **Agent Gateway** — the only path between agents and the only path to write systems, which is what makes the broker unbypassable rather than merely conventional.
- **Model Armor** — screens untrusted content only (vendor email bodies, contract PDFs, HRIS free text, ticket text). Structured Intune/Jamf/Entra responses are trusted transport — no latency where there is no threat. Screening verdicts are themselves ledger entries.
- **Agent Observability** — one OpenTelemetry span per proposal, `otel_trace_id` on the ledger entry (`observability/tracing.py`).
- `infra/Dockerfile`, `infra/cloudrun.yaml` (min instances 0, max-instance cap, budget alert), Cloud Scheduler → `/internal/sweep/grace` (15 min) and `/internal/ingest/{source}`.
- Gemini 3.5 Flash for volume; Pro reserved for contested calls only.
- **Submission set:** README spin-up instructions (an explicit requirement), architecture diagram, ~4-min unedited demo video per the §10 script, write-up. The video must show the Cloud Run dashboard / Vertex AI logs / the live `.run` URL.

**Exit criteria:** deployed, publicly reachable, seeded, and the §10 demo script runs start-to-finish without a stumble.

**Est.** ~5h. **Do not compress this phase** — 30% of judging is demo and production readiness, and Cloud Run/IAM/Firestore-rules friction all lands here.

---

### Phase 1 sequencing

```
1A foundation ──┬── 1B broker ──┬── 1D Resolver ───┐
                │               ├── 1E Normalizer ─┼── 1G API+UI ── 1H deploy
                └── 1C seed ────┴── 1F Custody ────┘
```

Critical path: **1A → 1B → 1D → 1G → 1H**. 1C parallels 1B; 1E and 1F parallel 1D.

**Cut-lines, in the order to cut them:** UI polish → Custody chain-gap detection → the Resolver LLM stage (deterministic-only still demos the funnel) → **never** the broker, the ledger, or the deploy.

**Demo-beat coverage check:** 0:00 four disagreeing sources (1C) · 0:30 Resolver funnel + merge rationale (1D) · 1:15 long-tail normalization (1E) · 1:50 T1 rollback timer + T2 gate (1B/1G) · 2:40 Custody refusal then acceptance (1F) · 3:10 ledger scroll (1G) · 3:40 Cloud Run proof (1H).

---

## Phase 2 — Read-only pilot

**Goal:** make the reuse claim credible. Point at production; write nothing.

- Set `DRY_RUN=true` and force **every** tier to gate. The broker classifies and logs; no executor acts.
- Implement real connectors behind `connectors/base.py` — Intune (`managedDevices`, `detectedApps`), Jamf (JPAPI inventory), Entra (`/devices`), SCCM (`v_GS_*`), Okta (`/api/v1/logs`), ServiceNow (`alm_asset`, `cmdb_ci`), HRIS, procurement. Per-source backoff.
- Handle the Entra reality: hybrid-joined and co-managed devices routinely duplicate; the Entra device object and the Intune managedDevice are separate objects correlated by `azureADDeviceId`.
- Measure proposal precision against a manually reviewed sample **before** granting any autonomy.
- Tune `RESOLVER_AUTO_MERGE_THRESHOLD` (0.92 is a starting guess) and the 30-day recency half-life against real data.
- Build **Attestor** here — publish the first evidence pack and have someone in compliance mark it up.
- Resolve the open questions: ServiceNow write-back mechanism (Import Set vs table API vs scoped app), per-class recency half-life, Steward's no-usage-API policy, and — if multi-tenancy is ever wanted — partition by `tenant_id` at the collection root **before** this phase, not after.

**Exit criteria:** measured precision on a reviewed sample; a compliance-reviewed Attestor pack; a chosen write-back mechanism.

**Status as of 2026-08-23:** `connectors/base.py` (shared `ingest()` pipeline
and `RetryPolicy`) plus real connectors for Entra, Intune (device +
detectedApps), Jamf (device + apps), SCCM (pyodbc, `connectors` extra) and
ServiceNow (`cmdb_ci` + `alm_asset`) are built and tested. `pilot/precision.py`
(sample/score CLI) is built. This checkout only has live credentials for
ServiceNow (a Personal Developer Instance) — every ServiceNow test in
`tests/test_connector_servicenow.py` and `tests/test_broker_servicenow_writeback.py`
runs live, including a real correct-then-rollback round trip through the new
`cmdb.servicenow.correct` (T1) executor, which resolved the write-back
mechanism question in favour of the Table API (real-time, single-record;
Import Sets are for staged bulk loads). Entra/Intune/Jamf/SCCM/Okta have no
credentials in this environment, so those connectors are unit-tested against
fakes only, not run live. **Not done:** Attestor (still unbuilt, per Phase 1
scope), and the remaining open questions (per-class recency half-life,
Steward's no-usage-API policy, multi-tenancy) are unresolved. A known gap
surfaced building this: `agents/resolver/matching.py::block_candidates()`
never blocks on `azure_ad_device_id`, so a live Entra device with no serial
number anywhere in its cluster will not be blocked against its Intune
counterpart — see `connectors/entra.py`'s docstring.

**Demo mode added (2026-08-23), so the full pipeline is showable without
Intune/Jamf/Entra/SCCM/Okta credentials at all:** `connectors/demo.py` runs
the *real* connector classes against `httpx.MockTransport` fixtures (or
`SccmDeviceConnector.rows`/`SccmSoftwareConnector.rows` for SCCM, which has
no HTTP transport to mock) shaped like each vendor's real API. `make
demo-ingest` (`connectors/ingest_demo.py`) and `POST /internal/ingest/{source
| all}` (wired in `api/main.py`, previously a 501 stub) both run it; the demo
UI's existing "run agent" button against `POST /api/agents/resolver/run`
needed zero changes, since the UI was already generic over whatever is in
`source_records`. The fixture estate has a deliberate hero device
(`prod-fin-014`) carrying one serial across Intune/Jamf/SCCM/ServiceNow that
merges to one asset with zero LLM calls, and demonstrates the
`azure_ad_device_id` blocking gap live rather than hiding it. Two real bugs
surfaced building this and were fixed at the source (not papered over in the
demo layer): ServiceNow's `manufacturer` field on `cmdb_ci` is a reference
field like `model_id` (`_ref_value()` wasn't applied to it), and
`JamfAppConnector` and `JamfDeviceConnector` shared the same Jamf computer id
as their `source_records` key, so ingesting apps after devices silently
clobbered the device's flat projection — fixed by namespacing
`JamfAppConnector.record_id()` as `apps:{id}`, the same pattern
`SccmSoftwareConnector` already used.

**Update, 2026-08-23/24 (superseding "Not done" above): Attestor is built.**
It shipped as part of the same fleet-completion push that built Position,
Lifecycle, Steward and Renewal — see "Current status" at the top of this
document. Everything else in the "Not done" sentence still holds: the open
questions (per-class recency half-life, Steward's no-usage-API policy,
multi-tenancy) are unresolved, live credentials are still ServiceNow-only,
and the `azure_ad_device_id` blocking gap is unpatched.

---

## Phase 3 — Graduated autonomy

Release tiers one at a time, lowest blast radius first.

1. **Normalizer T0 writes** — lowest blast radius, most immediate value against the unrecognized backlog.
2. **Resolver merges** — once the tuned threshold holds on real data.
3. **T1 with a generous grace window** — start well above the 168h default and tighten with evidence.
4. **Position** — only once normalization coverage makes an ELP meaningful. Metric mathematics stay code; the model explains exceptions and drafts assumptions. Never emit an ELP with an empty `assumptions` list.
5. **Steward** — guardrails as code, not prompt: never on-leave, never protected/break-glass seats, never signal-less seats under 90 days since assignment, batch cap 25. Report reclaimable spend in dollars.
6. **Renewal** — the primary consumer of Agent Runtime and Memory Bank; window opens at `end_date − notice_period − 30d`; `contract.sign` stays T3 permanently.
7. **Lifecycle last** — it touches people and access and deserves the most operating history behind it. The leaver path must hold on rehire, contractor-to-FTE conversion, and transfer-misfiled-as-termination.

**Report reclaimed reconciliation hours, not model calls.** That is the number that funds the next phase — the documented baseline is 16+ hours/month × 3 people × $150/hour ≈ $86k/year.

---

## Test gates

Each suite is the exit gate for its phase; none are deferred to the end.

| Suite | Gates | Key assertions |
|---|---|---|
| `test_broker_policy.py` | 1B | tier from table · escalation composes/caps at 3 · never de-escalates · hard blocks always refused · risk ceiling enforced · action plane blocked on contested identity |
| `test_rollback.py` | 1B | rollback within window restores state · settles after deadline · appends ledger entry |
| `test_resolver_matching.py` | 1D | exact serial bypasses LLM · blocking reduces candidates · four variants → one asset · similar hostnames not merged · reimaged merges on serial |
| `test_custody_invariants.py` | 1F | deregistration refused without certificate · allowed with · broken chain detected |
| `test_sod_enforcement.py` | 1G | agent cannot approve own proposal · principal from auth context · ledger has no update/delete path |
| `test_agent_position.py` | Position build-out | PVU counts eligible cluster not executing host · ILMT gap reverts to full capacity · downgrade rights no false shortfall · no ELP without assumptions |

---

## Judging alignment

- **Innovation & operational utility (40%)** — the Action Broker executing T0/T1 autonomously is the claim. No surveyed vendor ships autonomous risk-tiered action; every one stops at flag-or-suggest. Show execution, not suggestion.
- **Architectural discipline (30%)** — proposals-not-writes, deterministic tiering, append-only ledger, structural SoD, per-agent identity scoping, deterministic-before-inference cost control.
- **Demo & production readiness (30%)** — README spin-up, architecture diagram, unedited video, visible Cloud Run/Vertex proof, and stating plainly what's still open (Phase 2 credential coverage, Phase 3 autonomy rollout). A submission that states its own boundaries reads as more credible than one that claims the category.
- **Optional bonus:** a public build write-up tagged `#AllThingsAgenticHackathon`.
