"""Usage signals and dormancy scoring. PRD §6.5.

Signal quality is ranked, not treated equally: a direct vendor usage API
outranks SSO last-login, which outranks OAuth grant activity, which outranks
having no signal at all. A seat backed by no signal is low-confidence
dormant, never high-confidence -- absence of evidence is not evidence of
absence, and `dormancy_score` (in `agents/steward/dormancy.py`) enforces that
distinction in code, not in a prompt.
"""

from __future__ import annotations

from datetime import datetime
from enum import IntEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id
from provenance.models.facts import SourceSystem

SignalKind = Literal["vendor_usage_api", "sso_login", "oauth_grant", "none"]


class SignalQuality(IntEnum):
    """Higher is more trustworthy. PRD §6.5's confidence order."""

    NONE = 0
    OAUTH_GRANT = 1
    SSO_LOGIN = 2
    VENDOR_USAGE_API = 3


_QUALITY_BY_KIND: dict[SignalKind, SignalQuality] = {
    "none": SignalQuality.NONE,
    "oauth_grant": SignalQuality.OAUTH_GRANT,
    "sso_login": SignalQuality.SSO_LOGIN,
    "vendor_usage_api": SignalQuality.VENDOR_USAGE_API,
}


class UsageSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal_id: str = Field(default_factory=lambda: new_id("usg"))
    seat_id: str
    kind: SignalKind
    source: SourceSystem
    observed_at: AwareDatetime
    detail: str | None = None

    @field_validator("observed_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @property
    def quality(self) -> SignalQuality:
        return _QUALITY_BY_KIND[self.kind]


class DormancyAssessment(BaseModel):
    """Returned by `steward/dormancy.py::dormancy_score` -- pure, no store
    access. `high_confidence` gates whether Steward may even consider a T1
    suspension; the guardrails in `steward/tools.py` are a second, independent
    gate on top of this one."""

    model_config = ConfigDict(extra="forbid")

    seat_id: str
    days_idle: float
    signal_quality: SignalQuality
    high_confidence: bool
    reason: str


__all__ = ["DormancyAssessment", "SignalKind", "SignalQuality", "UsageSignal"]
