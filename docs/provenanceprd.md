# Provenance — Product Requirements Document

**Version:** 1.0
**Status:** Ready for implementation
**Target:** All Things Agentic Hackathon — Fortified Enterprise Fleet track, with a production reuse path
**Audience:** This document is written to be fed to a coding agent. It specifies concrete models, function signatures, collection shapes, and acceptance criteria rather than narrative.

---

## 0. Answer to the framing question

The four lifecycle workflows from the earlier concept (Onboarding, Optimisation, Renewal, Disposal) **are** part of Provenance, but they are not the whole fleet and two of them were previously mis-factored. Corrected mapping:

| Original concept | Lives in Provenance as | Status |
|---|---|---|
| Onboarding Agent (new-hire provisioning) | **Lifecycle** agent — the *joiner* and *mover* paths | Absorbed |
| Optimisation Agent (license reclaim) | **Steward** agent — utilisation and reclaim | Promoted to its own agent |
| Renewal Agent (contract watchdog) | **Renewal** agent — contract and vendor cycle | Was missing; now added |
| Disposal Agent (ITAD retirement) | **Custody** agent — disposal and chain of custody | Absorbed |

Two corrections were required:

1. **Optimisation is not a JML concern.** A seat can go dormant while its owner is still employed. Folding reclaim into Lifecycle conflated a person-triggered workflow with a usage-triggered one. They are now separate agents with separate triggers.
2. **Renewal had no home.** `Position` computes an effective license position but has no contract calendar, no vendor state, and no negotiation memory. Renewal is now its own agent, and it is the primary consumer of Agent Runtime and Memory Bank because its unit of work spans weeks.

The fleet is therefore **eight agents across three planes**.

---

## 1. Product summary

### 1.1 What it is

Provenance is a fleet of governed AI agents that owns the **reconciliation residual** in IT Asset Management — the records that deterministic matching engines cannot resolve — and acts on the resulting trustworthy data under an explicit, auditable risk policy.

### 1.2 What it is not

- Not a CMDB or system of record. ServiceNow remains authoritative.
- Not a discovery engine. It consumes Intune, Jamf, SCCM, Entra, network discovery.
- Not a procurement or ITSM platform. It proposes into the existing one.
- Not a replacement for a normalization catalogue. It handles the tail the catalogue will not commit to.
- Not an audit-response service. It assembles evidence; humans and counsel submit it.

### 1.3 Core architectural claim

Every agent emits **proposals**, never direct writes. A deterministic **Action Broker** classifies each proposal into one of four risk tiers and routes it. Every proposal and outcome is written to an append-only **Decision Ledger**. No surveyed vendor ships autonomous risk-tiered action; this is the differentiator and must be visible in the code, not only the pitch.

### 1.4 Success criteria

| Criterion | Measure |
|---|---|
| Reconciliation residual reduced | Human review queue shrinks ≥ 80% vs. deterministic-only baseline on seeded data |
| Normalization coverage | ≥ 90% of seeded long-tail titles mapped with rationale |
| Governance provable | 100% of executed actions have a ledger entry with tier, evidence and reasoning trace |
| Tier discipline | 0 Tier 2/3 actions executed without a recorded human approval |
| Rollback works | Tier 1 actions demonstrably auto-revert when objected to inside the window |

---

## 2. Fleet architecture

### 2.1 Three planes

```
DATA PLANE      establishes trustworthy facts (ISO 19770-1 "trustworthy data")
  1. Resolver     cross-source identity resolution
  2. Normalizer   software identity, long tail
  3. Position     effective license position

ACTION PLANE    acts on trustworthy facts
  4. Lifecycle    joiner / mover / leaver
  5. Steward      utilisation and reclaim
  6. Renewal      contract and vendor cycle
  7. Custody      disposal and chain of custody

GOVERNANCE PLANE
  8. Attestor     evidence assembly
```

**Ordering rule that must be enforced in code:** Action-plane agents may only act on subjects whose data-plane confidence exceeds a configured floor. A Steward reclaim proposal on an asset whose identity Resolver has flagged as contested must be blocked at the broker, not merely deprioritised. This prevents the classic failure of acting confidently on bad data.

### 2.2 Flow

```
Sources ──▶ Model Armor screen ──▶ Ingest ──▶ Fact store (provenance)
                                                  │
                                                  ▼
                                            Agent fleet
                                                  │  proposals
                                                  ▼
                                          Action Broker  ── policy table (deterministic)
                                          ├─ T0 execute now
                                          ├─ T1 execute + grace window
                                          ├─ T2 human approval gate
                                          └─ T3 refuse (never autonomous)
                                                  │
                                    ┌─────────────┴─────────────┐
                                    ▼                           ▼
                            ServiceNow / targets         Decision Ledger (append-only)
```

---

## 3. Risk policy

### 3.1 Tier definitions

| Tier | Rule | Behaviour |
|---|---|---|
| **T0** | Reversible, zero cost, no access change | Execute immediately on agent authority |
| **T1** | Reversible within a defined window | Execute, notify, auto-rollback on objection before deadline |
| **T2** | Irreversible, financial, or destructive | Assemble full decision package; block until a named human approves |
| **T3** | Legally binding, or barred by segregation of duties | Refuse. Never executable by an agent under any configuration |

### 3.2 Action tier table

This is **configuration, not model output**. The broker must never ask an LLM what tier something is.

```yaml
# config/risk_policy.yaml
actions:
  cmdb.field.correct:        { tier: 0 }
  cmdb.ci.merge:             { tier: 0 }
  cmdb.ci.split:             { tier: 0 }
  software.normalize.map:    { tier: 0 }
  asset.link_purchase:       { tier: 0 }
  elp.recompute:             { tier: 0 }
  evidence.assemble:         { tier: 0 }
  custody.record_event:      { tier: 0 }

  cmdb.ci.retire:            { tier: 1, grace_hours: 168 }
  saas.seat.suspend:         { tier: 1, grace_hours: 168 }
  hardware.stock.reserve:    { tier: 1, grace_hours: 72 }
  recovery.chase.open:       { tier: 1, grace_hours: 48 }
  renewal.draft:             { tier: 1, grace_hours: 120 }
  provisioning.request.open: { tier: 1, grace_hours: 24 }

  saas.seat.revoke:          { tier: 2 }
  license.reclaim_paid:      { tier: 2 }
  purchase.order.place:      { tier: 2 }
  device.wipe:               { tier: 2 }
  disposal.authorize:        { tier: 2 }
  vendor.email.send:         { tier: 2 }

  audit.response.submit:     { tier: 3 }
  contract.sign:             { tier: 3 }
  proposal.self_approve:     { tier: 3, hard_block: true }
  ledger.mutate:             { tier: 3, hard_block: true }

escalation_rules:
  - name: monetary
    condition: payload.monetary_value_usd > 1000
    effect: escalate_one_tier
  - name: blast_radius
    condition: len(payload.subject_ids) > 25
    effect: escalate_one_tier
  - name: contested_identity
    condition: subject.identity_confidence < 0.80
    effect: escalate_one_tier
  - name: stale_evidence
    condition: max_evidence_age_days > 30
    effect: escalate_one_tier

floors:
  action_plane_min_identity_confidence: 0.70
```

**Escalation composes and is capped at T3.** Escalation may never *de*-escalate. A T3 with `hard_block: true` cannot be reached by any path.

### 3.3 Segregation of duties

SOX asset controls require that the party proposing an acquisition or disposal is not the party approving it. Enforce structurally:

- An approval request whose `approver_principal` equals the proposing agent's identity is rejected at the API layer, not the UI layer.
- Ledger entries are write-once. There is no update or delete path in the repository interface — only `append`.
- The approver's principal is recorded from the authenticated request context, never from the request body.

---

## 4. Data model

Python 3.11+, Pydantic v2. All timestamps are timezone-aware UTC.

### 4.1 Provenance fact — the core primitive

```python
# src/provenance/models/facts.py
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from pydantic import BaseModel, Field

class SubjectType(StrEnum):
    ASSET = "asset"
    SOFTWARE_TITLE = "software_title"
    ENTITLEMENT = "entitlement"
    PERSON = "person"
    CONTRACT = "contract"
    SEAT = "seat"

class SourceSystem(StrEnum):
    INTUNE = "intune"
    JAMF = "jamf"
    ENTRA = "entra"
    SCCM = "sccm"
    LANSWEEPER = "lansweeper"
    SERVICENOW_ASSET = "servicenow_asset"     # alm_asset
    SERVICENOW_CI = "servicenow_ci"           # cmdb_ci
    OKTA = "okta"
    HRIS = "hris"
    PROCUREMENT = "procurement"
    AGENT = "agent"                           # asserted by the fleet itself

class ProvenancedFact(BaseModel):
    """Append-only. Never mutated. Corrections supersede."""
    fact_id: str
    subject_type: SubjectType
    subject_id: str
    attribute: str                    # dotted path, e.g. "hardware.serial_number"
    value: Any
    source: SourceSystem
    source_record_id: str | None = None
    observed_at: datetime             # when the SOURCE saw it, not when we ingested
    ingested_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    asserted_by: str | None = None    # "resolver@1.2.0" when agent-asserted
    rationale_id: str | None = None   # -> ledger entry
    superseded_by: str | None = None  # fact_id
```

**Resolution rule.** Current value of an attribute = the non-superseded fact with the highest `score`, where:

```
score = confidence
      * source_weight[source]
      * recency_decay(observed_at, half_life_days=30)
```

This deliberately differs from ServiceNow's IRE, which uses static numeric precedence regardless of recency or plausibility. `source_weight` is configuration; `recency_decay` is `0.5 ** (age_days / half_life_days)`.

### 4.2 Asset

```python
class AssetLifecycleState(StrEnum):
    ORDERED = "ordered"; RECEIVED = "received"; IN_STOCK = "in_stock"
    DEPLOYED = "deployed"; IN_REPAIR = "in_repair"; RECOVERY_PENDING = "recovery_pending"
    RETIRED = "retired"; AWAITING_DISPOSAL = "awaiting_disposal"
    DISPOSED = "disposed"; DEREGISTERED = "deregistered"

class Asset(BaseModel):
    asset_id: str                         # Provenance-native ULID
    asset_tag: str | None = None
    serial_number: str | None = None
    hardware_uuid: str | None = None
    mac_addresses: list[str] = []
    hostnames: list[str] = []
    manufacturer: str | None = None
    model: str | None = None
    lifecycle_state: AssetLifecycleState
    assigned_person_id: str | None = None
    cost_center: str | None = None
    purchase_order_id: str | None = None
    servicenow_asset_sys_id: str | None = None   # alm_asset
    servicenow_ci_sys_id: str | None = None      # cmdb_ci
    source_record_ids: dict[SourceSystem, str] = {}
    identity_confidence: float = 1.0
    identity_contested: bool = False
    last_seen_at: datetime | None = None
```

**Deregistration invariant (enforced in the repository, not the agent):**
`DISPOSED -> DEREGISTERED` requires at least one `CustodyEvent` of kind `destruction_certified` with a non-null `certificate_ref` for that `asset_id`. Reject the transition otherwise.

### 4.3 Software identity

```python
class RawInstall(BaseModel):
    raw_install_id: str
    device_source_id: str
    source: SourceSystem
    raw_name: str              # "Microsoft Office 16.0.1234"
    raw_publisher: str | None
    raw_version: str | None
    install_path: str | None
    observed_at: datetime
    normalized_title_id: str | None = None
    normalization_status: Literal["unrecognized","partial","normalized"] = "unrecognized"

class SoftwareTitle(BaseModel):
    title_id: str
    publisher: str
    product: str
    edition: str | None
    version_family: str | None
    is_commercial: bool = True
    license_metric: "LicenseMetric | None" = None
    aliases: list[str] = []
    mapping_rationale_id: str | None = None
    mapping_confidence: float = 1.0
```

### 4.4 Entitlement and licensing

```python
class LicenseMetric(StrEnum):
    PER_DEVICE = "per_device"; NAMED_USER = "named_user"
    CONCURRENT_USER = "concurrent_user"; PER_CORE = "per_core"
    PER_SOCKET = "per_socket"; IBM_PVU = "ibm_pvu"
    ORACLE_PROCESSOR = "oracle_processor"; ORACLE_NUP = "oracle_nup"
    SUBSCRIPTION_SEAT = "subscription_seat"

class Entitlement(BaseModel):
    entitlement_id: str
    title_id: str
    metric: LicenseMetric
    quantity: float
    effective_from: datetime
    effective_to: datetime | None
    contract_id: str | None
    downgrade_rights: bool = False
    upgrade_rights: bool = False
    virtualization_allowed: bool = True
    sub_capacity_eligible: bool = False
    bundled_cal_count: int | None = None
    purchase_order_id: str | None = None

class EffectiveLicensePosition(BaseModel):
    elp_id: str
    publisher: str
    title_id: str
    metric: LicenseMetric
    entitled_quantity: float
    effective_consumption: float      # metric-aware, NOT install count
    raw_install_count: int
    position: float                   # entitled - effective_consumption
    at: datetime
    assumptions: list[str]            # every PUR / virtualization call made
    evidence_fact_ids: list[str]
    coverage_warnings: list[str]      # e.g. ILMT coverage gap detected
    confidence: float
```

**Position must never emit an ELP without populating `assumptions`.** An unexplained number is not audit-defensible and the acceptance tests assert this.

### 4.5 Proposal and ledger

```python
class ProposalStatus(StrEnum):
    PENDING = "pending"; AUTO_EXECUTED = "auto_executed"
    AWAITING_APPROVAL = "awaiting_approval"; APPROVED = "approved"
    REJECTED = "rejected"; EXECUTED = "executed"
    ROLLED_BACK = "rolled_back"; EXPIRED = "expired"; REFUSED = "refused"

class Evidence(BaseModel):
    kind: str                          # "fact" | "source_record" | "computation" | "document"
    ref: str
    summary: str
    observed_at: datetime | None = None

class Proposal(BaseModel):
    proposal_id: str
    agent_id: str
    agent_version: str
    action_kind: str                   # must exist in risk_policy.yaml
    subject_type: SubjectType
    subject_ids: list[str]
    payload: dict[str, Any]
    evidence: list[Evidence]
    confidence: float
    rationale: str                     # natural language, human-readable
    requested_tier: int | None = None  # advisory only; broker decides
    assigned_tier: int | None = None
    status: ProposalStatus = ProposalStatus.PENDING
    created_at: datetime
    grace_deadline: datetime | None = None
    rollback_token: str | None = None
    approver_principal: str | None = None
    decided_at: datetime | None = None
    ledger_entry_ids: list[str] = []

class LedgerEntry(BaseModel):
    """Write-once. The repository exposes append() and nothing else."""
    entry_id: str
    ts: datetime
    proposal_id: str
    agent_id: str
    agent_version: str
    action_kind: str
    tier: int
    outcome: str                       # proposed|executed|approved|rejected|rolled_back|refused
    actor: str                         # agent identity, or human principal
    evidence_hash: str                 # sha256 of canonicalised evidence list
    reasoning_trace: str
    otel_trace_id: str | None
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    reversible_until: datetime | None
```

### 4.6 Supporting models

```python
class Person(BaseModel):
    person_id: str
    email: str
    display_name: str
    employment_status: Literal["active","terminated","on_leave","pre_start"]
    worker_type: Literal["employee","contractor","intern"]
    manager_id: str | None
    department: str | None
    cost_center: str | None
    hire_date: datetime | None
    termination_date: datetime | None
    rehire_of_person_id: str | None = None   # critical for Lifecycle exception handling

class Seat(BaseModel):
    seat_id: str
    title_id: str
    person_id: str | None
    assigned_at: datetime | None
    last_active_at: datetime | None
    activity_source: SourceSystem | None
    monthly_cost_usd: float | None
    status: Literal["active","suspended","revoked"]

class Contract(BaseModel):
    contract_id: str
    vendor: str
    title_ids: list[str]
    start_date: datetime
    end_date: datetime
    auto_renews: bool
    notice_period_days: int
    annual_value_usd: float
    seat_count: int | None
    document_refs: list[str] = []

class CustodyEvent(BaseModel):
    event_id: str
    asset_id: str
    kind: Literal["collected","in_transit","received_by_vendor",
                  "sanitized","destruction_certified","resold","recycled"]
    occurred_at: datetime
    actor: str
    vendor: str | None
    sanitization_method: str | None       # NIST SP 800-88: clear | purge | destroy
    certificate_ref: str | None
    recovered_value_usd: float | None
    weight_kg: float | None
```

---

## 5. Firestore layout

```
assets/{asset_id}
assets/{asset_id}/facts/{fact_id}
people/{person_id}
software_titles/{title_id}
raw_installs/{raw_install_id}
entitlements/{entitlement_id}
elp/{elp_id}
seats/{seat_id}
contracts/{contract_id}
custody_events/{event_id}
proposals/{proposal_id}
ledger/{entry_id}                       # append-only; security rules deny update/delete
source_records/{source}/records/{record_id}
agent_registry/{agent_id}
```

**Indexes required:**
- `proposals` on `(status, assigned_tier, created_at)`
- `proposals` on `(status, grace_deadline)` — rollback sweeper
- `ledger` on `(proposal_id, ts)` and `(agent_id, ts)`
- `raw_installs` on `(normalization_status, observed_at)`
- `seats` on `(status, last_active_at)`
- `contracts` on `(end_date)`
- `assets/{id}/facts` on `(attribute, superseded_by, observed_at)`

**Security rules:** `ledger` denies `update` and `delete` for all principals including service accounts. Enforce in Firestore rules *and* in the repository interface.

---

## 6. Agent specifications

Common contract, in `src/provenance/agents/base.py`:

```python
class BaseAgent(ABC):
    agent_id: str
    agent_version: str
    plane: Literal["data","action","governance"]
    risk_ceiling: int                  # highest tier this agent may ever request
    allowed_action_kinds: set[str]

    @abstractmethod
    async def run(self, trigger: Trigger) -> list[Proposal]: ...

    async def emit(self, p: Proposal) -> Proposal:
        assert p.action_kind in self.allowed_action_kinds
        return await broker.submit(p)
```

The broker independently re-validates `allowed_action_kinds` and `risk_ceiling`. Never trust the agent's self-declaration.

---

### 6.1 Resolver — cross-source identity resolution

| | |
|---|---|
| **Plane** | Data |
| **Trigger** | Scheduled sweep (default 6h) + Pub/Sub on new source records |
| **Risk ceiling** | T1 |
| **Action kinds** | `cmdb.ci.merge`, `cmdb.ci.split`, `cmdb.field.correct`, `cmdb.ci.retire`, `asset.link_purchase` |

**Deterministic stage (no LLM):**

```python
def block_candidates(records: list[SourceRecord]) -> list[CandidateBlock]:
    """Group by coarse key before pairwise comparison.
    Blocking keys, in order: serial_number | hardware_uuid | any MAC |
    (manufacturer, model, purchase_window_30d)."""

def deterministic_match(a: SourceRecord, b: SourceRecord) -> MatchResult:
    """Exact-key match on serial_number, hardware_uuid, azureADDeviceId.
    Returns confidence 1.0 on exact strong-key hit; auto-merge, no LLM."""

def score_pair(a: SourceRecord, b: SourceRecord) -> float:
    """Fellegi-Sunter style weighted score across:
      serial (weight 0.40), hardware_uuid (0.25), mac overlap (0.15),
      hostname similarity via Jaro-Winkler (0.08),
      assigned-user match (0.07), purchase-date proximity (0.05).
    Returns 0.0-1.0."""
```

Routing: `score >= 0.92` → auto-merge, no LLM. `score < 0.45` → discard. **Only `0.45 <= score < 0.92` reaches the model.**

**LLM stage.** Input per pair: both full records, all facts for both subjects, lifecycle history, and any related ticket text. The model must reason about mundane explanations before concluding a mismatch — reimaging, NIC replacement, cost-centre transfer, RMA with new serial, a VM cloned from a template.

Tools exposed:
```python
get_asset_facts(asset_id: str, attribute: str | None = None) -> list[ProvenancedFact]
get_source_record(source: SourceSystem, record_id: str) -> dict
get_lifecycle_history(asset_id: str) -> list[LedgerEntry]
search_similar_assets(serial_fragment: str | None, hostname: str | None,
                      mac: str | None, limit: int = 10) -> list[Asset]
propose_merge(primary_asset_id: str, duplicate_asset_id: str,
              rationale: str, evidence: list[Evidence], confidence: float) -> Proposal
propose_split(asset_id: str, split_spec: dict, rationale: str, ...) -> Proposal
propose_field_correction(asset_id: str, attribute: str, value: Any,
                         rationale: str, evidence: list[Evidence]) -> Proposal
flag_contested(asset_id: str, reason: str) -> None
```

**System prompt skeleton:**

> You resolve whether two IT asset records describe the same physical device. You are only shown pairs that deterministic key matching could not settle, so exact identifiers are absent, conflicting, or stale. Before concluding two records are different devices, consider whether an ordinary lifecycle event explains the discrepancy: a machine was reimaged and renamed; a NIC was replaced; the device moved cost centre with its owner; a warranty replacement issued a new serial under the same asset tag; a VM was cloned from a template and inherited a duplicate UUID. Cite specific field values as evidence. If the evidence does not support a confident conclusion, call `flag_contested` rather than guessing — a contested flag is a correct answer and blocks downstream agents from acting on bad identity.

**Acceptance criteria:**
- Given seeded records for one device under four naming conventions across four sources, produces exactly one merged asset.
- Given two genuinely distinct devices with similar hostnames, does not merge and records why.
- Given a reimaged device (hostname changed, serial constant), merges and cites the serial.
- ≤ 15% of blocked pairs reach the LLM on the seeded dataset.
- Every merge proposal carries ≥ 2 evidence items.

---

### 6.2 Normalizer — software identity, long tail

| | |
|---|---|
| **Plane** | Data |
| **Trigger** | Pub/Sub on new `RawInstall` with `normalization_status == "unrecognized"`; nightly backlog sweep |
| **Risk ceiling** | T0 |
| **Action kinds** | `software.normalize.map` |

**Deterministic stage:** exact match against `SoftwareTitle.aliases`; then normalised-string match (lowercase, strip version numerals, strip architecture and locale markers such as `x64`, `en-us`, collapse whitespace). Hits are mapped with confidence 1.0 and never reach the model.

**LLM stage** handles the residual — obscure, regional, newly-released, or rebranded titles that no catalogue covers.

Tools:
```python
search_titles(query: str, limit: int = 10) -> list[SoftwareTitle]
get_publisher_aliases(publisher: str) -> list[str]
propose_mapping(raw_install_id: str, title_id: str | None,
                new_title: SoftwareTitle | None, rationale: str,
                confidence: float) -> Proposal
mark_non_commercial(raw_install_id: str, rationale: str) -> Proposal
```

**Prompt guidance:** identify publisher, product, edition and version family from the raw string. Account for publisher rebrands and acquisitions (a product may still report a pre-acquisition publisher name). Distinguish commercial software requiring an entitlement from OS components, drivers, runtimes and freeware that do not. Where confidence is below 0.75, propose the mapping but flag it for review rather than asserting it silently.

**Acceptance criteria:**
- ≥ 90% of the seeded long tail (target: 40 titles, 15% deliberately obscure) mapped.
- Every mapping carries a rationale naming the evidence in the raw string.
- Correctly excludes seeded OS components and drivers from commercial entitlement scope.
- Zero mappings asserted at confidence < 0.75 without a review flag.

---

### 6.3 Position — effective license position

| | |
|---|---|
| **Plane** | Data |
| **Trigger** | Nightly; on-demand per publisher; on entitlement or normalization change |
| **Risk ceiling** | T2 |
| **Action kinds** | `elp.recompute`, plus T2 for any true-up recommendation |

**This agent is mostly deterministic.** The metric mathematics must be code, not model output. The model's role is explaining exceptions and drafting the assumption narrative.

```python
# src/provenance/agents/position/metrics.py
def effective_consumption(metric: LicenseMetric, installs: list[Install],
                          hosts: list[HostSpec], ent: Entitlement) -> float:
    """Metric-aware consumption. NOT an install count."""

def pvu_consumption(hosts: list[HostSpec], sub_capacity_eligible: bool) -> float:
    """PVU = cores * pvu_per_core[processor_family].
    If not sub-capacity eligible, count ALL cores in the eligible cluster,
    not only the host currently executing the workload."""

def check_ilmt_coverage(hosts: list[HostSpec], reports: list[IlmtReport]) -> list[str]:
    """Sub-capacity eligibility requires: approved hypervisor, ILMT deployed
    with no coverage gaps, quarterly reports retained 2 years.
    A gap silently reverts affected hosts to full capacity — an 8-15x multiplier
    with no deployment change. Return warning strings."""

def apply_product_use_rights(ent: Entitlement, installs: list[Install]) -> float:
    """Downgrade rights: an entitlement for vN may cover an installed vN-1.
    Bundled CALs. Multiplexing: shared service accounts do not reduce the
    named-user count for backend access."""
```

Tools for the LLM layer:
```python
get_elp(publisher: str) -> EffectiveLicensePosition
explain_variance(elp_id: str) -> str
draft_assumptions(elp_id: str) -> list[str]
propose_true_up(publisher: str, quantity: float, est_cost_usd: float,
                rationale: str, evidence: list[Evidence]) -> Proposal   # T2
```

**Acceptance criteria:**
- Per-device, named-user and PVU metrics each produce a distinct, correct number on seeded data.
- A seeded ILMT coverage gap produces a `coverage_warnings` entry and inflates effective consumption to full capacity.
- A seeded downgrade-rights case does not produce a false shortfall.
- No ELP is emitted with an empty `assumptions` list.
- Any true-up proposal is assigned T2 by the broker.

---

### 6.4 Lifecycle — joiner / mover / leaver

| | |
|---|---|
| **Plane** | Action |
| **Trigger** | Pub/Sub on HRIS delta (joiner, mover, leaver) |
| **Risk ceiling** | T2 |
| **Action kinds** | `provisioning.request.open`, `hardware.stock.reserve`, `recovery.chase.open`, `saas.seat.suspend`, `saas.seat.revoke`, `device.wipe` |

**Joiner path:** resolve role → standard bundle from policy corpus (RAG) → reserve stock (T1) → open provisioning request (T1) → notify manager with a day-one checklist.

**Mover path:** diff old and new role bundles → propose additions and reclaims → never revoke on a mover without a grace window.

**Leaver path — the judgment case.** A rigid state machine gets this wrong. Before proposing a wipe or revoke, the agent must classify:

- Genuine departure → proceed with recovery chase and staged deprovisioning.
- **Rehire** — `Person.rehire_of_person_id` set, or a new record matching a prior identity → hold; do not wipe.
- **Contractor-to-FTE conversion** — a termination immediately followed by a new record for the same human → hold; propose reassignment instead.
- **Internal transfer misfiled as termination** → hold; route to mover path.

Tools:
```python
get_person(person_id: str) -> Person
find_related_person_records(email: str, display_name: str) -> list[Person]
get_assigned_assets(person_id: str) -> list[Asset]
get_assigned_seats(person_id: str) -> list[Seat]
get_role_bundle(role: str, department: str) -> RoleBundle       # RAG over policy corpus
propose_provisioning(person_id: str, bundle: RoleBundle, ...) -> Proposal
propose_recovery_chase(asset_id: str, person_id: str, schedule: ChaseSchedule, ...) -> Proposal
propose_seat_suspend(seat_id: str, ...) -> Proposal              # T1
propose_seat_revoke(seat_id: str, ...) -> Proposal               # T2
propose_device_wipe(asset_id: str, ...) -> Proposal              # T2
hold_with_reason(person_id: str, reason: str) -> None
```

**Recovery chase schedule** (targets the 71% non-return rate; remote workers ~17% worse):
day 0 notify employee and manager · day 3 reminder with return logistics · day 7 escalate to manager · day 14 escalate to HR with payroll-deduction reference · day 30 propose write-off (T2).

**Acceptance criteria:**
- A seeded rehire produces a hold, not a wipe.
- A seeded contractor-to-FTE conversion produces a reassignment proposal, not a revoke.
- A genuine leaver produces a chase with correctly scheduled escalations.
- `device.wipe` and `saas.seat.revoke` are never auto-executed.

---

### 6.5 Steward — utilisation and reclaim

| | |
|---|---|
| **Plane** | Action |
| **Trigger** | Nightly utilisation sweep |
| **Risk ceiling** | T2 |
| **Action kinds** | `saas.seat.suspend`, `license.reclaim_paid`, `cmdb.ci.retire` |

This agent implements the capability the whole SaaS-management category stops short of. Every surveyed vendor runs detect → survey the user → wait for a human → manual removal. Steward instead **suspends with a rollback window** — reversible, self-service restore, no survey bottleneck — and reserves outright revocation for the T2 gate.

Dormancy signals, in confidence order: direct vendor usage API > SSO last-login (Okta System Log, Entra sign-in logs) > OAuth grant activity > licence assignment with no signal at all.

```python
def dormancy_score(seat: Seat, signals: list[UsageSignal]) -> DormancyAssessment:
    """Returns days_idle, signal_quality, and a confidence.
    A seat with NO usage signal available is low-confidence dormant, not
    high-confidence dormant — absence of evidence is not evidence of absence."""
```

Tools:
```python
get_dormant_seats(min_days_idle: int = 60, limit: int = 200) -> list[Seat]
get_usage_signals(seat_id: str) -> list[UsageSignal]
get_person_context(person_id: str) -> PersonContext    # leave status, role, recent tickets
propose_seat_suspend(seat_id: str, grace_hours: int, ...) -> Proposal   # T1
propose_seat_revoke(seat_id: str, ...) -> Proposal                       # T2
propose_ci_retire(asset_id: str, ...) -> Proposal                        # T1
```

**Guardrails that must be code, not prompt:**
- Never suspend a seat for a person with `employment_status == "on_leave"`.
- Never suspend an admin or break-glass seat (config-listed `protected_title_ids`).
- Never suspend where the only signal is "no usage API available" and `days_since_assignment < 90`.
- Batch cap: at most `N` suspensions per run (default 25) — beyond that, blast-radius escalation applies.

**Acceptance criteria:**
- A seeded 90-day-dormant seat suspends at T1 with a working rollback token.
- Rollback within the window restores the seat and appends a `rolled_back` ledger entry.
- A seeded on-leave employee's seat is never suspended.
- Outright revocation always requires approval.
- Reports reclaimable spend in dollars, not seat counts alone.

---

### 6.6 Renewal — contract and vendor cycle

| | |
|---|---|
| **Plane** | Action |
| **Trigger** | Daily contract calendar scan; inbound vendor mail (post Model Armor) |
| **Risk ceiling** | T2 |
| **Action kinds** | `renewal.draft`, `vendor.email.send`, `purchase.order.place` |

Primary consumer of **Agent Runtime** (a renewal cycle spans weeks) and **Memory Bank** (what a vendor already offered and what was refused must never be re-litigated).

Decision window opens at `end_date - notice_period_days - 30`.

```python
def renewal_recommendation(contract: Contract, elp: EffectiveLicensePosition,
                           utilisation: UtilisationSummary) -> Recommendation:
    """One of: renew_as_is | reduce_seats | increase_seats |
       renegotiate | consolidate | cancel — with a dollar delta and rationale."""
```

Tools:
```python
get_contracts_in_window(days_ahead: int = 120) -> list[Contract]
get_utilisation_summary(contract_id: str) -> UtilisationSummary
get_negotiation_memory(vendor: str) -> NegotiationMemory    # Memory Bank
record_negotiation_event(vendor: str, event: NegotiationEvent) -> None
propose_renewal_draft(contract_id: str, recommendation: Recommendation, ...) -> Proposal  # T1
propose_vendor_email(contract_id: str, subject: str, body: str, ...) -> Proposal          # T2
```

**Hard rule:** `contract.sign` is T3. Provenance never signs, varies, or commits to anything contractual. It drafts and recommends.

**Acceptance criteria:**
- A contract entering its window produces a recommendation with a dollar delta.
- The recommendation cites the current ELP and utilisation as evidence.
- Negotiation memory persists across sessions and suppresses repeat proposals on settled points.
- No vendor communication leaves the system without T2 approval.

---

### 6.7 Custody — disposal and chain of custody

| | |
|---|---|
| **Plane** | Action |
| **Trigger** | Asset entering `RETIRED`; scheduled custody-chain audit |
| **Risk ceiling** | T2 |
| **Action kinds** | `custody.record_event`, `disposal.authorize` |

Fills the hand-off gap every source independently identified: assets go dark in the ITAM system the moment they are flagged for disposal, with custody and destruction proof tracked in a disconnected system or not at all.

**Enforced invariant** (repository-level, not agent-level):

```python
def assert_deregistration_allowed(asset_id: str) -> None:
    """Raise unless a CustodyEvent exists with
    kind == 'destruction_certified' AND certificate_ref is not None."""
```

Tracks per handoff: custodian, timestamp, sanitization method against NIST SP 800-88 (`clear` | `purge` | `destroy`), vendor certification status (R2v3 / e-Stewards / NAID AAA), recovered value, and weight for sustainability reporting.

Tools:
```python
get_assets_awaiting_disposal() -> list[Asset]
get_custody_chain(asset_id: str) -> list[CustodyEvent]
find_chain_gaps(asset_id: str) -> list[ChainGap]
verify_vendor_certification(vendor: str) -> CertificationStatus
record_custody_event(asset_id: str, event: CustodyEvent) -> Proposal     # T0
propose_disposal_authorization(asset_ids: list[str], vendor: str, ...) -> Proposal  # T2
```

**Acceptance criteria:**
- Deregistration without a certificate is refused, and the refusal is logged.
- Deregistration succeeds once a certificate is attached.
- A seeded broken chain (a missing `in_transit` between collection and vendor receipt) is detected and reported.
- Disposal authorization always requires T2 approval.

---

### 6.8 Attestor — evidence assembly

| | |
|---|---|
| **Plane** | Governance |
| **Trigger** | On demand |
| **Risk ceiling** | T0 for assembly; `audit.response.submit` is T3 and permanently refused |
| **Action kinds** | `evidence.assemble` |

Practitioner guidance for any vendor audit is to collect your own usage data independently before engaging. Attestor is that capability, standing.

Pack types:
```python
class PackType(StrEnum):
    ELP_PUBLISHER = "elp_publisher"          # defensible position for one publisher
    ISO27001_A59 = "iso27001_a5_9"           # asset inventory with designated ownership
    SOX_SOD = "sox_sod"                      # segregation of duties across acquire/dispose
    CHAIN_OF_CUSTODY = "chain_of_custody"
    EXCEPTION_NARRATIVE = "exception_narrative"  # WHY a discrepancy exists
    RECONCILIATION_SUMMARY = "reconciliation_summary"
```

Tools:
```python
assemble_pack(pack_type: PackType, scope: dict) -> EvidencePack
query_ledger(agent_id: str | None, action_kind: str | None,
             since: datetime, until: datetime) -> list[LedgerEntry]
export_pack(pack_id: str, fmt: Literal["md","json","pdf"]) -> bytes
```

**Acceptance criteria:**
- An ELP pack reproduces the position with full drill-down to source facts.
- A SOX pack demonstrates that no proposer approved their own proposal.
- `audit.response.submit` is refused with a T3 ledger entry every time it is attempted.

---

## 7. Action Broker

```python
# src/provenance/broker/broker.py
class ActionBroker:
    async def submit(self, p: Proposal) -> Proposal:
        """1. validate action_kind exists in policy
           2. validate agent may emit this action_kind and tier
           3. enforce action-plane identity-confidence floor
           4. classify tier (deterministic) + apply escalation rules
           5. append 'proposed' ledger entry
           6. route by tier
        """

    def classify(self, p: Proposal) -> int:
        """Deterministic. Base tier from policy table, then escalation rules.
        Escalation composes, caps at 3, never de-escalates.
        hard_block actions are refused regardless of path."""

    async def _route(self, p: Proposal, tier: int) -> Proposal:
        # tier 0 -> execute immediately
        # tier 1 -> execute, set grace_deadline + rollback_token, notify
        # tier 2 -> status AWAITING_APPROVAL, assemble decision package
        # tier 3 -> status REFUSED, ledger entry, no execution path exists
```

```python
# src/provenance/broker/executor.py
class ActionExecutor(Protocol):
    action_kind: str
    async def execute(self, p: Proposal) -> ExecutionResult: ...
    async def rollback(self, p: Proposal, token: str) -> ExecutionResult: ...
```

One executor per action kind, registered in a map. Executors are the **only** code permitted to write to external systems. Every executor captures `before_state` and `after_state` for the ledger.

**Rollback sweeper** — Cloud Scheduler → Cloud Run endpoint, every 15 minutes:
```python
async def sweep_grace_windows() -> None:
    """Find T1 proposals past grace_deadline with no objection -> mark EXECUTED (settled).
    Find T1 proposals with objection_registered -> call executor.rollback(),
    append 'rolled_back' ledger entry."""
```

---

## 8. Ingestion and Model Armor

```python
# src/provenance/connectors/base.py
class SourceConnector(Protocol):
    source: SourceSystem
    async def fetch(self, since: datetime | None) -> AsyncIterator[dict]: ...
    def to_facts(self, record: dict) -> list[ProvenancedFact]: ...
```

Pipeline: `fetch → Model Armor screen → persist source_record → emit facts → publish Pub/Sub event`.

**Model Armor applies to untrusted content only** — inbound vendor email bodies, contract PDFs, HRIS free-text fields, ticket text. A malicious contract PDF attempting to instruct an agent to alter an ELP is the concrete threat. Screening verdicts are themselves ledger entries.

Structured API responses from Intune, Jamf and Entra are trusted transport and do not need screening; do not add latency where there is no threat.

Connector field mappings to implement:

| Source | Endpoint / table | Fields |
|---|---|---|
| Intune | `GET /deviceManagement/managedDevices` | `id`, `serialNumber`, `azureADDeviceId`, `model`, `manufacturer`, `wiFiMacAddress`, `ethernetMacAddress`, `userPrincipalName`, `lastSyncDateTime`, `managedDeviceOwnerType` |
| Intune | `GET /deviceManagement/detectedApps` | `displayName`, `version`, `publisher`, `deviceCount`, `/managedDevices` nav |
| Jamf | JPAPI computer inventory | serial, UDID, MAC, model, OS version, installed applications array |
| Entra | `GET /devices` | `deviceId`, `displayName`, `trustType`, `operatingSystem`, `approximateLastSignInDateTime`, `extensionAttributes` |
| SCCM | `v_GS_*` views | serial, MAC, hostname, `v_GS_INSTALLED_SOFTWARE` |
| Okta | `/api/v1/logs` | `eventType`, `actor`, `target` — aggregate to last-login per app |
| ServiceNow | `alm_asset`, `cmdb_ci` | `sys_id`, `serial_number`, `asset_tag`, `install_status`, `assigned_to` |
| HRIS | delta export or IdP provisioning log | worker id, status, hire/termination dates, manager, cost centre |

**Note on Entra duplicates:** hybrid-joined and co-managed devices routinely produce duplicate Entra device records. The Entra device object and the Intune managedDevice are separate objects correlated by `azureADDeviceId`. Resolver must expect and handle this.

---

## 9. API surface

FastAPI on Cloud Run.

```
GET    /healthz
GET    /api/assets/{asset_id}
GET    /api/assets/{asset_id}/facts?attribute=
GET    /api/assets/{asset_id}/custody
POST   /api/agents/{agent_id}/run          # manual trigger
GET    /api/proposals?status=&tier=&agent_id=&limit=
GET    /api/proposals/{proposal_id}
POST   /api/proposals/{proposal_id}/approve    # T2; principal from auth context
POST   /api/proposals/{proposal_id}/reject
POST   /api/proposals/{proposal_id}/object     # T1 rollback trigger
GET    /api/ledger?since=&until=&agent_id=&action_kind=&limit=
GET    /api/elp?publisher=
POST   /api/attestor/packs                     # {pack_type, scope}
GET    /api/attestor/packs/{pack_id}?fmt=md|json|pdf
POST   /internal/sweep/grace                   # Cloud Scheduler
POST   /internal/ingest/{source}               # Cloud Scheduler / Pub/Sub push
```

**Approval endpoint rules:**
- `approver_principal` is read from the authenticated request context only.
- Reject with 403 if `approver_principal` equals the proposing agent identity.
- Reject with 409 if the proposal is not `AWAITING_APPROVAL`.
- Every outcome appends a ledger entry before returning.

---

## 10. Repository layout

```
provenance/
├── pyproject.toml
├── README.md                        # spin-up instructions (submission requirement)
├── .env.example
├── Makefile                         # seed, run, test, deploy
├── config/
│   ├── risk_policy.yaml
│   ├── source_weights.yaml
│   └── protected_titles.yaml
├── infra/
│   ├── Dockerfile
│   ├── firestore.rules              # ledger deny update/delete
│   ├── firestore.indexes.json
│   └── cloudrun.yaml
├── src/provenance/
│   ├── config.py
│   ├── models/                      # facts, assets, software, entitlements,
│   │                                # proposals, ledger, people, contracts, custody
│   ├── store/
│   │   ├── firestore_client.py
│   │   ├── repositories.py
│   │   └── ledger_store.py          # append() only — no update/delete
│   ├── broker/
│   │   ├── policy.py
│   │   ├── broker.py
│   │   ├── executor.py
│   │   ├── executors/               # one per action_kind
│   │   └── rollback.py
│   ├── connectors/
│   │   ├── base.py
│   │   ├── intune.py jamf.py entra.py sccm.py servicenow.py okta.py hris.py procurement.py
│   │   ├── armor.py                 # Model Armor screening
│   │   └── mock/                    # synthetic sources for the demo
│   ├── agents/
│   │   ├── base.py
│   │   ├── resolver/     agent.py tools.py prompts.py matching.py
│   │   ├── normalizer/   agent.py tools.py prompts.py rules.py
│   │   ├── position/     agent.py tools.py prompts.py metrics.py
│   │   ├── lifecycle/    agent.py tools.py prompts.py chase.py
│   │   ├── steward/      agent.py tools.py prompts.py dormancy.py
│   │   ├── renewal/      agent.py tools.py prompts.py memory.py
│   │   ├── custody/      agent.py tools.py prompts.py invariants.py
│   │   └── attestor/     agent.py tools.py prompts.py packs.py
│   ├── api/
│   │   ├── main.py routes_proposals.py routes_ledger.py
│   │   ├── routes_agents.py routes_attestor.py deps.py
│   ├── observability/tracing.py     # OpenTelemetry
│   └── seed/generate.py
├── web/                             # demo UI (single-page, no framework required)
└── tests/
    ├── test_broker_policy.py
    ├── test_resolver_matching.py
    ├── test_position_metrics.py
    ├── test_custody_invariants.py
    ├── test_sod_enforcement.py
    └── test_rollback.py
```

---

## 11. Seed data specification

`make seed` must generate a deliberately messy estate. The demo depends on the mess being realistic.

**Devices — 2,000 canonical, projected into four sources with engineered disagreement:**
- 30% appear in only 2 of 4 sources (mirrors the ~30% undercount case: 12,847 recorded vs 16,749 found).
- 15% carry three different hostname conventions across sources (`prod-web-03` / `web-server-prod-3` / `PROD-WEB-03.acme.com`).
- 8% are genuine duplicates from hybrid Entra join.
- 5% are ghost assets: present in ServiceNow, absent everywhere else, last seen > 400 days (industry range 12–25%).
- 3% reimaged: hostname changed, serial constant.
- 2% RMA-replaced: new serial, same asset tag.
- 1% cloned VMs sharing a hardware UUID.

**Software — 40 titles, ~28,000 raw install records:**
- 60% exact-alias matches (deterministic path).
- 25% normalisable by rule (version and locale stripping).
- 15% genuine long tail requiring the model — obscure vendors, post-rebrand publisher names, regional products.
- Include OS components, drivers and freeware that must be excluded from entitlement scope.

**Entitlements — cover every metric:** per-device, named-user, per-core, IBM PVU with a seeded sub-capacity ILMT coverage gap, Oracle NUP, subscription seats. Include one downgrade-rights case and one bundled-CAL case.

**People — 500,** with JML events including: 20 straightforward leavers, 3 rehires, 2 contractor-to-FTE conversions, 1 internal transfer misfiled as termination, 5 on-leave employees holding dormant seats.

**Contracts — 15,** three inside a renewal decision window, one auto-renewing within 30 days.

**Custody — 40 assets awaiting disposal,** 3 with deliberately broken chains, 5 with valid certificates.

---

## 12. Build phases

### Phase 1 — hackathon weekend (this is the submission)

Build in this order; each step is independently testable.

1. `models/` + `store/` + Firestore rules and indexes
2. `broker/` with the policy table, all four tiers, and the rollback sweeper
3. `seed/generate.py` and `make seed`
4. **Resolver** (deterministic matching first, then the LLM residual layer)
5. **Normalizer**
6. **Custody** (the deregistration invariant is the cleanest governance demo)
7. `api/` + minimal single-page UI showing proposals, tiers, ledger and rationale
8. Registry, Identity and Gateway configured for real, even against synthetic data
9. Deploy to Cloud Run; capture Console and Vertex AI log evidence for the video

**Explicitly deferred to keep scope honest:** Position, Lifecycle, Steward, Renewal, Attestor. Stub their registry entries so the fleet architecture is visible, and say plainly in the video that they are specified but not built.

### Phase 2 — read-only pilot

Point connectors at real Intune, Jamf, Entra and ServiceNow read APIs. Force every tier to gate. Measure proposal precision against a manually reviewed sample before granting any autonomy. Tune the Resolver auto-merge threshold against real data. Publish the first Attestor pack and have compliance mark it up.

### Phase 3 — graduated autonomy

Release tiers one at a time, lowest blast radius first: Normalizer T0 writes, then Resolver merges, then T1 with a generous grace window. Add Position once normalization coverage makes an ELP meaningful. Add Lifecycle last — it touches people and access and deserves the most operating history behind it. Report reclaimed reconciliation hours, not model calls.

---

## 13. Environment and configuration

```bash
# .env.example
GOOGLE_CLOUD_PROJECT=
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=true
GEMINI_MODEL=gemini-3.7-flash
GEMINI_MODEL_ESCALATED=gemini-3.1-pro-preview

FIRESTORE_DATABASE=(default)
PUBSUB_TOPIC_SOURCE_EVENTS=provenance-source-events
PUBSUB_TOPIC_PROPOSALS=provenance-proposals

RESOLVER_AUTO_MERGE_THRESHOLD=0.92
RESOLVER_DISCARD_THRESHOLD=0.45
NORMALIZER_MIN_CONFIDENCE=0.75
STEWARD_MAX_SUSPENSIONS_PER_RUN=25
STEWARD_MIN_DAYS_IDLE=60
DEFAULT_GRACE_HOURS=168
ACTION_PLANE_MIN_IDENTITY_CONFIDENCE=0.70

MODEL_ARMOR_ENABLED=true
# Screens untrusted content only (vendor email, contract PDFs, HRIS free text,
# ticket text). Structured Intune/Jamf/Entra responses are trusted transport and
# are never sent here. Empty template -> local heuristic backstop.
MODEL_ARMOR_TEMPLATE=provenance-untrusted-content
# Model Armor is regional and has no `global` endpoint, unlike GOOGLE_CLOUD_LOCATION.
MODEL_ARMOR_LOCATION=us-central1
DRY_RUN=true          # Phase 2 safety: broker classifies and logs, never executes
```

`DRY_RUN=true` must be honoured by every executor. It is the switch that makes the read-only pilot safe.

---

## 14. Non-functional requirements

| Requirement | Target |
|---|---|
| Cost | Cloud Run min instances 0; Flash for volume; ≤ 15% of blocked pairs reach any model |
| Idempotency | Every executor is idempotent; re-running a sweep must not duplicate proposals |
| Observability | OpenTelemetry span per proposal; `otel_trace_id` recorded on the ledger entry |
| Auditability | Every executed action reconstructable from the ledger alone |
| Failure handling | Executor failure marks the proposal failed and appends a ledger entry; never silently drops |
| Rate limits | Per-source connector backoff; batch caps on all action-plane agents |
| Determinism | Tier classification, metric mathematics and invariants are code, never model output |

---

## 15. Test plan

Minimum suite before the demo:

```python
# test_broker_policy.py
test_tier_from_policy_table
test_escalation_composes_and_caps_at_three
test_escalation_never_de_escalates
test_hard_block_actions_always_refused
test_agent_cannot_exceed_declared_risk_ceiling
test_action_plane_blocked_on_contested_identity

# test_resolver_matching.py
test_exact_serial_match_bypasses_llm
test_blocking_reduces_candidate_set
test_four_source_variants_resolve_to_one_asset
test_similar_hostnames_distinct_devices_not_merged
test_reimaged_device_merges_on_serial

# test_position_metrics.py
test_pvu_counts_eligible_cluster_not_executing_host
test_ilmt_gap_reverts_to_full_capacity
test_downgrade_rights_no_false_shortfall
test_elp_never_emitted_without_assumptions

# test_custody_invariants.py
test_deregistration_refused_without_certificate
test_deregistration_allowed_with_certificate
test_broken_chain_detected

# test_sod_enforcement.py
test_agent_cannot_approve_own_proposal
test_approver_principal_taken_from_auth_context
test_ledger_has_no_update_or_delete_path

# test_rollback.py
test_t1_rollback_within_window_restores_state
test_t1_settles_after_grace_deadline
test_rollback_appends_ledger_entry
```

---

## 16. Open questions to resolve during the build

1. **Resolver auto-merge threshold.** 0.92 is a starting guess. Tune against the seeded set, then re-tune in Phase 2 against real data.
2. **Recency half-life.** 30 days suits laptops; servers and network gear may warrant longer. Consider per-class configuration.
3. **Steward without usage APIs.** Many SaaS vendors expose no per-seat usage API. Decide whether SSO-login-only seats get a lower confidence ceiling that permanently blocks T1 suspension, or a longer idle threshold.
4. **ServiceNow write-back mechanism.** Import Set API versus direct table API versus a scoped app. Affects how corrections land in the customer's change process.
5. **Multi-tenancy.** Not needed for the hackathon. If pursued for production, partition by `tenant_id` at the collection root before Phase 2, not after.

---

## Appendix A — action kind reference

| Action kind | Base tier | Agent | Reversible |
|---|---|---|---|
| `cmdb.field.correct` | 0 | Resolver | yes |
| `cmdb.ci.merge` | 0 | Resolver | yes |
| `cmdb.ci.split` | 0 | Resolver | yes |
| `software.normalize.map` | 0 | Normalizer | yes |
| `asset.link_purchase` | 0 | Resolver | yes |
| `elp.recompute` | 0 | Position | yes |
| `evidence.assemble` | 0 | Attestor | yes |
| `custody.record_event` | 0 | Custody | yes |
| `cmdb.ci.retire` | 1 | Resolver, Steward | window |
| `saas.seat.suspend` | 1 | Steward, Lifecycle | window |
| `hardware.stock.reserve` | 1 | Lifecycle | window |
| `recovery.chase.open` | 1 | Lifecycle | window |
| `renewal.draft` | 1 | Renewal | window |
| `provisioning.request.open` | 1 | Lifecycle | window |
| `saas.seat.revoke` | 2 | Steward, Lifecycle | no |
| `license.reclaim_paid` | 2 | Steward | no |
| `purchase.order.place` | 2 | Lifecycle, Renewal | no |
| `device.wipe` | 2 | Lifecycle | no |
| `disposal.authorize` | 2 | Custody | no |
| `vendor.email.send` | 2 | Renewal | no |
| `audit.response.submit` | 3 | — | n/a |
| `contract.sign` | 3 | — | n/a |
| `proposal.self_approve` | 3 hard block | — | n/a |
| `ledger.mutate` | 3 hard block | — | n/a |

---

## Appendix B — evidence base

Design decisions in this document trace to the following research findings.

- ServiceNow's IRE resolves source conflicts by **static numeric precedence**, regardless of plausibility — the seam this product occupies.
- ServiceNow provides **no committed timeline** for normalizing unrecognized software; practitioners are told to expect an open-ended backlog. → Normalizer.
- Flexera's Technopedia, the deepest catalogue in the industry, still draws "I cannot integrate what I cannot identify" complaints at its edges. → Normalizer's long-tail focus.
- **No surveyed vendor** (ServiceNow, Flexera, Oomnitza, Zylo, Zluri, Torii, Productiv) ships autonomous risk-tiered action; all stop at flag-or-suggest, with reclamation gated behind a user survey. → the Action Broker and Tier 1.
- Documented reconciliation labour: **16+ hours/month × 3 people × $150/hour ≈ $86,400/year**. → the residual-triage economics.
- A documented ServiceNow estate recorded **12,847 assets where discovery found 16,749** (~30% undercount). → seed data design.
- **Ghost assets run 12–25%** of fixed assets in most organisations. → seed data design.
- IBM sub-capacity eligibility depends on continuous ILMT coverage; a lapse reverts affected hosts to full capacity at a reported **8–15× multiplier** with no deployment change. → Position's coverage checks.
- **71% of HR professionals** report at least one departing employee who never returned equipment; remote workers ~17% worse. → Lifecycle's chase schedule.
- **44% of organisations spent over $1M on software audits** in three years; Microsoft audited 64% of those surveyed. → Attestor.
- ITAM/ITAD hand-off is an acknowledged industry gap — assets go dark at disposal flagging. → Custody's deregistration invariant.
- SOX asset controls require **segregation of duties** between the party authorising acquisition/disposal and the party recording it. → Tier 3 hard blocks and the approval endpoint rules.
- Hybrid-joined and co-managed devices routinely produce **duplicate Entra device records**; Entra device objects and Intune managedDevice objects are distinct, correlated by `azureADDeviceId`. → Resolver expectations and seed data.
