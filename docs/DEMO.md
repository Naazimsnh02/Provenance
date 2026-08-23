# Demo script — ~4 minutes, unedited

The video is 30% of the score alongside production readiness, and an unedited
run is worth more than a polished one: a single take that stumbles once and
recovers reads as a working system, while a cut every eight seconds reads as a
system that only works in eight-second pieces.

**Record in one take.** Have the tabs open before you start recording.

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

Trigger Resolver from the UI. Point at the funnel counters as they land:

```
candidate pairs        124
deterministic merges    66      ← no model call at all
LLM calls                1      ← 0.8% of blocked pairs
```

> "Sixty-six of these were settled by an exact serial or hardware-UUID match.
> The model never saw them. One pair reached Gemini — the residual. That ratio
> is an NFR budget of fifteen percent, and there's a test that fails if we
> exceed it. The cost control is architectural: the deterministic stage returns
> before the model stage is reachable."

Open the merge rationale. Show that it cites **two or more** evidence items and
that it considered the mundane explanations — reimage, NIC swap, cost-centre
move, RMA, cloned VM — before concluding.

## 1:15 — Normalizer on the long tail

Trigger Normalizer.

> "Twenty-eight thousand raw install strings, forty real titles. Sixty percent
> hit an exact alias, twenty-five percent normalise by rule — none of those
> reach the model either. The fifteen percent long tail does."

Show a mapping whose rationale names the evidence *in the raw string*, and show
an OS component or driver being **excluded from entitlement scope** rather than
counted as a licensable title.

## 1:50 — The broker: T1 rollback, then the T2 gate

This is the beat that separates the submission from every flag-or-suggest tool.

**T1.** Show a `cmdb.ci.retire` proposal that **already executed**, with a live
countdown to its `grace_deadline`. Click **object**. Watch it roll back and the
ledger gain a `rolled_back` entry with `before_state` restored.

> "It acted. It didn't ask first. And it's reversible for a defined window, with
> the undo already written before anyone needed it."

**T2.** Show a `disposal.authorize` proposal sitting at `AWAITING_APPROVAL`.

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
3. **T3.** Show `contract.sign` being refused.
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

## 3:50 — What is not built

Do not skip this. It is worth more than another feature.

> "Three of eight agents are built: Resolver, Normalizer, Custody. Position,
> Lifecycle, Steward, Renewal and Attestor are specified, scoped, and registered
> as stubs — you can see all eight in the registry with five marked `stub`. Their
> data is seeded and their indexes ship, but the agents aren't implemented, and
> I'd rather say that than imply otherwise."

Show `GET /api/agents` with the five `build_state: "stub"` rows visible.

---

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
- **`DRY_RUN=true` is the deployed default**, so ledger entries say
  `[DRY_RUN: nothing was written]`. Either explain that as the pilot-safety
  switch it is — the honest option, and it is a *feature* on this track — or
  deploy a revision with `DRY_RUN=false` against the synthetic estate for the
  recording. Do not leave it ambiguous on camera.
