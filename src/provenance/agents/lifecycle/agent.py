"""The Lifecycle agent. PRD §6.4.

`run()` reads `trigger.payload`:

- `people` (optional override, like every other agent's `records`/`seats`/
  `contracts` override) -- a list of `Person`/dicts; skips the store query,
  and is also what `classify_leaver` uses as its `all_people` universe (a
  rehire is only detectable against the set of records being reasoned about,
  so an override list must include both halves of a rehire pair to exercise
  that path).
- `movers` (optional) -- `[{"person_id": ..., "seat_ids_to_drop": [...]}]`.
  There is no seeded "department changed" signal in `Person` (no history),
  so mover detection is not automatic in this build; a real HRIS delta feed
  would populate this instead of a human/test supplying it directly.
- `misfiled_transfer_person_ids` (optional) -- see `chase.py`'s docstring on
  why this is the only way that judgment case is demonstrable at all.
- `now` (optional override for tests).

**The chase schedule is proposed once, not re-driven day by day.** A real
deployment would have a scheduler advancing a chase's state machine; this
sweep-based agent instead proposes the full `CHASE_SCHEDULE` as one
`recovery.chase.open` (T1) the first time a leaver is classified as a genuine
departure, and separately proposes the day-30 write-off
(`device.wipe`/`saas.seat.revoke`, T2) once `age_days(termination_date) >=
WRITE_OFF_DAY` and the person still holds the asset/seat -- an honest
simplification for a demo agent with no daily trigger behind it, not a claim
that days 3/7/14 fire real notifications.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.lifecycle.chase import WRITE_OFF_DAY, classify_leaver
from provenance.agents.lifecycle.tools import HoldResult, LifecycleTools
from provenance.ids import age_days, utc_now
from provenance.models.people import Person
from provenance.models.proposals import Proposal
from provenance.store import Stores


@dataclass
class FunnelStats:
    people_scanned: int = 0
    leavers_genuine: int = 0
    leavers_held: int = 0
    joiners_processed: int = 0
    movers_processed: int = 0
    proposals_emitted: int = 0


class LifecycleAgent(BaseAgent):
    agent_id = "lifecycle"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = LifecycleTools(
            stores=self.stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None
        self.last_run_holds: list[HoldResult] = []

    async def run(self, trigger: Trigger) -> list[Proposal]:
        stats = FunnelStats()
        self.last_run_holds = []
        now = trigger.payload.get("now") or utc_now()
        misfiled = frozenset(trigger.payload.get("misfiled_transfer_person_ids") or [])

        raw_people = trigger.payload.get("people")
        if raw_people is not None:
            people = [p if isinstance(p, Person) else Person.model_validate(p) for p in raw_people]
        else:
            people = await self.stores.people.all(limit=None)
        stats.people_scanned = len(people)

        proposals: list[Proposal] = []

        terminated = [p for p in people if p.employment_status == "terminated"]
        for person in terminated:
            classification = classify_leaver(person, people, misfiled)
            if classification.outcome != "genuine_departure":
                stats.leavers_held += 1
                self.last_run_holds.append(
                    self._tools.hold_with_reason(
                        person.person_id, classification.outcome, classification.reason
                    )
                )
                continue

            stats.leavers_genuine += 1
            chase_proposal = await self._tools.propose_recovery_chase(
                person, classification.reason
            )
            proposals.append(chase_proposal)
            stats.proposals_emitted += 1

            if person.termination_date is None:
                continue
            elapsed = age_days(person.termination_date, now)
            if elapsed < WRITE_OFF_DAY:
                continue

            for asset in await self._tools.get_assigned_assets(person.person_id):
                proposals.append(await self._tools.propose_device_wipe(person, asset, elapsed))
                stats.proposals_emitted += 1
            for seat in await self._tools.get_assigned_seats(person.person_id):
                if seat.status == "active":
                    proposals.append(
                        await self._tools.propose_seat_revoke(person, seat, elapsed)
                    )
                    stats.proposals_emitted += 1

        joiners = [
            p
            for p in people
            if p.employment_status == "active"
            and p.hire_date is not None
            and age_days(p.hire_date, now) <= 14
        ]
        for person in joiners:
            if await self._tools.get_assigned_assets(person.person_id):
                continue  # already provisioned; not a fresh joiner
            stats.joiners_processed += 1
            bundle = self._tools.get_role_bundle(person.department)
            proposals.append(await self._tools.propose_hardware_reserve(person, bundle))
            stats.proposals_emitted += 1
            proposals.append(await self._tools.propose_provisioning_request(person, bundle))
            stats.proposals_emitted += 1

        for mover in trigger.payload.get("movers", []):
            person = await self._tools.get_person(mover["person_id"])
            if person is None:
                continue
            stats.movers_processed += 1
            for seat_id in mover.get("seat_ids_to_drop", []):
                seat = next(
                    (s for s in await self._tools.get_assigned_seats(person.person_id)
                     if s.seat_id == seat_id),
                    None,
                )
                if seat is None:
                    continue
                proposals.append(
                    await self._tools.propose_seat_suspend(
                        person,
                        seat,
                        f"{person.person_id} moved off a role that used seat {seat_id}; "
                        "suspending with a grace window, never revoking on a mover directly",
                    )
                )
                stats.proposals_emitted += 1
            new_department = mover.get("new_department")
            if new_department:
                bundle = self._tools.get_role_bundle(new_department)
                proposals.append(await self._tools.propose_provisioning_request(person, bundle))
                stats.proposals_emitted += 1

        self.last_run_stats = stats
        return proposals


__all__ = ["FunnelStats", "LifecycleAgent"]
