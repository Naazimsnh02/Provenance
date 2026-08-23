"""SCCM connector -- `v_GS_*` SQL views. PRD §8.

The odd one out among Phase 2 connectors: every other source is a REST API,
this one is a read-only account against the site database. `pyodbc` is not a
core dependency (`pyproject.toml`'s `connectors` extra) because most
deployments of this repo will never touch SCCM and should not need an ODBC
driver installed to run `make test`. Import is deferred into `fetch()` so
importing this module never requires the extra -- only calling it does.

`pyodbc` is synchronous; every query runs inside `asyncio.to_thread` so it
does not block the event loop the other connectors share.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

from provenance.config import Settings, get_settings
from provenance.ids import utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.software import RawInstall

_DEVICE_QUERY = """
SELECT
    sys.ResourceID          AS resource_id,
    sys.Name0                AS hostname,
    bios.SerialNumber0       AS serial_number,
    cs.Manufacturer0         AS manufacturer,
    cs.Model0                AS model,
    nic.MACAddress0          AS mac_address
FROM v_R_System sys
LEFT JOIN v_GS_PC_BIOS bios ON sys.ResourceID = bios.ResourceID
LEFT JOIN v_GS_COMPUTER_SYSTEM cs ON sys.ResourceID = cs.ResourceID
LEFT JOIN v_GS_NETWORK_ADAPTER_CONFIGURATION nic
    ON sys.ResourceID = nic.ResourceID AND nic.IPEnabled0 = 1
"""

_SOFTWARE_QUERY = """
SELECT
    ResourceID    AS resource_id,
    ProductName0  AS product_name,
    ProductVersion0 AS product_version,
    Publisher0    AS publisher
FROM v_GS_INSTALLED_SOFTWARE
"""


class SccmDriverMissingError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "pyodbc is not installed; run `pip install -e '.[connectors]'` to query SCCM"
        )


class SccmConnectionError(RuntimeError):
    pass


def _connect(connection_string: str):
    try:
        import pyodbc
    except ImportError as exc:
        raise SccmDriverMissingError from exc
    try:
        return pyodbc.connect(connection_string, timeout=15)
    except Exception as exc:  # noqa: BLE001 - surfaced as a connector-specific error
        raise SccmConnectionError(f"could not connect to the SCCM site database: {exc}") from exc


def _run_query(connection_string: str, query: str) -> list[dict]:
    conn = _connect(connection_string)
    try:
        cursor = conn.cursor()
        cursor.execute(query)
        columns = [col[0] for col in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    finally:
        conn.close()


@dataclass
class SccmDeviceConnector:
    source: SourceSystem = field(default=SourceSystem.SCCM, init=False)
    settings: Settings = field(default_factory=get_settings)
    rows: list[dict] | None = None
    """Injectable for tests and demo mode: when set, `fetch()` yields these
    rows directly and never touches pyodbc or a connection string at all."""

    def record_id(self, record: dict) -> str:
        return str(record.get("resource_id"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        if self.rows is not None:
            for row in self.rows:
                yield row
            return

        import asyncio

        if not self.settings.sccm_connection_string:
            raise SccmConnectionError("SCCM_CONNECTION_STRING is not configured")
        rows = await asyncio.to_thread(
            _run_query, self.settings.sccm_connection_string, _DEVICE_QUERY
        )
        for row in rows:
            yield row

    def to_device_record(self, record: dict) -> dict | None:
        if not record.get("serial_number") and not record.get("hostname"):
            return None
        macs = [record["mac_address"]] if record.get("mac_address") else []
        return {
            "hostname": record.get("hostname"),
            "serial_number": record.get("serial_number"),
            "hardware_uuid": None,
            "mac_addresses": macs,
            "manufacturer": record.get("manufacturer"),
            "model": record.get("model"),
            "assigned_user_email": None,
            "cost_center": None,
            "asset_tag": None,
            "purchase_date": None,
            "last_seen_at": utc_now().isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        resource_id = record.get("resource_id")
        if not resource_id:
            return []
        observed_at = utc_now()
        facts: list[ProvenancedFact] = []

        def emit(attribute: str, value: object) -> None:
            if value in (None, ""):
                return
            facts.append(
                ProvenancedFact(
                    subject_type=SubjectType.ASSET,
                    subject_id=str(resource_id),
                    attribute=attribute,
                    value=value,
                    source=self.source,
                    source_record_id=str(resource_id),
                    observed_at=observed_at,
                    confidence=1.0,
                )
            )

        emit("hardware.serial_number", record.get("serial_number"))
        emit("hardware.manufacturer", record.get("manufacturer"))
        emit("hardware.model", record.get("model"))
        return facts


@dataclass
class SccmSoftwareConnector:
    source: SourceSystem = field(default=SourceSystem.SCCM, init=False)
    settings: Settings = field(default_factory=get_settings)
    rows: list[dict] | None = None
    """Injectable for tests and demo mode; see `SccmDeviceConnector.rows`."""

    def record_id(self, record: dict) -> str:
        return f"{record.get('resource_id')}:{record.get('product_name')}"

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        if self.rows is not None:
            for row in self.rows:
                yield row
            return

        import asyncio

        if not self.settings.sccm_connection_string:
            raise SccmConnectionError("SCCM_CONNECTION_STRING is not configured")
        rows = await asyncio.to_thread(
            _run_query, self.settings.sccm_connection_string, _SOFTWARE_QUERY
        )
        for row in rows:
            yield row

    def to_raw_installs(self, record: dict) -> list[RawInstall]:
        resource_id = record.get("resource_id")
        name = record.get("product_name")
        if not resource_id or not name:
            return []
        return [
            RawInstall(
                device_source_id=str(resource_id),
                source=self.source,
                raw_name=name,
                raw_publisher=record.get("publisher"),
                raw_version=record.get("product_version"),
                observed_at=utc_now(),
            )
        ]

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        return []


__all__ = [
    "SccmConnectionError",
    "SccmDeviceConnector",
    "SccmDriverMissingError",
    "SccmSoftwareConnector",
]
