"""Leaver classification and the recovery-chase schedule. PRD §6.4.

Both pure -- no store access -- mirroring `steward/dormancy.py`'s split, so
the judgment call at the center of Lifecycle (is this a genuine departure, or
one of the cases that must hold?) is testable against plain `Person` lists.

`classify_leaver` covers three of PRD §6.4's four named exception cases from
one detection signal: `Person.rehire_of_person_id`. A rehire and a
contractor-to-FTE conversion are structurally identical in this codebase's
seed data and model -- both are a `terminated` person with a newer `active`
record whose `rehire_of_person_id` points back at them. There is no field
that would let code tell them apart, so `classify_leaver` does not pretend
to; both land on `rehire_or_conversion` and both hold.

The fourth case -- an internal transfer misfiled as a termination -- has NO
queryable signal in the current data model at all: nothing links the
misfiled record to anything else, unlike a rehire. `classify_leaver` cannot
detect it and does not try to fake detection against data that does not
exist. `misfiled_transfer_person_ids` is the honest way to make the case
demonstrable anyway: an explicit override a human (or, eventually, a real
HRIS sync surfacing a department/cost-center trail) populates. Without it, a
misfiled transfer is indistinguishable from a genuine leaver and Lifecycle
would proceed to chase it -- a documented limitation, not a silent gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from provenance.models.people import Person

LeaverOutcome = Literal["genuine_departure", "rehire_or_conversion", "misfiled_transfer"]


@dataclass(frozen=True)
class LeaverClassification:
    outcome: LeaverOutcome
    reason: str


def classify_leaver(
    person: Person,
    all_people: list[Person],
    misfiled_transfer_person_ids: frozenset[str] = frozenset(),
) -> LeaverClassification:
    if person.person_id in misfiled_transfer_person_ids:
        return LeaverClassification(
            outcome="misfiled_transfer",
            reason=f"{person.person_id} is flagged as a misfiled internal transfer, "
            "not an exit -- routed to the mover path instead of a chase",
        )

    newer_record = next(
        (p for p in all_people if p.rehire_of_person_id == person.person_id), None
    )
    if newer_record is not None:
        if person.worker_type != newer_record.worker_type:
            reason = (
                f"{person.person_id} ({person.worker_type}) was converted to "
                f"{newer_record.person_id} ({newer_record.worker_type}) -- "
                "propose reassignment, not recovery/revocation"
            )
        else:
            reason = (
                f"{person.person_id} was rehired as {newer_record.person_id} -- "
                "holding rather than chasing equipment from someone who still works here"
            )
        return LeaverClassification(outcome="rehire_or_conversion", reason=reason)

    return LeaverClassification(
        outcome="genuine_departure",
        reason=f"{person.person_id} has no newer record referencing it; proceeding to chase",
    )


@dataclass(frozen=True)
class ChaseStep:
    day: int
    kind: str
    description: str


#: PRD §6.4's literal schedule (targets the 71%-never-returned-equipment
#: stat, ~17% worse for remote workers). Days 0/3/7/14 are notification and
#: escalation only; day 30 is the point a T2 write-off (device.wipe /
#: saas.seat.revoke) becomes proposable if the asset/seat is still held.
CHASE_SCHEDULE: tuple[ChaseStep, ...] = (
    ChaseStep(0, "notify_employee_and_manager", "notify employee and manager"),
    ChaseStep(3, "reminder", "reminder with return logistics"),
    ChaseStep(7, "escalate_manager", "escalate to manager"),
    ChaseStep(14, "escalate_hr", "escalate to HR with payroll-deduction reference"),
    ChaseStep(30, "propose_write_off", "propose write-off (device.wipe / saas.seat.revoke)"),
)

WRITE_OFF_DAY = 30


__all__ = [
    "CHASE_SCHEDULE",
    "WRITE_OFF_DAY",
    "ChaseStep",
    "LeaverClassification",
    "LeaverOutcome",
    "classify_leaver",
]
