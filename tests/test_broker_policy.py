"""PRD §15 — the broker's governance guarantees.

These are the assertions the architecture score rests on. Each one corresponds
to a way the system could look governed while not being governed.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from provenance.agents.registry import AgentDescriptor
from provenance.broker import (
    MAX_TIER,
    NEVER_EXECUTABLE,
    ActionBroker,
    PolicyConfigurationError,
    Refusals,
    TierClassifier,
    compile_rules,
)
from provenance.broker.executors import EXECUTOR_CLASSES
from provenance.config import EscalationRule, RiskPolicy, UnknownActionKindError, get_risk_policy
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.facts import SubjectType
from provenance.models.ledger import LedgerOutcome
from provenance.models.proposals import Evidence, Proposal, ProposalStatus
from provenance.store import Stores

# --------------------------------------------------------------------------- #
# classify(): tier from the table
# --------------------------------------------------------------------------- #


def test_tier_from_policy_table(classifier: TierClassifier, make_proposal) -> None:
    cases = {
        "cmdb.ci.merge": 0,
        "software.normalize.map": 0,
        "custody.record_event": 0,
        "cmdb.ci.retire": 1,
        "saas.seat.suspend": 1,
        "disposal.authorize": 2,
        "device.wipe": 2,
        "contract.sign": 3,
        "audit.response.submit": 3,
    }
    for action_kind, expected in cases.items():
        decision = classifier.classify(make_proposal(action_kind=action_kind))
        assert decision.base_tier == expected, action_kind
        assert decision.final_tier == expected, action_kind


def test_unknown_action_kind_raises_rather_than_defaulting(
    classifier: TierClassifier, make_proposal
) -> None:
    with pytest.raises(UnknownActionKindError):
        classifier.classify(make_proposal(action_kind="cmdb.ci.obliterate"))


# --------------------------------------------------------------------------- #
# Escalation
# --------------------------------------------------------------------------- #


def test_monetary_escalation_fires_above_the_configured_threshold(
    classifier: TierClassifier, make_proposal
) -> None:
    below = classifier.classify(
        make_proposal("cmdb.ci.retire", payload={"monetary_value_usd": 1000})
    )
    above = classifier.classify(
        make_proposal("cmdb.ci.retire", payload={"monetary_value_usd": 1000.01})
    )

    assert below.final_tier == 1 and not below.applied_rules
    assert above.final_tier == 2
    assert "monetary" in above.applied_rules[0]


def test_blast_radius_escalation_fires_above_twenty_five_subjects(
    classifier: TierClassifier, make_proposal
) -> None:
    at_cap = classifier.classify(
        make_proposal("cmdb.ci.merge", subject_ids=[f"ast_{i}" for i in range(25)])
    )
    over = classifier.classify(
        make_proposal("cmdb.ci.merge", subject_ids=[f"ast_{i}" for i in range(26)])
    )

    assert at_cap.final_tier == 0
    assert over.final_tier == 1


def test_contested_identity_escalates_but_unknown_confidence_does_not(
    classifier: TierClassifier, make_proposal
) -> None:
    p = make_proposal("cmdb.ci.merge")

    assert classifier.classify(p, subject_identity_confidence=0.79).final_tier == 1
    assert classifier.classify(p, subject_identity_confidence=0.80).final_tier == 0
    # A subject with no identity score at all must not be escalated by accident.
    assert classifier.classify(p, subject_identity_confidence=None).final_tier == 0


def test_stale_evidence_escalates_on_the_oldest_item(
    classifier: TierClassifier, make_proposal
) -> None:
    now = utc_now()
    fresh_and_stale = make_proposal(
        "cmdb.ci.merge",
        evidence=[
            Evidence(kind="fact", ref="f1", summary="recent", observed_at=now),
            Evidence(
                kind="fact", ref="f2", summary="stale", observed_at=now - timedelta(days=31)
            ),
        ],
    )

    assert classifier.classify(fresh_and_stale, now=now).final_tier == 1


def test_undated_evidence_does_not_fire_the_stale_rule(
    classifier: TierClassifier, make_proposal
) -> None:
    """Unknown age is not infinite age."""
    p = make_proposal(
        "cmdb.ci.merge",
        evidence=[Evidence(kind="computation", ref="score", summary="0.97 pair score")],
    )

    assert classifier.classify(p).final_tier == 0


def test_escalation_composes_and_caps_at_three(
    classifier: TierClassifier, make_proposal
) -> None:
    now = utc_now()
    # Every one of the four rules fires at once on a base-T1 action: 1+4 = 5.
    everything = make_proposal(
        "cmdb.ci.retire",
        subject_ids=[f"ast_{i}" for i in range(30)],
        payload={"monetary_value_usd": 25_000},
        evidence=[
            Evidence(kind="fact", ref="f1", summary="old", observed_at=now - timedelta(days=90))
        ],
    )

    decision = classifier.classify(everything, subject_identity_confidence=0.5, now=now)

    assert len(decision.applied_rules) == 4
    assert decision.final_tier == MAX_TIER
    assert decision.capped is True
    # Two rules on a T0 action compose to T2 without capping.
    two = classifier.classify(
        make_proposal(
            "cmdb.ci.merge",
            subject_ids=[f"ast_{i}" for i in range(30)],
            payload={"monetary_value_usd": 5_000},
        )
    )
    assert two.final_tier == 2 and two.capped is False


def test_escalation_never_de_escalates(classifier: TierClassifier, make_proposal) -> None:
    """Across every action kind and every combination of rule inputs, the final
    tier is never below the base tier. There is no configurable effect that
    lowers a tier, and this asserts none can be introduced by accident."""
    now = utc_now()
    inputs = [
        ({}, None, []),
        ({"monetary_value_usd": 50_000}, 0.1, []),
        ({"monetary_value_usd": -5}, 1.0, []),
        (
            {},
            0.79,
            [Evidence(kind="fact", ref="f", summary="s", observed_at=now - timedelta(days=400))],
        ),
    ]
    for action_kind in get_risk_policy().actions:
        for payload, confidence, evidence in inputs:
            for count in (1, 26):
                p = make_proposal(
                    action_kind,
                    subject_ids=[f"ast_{i}" for i in range(count)],
                    payload=payload,
                    evidence=evidence,
                )
                decision = classifier.classify(p, confidence, now=now)
                assert decision.final_tier >= decision.base_tier, action_kind
                assert decision.final_tier <= MAX_TIER, action_kind


def test_a_configured_rule_with_no_implementation_refuses_to_start() -> None:
    """A broker that starts with a rule it cannot evaluate would silently
    under-classify every proposal that rule exists to catch."""
    policy = RiskPolicy(
        actions=get_risk_policy().actions,
        escalation_rules=[
            EscalationRule(
                name="vibe_check", condition="payload.feels_risky", effect="escalate_one_tier"
            )
        ],
    )

    with pytest.raises(PolicyConfigurationError, match="vibe_check"):
        compile_rules(policy)


def test_a_rule_whose_threshold_cannot_be_read_refuses_to_start() -> None:
    policy = RiskPolicy(
        actions=get_risk_policy().actions,
        escalation_rules=[
            EscalationRule(
                name="monetary", condition="payload.monetary_value_usd is large",
                effect="escalate_one_tier",
            )
        ],
    )

    with pytest.raises(PolicyConfigurationError, match="threshold"):
        compile_rules(policy)


def test_the_yaml_threshold_is_load_bearing() -> None:
    """Editing the number in the config must actually change behaviour, or the
    reviewed governance file is decorative."""
    tightened = RiskPolicy(
        actions=get_risk_policy().actions,
        escalation_rules=[
            EscalationRule(
                name="monetary",
                condition="payload.monetary_value_usd > 10",
                effect="escalate_one_tier",
            )
        ],
    )

    assert compile_rules(tightened)[0].threshold == 10.0


# --------------------------------------------------------------------------- #
# Hard blocks and tier 3
# --------------------------------------------------------------------------- #


def test_hard_block_is_decided_before_anything_else(
    classifier: TierClassifier, make_proposal
) -> None:
    decision = classifier.classify(
        make_proposal("proposal.self_approve", payload={"monetary_value_usd": 0}),
        subject_identity_confidence=1.0,
    )

    assert decision.hard_blocked is True
    assert decision.final_tier == MAX_TIER


async def test_hard_block_actions_always_refused(broker: ActionBroker, make_proposal) -> None:
    for action_kind in ("proposal.self_approve", "ledger.mutate"):
        result = await broker.submit(
            make_proposal(action_kind, agent_id="resolver")
        )
        assert result.status is ProposalStatus.REFUSED, action_kind


async def test_no_agent_is_scoped_for_a_tier_three_action_in_the_shipped_registry(
    broker: ActionBroker, make_proposal
) -> None:
    """`contract.sign` never reaches tier routing, because no registry entry
    permits it. The scope check refuses it first."""
    result = await broker.submit(make_proposal("contract.sign", agent_id="renewal"))

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.OUT_OF_SCOPE in (result.failure_reason or "")


async def test_tier_three_actions_are_refused_and_logged(
    stores: Stores, make_proposal, broker_for
) -> None:
    """Even for an agent that *is* scoped for it, T3 has no execution path.

    Scoped deliberately here to reach past the scope check, which is what a
    misconfigured or compromised registry entry would look like. The refusal
    must still happen, one layer deeper.
    """
    over_scoped = AgentDescriptor(
        agent_id="renewal",
        agent_version="0.0.0",
        plane="action",
        risk_ceiling=3,
        allowed_action_kinds=frozenset({"contract.sign"}),
        build_state="stub",
        summary="deliberately over-scoped for this test",
    )
    broker = broker_for(fleet={"renewal": over_scoped})

    result = await broker.submit(
        make_proposal("contract.sign", agent_id="renewal", subject_type=SubjectType.CONTRACT)
    )

    assert result.status is ProposalStatus.REFUSED
    assert result.assigned_tier == 3

    chain = await stores.ledger.for_proposal(result.proposal_id)
    assert chain, "a refusal must leave a ledger entry"
    assert chain[-1].outcome is LedgerOutcome.REFUSED
    assert "no execution path" in chain[-1].reasoning_trace


def test_no_executor_exists_for_any_refused_action_kind() -> None:
    """The absence of an execution path is the control, so something has to
    defend the absence."""
    registered = {cls.action_kind for cls in EXECUTOR_CLASSES}

    assert not (registered & NEVER_EXECUTABLE)
    for action_kind, policy in get_risk_policy().actions.items():
        if policy.tier == 3:
            assert action_kind not in registered, action_kind


# --------------------------------------------------------------------------- #
# The broker re-validates the agent
# --------------------------------------------------------------------------- #


async def test_agent_cannot_exceed_declared_risk_ceiling(
    broker: ActionBroker, make_proposal
) -> None:
    """Normalizer is registered at T0 and scoped to one action kind."""
    result = await broker.submit(
        make_proposal(
            "software.normalize.map",
            agent_id="normalizer",
            subject_type=SubjectType.SOFTWARE_TITLE,
            subject_ids=[f"rin_{i}" for i in range(30)],  # blast radius -> T1
            payload={"title_id": "ttl_x"},
        )
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.RISK_CEILING in (result.failure_reason or "")


async def test_agent_cannot_emit_an_action_kind_outside_its_scope(
    broker: ActionBroker, make_proposal
) -> None:
    result = await broker.submit(
        make_proposal("disposal.authorize", agent_id="normalizer")
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.OUT_OF_SCOPE in (result.failure_reason or "")


async def test_the_proposal_cannot_widen_its_own_scope(
    stores: Stores, make_proposal, broker_for
) -> None:
    """The agent's self-declaration is never consulted.

    A proposal claiming `requested_tier=0` for a T2 action, from an agent whose
    registry entry does not permit it, is refused on the registry's word.
    """
    narrow = AgentDescriptor(
        agent_id="resolver",
        agent_version="1.0.0",
        plane="data",
        risk_ceiling=0,
        allowed_action_kinds=frozenset({"cmdb.ci.merge"}),
        build_state="built",
        summary="deliberately narrow for this test",
    )
    broker = broker_for(fleet={"resolver": narrow})

    result = await broker.submit(
        make_proposal("cmdb.ci.retire", agent_id="resolver", requested_tier=0)
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.OUT_OF_SCOPE in (result.failure_reason or "")


async def test_an_unregistered_agent_is_refused(broker: ActionBroker, make_proposal) -> None:
    result = await broker.submit(
        make_proposal("cmdb.ci.merge", agent_id="rogue")
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.UNKNOWN_AGENT in (result.failure_reason or "")


async def test_unknown_action_kind_is_refused_not_defaulted(
    broker: ActionBroker, make_proposal
) -> None:
    result = await broker.submit(
        make_proposal("cmdb.ci.obliterate", agent_id="resolver")
    )

    assert result.status is ProposalStatus.REFUSED
    assert result.assigned_tier == MAX_TIER


# --------------------------------------------------------------------------- #
# The data plane gates the action plane
# --------------------------------------------------------------------------- #


async def test_action_plane_blocked_on_contested_identity(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(
        Asset(
            asset_tag="ACME-1",
            lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL,
            identity_confidence=0.55,
            identity_contested=True,
        )
    )

    result = await broker.submit(
        make_proposal(
            "custody.record_event",
            agent_id="custody",
            subject_ids=[asset.asset_id],
            payload={
                "event": {
                    "kind": "collected",
                    "occurred_at": utc_now().isoformat(),
                    "actor": "itad-ops@acme.example",
                }
            },
        )
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.IDENTITY_FLOOR in (result.failure_reason or "")
    assert "blocked at the broker" in (result.failure_reason or "")


async def test_the_data_plane_is_not_subject_to_the_identity_floor(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """Resolver's whole job is acting on records whose identity is uncertain.

    Gating the data plane on identity confidence would deadlock the system: the
    only agent that can raise a contested asset's confidence is the one the gate
    would block.
    """
    asset = await stores.assets.put(
        Asset(
            asset_tag="ACME-2",
            lifecycle_state=AssetLifecycleState.DEPLOYED,
            identity_confidence=0.40,
            identity_contested=True,
        )
    )

    result = await broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "network.hostname", "value": "prod-web-03"},
        )
    )

    assert result.status is not ProposalStatus.REFUSED


async def test_the_weakest_subject_sets_the_identity_confidence(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """A batch is only as trustworthy as its worst-identified member; averaging
    would let one contested record hide inside a confident crowd."""
    good = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL, identity_confidence=1.0)
    )
    bad = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL, identity_confidence=0.4)
    )

    result = await broker.submit(
        make_proposal(
            "custody.record_event",
            agent_id="custody",
            subject_ids=[good.asset_id, bad.asset_id],
        )
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.IDENTITY_FLOOR in (result.failure_reason or "")


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #


async def test_tier_zero_executes_immediately(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.DEPLOYED, hostnames=["old-name"])
    )

    result = await live_broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "network.hostname", "value": "prod-web-03"},
        )
    )

    assert result.status is ProposalStatus.EXECUTED
    assert result.assigned_tier == 0
    current = await stores.assets.resolve(asset.asset_id, "network.hostname")
    assert current is not None and current.value == "prod-web-03"


async def test_tier_one_executes_with_a_grace_deadline_and_rollback_token(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(Asset(lifecycle_state=AssetLifecycleState.DEPLOYED))

    result = await live_broker.submit(
        make_proposal("cmdb.ci.retire", agent_id="resolver", subject_ids=[asset.asset_id])
    )

    assert result.status is ProposalStatus.AUTO_EXECUTED
    assert result.grace_deadline is not None
    assert result.rollback_token == str(AssetLifecycleState.DEPLOYED)
    # 168h for cmdb.ci.retire, per the tier table.
    assert (result.grace_deadline - utc_now()) > timedelta(hours=167)


async def test_tier_two_awaits_approval_and_does_not_execute(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    )

    result = await live_broker.submit(
        make_proposal(
            "disposal.authorize",
            agent_id="custody",
            subject_ids=[asset.asset_id],
            payload={"vendor": "SecureCycle ITAD"},
        )
    )

    assert result.status is ProposalStatus.AWAITING_APPROVAL
    unchanged = await stores.assets.get(asset.asset_id)
    assert unchanged is not None
    assert unchanged.lifecycle_state is AssetLifecycleState.AWAITING_DISPOSAL


async def test_a_governed_but_unimplemented_action_reports_itself(
    live_broker: ActionBroker, make_proposal
) -> None:
    """`purchase.order.place` is tiered in policy and jointly owned by
    Lifecycle and Renewal (PRD Appendix A), but neither builds an executor
    for it (see the `position`/`renewal`/`lifecycle` registry entries' own
    documentation of this joint-ownership gap). The broker must say so, not
    invent a write. It is T2, so the no-executor branch is only reached on
    approval, not on submission -- submission alone just parks it awaiting a
    human, exactly as any other T2 proposal would."""
    submitted = await live_broker.submit(
        make_proposal("purchase.order.place", agent_id="renewal", subject_ids=["ast_x"])
    )
    assert submitted.status is ProposalStatus.AWAITING_APPROVAL

    result = await live_broker.approve(
        submitted.proposal_id, approver_principal="alice@acme.example"
    )

    assert result.status is ProposalStatus.REFUSED
    assert Refusals.NO_EXECUTOR in (result.failure_reason or "")


# --------------------------------------------------------------------------- #
# Ledger and DRY_RUN
# --------------------------------------------------------------------------- #


async def test_every_submission_leaves_a_proposed_ledger_entry(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    result = await broker.submit(
        make_proposal("cmdb.ci.merge", agent_id="resolver", subject_ids=["ast_1", "ast_2"])
    )

    chain = await stores.ledger.for_proposal(result.proposal_id)

    assert chain[0].outcome is LedgerOutcome.PROPOSED
    assert chain[0].tier == 0
    assert chain[0].otel_trace_id
    assert chain[0].evidence_hash


async def test_the_ledger_records_the_derivation_not_just_the_tier(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    result = await broker.submit(
        make_proposal(
            "cmdb.ci.merge",
            agent_id="resolver",
            subject_ids=[f"ast_{i}" for i in range(30)],
            payload={"monetary_value_usd": 5_000},
        )
    )

    trace = (await stores.ledger.for_proposal(result.proposal_id))[0].reasoning_trace

    assert "base T0" in trace
    assert "monetary" in trace and "blast_radius" in trace


async def test_dry_run_classifies_routes_and_logs_but_never_writes(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """DRY_RUN is the switch that makes the Phase 2 read-only pilot safe."""
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.DEPLOYED, hostnames=["old-name"])
    )

    result = await broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "network.hostname", "value": "prod-web-03"},
        )
    )

    assert result.status is ProposalStatus.EXECUTED
    # The decision is fully recorded...
    chain = await stores.ledger.for_proposal(result.proposal_id)
    assert chain[-1].outcome is LedgerOutcome.EXECUTED
    assert "DRY_RUN" in chain[-1].reasoning_trace
    # ...and nothing was written to the world.
    assert await stores.assets.get_facts(asset.asset_id) == []


async def test_an_executor_failure_marks_failed_and_appends_an_entry(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """NFR §14: never a silent drop."""
    result = await live_broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=["ast_does_not_exist"],
            payload={"attribute": "network.hostname", "value": "x"},
        )
    )

    assert result.status is ProposalStatus.FAILED
    assert result.failure_reason
    chain = await stores.ledger.for_proposal(result.proposal_id)
    assert chain[-1].outcome is LedgerOutcome.FAILED


async def test_executors_are_idempotent(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """Re-running a sweep must not duplicate work (NFR §14)."""
    asset = await stores.assets.put(Asset(lifecycle_state=AssetLifecycleState.DEPLOYED))

    def merge() -> Proposal:
        return make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "hardware.serial_number", "value": "C02XL0GTJGH5"},
        )

    await live_broker.submit(merge())
    await live_broker.submit(merge())

    facts = await stores.assets.get_facts(asset.asset_id)
    assert len(facts) == 1


# --------------------------------------------------------------------------- #
# Segregation of duties
# --------------------------------------------------------------------------- #


async def test_agent_cannot_approve_own_proposal(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    from provenance.broker import SelfApprovalError

    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    )
    p = await live_broker.submit(
        make_proposal(
            "disposal.authorize",
            agent_id="custody",
            subject_ids=[asset.asset_id],
            payload={"vendor": "SecureCycle ITAD"},
        )
    )

    for impostor in ("custody", "custody@1.0.0", ""):
        with pytest.raises(SelfApprovalError):
            await live_broker.approve(p.proposal_id, impostor)

    still_waiting = await stores.proposals.get(p.proposal_id)
    assert still_waiting is not None
    assert still_waiting.status is ProposalStatus.AWAITING_APPROVAL


async def test_approval_executes_and_names_the_human(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    )
    p = await live_broker.submit(
        make_proposal(
            "disposal.authorize",
            agent_id="custody",
            subject_ids=[asset.asset_id],
            payload={"vendor": "SecureCycle ITAD"},
        )
    )

    approved = await live_broker.approve(p.proposal_id, "dana.okoro@acme.example")

    assert approved.status is ProposalStatus.EXECUTED
    assert approved.approver_principal == "dana.okoro@acme.example"
    disposed = await stores.assets.get(asset.asset_id)
    assert disposed is not None
    assert disposed.lifecycle_state is AssetLifecycleState.DISPOSED

    outcomes = [e.outcome for e in await stores.ledger.for_proposal(p.proposal_id)]
    assert LedgerOutcome.APPROVED in outcomes
    assert LedgerOutcome.EXECUTED in outcomes


async def test_an_approval_does_not_waive_a_repository_invariant(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """A human may authorise a disposal. Nobody can authorise deregistering an
    asset with no destruction certificate."""
    from provenance.store.repositories import InvariantViolation

    asset = await stores.assets.put(Asset(lifecycle_state=AssetLifecycleState.DISPOSED))

    with pytest.raises(InvariantViolation):
        await stores.assets.transition_lifecycle(
            asset.asset_id, AssetLifecycleState.DEREGISTERED
        )


async def test_rejection_is_recorded_and_nothing_executes(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    )
    p = await live_broker.submit(
        make_proposal(
            "disposal.authorize",
            agent_id="custody",
            subject_ids=[asset.asset_id],
            payload={"vendor": "SecureCycle ITAD"},
        )
    )

    rejected = await live_broker.reject(p.proposal_id, "dana.okoro@acme.example", "wrong vendor")

    assert rejected.status is ProposalStatus.REJECTED
    unchanged = await stores.assets.get(asset.asset_id)
    assert unchanged is not None
    assert unchanged.lifecycle_state is AssetLifecycleState.AWAITING_DISPOSAL


async def test_approving_a_tier_zero_proposal_is_refused(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    from provenance.broker import BrokerError

    asset = await stores.assets.put(Asset(lifecycle_state=AssetLifecycleState.DEPLOYED))
    p = await live_broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "network.hostname", "value": "x"},
        )
    )

    with pytest.raises(BrokerError, match="not awaiting approval"):
        await live_broker.approve(p.proposal_id, "dana.okoro@acme.example")


# --------------------------------------------------------------------------- #
# The registry itself
# --------------------------------------------------------------------------- #


def test_all_eight_agents_are_registered_and_built() -> None:
    from provenance.agents.registry import FLEET

    assert len(FLEET) == 8
    built = {d.agent_id for d in FLEET.values() if d.build_state == "built"}
    stubbed = {d.agent_id for d in FLEET.values() if d.build_state == "stub"}

    assert built == {
        "resolver",
        "normalizer",
        "custody",
        "attestor",
        "steward",
        "position",
        "renewal",
        "lifecycle",
    }
    assert stubbed == set()


def test_no_agent_declares_an_action_kind_absent_from_the_tier_table() -> None:
    from provenance.agents.registry import FLEET

    known = set(get_risk_policy().actions)
    for descriptor in FLEET.values():
        unknown = descriptor.allowed_action_kinds - known
        assert not unknown, f"{descriptor.agent_id} declares ungoverned {unknown}"


def test_no_agent_is_scoped_for_a_tier_three_action() -> None:
    from provenance.agents.registry import FLEET

    policy = get_risk_policy()
    for descriptor in FLEET.values():
        for action_kind in descriptor.allowed_action_kinds:
            assert policy.base_tier(action_kind) <= descriptor.risk_ceiling, (
                f"{descriptor.agent_id} is scoped for {action_kind} above its ceiling"
            )
            assert policy.base_tier(action_kind) < MAX_TIER, (
                f"{descriptor.agent_id} is scoped for the T3 action {action_kind}"
            )
