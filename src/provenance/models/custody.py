"""Chain of custody for disposal. PRD §4.6 and §6.7.

Assets go dark in the ITAM system the moment they are flagged for disposal --
every source in the research independently identified this hand-off as an
industry gap. The custody chain is how Provenance keeps them visible, and the
`destruction_certified` event with a `certificate_ref` is the thing the
deregistration invariant looks for.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id

CustodyEventKind = Literal[
    "collected",
    "in_transit",
    "received_by_vendor",
    "sanitized",
    "destruction_certified",
    "resold",
    "recycled",
]

#: The order a well-formed chain moves through. `find_chain_gaps()` (Phase 1F)
#: reads this to spot e.g. a missing `in_transit` between collection and
#: vendor receipt.
CUSTODY_CHAIN_ORDER: tuple[CustodyEventKind, ...] = (
    "collected",
    "in_transit",
    "received_by_vendor",
    "sanitized",
    "destruction_certified",
)


class SanitizationMethod(StrEnum):
    """NIST SP 800-88 media sanitization categories."""

    CLEAR = "clear"
    PURGE = "purge"
    DESTROY = "destroy"


class VendorCertification(StrEnum):
    """Recognised ITAD certification schemes."""

    R2V3 = "r2v3"
    E_STEWARDS = "e_stewards"
    NAID_AAA = "naid_aaa"


class CustodyEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: new_id("cus"))
    asset_id: str
    kind: CustodyEventKind
    occurred_at: AwareDatetime
    actor: str
    vendor: str | None = None
    sanitization_method: SanitizationMethod | None = None  # NIST SP 800-88
    certificate_ref: str | None = None
    recovered_value_usd: float | None = None
    weight_kg: float | None = None  # sustainability reporting

    @field_validator("occurred_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @property
    def certifies_destruction(self) -> bool:
        """The single condition the deregistration invariant turns on."""
        return self.kind == "destruction_certified" and bool(self.certificate_ref)
