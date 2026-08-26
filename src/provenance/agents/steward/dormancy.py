"""Dormancy scoring, over an already-fetched seat and its signal history.
PRD §6.5.

Pure: no store access. `StewardTools.get_dormant_seats`/`get_usage_signals`
do the fetching; this module only reasons over what is already in hand, so
it -- and its tests -- never need stores/broker/settings wiring, the same
split `resolver/matching.py` and `custody/invariants.py` use.

`days_idle` and `signal_quality` are derived from `UsageSignal` history, not
`Seat.last_active_at` directly -- the seat field is only a coarse pre-filter
the store query uses to shortlist candidates; the actual confidence call is
made here, against the ranked signal evidence.
"""

from __future__ import annotations

from datetime import datetime

from provenance.ids import age_days
from provenance.models.people import Seat
from provenance.models.usage import DormancyAssessment, SignalQuality, UsageSignal


def dormancy_score(
    seat: Seat,
    signals: list[UsageSignal],
    now: datetime,
    min_days_idle: int,
    min_days_since_assignment_when_signal_less: int,
) -> DormancyAssessment:
    """PRD §6.5: "Returns days_idle, signal_quality, and a confidence. A seat
    with NO usage signal available is low-confidence dormant, not
    high-confidence dormant -- absence of evidence is not evidence of
    absence."
    """
    real_signals = [s for s in signals if s.quality > SignalQuality.NONE]

    if not real_signals:
        days_since_assignment = (
            age_days(seat.assigned_at, now) if seat.assigned_at is not None else 0.0
        )
        high_confidence = days_since_assignment >= min_days_since_assignment_when_signal_less
        reason = (
            f"no usage signal available; {days_since_assignment:.0f} days since assignment "
            + (
                f">= the {min_days_since_assignment_when_signal_less}-day floor"
                if high_confidence
                else f"below the {min_days_since_assignment_when_signal_less}-day floor for a "
                "signal-less seat"
            )
        )
        return DormancyAssessment(
            seat_id=seat.seat_id,
            days_idle=days_since_assignment,
            signal_quality=SignalQuality.NONE,
            high_confidence=high_confidence,
            reason=reason,
        )

    best = max(real_signals, key=lambda s: (s.quality, s.observed_at))
    days_idle = age_days(best.observed_at, now)
    high_confidence = days_idle >= min_days_idle
    reason = f"last activity via {best.kind} {days_idle:.0f} days ago" + (
        "" if high_confidence else f" (below the {min_days_idle}-day idle floor)"
    )
    return DormancyAssessment(
        seat_id=seat.seat_id,
        days_idle=days_idle,
        signal_quality=best.quality,
        high_confidence=high_confidence,
        reason=reason,
    )


__all__ = ["dormancy_score"]
