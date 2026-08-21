"""People and seats. PRD §4.6.

Lifecycle and Steward are specified but NOT built in Phase 1. These models ship
now because the seed data populates them, and because the rehire and
contractor-to-FTE cases are what make the fleet's *refusals* demonstrable in
the demo.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id
from provenance.models.facts import SourceSystem

EmploymentStatus = Literal["active", "terminated", "on_leave", "pre_start"]
WorkerType = Literal["employee", "contractor", "intern"]
SeatStatus = Literal["active", "suspended", "revoked"]


class Person(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person_id: str = Field(default_factory=lambda: new_id("per"))
    email: str
    display_name: str
    employment_status: EmploymentStatus
    worker_type: WorkerType
    manager_id: str | None = None
    department: str | None = None
    cost_center: str | None = None
    hire_date: AwareDatetime | None = None
    termination_date: AwareDatetime | None = None
    rehire_of_person_id: str | None = None  # critical for Lifecycle exception handling

    @field_validator("hire_date", "termination_date")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class Seat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seat_id: str = Field(default_factory=lambda: new_id("sea"))
    title_id: str
    person_id: str | None = None
    assigned_at: AwareDatetime | None = None
    last_active_at: AwareDatetime | None = None
    activity_source: SourceSystem | None = None
    monthly_cost_usd: float | None = None
    status: SeatStatus = "active"

    @field_validator("assigned_at", "last_active_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None
