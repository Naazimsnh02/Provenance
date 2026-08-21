"""The Decision Ledger. Write-once. PRD §4.5.

Every executed action must be reconstructable from the ledger alone (NFR §14).
That is why `before_state`/`after_state` and the reasoning trace live here and
not in application logs: logs are retention-bounded debug telemetry, the ledger
is the audit deliverable.

The repository for this model exposes `append()` and nothing else, and the
Firestore rules deny `update` and `delete` on the collection for every
principal including service accounts. Both, not either -- a rule without a
matching interface invites a caller to reach around it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id, utc_now
from provenance.models.proposals import Evidence


class LedgerOutcome(StrEnum):
    PROPOSED = "proposed"
    EXECUTED = "executed"
    APPROVED = "approved"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"
    REFUSED = "refused"
    SETTLED = "settled"
    """A T1 action whose grace window closed with no objection."""
    FAILED = "failed"
    SCREENED = "screened"
    """A Model Armor verdict. Screening decisions are ledger entries too."""


def evidence_hash(evidence: list[Evidence]) -> str:
    """sha256 over the canonicalised evidence list.

    Canonical form is sorted-key JSON with UTC ISO-8601 timestamps, so the same
    evidence hashes identically regardless of field ordering or the process that
    produced it. This is what lets an auditor prove that the evidence attached to
    a decision is the evidence that was actually weighed.
    """
    canonical = [
        {
            "kind": item.kind,
            "ref": item.ref,
            "summary": item.summary,
            "observed_at": item.observed_at.isoformat() if item.observed_at else None,
        }
        for item in evidence
    ]
    canonical.sort(key=lambda d: (d["kind"], d["ref"], d["summary"]))
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class LedgerEntry(BaseModel):
    """Write-once. The repository exposes append() and nothing else."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entry_id: str = Field(default_factory=lambda: new_id("led"))
    ts: AwareDatetime = Field(default_factory=utc_now)
    proposal_id: str
    agent_id: str
    agent_version: str
    action_kind: str
    tier: int = Field(ge=0, le=3)
    outcome: LedgerOutcome
    actor: str  # agent identity, or human principal
    evidence_hash: str  # sha256 of canonicalised evidence list
    reasoning_trace: str
    otel_trace_id: str | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    reversible_until: AwareDatetime | None = None

    @field_validator("ts", "reversible_until")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None
