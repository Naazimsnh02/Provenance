"""Contracts. PRD §4.6.

Renewal is specified but NOT built in Phase 1. Note the one rule that holds
regardless: `contract.sign` is T3 permanently. Provenance drafts and
recommends; it never signs, varies, or commits to anything contractual.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from provenance.ids import ensure_utc, new_id


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_id: str = Field(default_factory=lambda: new_id("con"))
    vendor: str
    title_ids: list[str] = []
    start_date: AwareDatetime
    end_date: AwareDatetime
    auto_renews: bool = False
    notice_period_days: int = Field(default=0, ge=0)
    annual_value_usd: float = Field(ge=0.0)
    seat_count: int | None = None
    document_refs: list[str] = []

    @field_validator("start_date", "end_date")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @model_validator(mode="after")
    def _term_ordered(self) -> Contract:
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self

    @property
    def decision_window_opens_at(self) -> datetime:
        """`end_date - notice_period_days - 30` (PRD §6.6).

        Exposed on the model so the contract calendar scan and any future
        Renewal implementation cannot drift apart on the arithmetic.
        """
        return self.end_date - timedelta(days=self.notice_period_days + 30)
