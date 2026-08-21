"""Entitlements and the effective license position. PRD §4.4.

Position is specified but NOT built in Phase 1. These models ship anyway,
because the seed data populates them and because the ELP shape is what makes
the `assumptions` rule enforceable rather than aspirational.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from provenance.ids import ensure_utc, new_id, utc_now


class LicenseMetric(StrEnum):
    PER_DEVICE = "per_device"
    NAMED_USER = "named_user"
    CONCURRENT_USER = "concurrent_user"
    PER_CORE = "per_core"
    PER_SOCKET = "per_socket"
    IBM_PVU = "ibm_pvu"
    ORACLE_PROCESSOR = "oracle_processor"
    ORACLE_NUP = "oracle_nup"
    SUBSCRIPTION_SEAT = "subscription_seat"


class Entitlement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entitlement_id: str = Field(default_factory=lambda: new_id("ent"))
    title_id: str
    metric: LicenseMetric
    quantity: float = Field(ge=0.0)
    effective_from: AwareDatetime
    effective_to: AwareDatetime | None = None
    contract_id: str | None = None
    downgrade_rights: bool = False
    upgrade_rights: bool = False
    virtualization_allowed: bool = True
    sub_capacity_eligible: bool = False
    bundled_cal_count: int | None = None
    purchase_order_id: str | None = None

    @field_validator("effective_from", "effective_to")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None

    @model_validator(mode="after")
    def _window_ordered(self) -> Entitlement:
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError("effective_to must be after effective_from")
        return self


class EffectiveLicensePosition(BaseModel):
    """A defensible position for one publisher/title/metric at a point in time.

    `effective_consumption` is metric-aware and is NOT an install count. A PVU
    position counts cores in the eligible cluster; a named-user position counts
    distinct humans. Conflating either with installs is the error this model
    exists to make impossible to express.
    """

    model_config = ConfigDict(extra="forbid")

    elp_id: str = Field(default_factory=lambda: new_id("elp"))
    publisher: str
    title_id: str
    metric: LicenseMetric
    entitled_quantity: float
    effective_consumption: float  # metric-aware, NOT install count
    raw_install_count: int = Field(ge=0)
    position: float  # entitled - effective_consumption
    at: AwareDatetime = Field(default_factory=utc_now)
    assumptions: list[str]  # every PUR / virtualization call made
    evidence_fact_ids: list[str] = []
    coverage_warnings: list[str] = []  # e.g. ILMT coverage gap detected
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @field_validator("assumptions")
    @classmethod
    def _assumptions_required(cls, v: list[str]) -> list[str]:
        """An unexplained number is not audit-defensible.

        PRD §4.4 states Position must never emit an ELP without populating
        `assumptions`. Enforcing it on the model rather than in the agent means
        no code path -- including a future one -- can emit a bare number.
        """
        if not v:
            raise ValueError(
                "EffectiveLicensePosition requires a non-empty assumptions list: "
                "an unexplained position is not audit-defensible"
            )
        return v
