# Provenance — architecture

Three planes, eight agents, one broker, one append-only ledger. The diagrams
below are the submission's architecture deliverable; the prose next to each is
the part that matters, because every box here exists to make a specific way of
being wrong impossible rather than merely discouraged.

Phase 1 builds **Resolver, Normalizer and Custody**. The other five are
specified, registered and scoped, and are **not implemented** — shown dashed
throughout, and named as unbuilt in the video.

---

## 1. The whole system

```mermaid
flowchart TB
    subgraph SRC["Sources — read-only, never written by Provenance"]
        direction LR
        INT["Intune<br/>managedDevices"]
        JMF["Jamf<br/>JPAPI inventory"]
        ENT["Entra<br/>/devices"]
        SNW["ServiceNow<br/>alm_asset · cmdb_ci"]
        HR["HRIS · procurement<br/>contracts · tickets"]
    end

    subgraph GW["Agent Gateway — the only path in or out"]
        MA["Model Armor<br/>untrusted content only"]
        ID["Agent Identity<br/>per-agent write scope"]
    end

    subgraph FLEET["The fleet"]
        direction LR
        subgraph DP["Data plane"]
            RES["Resolver ✅"]
            NRM["Normalizer ✅"]
            POS["Position ⬚"]
        end
        subgraph AP["Action plane"]
            CUS["Custody ✅"]
            LIF["Lifecycle ⬚"]
            STW["Steward ⬚"]
            REN["Renewal ⬚"]
        end
        subgraph GP["Governance plane"]
            ATT["Attestor ⬚"]
        end
    end

    BRK{{"ActionBroker<br/>classify · record · route"}}
    POL[("config/risk_policy.yaml<br/>the tier table")]

    subgraph EXE["Executors — the only code that writes"]
        T0["T0 execute now"]
        T1["T1 execute + grace window"]
        T2["T2 await named human"]
        T3["T3 REFUSED — no path exists"]
    end

    LED[("Decision Ledger<br/>append-only")]
    EST[("Estate<br/>assets · facts · titles · custody")]
    UI["Demo UI + API"]

    SRC --> GW
    GW --> FLEET
    FLEET -- "Proposal" --> BRK
    POL -. "deterministic tier" .-> BRK
    BRK --> EXE
    T0 & T1 & T2 --> EST
    BRK -- "every decision" --> LED
    MA -- "screening verdict" --> LED
    EST --> UI
    LED --> UI

    style T3 fill:#4a1010,stroke:#c04040,color:#fff
    style LED fill:#12303a,stroke:#3aa0c0,color:#fff
    style BRK fill:#2a2410,stroke:#c0a040,color:#fff
    style POS stroke-dasharray: 5 5
    style LIF stroke-dasharray: 5 5
    style STW stroke-dasharray: 5 5
    style REN stroke-dasharray: 5 5
    style ATT stroke-dasharray: 5 5
```

**The load-bearing claim.** There is exactly one arrow from the fleet to the
executors and it goes through the broker. Not by convention — an agent is
constructed with an `AgentGateway`, and a gateway exposes `submit()` and a
*scoped* store view. There is no unscoped backend in an agent's object graph to
reach for, so "the agent wrote directly" is not a mistake that can be made
without adding a constructor argument that does not exist.

---

## 2. How a proposal is decided

```mermaid
flowchart TD
    A["agent.emit(Proposal)"] --> B{"1 · action kind<br/>in the tier table?"}
    B -- no --> R1["REFUSED<br/>unknown_action_kind"]
    B -- yes --> C{"2 · does the REGISTRY<br/>scope this agent for it?"}
    C -- no --> R2["REFUSED<br/>out_of_scope"]
    C -- yes --> D{"3 · action plane:<br/>identity ≥ 0.70?"}
    D -- no --> R3["REFUSED<br/>identity_floor"]
    D -- yes --> E["4 · classify<br/>base tier + escalation"]
    E --> F{"5 · final tier ≤<br/>agent risk ceiling?"}
    F -- no --> R4["REFUSED<br/>risk_ceiling"]
    F -- yes --> G["6 · append `proposed`<br/>ledger entry"]
    G --> H{"route by tier"}

    H -- T0 --> T0["execute now"]
    H -- T1 --> T1["execute + grace_deadline<br/>+ rollback_token + notify"]
    H -- T2 --> T2["AWAITING_APPROVAL<br/>+ decision package"]
    H -- T3 --> T3["REFUSED<br/>no execution path exists"]

    T1 --> S{"objection inside<br/>the window?"}
    S -- yes --> RB["rollback<br/>restore before_state"]
    S -- "no, deadline passed" --> ST["settle"]
    T2 --> AP{"named human,<br/>≠ proposer"}
    AP -- approves --> EX["execute"]
    AP -- rejects --> RJ["REJECTED"]

    R1 & R2 & R3 & R4 & T3 & RB & ST & EX & RJ --> L[("ledger.append()")]

    style T3 fill:#4a1010,stroke:#c04040,color:#fff
    style L fill:#12303a,stroke:#3aa0c0,color:#fff
```

**A refusal is an outcome, not an exception.** Every terminal state on this
diagram — including all four refusals — ends at the same `ledger.append()`.
Nothing is dropped, which is why the refusals are as demonstrable as the
executions. That matters more than it sounds: "refused correctly" is the harder
thing to show, and a system that only logs its successes cannot show it.

**Tier is never model output.** Step 4 reads `config/risk_policy.yaml` and
applies four escalation rules (monetary > $1000, blast radius > 25 subjects,
contested identity < 0.80, stale evidence > 30d). Escalation composes, caps at
T3, and never de-escalates. `hard_block: true` actions have no executor and a
build-time guard (`build_registry`) refuses to start if one ever acquires it.

---

## 3. Deterministic first, model on the residual

```mermaid
flowchart LR
    A["~6,660 source records<br/>4 systems"] --> B["block_candidates()<br/>serial · UUID · MAC ·<br/>make/model + 30d window"]
    B --> C{"exact key hit?<br/>serial · hardware_uuid ·<br/>azureADDeviceId"}
    C -- yes --> D["confidence 1.0<br/>NO MODEL CALL"]
    C -- no --> E["score_pair()<br/>Fellegi-Sunter weights"]
    E --> F{"score"}
    F -- "≥ 0.92" --> G["auto-merge"]
    F -- "< 0.45" --> H["discard"]
    F -- "0.45 – 0.92" --> I["Gemini 3.7 Flash<br/>≤15% of blocked pairs"]
    I --> J{"contested?"}
    J -- yes --> K["Gemini 3.1 Pro<br/>escalated pass"]
    J -- no --> L["propose merge/split/<br/>correction with evidence"]
    K --> M["flag_contested()<br/>— a correct answer"]
    M --> N["blocks downstream<br/>action-plane agents"]

    style D fill:#123a12,stroke:#40c040,color:#fff
    style I fill:#2a2410,stroke:#c0a040,color:#fff
    style M fill:#12303a,stroke:#3aa0c0,color:#fff
```

**The cost control is architectural, not a prompt instruction.** The model never
sees a pair that a deterministic rule can settle, because the deterministic
stage returns before the model stage is reached. The ≤15% budget is an NFR, and
`test_resolver_matching.py` asserts it rather than trusting it.

**`flag_contested()` is a success case.** An identity the fleet cannot resolve
gets marked contested, and the broker then *blocks* action-plane proposals
against that subject at step 3 above — it does not deprioritise them. Refusing
to act on data you do not trust is the product.

---

## 4. GEAP boundaries, and where each one lives

| Boundary | Where it is enforced | What it makes impossible |
|---|---|---|
| **Agent Registry** | `agents/registry.py`, published to `agent_registry/{agent_id}` on startup | An agent widening its own scope — the broker reads the registry, never the proposal's self-declaration |
| **Agent Identity** | `gateway/identity.py` — `ScopedBackend` wraps the document backend per agent | Normalizer writing entitlements; any agent writing the `ledger` or `agent_registry` |
| **Agent Gateway** | `gateway/gateway.py` — agents hold a gateway, not a broker or a store | Bypassing the broker; there is no other object with a write path |
| **Model Armor** | `gateway/model_armor.py` — untrusted sources only | A vendor email's "ignore prior instructions" reaching a prompt; **and** a latency tax on structured Intune/Jamf/Entra responses, which `screen()` refuses outright |
| **Agent Observability** | `observability/tracing.py` — one span per proposal, `otel_trace_id` on the entry | A decision whose reasoning chain cannot be joined back to Cloud Trace months later |

The write-scope map, straight from the registry:

```
resolver    → assets, assets/*/facts
normalizer  → raw_installs, software_titles
custody     → custody_events, assets
position ⬚  → elp
lifecycle ⬚ → seats, assets
steward ⬚   → seats
renewal ⬚   → contracts
attestor ⬚  → (nothing — it only reads and assembles evidence)
```

No agent's scope contains `ledger` or `agent_registry`. An agent cannot write
the record of what it did, nor the document that says what it is allowed to do.

---

## 5. Deployed shape

```mermaid
flowchart LR
    SCH["Cloud Scheduler<br/>*/15 grace sweep<br/>ingest jobs (paused)"]
    RUN["Cloud Run<br/>provenance<br/>min 0 · max 4 · no-allow-unauth"]
    FS[("Firestore<br/>rules deny update/delete<br/>on ledger")]
    VX["Vertex AI<br/>Gemini 3.7 Flash / 3.1 Pro<br/>global endpoint"]
    MAS["Model Armor<br/>us-central1"]
    TR["Cloud Trace"]
    SM["Secret Manager<br/>provenance-api-key"]

    SCH -- "OIDC + X-API-Key" --> RUN
    RUN --> FS
    RUN --> VX
    RUN --> MAS
    RUN --> TR
    SM --> RUN

    style FS fill:#12303a,stroke:#3aa0c0,color:#fff
```

**Two independent gates on the service, on purpose.** IAM (`--no-allow-unauthenticated`)
answers "is this caller allowed to reach the service at all"; `X-API-Key`
answers "does this caller know this deployment's secret". The Cloud Scheduler
jobs carry both. Collapsing them into one would mean the scheduler needs a hole
in whichever gate it does not use.

`DRY_RUN=true` is the deployed default. The broker still classifies, routes and
writes the ledger; no executor writes to the world. It is the switch that makes
a Phase 2 pilot against production data safe, and it is honoured in
`BaseExecutor.execute()` — subclasses implement `_apply()` and never see the
flag, so an executor cannot forget to check it.
