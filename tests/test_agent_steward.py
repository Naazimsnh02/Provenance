"""Steward acceptance criteria. PRD §6.5.

`dormancy.py` is pure (no store/broker) and tested directly against plain
`Seat`/`UsageSignal` objects. The agent-level tests drive `StewardAgent.run()`
against `live_broker` with `trigger.payload["seats"]` overriding the store
query, the same override pattern Resolver's `trigger.payload["records"]`
uses, so each case is deterministic regardless of what a seed run produced.
"""

from __future__ import annotations

from datetime import timedelta

from provenance.agents.base import Trigger
from provenance.agents.steward.agent import StewardAgent
from provenance.agents.steward.dormancy import dormancy_score
from provenance.ids import utc_now
from provenance.models.people import Person, Seat
from provenance.models.proposals import ProposalStatus
from provenance.models.software import SoftwareTitle
from provenance.models.usage import UsageSignal

NOW = utc_now()


def _seat(**overrides) -> Seat:
    defaults = dict(
        seat_id="sea_1",
        title_id="ttl_1",
        person_id="per_1",
        assigned_at=NOW - timedelta(days=400),
        status="active",
        monthly_cost_usd=25.0,
    )
    defaults.update(overrides)
    return Seat(**defaults)


def _signal(days_ago: int, kind: str = "vendor_usage_api") -> UsageSignal:
    from provenance.models.facts import SourceSystem

    return UsageSignal(
        seat_id="sea_1",
        kind=kind,
        source=SourceSystem.OKTA,
        observed_at=NOW - timedelta(days=days_ago),
    )


# --------------------------------------------------------------------------- #
# Pure dormancy scoring -- no store
# --------------------------------------------------------------------------- #


def test_dormancy_score_high_confidence_with_stale_vendor_signal():
    seat = _seat()
    assessment = dormancy_score(
        seat, [_signal(120)], NOW, min_days_idle=60, min_days_since_assignment_when_signal_less=90
    )
    assert assessment.high_confidence is True
    assert assessment.days_idle >= 60


def test_dormancy_score_low_confidence_with_recent_signal():
    seat = _seat()
    assessment = dormancy_score(
        seat, [_signal(5)], NOW, min_days_idle=60, min_days_since_assignment_when_signal_less=90
    )
    assert assessment.high_confidence is False


def test_dormancy_score_no_signal_and_young_assignment_is_never_high_confidence():
    """PRD §6.5: absence of evidence is not evidence of absence."""
    seat = _seat(assigned_at=NOW - timedelta(days=10))
    assessment = dormancy_score(
        seat, [], NOW, min_days_idle=60, min_days_since_assignment_when_signal_less=90
    )
    assert assessment.high_confidence is False


def test_dormancy_score_no_signal_but_old_assignment_is_high_confidence():
    seat = _seat(assigned_at=NOW - timedelta(days=200))
    assessment = dormancy_score(
        seat, [], NOW, min_days_idle=60, min_days_since_assignment_when_signal_less=90
    )
    assert assessment.high_confidence is True


# --------------------------------------------------------------------------- #
# Agent-level -- through the broker
# --------------------------------------------------------------------------- #


async def test_steward_suspends_a_dormant_seat_with_rollback_window(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Slack", product="Slack", is_commercial=True)
    )
    seat = _seat()
    await stores.seats.put(seat)
    await stores.usage_signals.put(_signal(120))

    agent = StewardAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="scheduled_sweep"))

    assert len(proposals) == 1
    assert proposals[0].action_kind == "saas.seat.suspend"
    assert proposals[0].status == ProposalStatus.AUTO_EXECUTED
    assert proposals[0].grace_deadline is not None

    updated = await stores.seats.get("sea_1")
    assert updated.status == "suspended"


async def test_steward_never_suspends_an_on_leave_employees_seat(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Slack", product="Slack", is_commercial=True)
    )
    await stores.people.put(
        Person(
            person_id="per_1",
            email="onleave@acme.example",
            display_name="On Leave",
            employment_status="on_leave",
            worker_type="employee",
        )
    )
    seat = _seat()
    await stores.seats.put(seat)
    await stores.usage_signals.put(_signal(120))

    agent = StewardAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="scheduled_sweep"))

    assert proposals == []
    assert agent.last_run_stats.guardrail_blocked == 1
    unchanged = await stores.seats.get("sea_1")
    assert unchanged.status == "active"


async def test_steward_never_suspends_a_protected_break_glass_title(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(
            title_id="ttl_1",
            publisher="Acme",
            product="Acme Global Admin Console",
            is_commercial=True,
        )
    )
    seat = _seat()
    await stores.seats.put(seat)
    await stores.usage_signals.put(_signal(120))

    agent = StewardAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="scheduled_sweep"))

    assert proposals == []
    assert agent.last_run_stats.guardrail_blocked == 1


async def test_steward_never_suspends_on_no_signal_within_the_90_day_floor(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Slack", product="Slack", is_commercial=True)
    )
    seat = _seat(assigned_at=NOW - timedelta(days=10), last_active_at=None)
    await stores.seats.put(seat)
    # no usage signal at all

    agent = StewardAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"seats": [seat]}))

    assert proposals == []
    assert agent.last_run_stats.low_confidence_skipped == 1


async def test_steward_batch_cap_defers_the_rest_of_a_run(stores, live_broker):
    from provenance.config import Settings

    seats = []
    for i in range(3):
        seat = _seat(seat_id=f"sea_{i}", person_id=None)
        seats.append(seat)
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Slack", product="Slack", is_commercial=True)
    )
    for seat in seats:
        await stores.usage_signals.put(_signal(120).model_copy(update={"seat_id": seat.seat_id}))

    from provenance.agents.steward.tools import StewardTools

    agent = StewardAgent(stores, live_broker)
    agent._tools = StewardTools(
        stores=stores,
        agent_id=agent.agent_id,
        agent_version=agent.agent_version,
        emit=agent.emit,
        settings=Settings(_env_file=None, steward_max_suspensions_per_run=1),
    )

    proposals = await agent.run(Trigger(kind="manual", payload={"seats": seats}))
    assert len(proposals) == 1
    assert agent.last_run_stats.batch_cap_deferred == 2
