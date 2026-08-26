"""The Steward agent's tool surface. PRD §6.5.

Every guardrail PRD §6.5 says "must be code, not prompt" lives in
`eligible_for_suspension`, ahead of any proposal being built:

- never suspend a seat held by a person in a protected employment status
  (`config/protected_titles.yaml`'s `protected_employment_statuses` --
  on_leave, pre_start)
- never suspend a protected/break-glass title (`ProtectedTitles.is_protected`)
- never suspend on a low-confidence dormancy assessment (no usage signal, or
  a seat younger than the configured floor)

None of these are advisory. A seat that fails any of them never reaches
`emit()` -- there is no proposal for a human to override, because PRD §6.5
treats "should Steward even consider this seat" as a deterministic question,
not a judgment call. The batch cap (`settings.steward_max_suspensions_per_run`)
is enforced by the agent's `run()` loop, since it is a property of the sweep
as a whole rather than of any one seat.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from provenance.agents.steward.dormancy import dormancy_score
from provenance.config import ProtectedTitles, Settings, get_protected_titles, get_settings
from provenance.ids import utc_now
from provenance.models.facts import SubjectType
from provenance.models.people import Person, Seat
from provenance.models.proposals import Evidence, Proposal
from provenance.models.usage import DormancyAssessment, UsageSignal
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]


@dataclass
class StewardTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn
    settings: Settings = field(default_factory=get_settings)
    protected_titles: ProtectedTitles = field(default_factory=get_protected_titles)

    # -- read tools -----------------------------------------------------------

    async def get_dormant_seats(
        self, min_days_idle: int | None = None, limit: int = 200
    ) -> list[Seat]:
        """Active seats either idle past the floor or never observed active at
        all. Two separate queries because a Firestore-style filter cannot
        express "idle >= N days OR never active" in one pass; the never-active
        set is exactly where the no-signal guardrail matters most."""
        threshold = (
            min_days_idle if min_days_idle is not None else self.settings.steward_min_days_idle
        )
        cutoff = utc_now() - timedelta(days=threshold)
        idle_seats = await self.stores.seats.active_idle_since(cutoff, limit=limit)
        all_active = await self.stores.seats.query(
            filters=[("status", "==", "active")], limit=limit
        )
        never_active = [s for s in all_active if s.last_active_at is None]
        combined = {s.seat_id: s for s in [*idle_seats, *never_active]}
        return list(combined.values())[:limit]

    async def get_usage_signals(self, seat_id: str) -> list[UsageSignal]:
        return await self.stores.usage_signals.for_seat(seat_id)

    async def get_person_context(self, person_id: str | None) -> Person | None:
        return await self.stores.people.get(person_id) if person_id else None

    # -- guardrails -------------------------------------------------------------

    def assess(self, seat: Seat, signals: list[UsageSignal], now: datetime) -> DormancyAssessment:
        return dormancy_score(
            seat,
            signals,
            now,
            min_days_idle=self.settings.steward_min_days_idle,
            min_days_since_assignment_when_signal_less=(
                self.protected_titles.min_days_since_assignment_when_signal_less
            ),
        )

    def eligible_for_suspension(
        self,
        seat: Seat,
        person: Person | None,
        assessment: DormancyAssessment,
        product: str | None = None,
    ) -> tuple[bool, str]:
        if seat.status != "active":
            return False, f"seat is already {seat.status}"
        if not assessment.high_confidence:
            return False, f"dormancy assessment is low-confidence: {assessment.reason}"
        if self.protected_titles.is_protected(seat.title_id, product):
            return False, f"title {seat.title_id} is protected (break-glass/PAM)"
        if (
            person is not None
            and person.employment_status in self.protected_titles.protected_employment_statuses
        ):
            return False, f"person is {person.employment_status}, a protected employment status"
        return True, "eligible"

    # -- write tools ------------------------------------------------------------

    async def propose_seat_suspend(
        self, seat: Seat, assessment: DormancyAssessment, grace_hours: int
    ) -> Proposal:
        from provenance.agents.steward.prompts import suspension_rationale

        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="saas.seat.suspend",
            subject_type=SubjectType.SEAT,
            subject_ids=[seat.seat_id],
            payload={"seat_id": seat.seat_id, "monthly_cost_usd": seat.monthly_cost_usd},
            evidence=[
                Evidence(
                    kind="computation",
                    ref=f"steward.dormancy_score:{seat.seat_id}",
                    summary=assessment.reason,
                )
            ],
            confidence=0.9,
            rationale=suspension_rationale(seat.seat_id, assessment, grace_hours),
        )
        return await self.emit(proposal)

    async def propose_license_reclaim(
        self, seat: Seat, monthly_cost_usd: float, rationale: str
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="license.reclaim_paid",
            subject_type=SubjectType.SEAT,
            subject_ids=[seat.seat_id],
            payload={"seat_id": seat.seat_id, "monthly_cost_usd": monthly_cost_usd},
            evidence=[],
            confidence=0.85,
            rationale=rationale,
        )
        return await self.emit(proposal)


__all__ = ["EmitFn", "StewardTools"]
