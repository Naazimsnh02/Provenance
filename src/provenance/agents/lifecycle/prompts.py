"""Lifecycle has no LLM stage. The one judgment call -- how to classify a
leaver -- is deterministic code (`chase.py::classify_leaver`), per this
codebase's "deterministic first" convention; there is no other reasoning step
in scope here. This module holds rationale-string builders so `agent.py`
stays free of string formatting.
"""

from __future__ import annotations

from provenance.agents.lifecycle.chase import CHASE_SCHEDULE
from provenance.models.people import Person


def chase_rationale(person: Person, reason: str) -> str:
    steps = ", ".join(f"day {s.day} {s.kind}" for s in CHASE_SCHEDULE)
    return f"{reason}; schedule: {steps}"


def write_off_rationale(person: Person, days_since_termination: float, kind: str) -> str:
    return (
        f"{person.person_id} terminated {days_since_termination:.0f} days ago, past the "
        f"{CHASE_SCHEDULE[-1].day}-day write-off point with no return; proposing {kind}"
    )


def hold_rationale(reason: str) -> str:
    return reason


def joiner_rationale(person: Person, role: str) -> str:
    return f"{person.person_id} ({role}) joined; provisioning the standard bundle"


__all__ = ["chase_rationale", "hold_rationale", "joiner_rationale", "write_off_rationale"]
