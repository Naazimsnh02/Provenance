"""Jamf connector -- `computers-inventory`. PRD §8.

Authenticates with OAuth2 client-credentials (an API Role + API Client),
never Basic Auth: Jamf disabled Basic Auth on the Classic API as of Jamf Pro
11.5.0, and client-credentials has been the supported path on both the
Classic and Jamf Pro APIs since 10.49.0.

Two connectors sharing one token cache, same split as Intune: device
identity (`JamfDeviceConnector`, `section=GENERAL,HARDWARE,USER_AND_LOCATION`)
feeds the Resolver; installed applications
(`JamfAppConnector`, `section=APPLICATIONS`) feed the Normalizer.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from provenance.config import Settings, get_settings
from provenance.connectors.base import RetryPolicy
from provenance.ids import ensure_utc, utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.software import RawInstall

_EXPIRY_SKEW_SECONDS = 30.0
_PAGE_SIZE = 100


class JamfAuthError(RuntimeError):
    pass


@dataclass
class JamfTokenCache:
    settings: Settings = field(default_factory=get_settings)
    transport: httpx.BaseTransport | None = None
    _token: str | None = field(default=None, init=False, repr=False)
    _expires_at: float = field(default=0.0, init=False, repr=False)

    async def token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - _EXPIRY_SKEW_SECONDS:
            return self._token
        if not (
            self.settings.jamf_base_url
            and self.settings.jamf_client_id
            and self.settings.jamf_client_secret
        ):
            raise JamfAuthError(
                "JAMF_BASE_URL/JAMF_CLIENT_ID/JAMF_CLIENT_SECRET are not configured"
            )
        url = f"{self.settings.jamf_base_url.rstrip('/')}/api/oauth/token"
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            response = await client.post(
                url,
                data={
                    "client_id": self.settings.jamf_client_id,
                    "client_secret": self.settings.jamf_client_secret,
                    "grant_type": "client_credentials",
                },
            )
        if response.status_code != 200:
            raise JamfAuthError(
                f"Jamf token request failed: {response.status_code} {response.text}"
            )
        payload = response.json()
        self._token = payload["access_token"]
        self._expires_at = time.monotonic() + float(payload.get("expires_in", 1800))
        return self._token


def _parse_epoch_millis(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return ensure_utc(datetime.fromtimestamp(int(value) / 1000, tz=UTC))
    except (TypeError, ValueError, OSError):
        return None


@dataclass
class JamfDeviceConnector:
    source: SourceSystem = field(default=SourceSystem.JAMF, init=False)
    settings: Settings = field(default_factory=get_settings)
    token_cache: JamfTokenCache | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests and demo mode; `None` uses the real network."""

    def __post_init__(self) -> None:
        if self.token_cache is None:
            self.token_cache = JamfTokenCache(self.settings)

    def record_id(self, record: dict) -> str:
        return str(record.get("id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        token = await self.token_cache.token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        base = self.settings.jamf_base_url.rstrip("/")
        url = f"{base}/api/v1/computers-inventory"
        page = 0
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            while True:
                params = {
                    "section": "GENERAL,HARDWARE,USER_AND_LOCATION",
                    "page": str(page),
                    "page-size": str(_PAGE_SIZE),
                }
                response = await self.retry.call(
                    lambda p=params: client.get(url, params=p, headers=headers)
                )
                response.raise_for_status()
                payload = response.json()
                results = payload.get("results", [])
                for record in results:
                    yield record
                if len(results) < _PAGE_SIZE:
                    return
                page += 1

    def to_device_record(self, record: dict) -> dict | None:
        general = record.get("general") or {}
        hardware = record.get("hardware") or {}
        user_loc = record.get("userAndLocation") or {}
        serial = hardware.get("serialNumber")
        udid = record.get("udid")
        if not serial and not udid:
            return None
        macs = [m for m in (hardware.get("macAddress"), hardware.get("altMacAddress")) if m]
        last_seen = _parse_epoch_millis(general.get("lastContactTime")) or utc_now()
        return {
            "hostname": general.get("name"),
            "serial_number": serial,
            "hardware_uuid": udid,
            "mac_addresses": macs,
            "manufacturer": "Apple",
            "model": hardware.get("model"),
            "assigned_user_email": user_loc.get("email"),
            "cost_center": user_loc.get("departmentId"),
            "asset_tag": general.get("assetTag"),
            "purchase_date": None,
            "last_seen_at": last_seen.isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        device_id = record.get("id")
        if not device_id:
            return []
        general = record.get("general") or {}
        hardware = record.get("hardware") or {}
        observed_at = _parse_epoch_millis(general.get("lastContactTime")) or utc_now()
        facts: list[ProvenancedFact] = []

        def emit(attribute: str, value: object) -> None:
            if value in (None, ""):
                return
            facts.append(
                ProvenancedFact(
                    subject_type=SubjectType.ASSET,
                    subject_id=str(device_id),
                    attribute=attribute,
                    value=value,
                    source=self.source,
                    source_record_id=str(device_id),
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("hardware.serial_number", hardware.get("serialNumber"))
        emit("hardware.udid", record.get("udid"))
        emit("hardware.model", hardware.get("model"))
        emit("software.os_version", (record.get("operatingSystem") or {}).get("version"))
        return facts


@dataclass
class JamfAppConnector:
    source: SourceSystem = field(default=SourceSystem.JAMF, init=False)
    settings: Settings = field(default_factory=get_settings)
    token_cache: JamfTokenCache | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests and demo mode; `None` uses the real network."""

    def __post_init__(self) -> None:
        if self.token_cache is None:
            self.token_cache = JamfTokenCache(self.settings)

    def record_id(self, record: dict) -> str:
        """`apps:` -- distinct from `JamfDeviceConnector.record_id()`.

        Both connectors page the same `computers-inventory` endpoint keyed by
        the same Jamf computer id, just with a different `section`. Without
        this prefix, ingesting apps after devices for the same computer would
        silently overwrite the device connector's flat `source_records` row
        (`to_device_record`'s projection) with this connector's raw payload
        (it has no `to_device_record`) -- the same collision
        `SccmSoftwareConnector.record_id()` already avoids by namespacing on
        `resource_id:product_name`.
        """
        return f"apps:{record.get('id')}"

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        token = await self.token_cache.token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        base = self.settings.jamf_base_url.rstrip("/")
        url = f"{base}/api/v1/computers-inventory"
        page = 0
        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            while True:
                params = {
                    "section": "GENERAL,APPLICATIONS",
                    "page": str(page),
                    "page-size": str(_PAGE_SIZE),
                }
                response = await self.retry.call(
                    lambda p=params: client.get(url, params=p, headers=headers)
                )
                response.raise_for_status()
                payload = response.json()
                results = payload.get("results", [])
                for record in results:
                    yield record
                if len(results) < _PAGE_SIZE:
                    return
                page += 1

    def to_raw_installs(self, record: dict) -> list[RawInstall]:
        device_id = record.get("id")
        apps = (record.get("applications") or []) if isinstance(record, dict) else []
        if not device_id or not apps:
            return []
        now = utc_now()
        return [
            RawInstall(
                device_source_id=str(device_id),
                source=self.source,
                raw_name=app.get("name", ""),
                raw_version=app.get("version"),
                install_path=app.get("path"),
                observed_at=now,
            )
            for app in apps
            if app.get("name")
        ]

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        return []  # installs go through `to_raw_installs`; no per-app fact yet


__all__ = ["JamfAppConnector", "JamfAuthError", "JamfDeviceConnector", "JamfTokenCache"]
