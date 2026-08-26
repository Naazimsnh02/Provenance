"""The Steward agent. PRD §6.5.

`run()` reads `trigger.payload`:

- `seats` (optional) -- a manual/test override list of `Seat` (or dicts);
  skips the store query so tests can drive a known seat set, the same
  pattern Resolver's `trigger.payload["records"]` uses.
- `min_days_idle` (optional) -- overrides `settings.steward_min_days_idle`
  for one sweep.

Every dormant seat is assessed (`dormancy.py`, pure) and gated through
`StewardTools.eligible_for_suspension` (code, not prompt) before a proposal
is ever built. The batch cap (`settings.steward_max_suspensions_per_run`) is
a property of the sweep as a whole, not of any one seat, so it is enforced
here rather than in the guardrail function.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.steward.tools import StewardTools
from provenance.config import get_risk_policy
from provenance.ids import utc_now
from provenance.models.people import Seat
from provenance.models.proposals import Proposal
from provenance.store import Stores


@dataclass
class FunnelStats:
    seats_scanned: int = 0
    high_confidence_dormant: int = 0
    low_confidence_skipped: int = 0
    guardrail_blocked: int = 0
    batch_cap_deferred: int = 0
    proposals_emitted: int = 0


class StewardAgent(BaseAgent):
    agent_id = "steward"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = StewardTools(
            stores=self.stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None

    async def run(self, trigger: Trigger) -> list[Proposal]:
        stats = FunnelStats()
        now = utc_now()

        raw_seats = trigger.payload.get("seats")
        if raw_seats is not None:
            seats = [s if isinstance(s, Seat) else Seat.model_validate(s) for s in raw_seats]
        else:
            seats = await self._tools.get_dormant_seats(
                min_days_idle=trigger.payload.get("min_days_idle")
            )
        stats.seats_scanned = len(seats)

        max_per_run = self._tools.settings.steward_max_suspensions_per_run
        grace_hours = get_risk_policy().grace_hours(
            "saas.seat.suspend", self._tools.settings.default_grace_hours
        )
        proposals: list[Proposal] = []

        for seat in seats:
            signals = await self._tools.get_usage_signals(seat.seat_id)
            assessment = self._tools.assess(seat, signals, now)
            if not assessment.high_confidence:
                stats.low_confidence_skipped += 1
                continue
            stats.high_confidence_dormant += 1

            person = await self._tools.get_person_context(seat.person_id)
            title = await self.stores.titles.get(seat.title_id)
            eligible, _reason = self._tools.eligible_for_suspension(
                seat, person, assessment, product=title.product if title else None
            )
            if not eligible:
                stats.guardrail_blocked += 1
                continue

            if len(proposals) >= max_per_run:
                stats.batch_cap_deferred += 1
                continue

            proposal = await self._tools.propose_seat_suspend(seat, assessment, grace_hours)
            proposals.append(proposal)
            stats.proposals_emitted += 1

        self.last_run_stats = stats
        return proposals


__all__ = ["FunnelStats", "StewardAgent"]
