Design specification · v1 · draft
Provenance
An agent fleet for the reconciliation residual
A Fortified Enterprise Fleet submission for the All Things Agentic Hackathon, designed against real ITAM practice so it survives reuse in a production ServiceNow environment afterward. It does not replace ServiceNow ITAM. It owns the part ServiceNow leaves unresolved.

Track Fortified Enterprise Fleet
Anchor ServiceNow ITAM shop
Stack Gemini 3.5 · ADK · Cloud Run · Firestore · GEAP
01
The thesis
ServiceNow ITAM is a competent system of record with a deterministic reconciliation engine underneath it. Its Identification and Reconciliation Engine matches incoming data to existing CIs using per-class identification rules, then resolves conflicts between sources using a static numeric precedence table — lower number wins, regardless of whether the winning value is plausible.

That is the seam. Deterministic rules and precedence tables are exactly right for the 85–90% of records where identity is unambiguous and one source is obviously authoritative. They are exactly wrong for the remainder — where the signal is noisy, the evidence is contradictory, and resolving it correctly requires holding several weak signals in mind at once and reasoning about what plausibly happened.

The residual is where all four of your pain points actually live. Data accuracy fails because nothing resolves cross-source identity conflicts. Licensing fails because unrecognized software never reaches the entitlement calculation. Hardware ops fails because offboarding triggers arrive late and ambiguous. Reporting fails because the numbers underneath were never defensible.

Provenance is a fleet of agents whose entire job is the residual — and an action broker that decides, per proposal, whether the fleet may act on its own.

The corollary matters as much as the thesis: Provenance is not the system of record. ServiceNow stays authoritative. Provenance reads from the same sources ServiceNow reads from, reasons about the conflicts ServiceNow parked, and writes corrections back with a rationale attached. That single architectural decision is what makes it deployable in a real environment rather than a parallel truth nobody trusts.

02
What the research changed
Four findings redirected the design away from the lifecycle-workflow platform in the earlier brief. The workflows were fine; they were also the part ServiceNow already does.

0
vendors
Nobody ships autonomous, risk-tiered action. Every "agentic ITAM" feature surveyed across ServiceNow, Flexera, Oomnitza, Zylo, Zluri and Torii stops at flag-or-suggest. Zylo's own documentation describes the pattern plainly: surface inactive users, survey them, wait for a human, then have IT remove the license. Nothing autonomously classifies an action's risk and executes the safe ones. That whitespace is the submission's actual claim to novelty.

no SLA
servicenow
Unrecognized software has no committed resolution timeline. ServiceNow's own SAM documentation states it provides no timeline for when an unrecognized install will be normalized in its content service. Practitioners are told to expect an open-ended backlog on precisely the data that license compliance depends on. Flexera's Technopedia — the deepest catalog in the industry — draws the same complaint at its edges: "I cannot integrate what I cannot identify."

$86k
per year
The gap is labor, not concept. One documented reconciliation programme cost 16+ hours/month × 3 people × $150/hour purely chasing discrepancies. The industry knows what needs checking continuously; it does not have the headcount to check it continuously. That is the specific shape of problem sustained agent labor is suited to.

8–15×
exposure
Effective License Position is not an install count. IBM sub-capacity eligibility depends on continuous ILMT coverage; when coverage silently lapses, affected hosts revert to full-capacity licensing at a reported 8–15× multiplier — with no new software installed. Any ELP engine that compares installs to entitlements without modelling metric, product use rights and virtualization eligibility produces a number that is confidently wrong.

Supporting evidence that shaped scope rather than direction: a documented ServiceNow estate recorded 12,847 assets where discovery found 16,749 active devices (a ~30% undercount); ghost assets run 12–25% of fixed assets in most organizations; 71% of HR professionals report at least one departing employee who never returned equipment, with remote workers ~17% worse; and 44% of organizations spent over $1M on software audits in three years, with Microsoft auditing 64% of those surveyed.

03
Architecture
Every agent in the fleet produces proposals, never direct writes. A single Action Broker classifies each proposal by blast radius and reversibility, then routes it down one of four paths. This is the component that distinguishes the design from a workflow engine with an LLM bolted on, and it is the thing to point a judge at.

SOURCE SYSTEMS
Intune / SCCM
Jamf
Entra ID / Okta
Workday (JML)
Procurement / PO
ServiceNow CMDB
Model
Armor
screens
vendor mail,
contracts, PII
AGENT FLEET
DATA
Resolver
Normalizer
Position
ACTION
Lifecycle
Steward
Renewal
Custody
Attestor
proposal
Action
Broker
classify risk
+ route
T0 · execute now
reversible, no cost, no access change
T1 · execute + grace window
auto-rollback on objection
T2 · human approval gate
irreversible or financial
T3 · never autonomous
legally binding acts
ServiceNow — system of record
alm_asset · cmdb_ci · normalization tables
Decision Ledger — append-only, one entry per proposal
evidence · confidence · reasoning trace · tier · outcome · rollback state
writes every decision
screening verdicts
The Action Broker is the load-bearing component. Agents never write to ServiceNow directly — they emit proposals, and the broker decides whether a proposal executes immediately, executes with a rollback window, waits for a human, or is refused autonomy entirely. Every branch lands in the same append-only ledger, which is what makes the fleet auditable rather than merely automated.
The four risk tiers
Tiering is by reversibility and blast radius, not by agent or by confidence score. A low-confidence Tier 0 action still executes (and gets corrected later); a high-confidence Tier 2 action still waits for a human.

Tier 0 · auto
Reversible, zero cost, no access change
Executes immediately on the agent's own authority. Wrong answers are cheap and self-correcting because the ledger records what changed and why.

correct a CMDB field · merge duplicate CIs · publish a normalization mapping · attach a discovered serial to a PO line · recompute an ELP · assemble an evidence pack
Tier 1 · grace
Reversible within a defined window
Executes, notifies the affected human, and automatically rolls back if anyone objects inside the window. This is the tier that closes the survey-then-wait bottleneck every SaaS management platform still has.

suspend (not delete) a dormant SaaS seat with 7-day self-restore · reserve stockroom inventory · retire a CI not seen in 90 days · open a recovery chase for an unreturned device
Tier 2 · gate
Irreversible, financial, or destructive
The agent assembles the complete decision package — evidence, options, recommendation, cost — and a named human approves. The agent does the work; the human owns the call.

revoke a paid license outright · place a purchase order · authorize a device wipe · authorize physical disposal · send a renewal decision to a vendor
Tier 3 · never
Legally binding, or barred by segregation of duties
Structurally outside the fleet's authority. SOX asset controls require that the party proposing an acquisition or disposal is not the party approving it — so an agent that proposes may never also approve, no matter how the policy is configured.

submit an audit response to a publisher · sign or vary a contract · approve its own Tier 2 proposal · alter the ledger
04
The fleet
Eight agents across three planes. The data plane establishes trustworthy facts; the action plane acts on them; the governance plane attests to what happened. Each agent has a narrow scope, its own identity, and a declared risk ceiling it cannot exceed, and each is registered independently so a department can discover and invoke exactly one without inheriting the others.

One ordering rule is enforced at the broker rather than left to convention: an action-plane agent may not act on a subject whose data-plane identity confidence is below the configured floor. A reclaim proposal against an asset Resolver has flagged as contested is blocked, not merely deprioritised — which is how you avoid the classic failure of acting confidently on bad data.

Data plane establishes trustworthy facts
Resolver
cross-source identity resolution
Decides whether prod-web-03, web-server-prod-3 and PROD-WEB-03.acme.com are one machine or three — the single highest-volume source of CMDB drift.

Reads
Intune managedDevices, Jamf inventory, Entra devices, SCCM v_GS_*, Lansweeper, ServiceNow cmdb_ci + alm_asset
Method
Deterministic blocking and exact-key matching first; the language model only sees the mid-confidence residual, with full record history so it can reason about reimages, NIC swaps and cost-centre transfers
Writes
Merge and split proposals with a written rationale; correlation keys back to ServiceNow
Ceiling
T0 merge
T1 retire CI
Normalizer
long-tail software identity
Owns the "unrecognized" bucket that ServiceNow will not commit a timeline to. Maps arbitrary discovered strings to canonical publisher, product, edition and version — and explains the mapping so it survives audit scrutiny.

Reads
Raw discovered install strings, existing normalization tables, publisher rebrand and acquisition history
Why an LLM
Curated catalogues cover the well-known 80% and degrade on niche, regional and newly-released titles. General world knowledge of software vendors resolves these without a pre-existing dictionary entry
Writes
Canonical mappings plus an evidence note; flags low-confidence ones for review rather than guessing silently
Ceiling
T0
Position
continuous effective license position
Recomputes ELP per publisher continuously rather than scrambling when an audit letter lands — and models the metric properly instead of counting installs.

Models
Per-device, named-user, concurrent, per-core, per-socket, IBM PVU, Oracle NUP; product use rights including downgrade rights and CAL bundling; virtualization eligibility (licensable scope is where software can run, not where it happens to run)
Watches
ILMT coverage continuity — a silently failed monitoring agent retroactively converts sub-capacity to full-capacity exposure with no deployment change
Writes
A live position per publisher with a drill-down to the evidence behind every number
Ceiling
T0 compute
T2 any true-up
Action plane acts on trustworthy facts
Lifecycle
joiner / mover / leaver
Absorbs the old Onboarding workflow as its joiner path. Consumes HR events and drives provisioning, reassignment and recovery — including the exceptions a rigid state machine gets wrong.

Reads
Workday or equivalent JML deltas (usually via the IdP's provisioning log, not the HRIS directly), ticket history, org-chart context
Judgment
Distinguishes a genuine departure from a rehire or a contractor-to-FTE conversion misclassified as a termination, and holds the wipe rather than executing it
Writes
Provisioning requests, escalating recovery chases against the 71% non-return rate, license deprovisioning proposals
Ceiling
T1 suspend, chase
T2 wipe, revoke
Steward
utilisation and reclaim
Absorbs the old Optimisation workflow, and does the thing the entire SaaS-management category stops short of. Every surveyed vendor runs detect → survey the user → wait → manual removal. Steward suspends with a rollback window instead — reversible, self-service restore, no survey bottleneck.

Signals
Ranked by quality: direct vendor usage API > SSO last-login (Okta system log, Entra sign-ins) > OAuth grant activity > a seat with no signal at all. Absence of evidence is scored as low-confidence dormancy, never high-confidence dormancy
Guardrails
Code, not prompt — never suspends a seat belonging to someone on leave, never touches break-glass or admin seats, caps suspensions per run so blast-radius escalation applies beyond the threshold
Reports
Reclaimable spend in dollars, not seat counts
Ceiling
T1 suspend
T2 revoke
Renewal
contract and vendor cycle
Absorbs the old Renewal Watchdog, which had no home in the earlier six-agent cut — Position computes a license position but has no contract calendar, no vendor state and no negotiation memory. This is the fleet's primary consumer of Agent Runtime and Memory Bank, because its unit of work spans weeks.

Window
Opens at end_date − notice_period − 30d, so nothing auto-renews before a decision is possible
Recommends
renew as-is · reduce seats · increase seats · renegotiate · consolidate · cancel — each with a dollar delta, citing the live ELP and utilisation as evidence
Remembers
What a vendor already offered and what was refused, so a settled point is never re-litigated in the next cycle
Ceiling
T1 draft
T2 vendor contact
T3 sign
Custody
disposal chain closure
Absorbs the old Disposal workflow, and fills the hand-off cliff every source independently identified: assets currently go dark in the ITAM system the moment they are flagged for disposal, with custody and destruction proof tracked in a disconnected system or not at all.

Enforces
An asset cannot reach a deregistered state until a destruction or recycling certificate is attached to that specific asset ID — the standard audit-defence pattern, made structural rather than procedural
Tracks
Chain of custody per handoff, sanitization method against NIST SP 800-88, vendor certification status (R2v3 / e-Stewards / NAID AAA), recovered value, and weight data for sustainability reporting
Ceiling
T1 schedule
T2 authorize disposal
Governance plane attests to what happened
Attestor
evidence assembly
Turns the ledger into the specific artifact somebody is asking for. Practitioner guidance for a vendor audit is to collect your own usage data independently before engaging — this agent is that capability, standing.

Produces
ELP evidence pack for a named publisher · ISO 27001 A.5.9 asset inventory with ownership · SOX segregation-of-duties evidence across acquisition and disposal · chain-of-custody pack · exception narrative explaining why a discrepancy exists
Never
Submits anything to a publisher. Assembly is Tier 0; transmission is Tier 3 and belongs to counsel
Ceiling
T0 assemble
T3 submit
05
Why this stays affordable
An obvious objection to agent-based reconciliation is cost: you cannot put a language model in front of every record in a 5,000-employee estate — tens of thousands of detected-app records before normalization even collapses duplicates. You do not have to. The deterministic layer stays in front and the model only ever sees what the deterministic layer could not resolve.

candidate
pairs
~10⁵
blocking
blocked set
~8,000
deterministic
serial · UUID · MAC
exact-key match
resolved, no model
~85% · $0 inference
residual
Gemini triage
~1,200 pairs
merged + rationale
Tier 0 · auto
human queue
~240 · was ~8,000
The model is a triage layer over the residual, not a replacement for the matching engine. Volumes are illustrative for a mid-size estate, but the shape is the point: deterministic matching handles the bulk at zero inference cost, and the review pile a human actually faces shrinks by roughly an order of magnitude. This is also the honest answer to "why not just use Gemini for everything" — because you would pay for 8,000 inferences to improve on 1,200.
The same pattern applies across the fleet: Gemini 3.5 Flash for classification, routing and the high-volume residual; escalation to a heavier model reserved for the genuinely hard calls — a contested ELP interpretation, a disposal exception, a JML case that looks like a conversion. Cheap by construction, not by throttling.

06
Provenance model
The platform's name is its data model. Every asset fact carries where it came from and why it is believed, which is precisely what a conventional CMDB field discards the moment precedence picks a winner.

Field	Holds	Why it exists
value	The asserted fact	What a normal CMDB stores
source	Which system asserted it	Lets a disagreement be reconstructed rather than silently overwritten
observed_at	When that source last saw it	Staleness is a first-class signal — a 90-day-old assertion should not beat a fresh one on precedence alone
confidence	Score plus the tier that produced it	Separates "we know" from "we inferred"
asserted_by	Agent identity and version	A bad normalization rule can be traced to the agent version that shipped it and reverted wholesale
rationale_id	Pointer into the decision ledger	The reasoning trace behind the value, which is the artifact an auditor actually asks for
superseded_by	Later assertion, if any	Append-only — nothing is ever destructively updated, so history is intact
Mapping to ServiceNow without fighting it
ServiceNow deliberately separates the financial-and-lifecycle record (alm_asset and its subtypes — cost, depreciation, warranty, stockroom state, assigned user) from the operational record (cmdb_ci and its subtypes — configuration, dependencies, incidents). They are populated by different processes and fall out of sync constantly: an asset retired in the asset table while discovery still finds the CI powered on, or a CI discovered with no asset record because it never came through tracked procurement.

Provenance treats that divergence as its primary input signal rather than a defect to be designed around. Resolver reconciles the two and writes corrections to whichever side is wrong, with the evidence attached. Nothing in the design requires ServiceNow to change its schema, which is the difference between something you can pilot next quarter and something that needs a platform project.

07
Google platform mapping
Every GEAP component earns its place here because ITAM genuinely needs it — which is the argument this track wants to see made, rather than a checklist of services wired in for scoring.

Component	Used for	Why it is not decoration
Agent Registry	Each of the eight agents published with a version and declared scope	Finance discovers Position without inheriting Custody's disposal authority; a bad agent version is identifiable and revocable estate-wide
Agent Runtime	Long-running reconciliation sweeps, multi-week recovery chases, months-long renewal cycles	A device recovery chase runs for weeks; a renewal cycle runs for months. Neither fits a request-response lifetime
Memory Bank	Prior normalization decisions, custody chains, negotiation state, per-publisher interpretation history	Stops the fleet re-litigating a closed question and keeps normalization decisions consistent over time
Agent Identity	Per-agent scoping of read and write surfaces	Normalizer can write normalization tables and nothing else; Custody can authorize a pickup but never touch entitlements. Zero-trust is the SOX control expressed in infrastructure
Agent Gateway	The only path between agents, and the only path to write systems	Makes the Action Broker unbypassable rather than merely conventional
Model Armor	Screens inbound vendor email, contract PDFs and HR records before ingestion	A fleet that reads external mail and personal data has a real prompt-injection and PII surface — a malicious contract PDF attempting to alter an ELP is the concrete threat
Agent Observability	OpenTelemetry traces per proposal, joined to the decision ledger	The reasoning chain behind a license or disposal decision is the audit artifact — this is not telemetry for debugging, it is the deliverable
Gemini 3.5 Flash	Classification, routing, residual triage	Volume tier; escalation reserved for contested interpretations
Cloud Run · Firestore · Pub/Sub	Agent hosting, ledger and provenance store, source event bus	Scales to zero between sweeps; ledger is append-only by access pattern
08
Honest limits
Worth writing down before you build, and worth saying out loud in the demo — a submission that names its own boundaries reads as more credible than one that claims the category.

What this deliberately is not
Not a CMDB, and not a system of record. It corrects one; it does not become one.
Not a discovery engine. It consumes Intune, Jamf, SCCM and network discovery — it does not replace them, and it inherits their blind spots for non-networked assets.
Not a procurement or ITSM platform. It proposes into yours.
Not a replacement for a normalization catalogue. It handles the tail the catalogue admits it will not commit to.
Not an audit-response service. Assembly yes; submission and negotiation stay with humans and counsel.
What no agent fixes
Absent executive sponsorship and the one-year-payback budgeting norm that starves ITAM programmes after their first wins.
ITAM's unresolved org placement — accountable for audit exposure without authority over procurement or HR offboarding.
Procurement bypass at its root: employees reach for a corporate card because official procurement is slow. Detection is automatable; the friction that causes it is not.
Vendor-side audit-as-sales-lever tactics. Better internal data improves your negotiating position; it does not change the counterparty's incentive.
Vendor infrastructure failures that desync entitlements with no warning.
09
Build path
Sequenced so the hackathon build is a genuine subset of the production system rather than a prototype you throw away. Phase 1 is the submission; phases 2 and 3 are what you keep.

Phase 1 · hackathon weekend
Resolver, Normalizer, Custody + the broker and ledger
Three agents chosen because they demonstrate all four tiers without needing live enterprise credentials, and because Resolver and Normalizer are the two with no real competitor.

Synthetic estate: ~2,000 devices across four deliberately-disagreeing discovery sources, ~40 software titles with a seeded long tail of unrecognized strings, ~15 contracts.
Action Broker with all four tiers live, including a working grace-period rollback.
Decision ledger in Firestore with reasoning traces surfaced in the UI — this is the demo's centrepiece.
Registry, Identity and Gateway configured for real, even against synthetic data. The boundaries must exist in the code, not in the slides.
Phase 2 · read-only pilot
Point it at production, let it write nothing
The step that makes reuse credible. Connect real Intune, Jamf, Entra and ServiceNow read APIs; let the fleet propose against real data with every tier forced to gate.

Measure proposal precision against a manually-reviewed sample before granting any autonomy.
Tune the confidence threshold where Resolver's merges become safe to auto-execute.
Publish the first Attestor evidence pack and have someone in compliance mark it up.
Phase 3 · graduated autonomy
Release tiers one at a time
Turn on Tier 0 writes for Normalizer first — lowest blast radius, most immediate value against the unrecognized backlog. Then Resolver merges. Then Tier 1 with a generous grace window.

Add Position once normalization coverage is high enough for an ELP to mean anything.
Add Lifecycle last — it touches people and access, and deserves the most operating history behind it.
Report the reclaimed reconciliation hours, not the model calls. That is the number that funds phase 4.
10
Demo script
Four minutes, unedited, one continuous thread. Resist showing all eight agents — show one problem resolved end to end and the governance around it.

0:00
The problem, in one screen: four discovery sources open side by side, all disagreeing about the same laptop. No narration about AI yet.
0:30
Resolver runs. Show the funnel counters — deterministic resolves the bulk, the model sees only the residual. Open one merge and read its rationale aloud.
1:15
Normalizer clears a seeded unrecognized title that no catalogue would have. Show the evidence note.
1:50
The tier moment: a dormant seat suspends on Tier 1 with a visible rollback timer, and a disposal authorization stops dead at a Tier 2 gate. Say plainly that the agent could have done it and was not permitted to.
2:40
Custody refuses to deregister an asset with no destruction certificate attached — then accepts it once uploaded.
3:10
Attestor assembles the evidence pack. Scroll the ledger: every decision, tier and trace.
3:40
Google Cloud proof — Cloud Run dashboard, Vertex AI logs, the live URL. Close on the reclaimed-hours number, not the feature list.
Sources
CMDB Identification & Reconciliation (IRE) — ServiceNow
Assets and CIs, understanding the difference — ServiceNow
Review software installs normalization — ServiceNow
Using workflows to reclaim unused SaaS licenses — Zylo
Why your ServiceNow CMDB never matches reality — Infoblox
45 IT asset management statistics for 2026 — Virima
IBM sub-capacity licensing and ILMT compliance — Redress
ILMT no longer a get-out-of-jail-free card — ITAM Review
71% of employees don't return company equipment — Teqtivity
Bridging the ITAM–ITAD gap — Hardware Secrets
Why SAM programs fail — Anglepoint
ITAM's worst enemy: ITAM — IAITAM
Effective license position — Flexera
ISO/IEC 19770-1:2017 — ISO
ISO 27001:2022 Annex A 5.9 — ISMS.online
List managedDevices — Microsoft Graph
Fuzzy and probabilistic data matching — MatchDataPro
Fixed asset internal controls under SOX — CPCON
R2v3 vs e-Stewards ITAD certification — Invrecovery
Official Rules — All Things Agentic Hackathon