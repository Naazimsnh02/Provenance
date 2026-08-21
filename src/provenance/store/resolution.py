"""Fact resolution -- how Provenance decides what an attribute currently is.

    score = confidence * source_weight[source] * 0.5 ** (age_days / half_life_days)

This is the deliberate departure from ServiceNow's Identification and
Reconciliation Engine, which settles source conflicts by static numeric
precedence regardless of recency or plausibility (PRD §4.1). Here precedence is
one term of three: a high-precedence source that last saw a device 400 days ago
loses to a lower-precedence source that saw it this morning, which is exactly
the ghost-asset case.

All three terms are code. Nothing here consults a model.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from provenance.config import SourceWeights, get_source_weights
from provenance.ids import age_days, utc_now
from provenance.models.facts import ProvenancedFact


def recency_decay(
    observed_at: datetime, half_life_days: float, now: datetime | None = None
) -> float:
    """`0.5 ** (age_days / half_life_days)`. Halves every `half_life_days`."""
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    return 0.5 ** (age_days(observed_at, now) / half_life_days)


def fact_score(
    fact: ProvenancedFact,
    weights: SourceWeights | None = None,
    now: datetime | None = None,
) -> float:
    """Resolution score for a single fact. Higher wins."""
    weights = weights or get_source_weights()
    half_life = weights.half_life_for(fact.subject_type)
    return fact.confidence * weights.weight_for(fact.source) * recency_decay(
        fact.observed_at, half_life, now
    )


def resolve_attribute(
    facts: Iterable[ProvenancedFact],
    attribute: str | None = None,
    weights: SourceWeights | None = None,
    now: datetime | None = None,
) -> ProvenancedFact | None:
    """The current fact for an attribute: the highest-scoring non-superseded one.

    Superseded facts are excluded but never deleted -- they remain readable, and
    a correction that turns out to be wrong is itself reconstructable.

    Ties break on `observed_at` then `fact_id`, so resolution is deterministic
    and two replicas cannot disagree about what the current value is.
    """
    candidates = [
        f
        for f in facts
        if f.is_current and (attribute is None or f.attribute == attribute)
    ]
    if not candidates:
        return None
    # One reference instant for the whole comparison. Letting each fact read the
    # clock separately makes two equally-aged facts score microseconds apart, so
    # the winner would depend on iteration order -- and two replicas resolving
    # the same attribute could disagree about the current value.
    reference = now or utc_now()
    return max(
        candidates,
        key=lambda f: (fact_score(f, weights, reference), f.observed_at, f.fact_id),
    )


def resolve_all(
    facts: Iterable[ProvenancedFact],
    weights: SourceWeights | None = None,
    now: datetime | None = None,
) -> dict[str, ProvenancedFact]:
    """Resolve every attribute present in `facts`, keyed by attribute path."""
    reference = now or utc_now()
    grouped: dict[str, list[ProvenancedFact]] = {}
    for fact in facts:
        grouped.setdefault(fact.attribute, []).append(fact)
    resolved: dict[str, ProvenancedFact] = {}
    for attribute, group in grouped.items():
        winner = resolve_attribute(group, attribute, weights, reference)
        if winner is not None:
            resolved[attribute] = winner
    return resolved
