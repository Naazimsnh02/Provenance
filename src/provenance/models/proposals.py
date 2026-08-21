"""Proposals -- the only thing an agent may produce. PRD §4.5.

No agent writes to an external system. An agent emits a `Proposal`; the
ActionBroker classifies it deterministically and routes it; only an executor in
`broker/executors/` ever touches a target system. That indirection is the
submission's entire claim to novelty, so it is expressed in the type system:
there is no "write" model, only this one.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id, utc_now
from provenance.models.facts import SubjectType


class ProposalStatus(StrEnum):
    PENDING = "pending"
    AUTO_EXECUTED = "auto_executed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    ROLLED_BACK = "rolled_back"
    EXPIRED = "expired"
    REFUSED = "refused"
    FAILED = "failed"
    """An executor raised. NFR §14: failure marks the proposal failed and
    appends a ledger entry -- it is never silently dropped."""


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str  # "fact" | "source_record" | "computation" | "document"
    ref: str
    summary: str
    observed_at: AwareDatetime | None = None

    @field_validator("observed_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(default_factory=lambda: new_id("prp"))
    agent_id: str
    agent_version: str
    action_kind: str  # must exist in risk_policy.yaml
    subject_type: SubjectType
    subject_ids: list[str]
    payload: dict[str, Any] = {}
    evidence: list[Evidence] = []
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str  # natural language, human-readable
    requested_tier: int | None = Field(default=None, ge=0, le=3)
    """Advisory only. The broker decides, and re-derives the tier from the
    policy table without consulting this field."""
    assigned_tier: int | None = Field(default=None, ge=0, le=3)
    status: ProposalStatus = ProposalStatus.PENDING
    created_at: AwareDatetime = Field(default_factory=utc_now)
    grace_deadline: AwareDatetime | None = None
    rollback_token: str | None = None
    approver_principal: str | None = None
    """Written by the API from the authenticated request context ONLY -- never
    from a request body. See PRD §3.3 and §9."""
    decided_at: AwareDatetime | None = None
    ledger_entry_ids: list[str] = []
    objection_registered: bool = False
    objected_by: str | None = None
    failure_reason: str | None = None

    @field_validator("created_at", "grace_deadline", "decided_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None

    @field_validator("subject_ids")
    @classmethod
    def _at_least_one_subject(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("a proposal must name at least one subject")
        return v

    @field_validator("rationale")
    @classmethod
    def _rationale_required(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("a proposal without a rationale is not auditable")
        return v

    @property
    def agent_identity(self) -> str:
        """The proposing identity, as recorded on the ledger and compared
        against `approver_principal` for segregation of duties."""
        return f"{self.agent_id}@{self.agent_version}"

    @property
    def blast_radius(self) -> int:
        return len(self.subject_ids)
