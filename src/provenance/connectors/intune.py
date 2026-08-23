"""Intune connectors -- `managedDevices` (device identity) and `detectedApps`
(software installs). PRD §8.

Two separate connectors, both `source = SourceSystem.INTUNE`, because they
feed two different repositories: `IntuneDeviceConnector` projects into the
flat shape the Resolver reads from `source_records`; `IntuneAppConnector`
projects into `RawInstall` rows the Normalizer reads from `raw_installs`.
Splitting them means a device-only sweep does not pay for the app listing's
`$expand`, and vice versa.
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
from provenance.models.software import RawInstall


def _parse_graph_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _macs(record: dict) -> list[str]:
    return [
        mac
        for mac in (record.get("wiFiMacAddress"), record.get("ethernetMacAddress"))
        if mac
    ]


@dataclass
class IntuneDeviceConnector:
    """`GET /deviceManagement/managedDevices`."""

    source: SourceSystem = field(default=SourceSystem.INTUNE, init=False)
    settings: Settings = field(default_factory=get_settings)
    token_cache: GraphTokenCache | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests and demo mode; `None` uses the real network."""

    def __post_init__(self) -> None:
        if self.token_cache is None:
            self.token_cache = GraphTokenCache(self.settings)

    def record_id(self, record: dict) -> str:
        return str(record.get("id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        token = await self.token_cache.token()
        headers = {"Authorization": f"Bearer {token}"}
        url = f"{GRAPH_BASE}/deviceManagement/managedDevices"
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
                params = None

    def to_device_record(self, record: dict) -> dict | None:
        serial = record.get("serialNumber")
        if not serial and not record.get("azureADDeviceId"):
            return None  # nothing to key an asset on at all
        last_seen = _parse_graph_time(record.get("lastSyncDateTime")) or utc_now()
        return {
            "hostname": record.get("deviceName"),
            "serial_number": serial,
            "hardware_uuid": None,
            "azure_ad_device_id": record.get("azureADDeviceId"),
            "mac_addresses": _macs(record),
            "manufacturer": record.get("manufacturer"),
            "model": record.get("model"),
            "assigned_user_email": record.get("userPrincipalName"),
            "cost_center": None,
            "asset_tag": None,
            "purchase_date": None,
            "last_seen_at": last_seen.isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        device_id = record.get("id")
        if not device_id:
            return []
        observed_at = _parse_graph_time(record.get("lastSyncDateTime")) or utc_now()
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
                    source_record_id=device_id,
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("hardware.serial_number", record.get("serialNumber"))
        emit("identity.azure_ad_device_id", record.get("azureADDeviceId"))
        emit("hardware.manufacturer", record.get("manufacturer"))
        emit("hardware.model", record.get("model"))
        emit("identity.owner_type", record.get("managedDeviceOwnerType"))
        return facts


@dataclass
class IntuneAppConnector:
    """`GET /deviceManagement/detectedApps` for `RawInstall` rows.

    Requests `$expand=managedDevices` so device correlation comes back inline
    instead of one extra Graph call per app -- Graph honours `$expand` on
    `detectedApps` for exactly this. Where a tenant does not return the
    expansion, `to_raw_installs()` still emits nothing rather than guessing a
    device, since a `RawInstall` with no `device_source_id` is not
    reconstructable evidence.
    """

    source: SourceSystem = field(default=SourceSystem.INTUNE, init=False)
    settings: Settings = field(default_factory=get_settings)
    token_cache: GraphTokenCache | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests and demo mode; `None` uses the real network."""

    def __post_init__(self) -> None:
        if self.token_cache is None:
            self.token_cache = GraphTokenCache(self.settings)

    def record_id(self, record: dict) -> str:
        return str(record.get("id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        token = await self.token_cache.token()
        headers = {"Authorization": f"Bearer {token}"}
        url = f"{GRAPH_BASE}/deviceManagement/detectedApps"
        params: dict[str, str] | None = {"$top": "100", "$expand": "managedDevices"}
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
                params = None

    def to_raw_installs(self, record: dict) -> list[RawInstall]:
        display_name = record.get("displayName")
        if not display_name:
            return []
        now = utc_now()
        installs: list[RawInstall] = []
        for device in record.get("managedDevices") or []:
            device_id = device.get("id") or device.get("deviceId")
            if not device_id:
                continue
            installs.append(
                RawInstall(
                    device_source_id=str(device_id),
                    source=self.source,
                    raw_name=display_name,
                    raw_publisher=record.get("publisher"),
                    raw_version=record.get("version"),
                    observed_at=now,
                )
            )
        return installs

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        app_id = record.get("id")
        display_name = record.get("displayName")
        if not app_id or not display_name:
            return []
        return [
            ProvenancedFact(
                subject_type=SubjectType.SOFTWARE_TITLE,
                subject_id=app_id,
                attribute="software.display_name",
                value=display_name,
                source=self.source,
                source_record_id=app_id,
                observed_at=utc_now(),
                confidence=1.0,
            )
        ]


__all__ = ["IntuneAppConnector", "IntuneDeviceConnector"]
