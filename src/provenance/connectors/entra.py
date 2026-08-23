"""Entra ID connector -- `GET /devices`. PRD §8.

Hybrid-joined and co-managed devices routinely produce duplicate Entra device
records; the Entra device object and the Intune managedDevice object are
separate objects correlated by `azureADDeviceId` (Entra's own `deviceId`).
This connector does not deduplicate -- that is the Resolver's job, working
from what both connectors write to `source_records`.

**Known correlation gap.** `/devices` does not expose a serial number,
hardware UUID or MAC address -- those live on the Intune `managedDevice`
object, not the Entra device object. `matching.SourceRecord` carries
`azure_ad_device_id` for exactly this join, but
`matching.block_candidates()` (1D, already tested) only blocks on serial,
hardware UUID, MAC and the purchase-date window -- it does not open a block
on `azure_ad_device_id`. Against seeded data every source also carries a
serial, so this never mattered; against live data an Entra record with no
serial anywhere in its cluster will not be blocked with its Intune
counterpart at all. This is a real Phase 2 finding, not a connector bug --
recorded here rather than silently patched into 1D's tested matching code,
and it is exactly the kind of thing `pilot/precision.py` (2G) is meant to
surface against a reviewed sample before anyone tunes around it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from provenance.config import Settings, get_settings
from provenance.connectors.base import RetryPolicy
from provenance.connectors.graph_auth import GRAPH_BASE, GraphTokenCache
from provenance.ids import ensure_utc, utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType


def _parse_graph_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


@dataclass
class EntraConnector:
    source: SourceSystem = field(default=SourceSystem.ENTRA, init=False)
    settings: Settings = field(default_factory=get_settings)
    token_cache: GraphTokenCache | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests (`httpx.MockTransport`); `None` uses the real network."""

    def __post_init__(self) -> None:
        if self.token_cache is None:
            self.token_cache = GraphTokenCache(self.settings)

    def record_id(self, record: dict) -> str:
        return str(record.get("id") or record.get("deviceId"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        token = await self.token_cache.token()
        headers = {"Authorization": f"Bearer {token}"}
        url = f"{GRAPH_BASE}/devices"
        params: dict[str, str] | None = {"$top": "100"}
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            while url:
                response = await self.retry.call(
                    lambda u=url, p=params: client.get(u, params=p, headers=headers)
                )
                response.raise_for_status()
                payload = response.json()
                for record in payload.get("value", []):
                    yield record
                url = payload.get("@odata.nextLink")
                params = None  # nextLink already carries the query string

    def to_device_record(self, record: dict) -> dict | None:
        """Project into the flat shape `matching.SourceRecord.from_payload` reads."""
        device_id = record.get("deviceId")
        if not device_id:
            return None
        last_seen = _parse_graph_time(record.get("approximateLastSignInDateTime")) or utc_now()
        return {
            "hostname": record.get("displayName"),
            "serial_number": None,
            "hardware_uuid": None,
            "azure_ad_device_id": device_id,
            "mac_addresses": [],
            "manufacturer": None,
            "model": None,
            "assigned_user_email": None,
            "cost_center": None,
            "asset_tag": None,
            "purchase_date": None,
            "last_seen_at": last_seen.isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        device_id = record.get("deviceId")
        if not device_id:
            return []
        observed_at = _parse_graph_time(record.get("approximateLastSignInDateTime")) or utc_now()
        facts: list[ProvenancedFact] = []

        def emit(attribute: str, value: object) -> None:
            if value in (None, ""):
                return
            facts.append(
                ProvenancedFact(
                    subject_type=SubjectType.ASSET,
                    subject_id=device_id,
                    attribute=attribute,
                    value=value,
                    source=self.source,
                    source_record_id=record.get("id"),
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("identity.azure_ad_device_id", device_id)
        emit("identity.hostname", record.get("displayName"))
        emit("software.os", record.get("operatingSystem"))
        emit("identity.trust_type", record.get("trustType"))
        return facts


__all__ = ["EntraConnector"]
