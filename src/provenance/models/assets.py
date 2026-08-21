"""Asset and its lifecycle state machine. PRD §4.2."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id
from provenance.models.facts import SourceSystem


class AssetLifecycleState(StrEnum):
    ORDERED = "ordered"
    RECEIVED = "received"
    IN_STOCK = "in_stock"
    DEPLOYED = "deployed"
    IN_REPAIR = "in_repair"
    RECOVERY_PENDING = "recovery_pending"
    RETIRED = "retired"
    AWAITING_DISPOSAL = "awaiting_disposal"
    DISPOSED = "disposed"
    DEREGISTERED = "deregistered"


class Asset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: str = Field(default_factory=lambda: new_id("ast"))  # Provenance-native ULID
    asset_tag: str | None = None
    serial_number: str | None = None
    hardware_uuid: str | None = None
    mac_addresses: list[str] = []
    hostnames: list[str] = []
    manufacturer: str | None = None
    model: str | None = None
    lifecycle_state: AssetLifecycleState
    assigned_person_id: str | None = None
    cost_center: str | None = None
    purchase_order_id: str | None = None
    servicenow_asset_sys_id: str | None = None  # alm_asset
    servicenow_ci_sys_id: str | None = None  # cmdb_ci
    source_record_ids: dict[SourceSystem, str] = {}
    identity_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    identity_contested: bool = False
    last_seen_at: AwareDatetime | None = None

    @field_validator("last_seen_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None

    @field_validator("mac_addresses")
    @classmethod
    def _normalize_macs(cls, v: list[str]) -> list[str]:
        """MACs arrive in four punctuations across four sources.

        Normalising at the model boundary means the Resolver's MAC-overlap term
        compares like with like without every call site remembering to strip
        separators.
        """
        seen: list[str] = []
        for mac in v:
            cleaned = mac.replace(":", "").replace("-", "").replace(".", "").strip().upper()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
        return seen
