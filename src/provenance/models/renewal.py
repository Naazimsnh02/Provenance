"""Renewal's own models. PRD §6.6.

`UtilisationSummary` and `Recommendation` are Renewal's evidence: a dollar
delta with no utilisation ratio or ELP position behind it is not
defensible, the same rule Position's `assumptions` and Attestor's
`findings` already enforce for their own outputs.

`NegotiationMemory` is the Memory Bank PRD §6.6 asks for -- "what a vendor
already offered and what was refused must never be re-litigated." It is
keyed by vendor, not by a ULID, so `store/repositories.py` gives it a small
standalone repository rather than the generic `Repository[ModelT]`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id, utc_now


class UtilisationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_id: str
    seats_entitled: int = Field(ge=0)
    seats_active: int = Field(ge=0)
    seats_dormant: int = Field(ge=0)
    at: AwareDatetime = Field(default_factory=utc_now)

    @field_validator("at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @property
    def utilisation_ratio(self) -> float:
        if self.seats_entitled == 0:
            return 0.0
        return self.seats_active / self.seats_entitled


RecommendationOutcome = Literal[
    "renew_as_is", "reduce_seats", "increase_seats", "renegotiate", "consolidate", "cancel"
]


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_id: str
    outcome: RecommendationOutcome
    delta_usd: float
    rationale: str
    at: AwareDatetime = Field(default_factory=utc_now)

    @field_validator("at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @field_validator("rationale")
    @classmethod
    def _rationale_required(cls, v: str) -> str:
        """A renewal recommendation without a rationale is not defensible,
        mirroring `EffectiveLicensePosition.assumptions`'s non-empty rule."""
        if not v.strip():
            raise ValueError(
                "Recommendation requires a non-empty rationale: a renewal "
                "recommendation without one is not defensible"
            )
        return v


class NegotiationEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: new_id("neg"))
    vendor: str
    occurred_at: AwareDatetime = Field(default_factory=utc_now)
    summary: str
    offered_terms: str | None = None
    refused: bool = False

    @field_validator("occurred_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)


class NegotiationMemory(BaseModel):
    """Per-vendor Memory Bank. Keyed by `vendor`, not a ULID."""

    model_config = ConfigDict(extra="forbid")

    vendor: str
    events: list[NegotiationEvent] = []

    def has_refused(self, term_substring: str) -> bool:
        """Whether the vendor has already refused a term matching this
        substring -- the code behind "never re-litigate a point the vendor
        already refused" (PRD §6.6)."""
        needle = term_substring.lower()
        return any(
            e.refused and e.offered_terms is not None and needle in e.offered_terms.lower()
            for e in self.events
        )


__all__ = [
    "NegotiationEvent",
    "NegotiationMemory",
    "Recommendation",
    "RecommendationOutcome",
    "UtilisationSummary",
]
