"""The Action Broker.

Every agent emits a proposal here and nowhere else. The broker is the only thing
that decides what happens next, and it decides deterministically.

`submit()` runs the six steps of PRD §7 in order:

1. the action kind must exist in the tier table;
2. the *registry* — not the proposal — must say this agent may emit it;
3. an action-plane proposal must clear the identity-confidence floor;
4. classify, deterministically, with escalation;
5. append a `proposed` ledger entry;
6. route by tier.

Two things worth being explicit about, because they are the difference between
governance and the appearance of it:

**The broker re-validates the agent.** A `Proposal` carries no authority. The
agent's own `risk_ceiling` and `allowed_action_kinds` are never read from the
message; the broker looks the agent up in the registry. Otherwise a compromised
or buggy agent could widen its own scope by asserting a wider one.

**A refusal is an outcome, not an exception.** Every rejected proposal gets a
status and a ledger entry naming which check failed. Nothing is dropped, and the
refusals are as demonstrable as the executions — which is the point, since
"refused correctly" is the harder thing to show.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from provenance.agents.registry import (
    FLEET,
    AgentDescriptor,
    UnknownAgentError,
)
from provenance.broker.executor import ActionExecutor, ExecutorError
from provenance.broker.executors import build_registry
from provenance.broker.policy import MAX_TIER, TierClassifier, TierDecision
from provenance.config import Settings, UnknownActionKindError, get_settings
from provenance.ids import new_id, utc_now
from provenance.models.facts import SubjectType
from provenance.models.ledger import LedgerEntry, LedgerOutcome, evidence_hash
from provenance.models.proposals import Proposal, ProposalStatus
from provenance.observability.tracing import proposal_span

logger = logging.getLogger(__name__)

#: Tiers the broker may execute on its own authority. T2 executes only after an
#: explicit approval; T3 has no execution path at all.
AUTONOMOUS_TIERS = frozenset({0, 1})


class Notifier(Protocol):
    """Where a T1 grace-window notice goes.

    A T1 action executes immediately and can be objected to. If nobody is told,
    the window is theatre — so the notify step is a real collaborator with a real
    default, not a comment.
    """

    async def notify_grace_window(self, proposal: Proposal, deadline: datetime) -> None: ...


class LoggingNotifier:
    async def notify_grace_window(self, proposal: Proposal, deadline: datetime) -> None:
        logger.info(
            "T1 %s on %s executed by %s; objectable until %s (proposal %s)",
            proposal.action_kind,
            ", ".join(proposal.subject_ids),
            proposal.agent_identity,
            deadline.isoformat(),
            proposal.proposal_id,
        )


class BrokerError(RuntimeError):
    """A caller asked the broker to do something incoherent."""


class SelfApprovalError(BrokerError):
    """The approver is the proposer.

    SOX asset controls require that the party proposing an acquisition or
    disposal is not the party approving it. Enforced here as well as at the API
    layer: the API check protects the HTTP surface, this one protects every
    other caller.
    """


@dataclass(frozen=True)
class RefusalReason:
    code: str
    detail: str


class Refusals:
    UNKNOWN_ACTION = "unknown_action_kind"
    UNKNOWN_AGENT = "unknown_agent"
    OUT_OF_SCOPE = "action_kind_out_of_agent_scope"
    RISK_CEILING = "exceeds_agent_risk_ceiling"
    IDENTITY_FLOOR = "below_action_plane_identity_floor"
    HARD_BLOCK = "hard_blocked_by_policy"
    TIER_THREE = "tier_three_refused"
    NO_EXECUTOR = "no_executor_registered"


class ActionBroker:
    """Classify, record, route. The only path from a proposal to a write."""

    def __init__(
        self,
        stores,
        settings: Settings | None = None,
        classifier: TierClassifier | None = None,
        executors: dict[str, ActionExecutor] | None = None,
        notifier: Notifier | None = None,
        fleet: dict[str, AgentDescriptor] | None = None,
    ) -> None:
        self._stores = stores
        self._settings = settings or get_settings()
        self._classifier = classifier or TierClassifier()
        #: An explicit registry (tests, fakes) is used as given. Otherwise the
        #: broker builds one registry *per agent*, over that agent's scoped
        #: stores, so Agent Identity is enforced on the write itself.
        self._injected_executors = executors
        self._executors_by_agent: dict[str, dict[str, ActionExecutor]] = {}
        self._notifier = notifier or LoggingNotifier()
        self._fleet = fleet if fleet is not None else FLEET

    def _executors_for(self, agent_id: str) -> dict[str, ActionExecutor]:
        """The executor registry an agent's proposals are run through.

        Built over `scoped_stores(...)` so an executor acting for Normalizer
        physically cannot write `entitlements`, regardless of what the executor
        code tries to do. The scoping is on the backend, not on the executor,
        so a new executor added later inherits it without knowing it exists.
        """
        if self._injected_executors is not None:
            return self._injected_executors
        if agent_id not in self._executors_by_agent:
            from provenance.gateway.identity import scoped_stores

            descriptor = self._fleet.get(agent_id)
            stores = (
                scoped_stores(self._stores, descriptor) if descriptor is not None else self._stores
            )
            self._executors_by_agent[agent_id] = build_registry(stores, self._settings)
        return self._executors_by_agent[agent_id]

    # ----------------------------------------------------------------- submit

    async def submit(self, p: Proposal) -> Proposal:
        with proposal_span(p.proposal_id, p.agent_id, p.action_kind) as span:
            trace_id = span.trace_id

            # -- 1. the action kind must be governed -------------------------
            if not self._classifier.policy.known_action(p.action_kind):
                span.event("refused", reason=Refusals.UNKNOWN_ACTION)
                return await self._refuse(
                    p,
                    tier=MAX_TIER,
                    reason=RefusalReason(
                        Refusals.UNKNOWN_ACTION,
                        str(UnknownActionKindError(p.action_kind)),
                    ),
                    trace_id=trace_id,
                )

            # -- 2. the registry, not the proposal, says what the agent may do -
            try:
                descriptor = self._descriptor(p)
            except UnknownAgentError as exc:
                span.event("refused", reason=Refusals.UNKNOWN_AGENT)
                return await self._refuse(
                    p,
                    tier=MAX_TIER,
                    reason=RefusalReason(Refusals.UNKNOWN_AGENT, str(exc)),
                    trace_id=trace_id,
                )

            if not descriptor.may_emit(p.action_kind):
                span.event("refused", reason=Refusals.OUT_OF_SCOPE)
                return await self._refuse(
                    p,
                    tier=self._classifier.policy.base_tier(p.action_kind),
                    reason=RefusalReason(
                        Refusals.OUT_OF_SCOPE,
                        f"{descriptor.identity} is not scoped for {p.action_kind}; "
                        f"its registry entry allows "
                        f"{sorted(descriptor.allowed_action_kinds)}",
                    ),
                    trace_id=trace_id,
                )

            # -- 3. the action plane may not act on contested identity --------
            identity_confidence, contested = await self._subject_identity(p)
            floor = self._classifier.action_plane_min_identity_confidence
            if descriptor.plane == "action" and (
                contested or (identity_confidence is not None and identity_confidence < floor)
            ):
                span.event("refused", reason=Refusals.IDENTITY_FLOOR)
                return await self._refuse(
                    p,
                    tier=self._classifier.policy.base_tier(p.action_kind),
                    reason=RefusalReason(
                        Refusals.IDENTITY_FLOOR,
                        f"subject identity confidence "
                        f"{identity_confidence if identity_confidence is not None else 'n/a'} "
                        f"is below the action-plane floor of {floor}"
                        + (" and the identity is flagged contested" if contested else "")
                        + "; blocked at the broker rather than deprioritised",
                    ),
                    trace_id=trace_id,
                )

            # -- 4. classify, deterministically -------------------------------
            decision = self._classifier.classify(p, identity_confidence)
            span.set("tier", decision.final_tier)
            span.set("base_tier", decision.base_tier)
            if decision.applied_rules:
                span.event("escalated", rules=", ".join(decision.applied_rules))

            # The ceiling is re-checked against the FINAL tier: an agent scoped
            # to T1 must not reach T2 by way of an escalation rule either.
            if decision.final_tier > descriptor.risk_ceiling:
                span.event("refused", reason=Refusals.RISK_CEILING)
                return await self._refuse(
                    p,
                    tier=decision.final_tier,
                    reason=RefusalReason(
                        Refusals.RISK_CEILING,
                        f"{decision.explain()} {descriptor.identity} declares a risk "
                        f"ceiling of T{descriptor.risk_ceiling}",
                    ),
                    decision=decision,
                    trace_id=trace_id,
                )

            # -- 5. record the proposal before anything happens ---------------
            p = p.model_copy(update={"assigned_tier": decision.final_tier})
            await self._stores.proposals.put(p)
            await self._append(
                p,
                tier=decision.final_tier,
                outcome=LedgerOutcome.PROPOSED,
                actor=p.agent_identity,
                reasoning=f"{decision.explain()} Agent rationale: {p.rationale}",
                trace_id=trace_id,
            )

            # -- 6. route -----------------------------------------------------
            return await self._route(p, decision, trace_id)

    # ------------------------------------------------------------------ route

    async def _route(self, p: Proposal, decision: TierDecision, trace_id: str) -> Proposal:
        tier = decision.final_tier

        if tier == 3:
            return await self._refuse(
                p,
                tier=tier,
                reason=RefusalReason(
                    Refusals.HARD_BLOCK if decision.hard_blocked else Refusals.TIER_THREE,
                    decision.explain()
                    + " Tier 3 actions are legally binding or barred by segregation "
                    "of duties; no execution path exists.",
                ),
                decision=decision,
                trace_id=trace_id,
                already_recorded=True,
            )

        if tier == 2:
            updated = p.model_copy(update={"status": ProposalStatus.AWAITING_APPROVAL})
            await self._stores.proposals.put(updated)
            await self._append(
                updated,
                tier=tier,
                outcome=LedgerOutcome.PROPOSED,
                actor=p.agent_identity,
                reasoning=(
                    f"{decision.explain()} Held for a named human approver. "
                    f"Decision package: {self.decision_package(updated, decision)}"
                ),
                trace_id=trace_id,
            )
            return updated

        if tier == 1:
            grace_hours = self._classifier.grace_hours(
                p.action_kind, self._settings.default_grace_hours
            )
            deadline = utc_now() + timedelta(hours=grace_hours)
            staged = p.model_copy(
                update={
                    "grace_deadline": deadline,
                    "rollback_token": new_id("rbk"),
                }
            )
            executed = await self._execute(
                staged, decision, trace_id, status=ProposalStatus.AUTO_EXECUTED
            )
            if executed.status is ProposalStatus.AUTO_EXECUTED:
                await self._notifier.notify_grace_window(executed, deadline)
            return executed

        # tier 0
        return await self._execute(p, decision, trace_id, status=ProposalStatus.EXECUTED)

    # --------------------------------------------------------------- execute

    async def _execute(
        self,
        p: Proposal,
        decision: TierDecision,
        trace_id: str,
        status: ProposalStatus,
    ) -> Proposal:
        """Run the executor for an already-authorised proposal.

        The tier guard here is redundant with `_route` on purpose. This is the
        single funnel into every write in the system, so it re-checks rather
        than trusting that its only caller got the branch right.
        """
        tier = decision.final_tier
        if tier not in AUTONOMOUS_TIERS and status is not ProposalStatus.EXECUTED:
            raise BrokerError(f"refusing to execute a T{tier} proposal autonomously")

        executor = self._executors_for(p.agent_id).get(p.action_kind)
        if executor is None:
            # Governed but unimplemented. The broker says so rather than
            # inventing a write or pretending the action happened.
            return await self._refuse(
                p,
                tier=tier,
                reason=RefusalReason(
                    Refusals.NO_EXECUTOR,
                    f"{p.action_kind} is tiered in policy but no executor is "
                    "registered in this build",
                ),
                decision=decision,
                trace_id=trace_id,
                already_recorded=True,
            )

        try:
            result = await executor.execute(p)
        except Exception as exc:  # noqa: BLE001 - a failed action must still be recorded
            logger.exception("executor %s failed", p.action_kind)
            return await self._fail(p, tier, f"{type(exc).__name__}: {exc}", trace_id)

        if not result.ok:
            return await self._fail(p, tier, result.detail, trace_id)

        updated = p.model_copy(
            update={
                "status": status,
                "decided_at": utc_now(),
                # The executor knows what "before" actually was; prefer its token
                # over the placeholder minted at routing time.
                "rollback_token": result.rollback_token or p.rollback_token,
            }
        )
        await self._stores.proposals.put(updated)
        await self._append(
            updated,
            tier=tier,
            outcome=LedgerOutcome.EXECUTED,
            actor=p.agent_identity,
            reasoning=f"{decision.explain()} {result.detail}"
            + (" [DRY_RUN: nothing was written]" if result.dry_run else ""),
            before=result.before_state,
            after=result.after_state,
            reversible_until=updated.grace_deadline,
            trace_id=trace_id,
        )
        return updated

    async def _fail(self, p: Proposal, tier: int, detail: str, trace_id: str) -> Proposal:
        """Mark failed and record it. Never a silent drop (NFR §14)."""
        failed = p.model_copy(
            update={
                "status": ProposalStatus.FAILED,
                "failure_reason": detail,
                "decided_at": utc_now(),
            }
        )
        await self._stores.proposals.put(failed)
        await self._append(
            failed,
            tier=tier,
            outcome=LedgerOutcome.FAILED,
            actor=p.agent_identity,
            reasoning=f"executor for {p.action_kind} failed: {detail}",
            trace_id=trace_id,
        )
        return failed

    # ------------------------------------------------------- human decisions

    async def approve(self, proposal_id: str, approver_principal: str) -> Proposal:
        """Approve a T2 proposal and execute it.

        `approver_principal` must come from the caller's authenticated context.
        The broker cannot verify where it came from, so the API layer is
        responsible for never reading it from a request body — but the broker
        does verify that it is not the proposer.
        """
        p = await self._require(proposal_id)
        if p.status is not ProposalStatus.AWAITING_APPROVAL:
            raise BrokerError(f"proposal {proposal_id} is {p.status}, not awaiting approval")
        self._assert_segregation(p, approver_principal)

        decision = self._classifier.classify(p, await self._identity_confidence_only(p))
        with proposal_span(p.proposal_id, p.agent_id, p.action_kind) as span:
            approved = p.model_copy(
                update={
                    "status": ProposalStatus.APPROVED,
                    "approver_principal": approver_principal,
                    "decided_at": utc_now(),
                }
            )
            await self._stores.proposals.put(approved)
            await self._append(
                approved,
                tier=decision.final_tier,
                outcome=LedgerOutcome.APPROVED,
                actor=approver_principal,
                reasoning=f"approved by {approver_principal}, who is not the proposer "
                f"({p.agent_identity})",
                trace_id=span.trace_id,
            )
            return await self._execute(
                approved, decision, span.trace_id, status=ProposalStatus.EXECUTED
            )

    async def reject(self, proposal_id: str, approver_principal: str, reason: str = "") -> Proposal:
        p = await self._require(proposal_id)
        if p.status is not ProposalStatus.AWAITING_APPROVAL:
            raise BrokerError(f"proposal {proposal_id} is {p.status}, not awaiting approval")
        self._assert_segregation(p, approver_principal)

        with proposal_span(p.proposal_id, p.agent_id, p.action_kind) as span:
            rejected = p.model_copy(
                update={
                    "status": ProposalStatus.REJECTED,
                    "approver_principal": approver_principal,
                    "decided_at": utc_now(),
                }
            )
            await self._stores.proposals.put(rejected)
            await self._append(
                rejected,
                tier=p.assigned_tier or 2,
                outcome=LedgerOutcome.REJECTED,
                actor=approver_principal,
                reasoning=f"rejected by {approver_principal}" + (f": {reason}" if reason else ""),
                trace_id=span.trace_id,
            )
            return rejected

    async def register_objection(
        self, proposal_id: str, objector_principal: str, reason: str = ""
    ) -> Proposal:
        """Object to a T1 action inside its grace window, and roll it back now.

        The 15-minute sweeper also handles objections, but waiting up to fifteen
        minutes to undo something someone just objected to is not what the window
        promises. The sweeper is the safety net for objections registered while
        this path was unavailable, not the primary route.
        """
        p = await self._require(proposal_id)
        if p.status is not ProposalStatus.AUTO_EXECUTED:
            raise BrokerError(
                f"proposal {proposal_id} is {p.status}; only an executed T1 action "
                "inside its grace window can be objected to"
            )
        if p.grace_deadline is not None and utc_now() > p.grace_deadline:
            raise BrokerError(
                f"the grace window for {proposal_id} closed at {p.grace_deadline.isoformat()}"
            )

        objected = p.model_copy(
            update={"objection_registered": True, "objected_by": objector_principal}
        )
        await self._stores.proposals.put(objected)
        return await self.rollback(objected, objector_principal, reason)

    async def rollback(self, p: Proposal, actor: str, reason: str = "") -> Proposal:
        """Revert an executed T1 action and append a `rolled_back` entry."""
        executor = self._executors_for(p.agent_id).get(p.action_kind)
        tier = p.assigned_tier if p.assigned_tier is not None else 1

        with proposal_span(p.proposal_id, p.agent_id, p.action_kind) as span:
            if executor is None:
                return await self._fail(
                    p, tier, f"no executor registered to roll back {p.action_kind}", span.trace_id
                )
            try:
                result = await executor.rollback(p, p.rollback_token or "")
            except (ExecutorError, Exception) as exc:  # noqa: BLE001
                logger.exception("rollback of %s failed", p.action_kind)
                return await self._fail(
                    p, tier, f"rollback failed: {type(exc).__name__}: {exc}", span.trace_id
                )

            if not result.ok:
                return await self._fail(p, tier, f"rollback failed: {result.detail}", span.trace_id)

            rolled_back = p.model_copy(
                update={"status": ProposalStatus.ROLLED_BACK, "decided_at": utc_now()}
            )
            await self._stores.proposals.put(rolled_back)
            await self._append(
                rolled_back,
                tier=tier,
                outcome=LedgerOutcome.ROLLED_BACK,
                actor=actor,
                reasoning=f"objection by {actor} inside the grace window"
                + (f": {reason}. " if reason else ". ")
                + result.detail
                + (" [DRY_RUN: nothing was written]" if result.dry_run else ""),
                before=result.before_state,
                after=result.after_state,
                trace_id=span.trace_id,
            )
            return rolled_back

    async def settle(self, p: Proposal) -> Proposal:
        """Close a T1 grace window that expired with no objection."""
        with proposal_span(p.proposal_id, p.agent_id, p.action_kind) as span:
            settled = p.model_copy(update={"status": ProposalStatus.EXECUTED})
            await self._stores.proposals.put(settled)
            await self._append(
                settled,
                tier=p.assigned_tier if p.assigned_tier is not None else 1,
                outcome=LedgerOutcome.SETTLED,
                actor="broker@grace-sweeper",
                reasoning=f"grace window closed at "
                f"{p.grace_deadline.isoformat() if p.grace_deadline else 'n/a'} "
                "with no objection; the action stands",
                trace_id=span.trace_id,
            )
            return settled

    # --------------------------------------------------------------- helpers

    def decision_package(self, p: Proposal, decision: TierDecision) -> str:
        """What a human needs in order to approve or reject without digging."""
        evidence = "; ".join(f"{e.kind}:{e.ref} — {e.summary}" for e in p.evidence) or "none"
        return (
            f"action={p.action_kind} tier=T{decision.final_tier} "
            f"subjects={len(p.subject_ids)} confidence={p.confidence:.2f} "
            f"proposer={p.agent_identity} evidence=[{evidence}]"
        )

    def _descriptor(self, p: Proposal) -> AgentDescriptor:
        try:
            return self._fleet[p.agent_id]
        except KeyError as exc:
            raise UnknownAgentError(p.agent_id) from exc

    def _assert_segregation(self, p: Proposal, approver_principal: str) -> None:
        if not approver_principal:
            raise SelfApprovalError("an approval requires a named principal")
        if approver_principal in {p.agent_identity, p.agent_id}:
            raise SelfApprovalError(
                f"{approver_principal} proposed this action and may not approve it; "
                "segregation of duties is structural, not advisory"
            )

    async def _subject_identity(self, p: Proposal) -> tuple[float | None, bool]:
        """Weakest identity confidence across the subjects, and whether any is
        flagged contested.

        The minimum rather than the mean: a batch of 25 assets is only as
        trustworthy as its worst-identified member, and averaging would let one
        contested record hide inside a confident crowd.
        """
        if p.subject_type is not SubjectType.ASSET:
            return None, False

        confidences: list[float] = []
        contested = False
        for asset_id in p.subject_ids:
            asset = await self._stores.assets.get(asset_id)
            if asset is None:
                continue
            confidences.append(asset.identity_confidence)
            contested = contested or asset.identity_contested
        return (min(confidences) if confidences else None), contested

    async def _identity_confidence_only(self, p: Proposal) -> float | None:
        confidence, _ = await self._subject_identity(p)
        return confidence

    async def _require(self, proposal_id: str) -> Proposal:
        p = await self._stores.proposals.get(proposal_id)
        if p is None:
            raise BrokerError(f"unknown proposal {proposal_id}")
        return p

    async def _refuse(
        self,
        p: Proposal,
        tier: int,
        reason: RefusalReason,
        trace_id: str,
        decision: TierDecision | None = None,
        already_recorded: bool = False,
    ) -> Proposal:
        refused = p.model_copy(
            update={
                "status": ProposalStatus.REFUSED,
                "assigned_tier": tier,
                "decided_at": utc_now(),
                "failure_reason": f"{reason.code}: {reason.detail}",
            }
        )
        await self._stores.proposals.put(refused)
        await self._append(
            refused,
            tier=tier,
            outcome=LedgerOutcome.REFUSED,
            actor="broker",
            reasoning=f"[{reason.code}] {reason.detail}",
            trace_id=trace_id,
        )
        logger.info("refused %s from %s: %s", p.action_kind, p.agent_identity, reason.code)
        return refused

    async def _append(
        self,
        p: Proposal,
        tier: int,
        outcome: LedgerOutcome,
        actor: str,
        reasoning: str,
        trace_id: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        reversible_until: datetime | None = None,
    ) -> LedgerEntry:
        entry = LedgerEntry(
            proposal_id=p.proposal_id,
            agent_id=p.agent_id,
            agent_version=p.agent_version,
            action_kind=p.action_kind,
            tier=tier,
            outcome=outcome,
            actor=actor,
            evidence_hash=evidence_hash(p.evidence),
            reasoning_trace=reasoning,
            otel_trace_id=trace_id,
            before_state=before,
            after_state=after,
            reversible_until=reversible_until,
        )
        await self._stores.ledger.append(entry)
        # The proposal keeps a pointer to its own chain, so the UI can render the
        # trace without a second query.
        current = await self._stores.proposals.get(p.proposal_id)
        if current is not None:
            await self._stores.proposals.put(
                current.model_copy(
                    update={"ledger_entry_ids": [*current.ledger_entry_ids, entry.entry_id]}
                )
            )
        return entry
