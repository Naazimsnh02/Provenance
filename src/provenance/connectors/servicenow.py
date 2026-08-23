"""ServiceNow connector -- `alm_asset` and `cmdb_ci` via the Table API. PRD §8.

The one connector Phase 2 can actually run live against: `.env` carries a
Personal Developer Instance's credentials (both an OAuth2 client-credentials
app registration and an admin Basic Auth fallback), so `ServiceNowClient` and
the two read connectors below are exercised against a real ServiceNow
instance, not a mock, in `tests/test_connector_servicenow.py`.

Two tables, two connectors, both feeding the Resolver's flat shape:
`cmdb_ci` is closer to a discovered device record (`name`, `serial_number`,
`mac_address`); `alm_asset` is closer to the financial/lifecycle record
(`asset_tag`, `install_status`, `assigned_to`). ServiceNow's own IRE treats
these as effectively one identity space with static source precedence; this
fleet keeps them as two `SourceSystem` values (`servicenow_ci`,
`servicenow_asset`) so a disagreement between them is a Resolver contest, not
silently pre-merged the way ServiceNow's own reconciliation would.

The write-back path (correcting a ServiceNow record with a resolved fact) is
`broker/executors/servicenow.py`, not here -- only `broker/executors/*` may
write to an external system. This module is read-only by construction: it
has no PATCH/POST method at all.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from provenance.config import Settings, get_settings
from provenance.connectors.base import RetryPolicy
from provenance.ids import utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType

_EXPIRY_SKEW_SECONDS = 30.0
_PAGE_SIZE = 100


class ServiceNowAuthError(RuntimeError):
    pass


@dataclass
class ServiceNowAuth:
    """OAuth2 client-credentials when a client id/secret is configured, Basic
    Auth otherwise. A PDI issues both by default; a production instance may
    only have Basic Auth enabled for a service account, which is why this
    does not require the OAuth path."""

    settings: Settings = field(default_factory=get_settings)
    transport: httpx.BaseTransport | None = None
    _token: str | None = field(default=None, init=False, repr=False)
    _expires_at: float = field(default=0.0, init=False, repr=False)

    @property
    def configured(self) -> bool:
        return bool(self.settings.servicenow_instance_url) and (
            bool(self.settings.servicenow_client_id and self.settings.servicenow_client_secret)
            or bool(self.settings.servicenow_username and self.settings.servicenow_password)
        )

    @property
    def uses_oauth(self) -> bool:
        return bool(self.settings.servicenow_client_id and self.settings.servicenow_client_secret)

    async def headers(self) -> dict[str, str]:
        if not self.settings.servicenow_instance_url:
            raise ServiceNowAuthError("SERVICENOW_INSTANCE_URL is not configured")
        if self.uses_oauth:
            token = await self._oauth_token()
            return {"Authorization": f"Bearer {token}"}
        if self.settings.servicenow_username and self.settings.servicenow_password:
            return {}  # httpx.BasicAuth is applied at the client, not via a header here
        raise ServiceNowAuthError(
            "neither SERVICENOW_CLIENT_ID/SECRET nor SERVICENOW_USERNAME/PASSWORD are configured"
        )

    def basic_auth(self) -> httpx.BasicAuth | None:
        if self.uses_oauth:
            return None
        return httpx.BasicAuth(self.settings.servicenow_username, self.settings.servicenow_password)

    async def _oauth_token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - _EXPIRY_SKEW_SECONDS:
            return self._token
        url = f"{self.settings.servicenow_instance_url.rstrip('/')}/oauth_token.do"
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            response = await client.post(
                url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.settings.servicenow_client_id,
                    "client_secret": self.settings.servicenow_client_secret,
                },
            )
        if response.status_code != 200:
            raise ServiceNowAuthError(
                f"ServiceNow OAuth token request failed: {response.status_code} {response.text}"
            )
        payload = response.json()
        self._token = payload["access_token"]
        self._expires_at = time.monotonic() + float(payload.get("expires_in", 1800))
        return self._token


@dataclass
class ServiceNowClient:
    """Thin Table API wrapper both the read connectors and the write-back
    executor share, so the auth path is exercised identically by both."""

    auth: ServiceNowAuth = field(default_factory=ServiceNowAuth)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    transport: httpx.BaseTransport | None = None
    """Injectable for tests (`httpx.MockTransport`); `None` uses the real network."""

    @property
    def base_url(self) -> str:
        return self.auth.settings.servicenow_instance_url.rstrip("/")

    async def _client(self) -> httpx.AsyncClient:
        headers = await self.auth.headers()
        headers["Accept"] = "application/json"
        return httpx.AsyncClient(
            timeout=30.0, headers=headers, auth=self.auth.basic_auth(), transport=self.transport
        )

    async def query(
        self, table: str, fields: list[str] | None = None, limit: int | None = None
    ) -> AsyncIterator[dict]:
        offset = 0
        fetched = 0
        async with await self._client() as client:
            while True:
                params: dict[str, str] = {
                    "sysparm_limit": str(_PAGE_SIZE),
                    "sysparm_offset": str(offset),
                }
                if fields:
                    params["sysparm_fields"] = ",".join(fields)
                url = f"{self.base_url}/api/now/table/{table}"
                response = await self.retry.call(
                    lambda u=url, p=params, c=client: c.get(u, params=p)
                )
                response.raise_for_status()
                rows = response.json().get("result", [])
                for row in rows:
                    yield row
                    fetched += 1
                    if limit is not None and fetched >= limit:
                        return
                if len(rows) < _PAGE_SIZE:
                    return
                offset += _PAGE_SIZE

    async def get_record(self, table: str, sys_id: str, fields: list[str] | None = None) -> dict:
        params = {"sysparm_fields": ",".join(fields)} if fields else {}
        async with await self._client() as client:
            url = f"{self.base_url}/api/now/table/{table}/{sys_id}"
            response = await self.retry.call(lambda: client.get(url, params=params))
            response.raise_for_status()
            return response.json().get("result", {})

    async def patch_record(self, table: str, sys_id: str, fields: dict[str, str]) -> dict:
        async with await self._client() as client:
            url = f"{self.base_url}/api/now/table/{table}/{sys_id}"
            response = await self.retry.call(lambda: client.patch(url, json=fields))
            response.raise_for_status()
            return response.json().get("result", {})


def _ref_value(value: object) -> str | None:
    """ServiceNow reference fields come back as `{"value": sys_id, "link": ...}`
    unless `sysparm_display_value` is requested; handle both shapes."""
    if isinstance(value, dict):
        return value.get("value") or None
    return str(value) if value else None


@dataclass
class ServiceNowCiConnector:
    """`cmdb_ci` -- closer to a discovered device record."""

    source: SourceSystem = field(default=SourceSystem.SERVICENOW_CI, init=False)
    client: ServiceNowClient = field(default_factory=ServiceNowClient)
    _fields = (
        "sys_id", "name", "serial_number", "asset_tag", "mac_address", "manufacturer", "model_id",
    )

    def record_id(self, record: dict) -> str:
        return str(record.get("sys_id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        async for row in self.client.query("cmdb_ci", fields=list(self._fields)):
            yield row

    def to_device_record(self, record: dict) -> dict | None:
        serial = record.get("serial_number")
        if not serial and not record.get("name"):
            return None
        macs = [record["mac_address"]] if record.get("mac_address") else []
        return {
            "hostname": record.get("name"),
            "serial_number": serial or None,
            "hardware_uuid": None,
            "mac_addresses": macs,
            "manufacturer": _ref_value(record.get("manufacturer")),
            "model": _ref_value(record.get("model_id")),
            "assigned_user_email": None,
            "cost_center": None,
            "asset_tag": record.get("asset_tag"),
            "purchase_date": None,
            "last_seen_at": utc_now().isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        sys_id = record.get("sys_id")
        if not sys_id:
            return []
        observed_at = utc_now()
        facts: list[ProvenancedFact] = []

        def emit(attribute: str, value: object) -> None:
            if value in (None, ""):
                return
            facts.append(
                ProvenancedFact(
                    subject_type=SubjectType.ASSET,
                    subject_id=str(sys_id),
                    attribute=attribute,
                    value=value,
                    source=self.source,
                    source_record_id=str(sys_id),
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("hardware.serial_number", record.get("serial_number"))
        emit("identity.hostname", record.get("name"))
        emit("hardware.asset_tag", record.get("asset_tag"))
        return facts


@dataclass
class ServiceNowAssetConnector:
    """`alm_asset` -- closer to the financial/lifecycle record."""

    source: SourceSystem = field(default=SourceSystem.SERVICENOW_ASSET, init=False)
    client: ServiceNowClient = field(default_factory=ServiceNowClient)
    _fields = ("sys_id", "serial_number", "asset_tag", "install_status", "assigned_to")

    def record_id(self, record: dict) -> str:
        return str(record.get("sys_id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        async for row in self.client.query("alm_asset", fields=list(self._fields)):
            yield row

    def to_device_record(self, record: dict) -> dict | None:
        serial = record.get("serial_number")
        if not serial and not record.get("asset_tag"):
            return None
        return {
            "hostname": None,
            "serial_number": serial or None,
            "hardware_uuid": None,
            "mac_addresses": [],
            "manufacturer": None,
            "model": None,
            "assigned_user_email": None,
            "cost_center": None,
            "asset_tag": record.get("asset_tag"),
            "purchase_date": None,
            "last_seen_at": utc_now().isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        sys_id = record.get("sys_id")
        if not sys_id:
            return []
        observed_at = utc_now()
        facts: list[ProvenancedFact] = []

        def emit(attribute: str, value: object) -> None:
            if value in (None, ""):
                return
            facts.append(
                ProvenancedFact(
                    subject_type=SubjectType.ASSET,
                    subject_id=str(sys_id),
                    attribute=attribute,
                    value=value,
                    source=self.source,
                    source_record_id=str(sys_id),
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("hardware.serial_number", record.get("serial_number"))
        emit("hardware.asset_tag", record.get("asset_tag"))
        emit("lifecycle.install_status", record.get("install_status"))
        emit("lifecycle.assigned_to", _ref_value(record.get("assigned_to")))
        return facts


__all__ = [
    "ServiceNowAssetConnector",
    "ServiceNowAuth",
    "ServiceNowAuthError",
    "ServiceNowCiConnector",
    "ServiceNowClient",
]
