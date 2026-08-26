"""Steward has no LLM stage. Dormancy is scored deterministically
(`dormancy.py`) and every guardrail is code (`tools.py::eligible_for_suspension`)
per PRD §6.5's "must be code, not prompt." This module holds the natural-
language rationale text so `agent.py` stays free of string formatting.
"""

from __future__ import annotations

from provenance.models.usage import DormancyAssessment


def suspension_rationale(seat_id: str, assessment: DormancyAssessment, grace_hours: int) -> str:
    return (
        f"seat {seat_id} idle {assessment.days_idle:.0f} days ({assessment.reason}); "
        f"suspending with a {grace_hours}h rollback window rather than a survey-and-wait cycle"
    )


__all__ = ["suspension_rationale"]
