# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Current state

This repo is **specification-only**. `docs/` contains the full design; there is no source tree, `pyproject.toml`, `Makefile`, or git repo yet. The first implementation task is to scaffold the layout defined in `docs/provenanceprd.md` §10 — do not invent a different structure.

- `docs/provenanceprd.md` — the implementation contract: Pydantic models, function signatures, Firestore collections, API routes, repo layout, seed-data spec, build order, test plan. Written to be executed literally.
- `docs/DESIGN_SPECIFICATION.md` — the narrative/pitch version: why the residual is the seam, evidence base, honest limits, demo script.
- `docs/HACKATHON.md` — the All Things Agentic Hackathon brief (tracks, judging, submission requirements).

When the two specs disagree on detail, the PRD wins; the design spec is the source for rationale and demo framing.

## Planned commands (from PRD §10/§13, once scaffolded)

```bash
make seed     # generate the synthetic estate (PRD §11) into Firestore
make run      # FastAPI app locally
make test     # pytest
make deploy   # Cloud Run
pytest tests/test_broker_policy.py::test_name    # single test
```

Config lives in `config/*.yaml` and `.env` (see PRD §13). `DRY_RUN=true` must be honoured by **every** executor — it is the switch that makes a read-only pilot safe.

## Architecture: what must not be compromised

Provenance is a fleet of eight agents (three planes) that owns the ITAM *reconciliation residual*. The governance mechanics below are the submission's entire claim to novelty — they must be visible in code, not just in the pitch.

**Proposals, never direct writes.** Every agent emits a `Proposal`. The `ActionBroker` classifies and routes it. Only `broker/executors/*` may write to external systems, and each captures `before_state`/`after_state`.

**Tier classification is deterministic configuration, never model output.** Base tier comes from `config/risk_policy.yaml`; escalation rules compose, cap at T3, and never de-escalate. `hard_block: true` actions are unreachable by any path.

- T0 — reversible, no cost, no access change → execute immediately
- T1 — reversible in a window → execute + `grace_deadline`; auto-rollback on objection (15-min sweeper)
- T2 — irreversible/financial/destructive → `AWAITING_APPROVAL` until a named human approves
- T3 — legally binding or SoD-barred → `REFUSED`; no execution path exists

**Segregation of duties is structural.** `approver_principal` is read from the authenticated request context only, never the request body; 403 if it equals the proposing agent. The ledger repository exposes `append()` only — no update/delete path — and Firestore rules deny update/delete on `ledger` for all principals including service accounts.

**The broker re-validates everything.** Agents declare `risk_ceiling` and `allowed_action_kinds`; the broker independently re-checks both. Never trust the agent's self-declaration.

**Data plane gates the action plane.** An action-plane proposal against a subject whose identity confidence is below `ACTION_PLANE_MIN_IDENTITY_CONFIDENCE` is *blocked at the broker*, not deprioritised.

**Deterministic first, model on the residual.** Resolver blocks and exact-key matches (serial/UUID/MAC) before any inference; Gemini only sees the mid-confidence residual (~15% of blocked pairs, an NFR budget). Metric mathematics, invariants and tier classification are code — the model reasons, it does not adjudicate.

**Provenance is the data model.** Facts are append-only and carry `value`, `source`, `observed_at`, `confidence`, `asserted_by`, `rationale_id`, `superseded_by`. Nothing is destructively updated. ServiceNow stays the system of record — Provenance reads the same sources, resolves what ServiceNow parked, and writes corrections back with rationale attached. No ServiceNow schema change is ever required.

**Model Armor screens untrusted content only** — vendor email bodies, contract PDFs, HRIS free text, ticket text. Structured Intune/Jamf/Entra API responses are trusted transport; do not add latency there. Screening verdicts are themselves ledger entries.

## Fleet scope for the hackathon build

Phase 1 ships **Resolver, Normalizer, Custody** plus the broker, ledger, API and UI, in the order given in PRD §12. Position, Lifecycle, Steward, Renewal and Attestor are specified but deliberately **not built** — stub their registry entries so the fleet architecture is visible, and say so plainly rather than faking them.

## Conventions

Python 3.11+, Pydantic v2, FastAPI, async throughout. All timestamps timezone-aware UTC. Every executor is idempotent — re-running a sweep must not duplicate proposals. Executor failure marks the proposal failed and appends a ledger entry; never silently drop. One OpenTelemetry span per proposal, with `otel_trace_id` on the ledger entry — the reasoning chain is the audit deliverable, not debug telemetry.
