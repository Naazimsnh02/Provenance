"""Evidence packs. PRD §6.8.

Attestor assembles; it never submits. Assembly is `evidence.assemble` (T0) and
reads only the ledger, which is already populated by every other agent's
proposals -- unlike Position/Steward/Renewal/Lifecycle, Attestor has no data-
gap dependency on a connector or seed source that doesn't exist yet.
`audit.response.submit` is T3 and permanently refused; no model exists for it
because there is nothing for Attestor to construct on that path.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id, utc_now


class PackType(StrEnum):
    ELP_PUBLISHER = "elp_publisher"
    ISO27001_A59 = "iso27001_a5_9"
    SOX_SOD = "sox_sod"
    CHAIN_OF_CUSTODY = "chain_of_custody"
    EXCEPTION_NARRATIVE = "exception_narrative"
    RECONCILIATION_SUMMARY = "reconciliation_summary"


class EvidencePack(BaseModel):
    """Assembled once from the ledger and whatever `scope` names -- never a
    fresh assertion of its own. Every finding cites a `ledger_entry_id`, so a
    reviewer can walk from a claim in the pack back to the proposal that made
    it and the evidence that proposal itself cited."""

    model_config = ConfigDict(extra="forbid")

    pack_id: str = Field(default_factory=lambda: new_id("pak"))
    pack_type: PackType
    scope: dict[str, Any] = {}
    generated_at: AwareDatetime = Field(default_factory=utc_now)
    ledger_entry_ids: list[str] = []
    summary: str
    findings: list[str] = []

    @field_validator("generated_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @field_validator("summary")
    @classmethod
    def _summary_required(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("an evidence pack without a summary is not reviewable")
        return v


__all__ = ["EvidencePack", "PackType"]
