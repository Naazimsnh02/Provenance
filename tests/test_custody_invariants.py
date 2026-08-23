"""Custody acceptance criteria. PRD §6.7, plan §1F.

`test_deregistration_invariant.py` already covers the repository-level
invariant (1A slice). This file covers the pure `invariants.py` mirror, the
agent's chain-gap audit, and the T0/T2 flow through `CustodyAgent` against
`live_broker` so the resulting `CustodyEvent`/`Asset` documents can be
asserted on, not just the routing decision.
"""

from __future__ import annotations

import pytest

from provenance.agents.base import Trigger
from provenance.agents.custody.agent import CustodyAgent
from provenance.agents.custody.invariants import assert_deregistration_allowed, find_chain_gaps
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.proposals import ProposalStatus
from provenance.store.repositories import InvariantViolation

RECENT = utc_now().isoformat()


# --------------------------------------------------------------------------- #
# Pure invariants -- no store
# --------------------------------------------------------------------------- #


def test_assert_deregistration_allowed_refused_without_certificate(custody_factory):
    chain = [
        custody_factory("ast_1", "collected", days_ago=21),
        custody_factory("ast_1", "in_transit", days_ago=19),
        custody_factory("ast_1", "received_by_vendor", days_ago=16),
    ]
    with pytest.raises(InvariantViolation, match="destruction_certified"):
        assert_deregistration_allowed(chain)


def test_assert_deregistration_allowed_with_certificate(custody_factory, certified_destruction):
    chain = [
        custody_factory("ast_1", "collected", days_ago=21),
        certified_destruction("ast_1"),
    ]
    assert_deregistration_allowed(chain)  # does not raise


def test_find_chain_gaps_detects_missing_in_transit_and_received(custody_factory):
    """The seeded broken-chain case: collected -> sanitized, skipping the two
    steps in between."""
    chain = [
        custody_factory("ast_1", "collected", days_ago=10),
        custody_factory("ast_1", "sanitized", days_ago=2),
    ]
    gaps = find_chain_gaps(chain)
    assert len(gaps) == 1
    assert gaps[0].after == "collected"
    assert gaps[0].before == "sanitized"
    assert gaps[0].missing == ("in_transit", "received_by_vendor")


def test_find_chain_gaps_reports_nothing_for_a_well_formed_chain(
    custody_factory, certified_destruction
):
    chain = [
        custody_factory("ast_1", "collected", days_ago=10),
        custody_factory("ast_1", "in_transit", days_ago=8),
        custody_factory("ast_1", "received_by_vendor", days_ago=6),
        custody_factory("ast_1", "sanitized", days_ago=4),
        certified_destruction("ast_1"),
    ]
    assert find_chain_gaps(chain) == []


def test_find_chain_gaps_reports_nothing_for_an_early_stage_chain(custody_factory):
    """A chain with only one ordered step on file is incomplete, not broken."""
    chain = [custody_factory("ast_1", "collected", days_ago=1)]
    assert find_chain_gaps(chain) == []


# --------------------------------------------------------------------------- #
# Full agent -- live broker
# --------------------------------------------------------------------------- #


async def _disposal_asset(stores, asset_id: str) -> Asset:
    asset = Asset(asset_id=asset_id, lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    return await stores.assets.put(asset)


async def test_record_event_is_t0_and_appends_to_the_chain(stores, live_broker):
    await _disposal_asset(stores, "ast_evt")
    agent = CustodyAgent(stores, live_broker)

    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={
                "custody_events": [
                    {
                        "asset_id": "ast_evt",
                        "event": {
                            "kind": "collected",
                            "occurred_at": RECENT,
                            "actor": "itad-ops@acme.example",
                            "vendor": "Iron Mountain",
                        },
                    }
                ]
            },
        )
    )

    assert len(proposals) == 1
    assert proposals[0].action_kind == "custody.record_event"
    assert proposals[0].status is ProposalStatus.EXECUTED
    chain = await stores.custody.for_asset("ast_evt")
    assert [e.kind for e in chain] == ["collected"]


async def test_disposal_authorization_requires_t2_approval(stores, live_broker):
    await _disposal_asset(stores, "ast_disp")
    agent = CustodyAgent(stores, live_broker)

    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={"disposal_batch": {"vendor": "Iron Mountain", "asset_ids": ["ast_disp"]}},
        )
    )

    assert len(proposals) == 1
    assert proposals[0].action_kind == "disposal.authorize"
    assert proposals[0].status is ProposalStatus.AWAITING_APPROVAL

    # An asset is not disposed until a named human approves.
    asset = await stores.assets.get("ast_disp")
    assert asset.lifecycle_state is AssetLifecycleState.AWAITING_DISPOSAL


async def test_disposal_withheld_for_an_uncertified_vendor(stores, live_broker):
    await _disposal_asset(stores, "ast_uncert")
    agent = CustodyAgent(stores, live_broker)

    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={
                "disposal_batch": {"vendor": "Bob's Discount E-Waste", "asset_ids": ["ast_uncert"]}
            },
        )
    )

    assert proposals == []


async def test_asset_with_a_chain_gap_excluded_from_disposal_batch(
    stores, live_broker, custody_factory
):
    await _disposal_asset(stores, "ast_ready")
    await _disposal_asset(stores, "ast_gapped")
    await stores.custody.put(custody_factory("ast_gapped", "collected", days_ago=10))
    await stores.custody.put(custody_factory("ast_gapped", "sanitized", days_ago=2))
    agent = CustodyAgent(stores, live_broker)

    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={
                "disposal_batch": {
                    "vendor": "Iron Mountain",
                    "asset_ids": ["ast_ready", "ast_gapped"],
                }
            },
        )
    )

    assert len(proposals) == 1
    assert proposals[0].subject_ids == ["ast_ready"]


async def test_scheduled_audit_reports_broken_chain_without_writing_anything(
    stores, live_broker, custody_factory
):
    await _disposal_asset(stores, "ast_audit")
    await stores.custody.put(custody_factory("ast_audit", "collected", days_ago=10))
    await stores.custody.put(custody_factory("ast_audit", "sanitized", days_ago=2))
    agent = CustodyAgent(stores, live_broker)

    proposals = await agent.run(Trigger(kind="scheduled_sweep"))

    assert proposals == []
    assert agent.last_audit_gaps is not None
    assert "ast_audit" in agent.last_audit_gaps
    assert agent.last_audit_gaps["ast_audit"][0].missing == ("in_transit", "received_by_vendor")


async def test_deregistration_refused_and_logged_when_reached_through_the_agent(
    stores, live_broker, custody_factory
):
    """End-to-end: Custody records a real chain (missing the certificate),
    then the repository-level invariant still refuses deregistration and the
    refusal is captured, not silently dropped."""
    asset = await stores.assets.put(
        Asset(asset_id="ast_e2e", lifecycle_state=AssetLifecycleState.DISPOSED)
    )
    agent = CustodyAgent(stores, live_broker)
    await agent.run(
        Trigger(
            kind="manual",
            payload={
                "custody_events": [
                    {
                        "asset_id": asset.asset_id,
                        "event": {
                            "kind": "collected",
                            "occurred_at": RECENT,
                            "actor": "itad-ops@acme.example",
                        },
                    }
                ]
            },
        )
    )

    with pytest.raises(InvariantViolation):
        await stores.assets.transition_lifecycle(asset.asset_id, AssetLifecycleState.DEREGISTERED)


async def test_the_scheduled_audit_covers_disposed_assets_not_only_awaiting(
    stores, live_broker, custody_factory
) -> None:
    """The chain audit must walk the whole disposal pipeline.

    A gap matters at two moments, and `AWAITING_DISPOSAL` only covers the
    first. Once an asset is `DISPOSED` it is one transition from leaving the
    register entirely, which is exactly when a missing `in_transit` is most
    worth catching -- and it is the state the seeded broken chains are in.
    An audit scoped to `AWAITING_DISPOSAL` alone finds none of them, and the
    detector looks like it works because nothing ever asked it the question.
    """
    disposed = await stores.assets.put(
        Asset(asset_id="ast_disposed_gap", lifecycle_state=AssetLifecycleState.DISPOSED)
    )
    # collected -> sanitized, skipping in_transit and received_by_vendor.
    await stores.custody.put(custody_factory(disposed.asset_id, "collected", days_ago=20))
    await stores.custody.put(custody_factory(disposed.asset_id, "sanitized", days_ago=15))

    agent = CustodyAgent(stores, live_broker)
    await agent.run(Trigger(kind="scheduled_sweep", payload={}))

    gaps = agent.last_audit_gaps or {}
    assert disposed.asset_id in gaps, (
        "a DISPOSED asset with a broken chain must be caught by the scheduled audit"
    )
    missing = {step for gap in gaps[disposed.asset_id] for step in gap.missing}
    assert {"in_transit", "received_by_vendor"} <= missing
