# Demo script — ~4 minutes, unedited

The video is 30% of the score alongside production readiness, and an unedited
run is worth more than a polished one: a single take that stumbles once and
recovers reads as a working system, while a cut every eight seconds reads as a
system that only works in eight-second pieces.

**Record in one take.** Have the tabs open before you start recording.

**This script was checked live against the deployed app on 2026-08-27.** All
8 agents now show `build_state: "built"` at `GET /api/agents` — the fleet is
complete, not the 3-of-8 slice this doc previously described. That changes the
closing beat (see 3:50) and gives you a live proposal to show for every agent
in the left nav, not just three.

## Before you press record

```bash
make url                      # confirm the service is up
make smoke                    # confirm IAM + API key both work
```

Tabs, in this order:

1. The demo UI at the Cloud Run URL (`make url`), with `X-API-Key` and
   `X-Principal` already entered in the top bar
2. Firestore console → the `ledger` collection
3. Cloud Run console → the `provenance` service (revisions, logs)
4. Cloud Scheduler console → `provenance-grace-sweep`

Set `X-Principal` to a **person's** name, e.g. `naazim@acme.com`. It has to be a
human for the T2 beat to mean anything, and the API rejects it if it equals the
proposing agent.

**Do these two things before recording, or the two best beats fall flat:**

- **Click Run on Resolver first.** As of this check, Resolver's funnel panel
  reads "No funnel stats yet for this agent" even though its proposal queue
  has old `cmdb.ci.merge` entries — the funnel only populates from a fresh run
  in this session. Trigger it once off-camera (see the 300s-timeout warning
  below), confirm the counters land, then you can re-trigger on camera.
- **Custody's existing `disposal.authorize` proposal is already resolved**
  (approved by `naazim@acme.example` and executed). The T2 approval beat needs
  a proposal sitting at `AWAITING_APPROVAL`, so trigger Custody's Run once
  before recording to get a fresh one queued, and leave it unapproved for the
  live take.

---

## 0:00 — The problem, in the data

> "Four systems, one laptop, four different answers. Intune calls it
> `LT-4821`, Jamf calls it `Naazims-MacBook-Pro`, Entra has it twice because
> it's hybrid-joined, and ServiceNow parked it as unresolved. This is the
> reconciliation residual, and it's worked by hand — sixteen hours a month
> across three people."

Show the seeded estate: **2,000 devices → 6,660 source records** across four
sources. 30% appear in only two of four systems; 15% carry three hostname
conventions; 8% are hybrid-Entra duplicates; 5% are ghosts unseen for 400+ days.

Say plainly that the estate is synthetic and why: nobody's real CMDB is
available for a hackathon, and the mess is modelled on the documented failure
modes rather than invented.

## 0:30 — Resolver, and the funnel

Click **Resolver** in the left nav, then **Run** (you already did a dry run
before recording, so this confirms the counters land live). Point at the
funnel counters as they land — numbers will vary run to run since the
estate's residual is finite, but the shape holds:

```
candidate pairs        124
deterministic merges    66      ← no model call at all
LLM calls                1      ← well under the 15% NFR budget
```

> "Most of these were settled by an exact serial or hardware-UUID match. The
> model never saw them. The residual reached Gemini, and that ratio is an NFR
> budget of fifteen percent — there's a test that fails if we exceed it. The
> cost control is architectural: the deterministic stage returns before the
> model stage is reachable."

Open a `cmdb.ci.merge` rationale from the proposal queue. Show that it cites
**two or more** evidence items (e.g. `serial_number`, `hardware_uuid`) and that
it considered the mundane explanations — reimage, NIC swap, cost-centre move,
RMA, cloned VM — before concluding.

## 1:15 — Normalizer on the long tail

Click **Normalizer**, then **Run**. The last live run showed:

```
proposals emitted       200
exact alias matches     152
normalized matches       48
LLM calls                 0      ← 0.0% this run, under the 15% budget
```

> "Two hundred raw install strings this pass. The exact-alias and rule-based
> stages absorbed all of them — the model wasn't needed at all this run. On a
> larger batch the long tail does reach it; the budget test is what stops that
> from becoming the common case, not a hard ceiling on it happening."

Say plainly that the LLM-call count is workload-dependent — don't claim a
fixed "15% always reaches the model" number on camera; show the counter
that's actually on screen and explain what it means.

Show a mapping whose rationale names the evidence *in the raw string*, and show
an OS component or driver being **excluded from entitlement scope** rather than
counted as a licensable title.

## 1:50 — The broker: T1 rollback, then the T2 gate

This is the beat that separates the submission from every flag-or-suggest tool.

**T1.** Click **Steward** or **Renewal** — both currently have a live
`AUTO_EXECUTED` proposal sitting in its rollback window (`saas.seat.suspend`
on Steward, `renewal.draft` on Renewal), each showing `objectable for ~Nh
Nm Ns`. Click **Object (rollback now)**. Watch it roll back and the ledger
gain a `rolled_back` entry with `before_state` restored.

> "It acted. It didn't ask first. And it's reversible for a defined window, with
> the undo already written before anyone needed it."

**T2.** Click **Custody**. Show the fresh `disposal.authorize` proposal sitting
at `AWAITING_APPROVAL` (the one you queued before recording).

> "This one is irreversible, so it doesn't execute. It waits for a named human."

Approve it as yourself. Then show the ledger entry naming **you** as approver,
not the agent.

## 2:40 — The refusals (the harder thing to show)

Three refusals, each structural rather than a policy note:

1. **Custody without a certificate.** Try to deregister a `DISPOSED` asset with
   a broken chain of custody. It refuses — *and the refusal is logged*. Attach
   the R2v3 destruction certificate; now it proceeds.
2. **Self-approval.** Attempt to approve a proposal as the proposing agent. 403.
   > "Segregation of duties is structural. The approver comes from the
   > authenticated request context, never the request body — there is no field
   > in any schema to put it in."
3. **T3.** Show `contract.sign` being refused (`config/risk_policy.yaml` tiers
   it T3; `proposal.self_approve` and `ledger.mutate` are additionally marked
   `hard_block: true` in the same file — worth showing that line too).
   > "There is no code path to execute this. Not a disabled flag — no executor,
   > and a build-time guard that refuses to start the process if one is ever
   > registered for it."

## 3:10 — The ledger

Scroll the Decision Ledger. Expand a reasoning trace.

> "Every proposal, every refusal, every rollback, and every Model Armor
> screening verdict. Append-only — the repository exposes `append()` and nothing
> else, and the Firestore rules deny update and delete to every principal
> including the service account. Each entry carries its evidence hash and its
> OpenTelemetry trace id."

Show the Firestore console tab: the `ledger` collection, and the rules denying
`update`/`delete`.

## 3:40 — It is actually deployed

Cloud Run console: the `provenance` service, its revisions, `min 0 / max 4`,
**not** `allow-unauthenticated`. Cloud Scheduler: `provenance-grace-sweep`
running every 15 minutes. Show a Vertex AI / Gemini call in the logs.

## 3:50 — The whole fleet, and its honest limits

This replaces the old "what is not built" beat. All eight agents now build for
real — show `GET /api/agents` with all eight rows at `build_state: "built"`.
That is worth stating plainly, but so is what's still a known, documented
stand-in rather than the real thing:

> "All eight agents are built, not stubbed — Resolver, Normalizer, Position,
> Custody, Lifecycle, Steward, Renewal, Attestor. That doesn't mean every input
> is real. Position's license-position math runs against synthetic host data
> because no real hypervisor or ILMT connector exists yet — that's commented
> in the code, not hidden. And `purchase.order.place` is deliberately governed
> but unimplemented: three agents declare it in their allowed action kinds,
> none of them have an executor, and there's a test that exercises exactly
> that gap. Declaring the seam beats faking the fill."

## The two sentences to land

> Every ITAM tool on the market stops at flag-or-suggest. This one classifies
> its own actions by risk and executes the safe ones autonomously — with a
> rollback window, a human gate, and a refusal path that has no code behind it.

## Things that will bite you on the day

- **Cold start.** `min-instances 0` means the first request takes a few seconds.
  Hit the URL once before recording.
- **`/healthz` returns Google's 404** on Cloud Run — the frontend answers it.
  Use `/livez` if you show a health check.
- **A full Resolver sweep over all 6,660 records exceeds the 300s Cloud Run
  timeout.** Trigger it with a bounded batch, or run the sweep beforehand and
  demo the results.
- **Resolver's and Custody's proposal queues can be stale from a previous
  session** (old `cmdb.ci.merge` entries with no funnel stats attached, an
  already-approved `disposal.authorize`). Re-run each once before recording so
  the on-camera state is fresh, not leftover from a prior take.
- **`DRY_RUN=true` is the deployed default** — confirmed live: ledger entries
  read `[DRY_RUN: nothing was written]` in `reasoning_trace`. Either explain
  that as the pilot-safety switch it is — the honest option, and it is a
  *feature* on this track — or deploy a revision with `DRY_RUN=false` against
  the synthetic estate for the recording. Do not leave it ambiguous on camera.
