"""PRD §15 — the Tier 1 grace window.

T1 is the claim: act now, reversibly, and let a human veto inside a window
rather than blocking on one before anything happens. Every surveyed vendor stops
at flag-or-suggest precisely because they have no way to take that back. So the
rollback path is the most load-bearing and least obvious code in the build, and
these tests were written before the sweeper was.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from provenance.broker import ActionBroker, BrokerError, sweep_grace_windows
from provenance.broker.rollback import SWEEPER_PRINCIPAL
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.ledger import LedgerOutcome
from provenance.models.proposals import ProposalStatus
from provenance.store import Stores


async def _retire(live_broker: ActionBroker, stores: Stores, make_proposal, **asset_kwargs):
    """Execute a T1 retire and hand back (proposal, asset)."""
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.DEPLOYED, **asset_kwargs)
    )
    proposal = await live_broker.submit(
        make_proposal(
            "cmdb.ci.retire",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            rationale="Not seen by any source in 412 days; ServiceNow still lists it deployed.",
        )
    )
    return proposal, asset


# --------------------------------------------------------------------------- #
# The window opens
# --------------------------------------------------------------------------- #


async def test_t1_executes_immediately_and_opens_a_window(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, asset = await _retire(live_broker, stores, make_proposal)

    assert p.status is ProposalStatus.AUTO_EXECUTED
    assert p.grace_deadline is not None
    # The action really happened — this is not a suggestion queue.
    retired = await stores.assets.get(asset.asset_id)
    assert retired is not None
    assert retired.lifecycle_state is AssetLifecycleState.RETIRED

    entry = (await stores.ledger.for_proposal(p.proposal_id))[-1]
    assert entry.outcome is LedgerOutcome.EXECUTED
    assert entry.reversible_until == p.grace_deadline
    assert entry.before_state == {"lifecycle_state": "deployed"}
    assert entry.after_state == {"lifecycle_state": "retired"}


# --------------------------------------------------------------------------- #
# Objection inside the window
# --------------------------------------------------------------------------- #


async def test_t1_rollback_within_window_restores_state(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, asset = await _retire(live_broker, stores, make_proposal)

    rolled_back = await live_broker.register_objection(
        p.proposal_id, "dana.okoro@acme.example", "still in the lab, just off the network"
    )

    assert rolled_back.status is ProposalStatus.ROLLED_BACK
    restored = await stores.assets.get(asset.asset_id)
    assert restored is not None
    assert restored.lifecycle_state is AssetLifecycleState.DEPLOYED


async def test_rollback_appends_ledger_entry(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, _ = await _retire(live_broker, stores, make_proposal)

    await live_broker.register_objection(p.proposal_id, "dana.okoro@acme.example", "in the lab")

    chain = await stores.ledger.for_proposal(p.proposal_id)
    outcomes = [e.outcome for e in chain]
    assert outcomes == [
        LedgerOutcome.PROPOSED,
        LedgerOutcome.EXECUTED,
        LedgerOutcome.ROLLED_BACK,
    ]

    reversal = chain[-1]
    assert reversal.actor == "dana.okoro@acme.example"
    assert "in the lab" in reversal.reasoning_trace
    assert reversal.before_state == {"lifecycle_state": "retired"}
    assert reversal.after_state == {"lifecycle_state": "deployed"}
    # The whole episode is reconstructable from the ledger alone (NFR §14).
    assert all(e.otel_trace_id for e in chain)


async def test_objection_after_the_deadline_is_refused(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, _ = await _retire(live_broker, stores, make_proposal)
    expired = p.model_copy(update={"grace_deadline": utc_now() - timedelta(minutes=1)})
    await stores.proposals.put(expired)

    with pytest.raises(BrokerError, match="grace window"):
        await live_broker.register_objection(p.proposal_id, "dana.okoro@acme.example")


async def test_a_tier_zero_action_cannot_be_objected_to(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    asset = await stores.assets.put(Asset(lifecycle_state=AssetLifecycleState.DEPLOYED))
    p = await live_broker.submit(
        make_proposal(
            "cmdb.field.correct",
            agent_id="resolver",
            subject_ids=[asset.asset_id],
            payload={"attribute": "network.hostname", "value": "x"},
        )
    )

    with pytest.raises(BrokerError, match="grace window"):
        await live_broker.register_objection(p.proposal_id, "dana.okoro@acme.example")


# --------------------------------------------------------------------------- #
# The sweeper
# --------------------------------------------------------------------------- #


async def test_t1_settles_after_grace_deadline(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, asset = await _retire(live_broker, stores, make_proposal)

    report = await sweep_grace_windows(
        live_broker, stores, now=p.grace_deadline + timedelta(minutes=1)
    )

    assert report.settled == [p.proposal_id]
    settled = await stores.proposals.get(p.proposal_id)
    assert settled is not None
    assert settled.status is ProposalStatus.EXECUTED
    # Settling confirms the action; it does not undo it.
    still_retired = await stores.assets.get(asset.asset_id)
    assert still_retired is not None
    assert still_retired.lifecycle_state is AssetLifecycleState.RETIRED

    assert (await stores.ledger.for_proposal(p.proposal_id))[-1].outcome is LedgerOutcome.SETTLED


async def test_the_sweeper_leaves_open_windows_alone(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, _ = await _retire(live_broker, stores, make_proposal)

    report = await sweep_grace_windows(live_broker, stores, now=utc_now())

    assert report.total == 0
    still_open = await stores.proposals.get(p.proposal_id)
    assert still_open is not None
    assert still_open.status is ProposalStatus.AUTO_EXECUTED


async def test_the_sweeper_rolls_back_an_objected_proposal(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """The path for an objection registered while the direct route was down."""
    p, asset = await _retire(live_broker, stores, make_proposal)
    await stores.proposals.put(
        p.model_copy(
            update={"objection_registered": True, "objected_by": "dana.okoro@acme.example"}
        )
    )

    report = await sweep_grace_windows(live_broker, stores, now=utc_now())

    assert report.rolled_back == [p.proposal_id]
    restored = await stores.assets.get(asset.asset_id)
    assert restored is not None
    assert restored.lifecycle_state is AssetLifecycleState.DEPLOYED


async def test_an_objection_beats_the_clock(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """An objection registered seconds before the deadline must not be
    overtaken by the same sweep settling it. A veto wins regardless of timing."""
    p, asset = await _retire(live_broker, stores, make_proposal)
    await stores.proposals.put(
        p.model_copy(
            update={
                "objection_registered": True,
                "objected_by": "dana.okoro@acme.example",
                "grace_deadline": utc_now() - timedelta(seconds=1),
            }
        )
    )

    report = await sweep_grace_windows(live_broker, stores, now=utc_now())

    assert report.rolled_back == [p.proposal_id]
    assert report.settled == []
    restored = await stores.assets.get(asset.asset_id)
    assert restored is not None
    assert restored.lifecycle_state is AssetLifecycleState.DEPLOYED


async def test_the_sweep_is_idempotent(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """Cloud Scheduler fires every 15 minutes; a re-run must find nothing to do."""
    p, _ = await _retire(live_broker, stores, make_proposal)
    after = p.grace_deadline + timedelta(minutes=1)

    first = await sweep_grace_windows(live_broker, stores, now=after)
    second = await sweep_grace_windows(live_broker, stores, now=after)

    assert first.settled == [p.proposal_id]
    assert second.total == 0
    # And exactly one settlement entry, not two.
    settlements = [
        e
        for e in await stores.ledger.for_proposal(p.proposal_id)
        if e.outcome is LedgerOutcome.SETTLED
    ]
    assert len(settlements) == 1


async def test_rollback_is_idempotent(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, asset = await _retire(live_broker, stores, make_proposal)
    await live_broker.register_objection(p.proposal_id, "dana.okoro@acme.example")

    # A second objection on an already-reverted proposal is refused rather than
    # re-running the executor.
    with pytest.raises(BrokerError):
        await live_broker.register_objection(p.proposal_id, "dana.okoro@acme.example")

    restored = await stores.assets.get(asset.asset_id)
    assert restored is not None
    assert restored.lifecycle_state is AssetLifecycleState.DEPLOYED


async def test_the_sweeper_reports_a_failed_rollback_rather_than_hiding_it(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, asset = await _retire(live_broker, stores, make_proposal)
    # Corrupt the token so the executor cannot know what "before" was.
    await stores.proposals.put(
        p.model_copy(
            update={
                "objection_registered": True,
                "objected_by": "dana.okoro@acme.example",
                "rollback_token": "not-a-lifecycle-state",
            }
        )
    )

    report = await sweep_grace_windows(live_broker, stores, now=utc_now())

    assert report.failed == [p.proposal_id]
    assert report.rolled_back == []
    failed = await stores.proposals.get(p.proposal_id)
    assert failed is not None
    assert failed.status is ProposalStatus.FAILED
    assert (await stores.ledger.for_proposal(p.proposal_id))[-1].outcome is LedgerOutcome.FAILED


async def test_the_sweeper_settles_under_its_own_principal(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """The settlement was nobody's decision; the ledger should say so rather
    than attributing it to a human who never looked at it."""
    p, _ = await _retire(live_broker, stores, make_proposal)

    await sweep_grace_windows(live_broker, stores, now=p.grace_deadline + timedelta(minutes=1))

    assert (await stores.ledger.for_proposal(p.proposal_id))[-1].actor == SWEEPER_PRINCIPAL


# --------------------------------------------------------------------------- #
# DRY_RUN
# --------------------------------------------------------------------------- #


async def test_dry_run_opens_a_window_but_writes_nothing(
    broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    """The pilot still exercises the whole T1 path — classification, window,
    notification, ledger — without touching the estate."""
    p, asset = await _retire(broker, stores, make_proposal)

    assert p.status is ProposalStatus.AUTO_EXECUTED
    assert p.grace_deadline is not None
    untouched = await stores.assets.get(asset.asset_id)
    assert untouched is not None
    assert untouched.lifecycle_state is AssetLifecycleState.DEPLOYED
    assert "DRY_RUN" in (await stores.ledger.for_proposal(p.proposal_id))[-1].reasoning_trace


async def test_grace_hours_come_from_the_tier_table_per_action(
    live_broker: ActionBroker, stores: Stores, make_proposal
) -> None:
    p, _ = await _retire(live_broker, stores, make_proposal)

    window = p.grace_deadline - utc_now()

    # cmdb.ci.retire declares 168h in config/risk_policy.yaml.
    assert timedelta(hours=167) < window <= timedelta(hours=168)
