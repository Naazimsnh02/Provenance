"""The provenanced fact -- the core primitive of the whole system.

Facts are append-only. Nothing is ever destructively updated: a correction is a
new fact that supersedes an old one, and the old one stays readable. That is
what makes an ELP or a merge decision reconstructable months later, and it is
why ServiceNow can stay the system of record while Provenance still holds the
reasoning.

PRD §4.1.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id, utc_now


class SubjectType(StrEnum):
    ASSET = "asset"
    SOFTWARE_TITLE = "software_title"
    ENTITLEMENT = "entitlement"
    PERSON = "person"
    CONTRACT = "contract"
    SEAT = "seat"
    EVIDENCE_PACK = "evidence_pack"


class SourceSystem(StrEnum):
    INTUNE = "intune"
    JAMF = "jamf"
    ENTRA = "entra"
    SCCM = "sccm"
    LANSWEEPER = "lansweeper"
    SERVICENOW_ASSET = "servicenow_asset"  # alm_asset
    SERVICENOW_CI = "servicenow_ci"  # cmdb_ci
    OKTA = "okta"
    HRIS = "hris"
    PROCUREMENT = "procurement"
    AGENT = "agent"  # asserted by the fleet itself


class ProvenancedFact(BaseModel):
    """Append-only. Never mutated. Corrections supersede."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(default_factory=lambda: new_id("fact"))
    subject_type: SubjectType
    subject_id: str
    attribute: str  # dotted path, e.g. "hardware.serial_number"
    value: Any
    source: SourceSystem
    source_record_id: str | None = None
    observed_at: AwareDatetime  # when the SOURCE saw it, not when we ingested
    ingested_at: AwareDatetime = Field(default_factory=utc_now)
    confidence: float = Field(ge=0.0, le=1.0)
    asserted_by: str | None = None  # "resolver@1.2.0" when agent-asserted
    rationale_id: str | None = None  # -> ledger entry
    superseded_by: str | None = None  # fact_id

    @field_validator("observed_at", "ingested_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @field_validator("attribute")
    @classmethod
    def _non_empty_attribute(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("attribute must be a non-empty dotted path")
        return v

    @property
    def is_current(self) -> bool:
        """A fact is current until something supersedes it."""
        return self.superseded_by is None

    def supersede(self, by_fact_id: str) -> ProvenancedFact:
        """Return a copy marked superseded.

        The caller persists the copy; the original object is not mutated in
        place, because a fact that can be mutated in memory is a fact that will
        eventually be mutated in storage.
        """
        if by_fact_id == self.fact_id:
            raise ValueError("a fact cannot supersede itself")
        return self.model_copy(update={"superseded_by": by_fact_id})
