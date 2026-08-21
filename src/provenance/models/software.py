"""Software identity: the raw install as discovered, and the title it maps to.

PRD §4.3. The gap between these two models is the Normalizer's whole job --
the bucket ServiceNow commits no timeline to.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from provenance.ids import ensure_utc, new_id
from provenance.models.entitlements import LicenseMetric
from provenance.models.facts import SourceSystem

NormalizationStatus = Literal["unrecognized", "partial", "normalized"]


class RawInstall(BaseModel):
    """One discovered installation, exactly as the source reported it."""

    model_config = ConfigDict(extra="forbid")

    raw_install_id: str = Field(default_factory=lambda: new_id("rin"))
    device_source_id: str
    source: SourceSystem
    raw_name: str  # "Microsoft Office 16.0.1234"
    raw_publisher: str | None = None
    raw_version: str | None = None
    install_path: str | None = None
    observed_at: AwareDatetime
    normalized_title_id: str | None = None
    normalization_status: NormalizationStatus = "unrecognized"

    @field_validator("observed_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)


class SoftwareTitle(BaseModel):
    """A normalized software identity.

    `is_commercial=False` marks OS components, drivers, runtimes and freeware --
    the things that must be excluded from entitlement scope rather than counted
    into a shortfall.
    """

    model_config = ConfigDict(extra="forbid")

    title_id: str = Field(default_factory=lambda: new_id("ttl"))
    publisher: str
    product: str
    edition: str | None = None
    version_family: str | None = None
    is_commercial: bool = True
    license_metric: LicenseMetric | None = None
    aliases: list[str] = []
    mapping_rationale_id: str | None = None
    mapping_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
