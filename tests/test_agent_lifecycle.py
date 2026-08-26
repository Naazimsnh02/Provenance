"""Lifecycle acceptance criteria. PRD §6.4.

`chase.py::classify_leaver` is pure (no store/broker) and tested directly
against plain `Person` lists. The agent-level tests drive `LifecycleAgent.run()`
against `live_broker` with `trigger.payload["people"]` overriding the store
query, the same override pattern every other built agent's test module uses.
"""

from __future__ import annotations

from datetime import timedelta

from provenance.agents.base import Trigger
from provenance.agents.lifecycle.agent import LifecycleAgent
from provenance.agents.lifecycle.chase import classify_leaver
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.people import Person, Seat

NOW = utc_now()


def _person(**overrides) -> Person:
    defaults = dict(
        person_id="per_1",
        email="a@acme.example",
        display_name="A",
        employment_status="terminated",
        worker_type="employee",
    )
    defaults.update(overrides)
    return Person(**defaults)


# --------------------------------------------------------------------------- #
# Pure classification -- no store
# --------------------------------------------------------------------------- #


def test_classify_leaver_with_no_newer_record_is_genuine_departure():
    leaver = _person(person_id="per_1")
    result = classify_leaver(leaver, [leaver])
    assert result.outcome == "genuine_departure"


def test_classify_leaver_with_a_rehire_pointing_back_holds():
    original = _person(person_id="per_1", worker_type="employee")
    rehire = _person(
        person_id="per_2",
        employment_status="active",
        worker_type="employee",
        rehire_of_person_id="per_1",
    )
    result = classify_leaver(original, [original, rehire])
    assert result.outcome == "rehire_or_conversion"


def test_classify_leaver_contractor_to_fte_conversion_holds():
    contractor = _person(person_id="per_1", worker_type="contractor")
    fte = _person(
        person_id="per_2",
        employment_status="active",
        worker_type="employee",
        rehire_of_person_id="per_1",
    )
    result = classify_leaver(contractor, [contractor, fte])
    assert result.outcome == "rehire_or_conversion"
    assert "converted" in result.reason


def test_classify_leaver_misfiled_transfer_without_override_is_indistinguishable():
    """Documented gap: nothing in the `Person` model links a misfiled
    transfer back to anything, so without the override list it reads as a
    genuine departure -- a known limitation, not a silent one."""
    transfer = _person(person_id="per_1")
    result = classify_leaver(transfer, [transfer])
    assert result.outcome == "genuine_departure"


def test_classify_leaver_misfiled_transfer_with_override_holds():
    transfer = _person(person_id="per_1")
    result = classify_leaver(
        transfer, [transfer], misfiled_transfer_person_ids=frozenset({"per_1"})
    )
    assert result.outcome == "misfiled_transfer"


# --------------------------------------------------------------------------- #
# Agent-level -- through the broker
# --------------------------------------------------------------------------- #


async def test_genuine_leaver_past_30_days_gets_chase_and_writeoff(stores, live_broker):
    person = _person(person_id="per_1", termination_date=NOW - timedelta(days=45))
    asset = Asset(
        asset_id="ast_1",
        assigned_person_id="per_1",
        lifecycle_state=AssetLifecycleState.DEPLOYED,
    )
    seat = Seat(seat_id="sea_1", title_id="ttl_1", person_id="per_1", status="active")
    await stores.assets.put(asset)
    await stores.seats.put(seat)

    agent = LifecycleAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"people": [person]}))

    kinds = {p.action_kind for p in proposals}
    assert "recovery.chase.open" in kinds
    assert "device.wipe" in kinds
    assert "saas.seat.revoke" in kinds
    assert agent.last_run_stats.leavers_genuine == 1


async def test_genuine_leaver_within_30_days_only_gets_chase(stores, live_broker):
    person = _person(person_id="per_1", termination_date=NOW - timedelta(days=5))
    agent = LifecycleAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"people": [person]}))

    kinds = {p.action_kind for p in proposals}
    assert kinds == {"recovery.chase.open"}


async def test_rehire_is_held_not_wiped(stores, live_broker):
    original = _person(
        person_id="per_1", termination_date=NOW - timedelta(days=200), worker_type="employee"
    )
    rehire = _person(
        person_id="per_2",
        employment_status="active",
        worker_type="employee",
        rehire_of_person_id="per_1",
    )
    asset = Asset(
        asset_id="ast_1",
        assigned_person_id="per_1",
        lifecycle_state=AssetLifecycleState.DEPLOYED,
    )
    await stores.assets.put(asset)

    agent = LifecycleAgent(stores, live_broker)
    proposals = await agent.run(
        Trigger(kind="manual", payload={"people": [original, rehire]})
    )

    assert not any(p.action_kind == "device.wipe" for p in proposals)
    assert not any(p.action_kind == "saas.seat.revoke" for p in proposals)
    assert any(h.person_id == "per_1" for h in agent.last_run_holds)
    assert agent.last_run_stats.leavers_held == 1


async def test_joiner_gets_hardware_reserve_then_provisioning_request(stores, live_broker):
    joiner = _person(
        person_id="per_1",
        employment_status="active",
        hire_date=NOW - timedelta(days=3),
        department="Engineering",
    )
    agent = LifecycleAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"people": [joiner]}))

    kinds = [p.action_kind for p in proposals]
    assert kinds == ["hardware.stock.reserve", "provisioning.request.open"]
    assert agent.last_run_stats.joiners_processed == 1


async def test_mover_reuses_stewards_seat_suspend_executor(stores, live_broker):
    mover = _person(person_id="per_1", employment_status="active", worker_type="employee")
    seat = Seat(seat_id="sea_1", title_id="ttl_1", person_id="per_1", status="active")
    await stores.people.put(mover)
    await stores.seats.put(seat)

    agent = LifecycleAgent(stores, live_broker)
    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={
                "people": [mover],
                "movers": [{"person_id": "per_1", "seat_ids_to_drop": ["sea_1"]}],
            },
        )
    )

    suspend = next(p for p in proposals if p.action_kind == "saas.seat.suspend")
    from provenance.models.proposals import ProposalStatus

    assert suspend.status == ProposalStatus.AUTO_EXECUTED
    updated = await stores.seats.get("sea_1")
    assert updated.status == "suspended"
    assert agent.last_run_stats.movers_processed == 1
