"""Phase 2: the shared `ingest()` pipeline. Exercises the contract every
connector in `connectors/` is written against, with a fake connector so the
test has no network dependency."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

from provenance.connectors.base import RetryPolicy, ingest
from provenance.ids import utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.software import RawInstall


@dataclass
class FakeDeviceConnector:
    """A minimal device connector: two clean records, one record with
    nothing to key an asset on (dropped), and a `to_facts` count to verify
    against."""

    source: SourceSystem = SourceSystem.INTUNE
    records: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.records:
            self.records = [
                {"id": "dev-1", "serial_number": "SN001", "hostname": "host-1"},
                {"id": "dev-2", "serial_number": "SN002", "hostname": "host-2"},
                {"id": "dev-3", "serial_number": None, "hostname": None},  # unkeyable
            ]

    def record_id(self, record: dict) -> str:
        return str(record["id"])

    async def fetch(self, since: datetime | None) -> AsyncIterator[dict]:
        for r in self.records:
            yield r

    def to_device_record(self, record: dict) -> dict | None:
        if not record.get("serial_number"):
            return None
        return {
            "hostname": record["hostname"],
            "serial_number": record["serial_number"],
            "hardware_uuid": None,
            "mac_addresses": [],
            "manufacturer": None,
            "model": None,
            "assigned_user_email": None,
            "cost_center": None,
            "asset_tag": None,
            "purchase_date": None,
            "last_seen_at": utc_now().isoformat(),
        }

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        if not record.get("serial_number"):
            return []
        return [
            ProvenancedFact(
                subject_type=SubjectType.ASSET,
                subject_id=record["id"],
                attribute="hardware.serial_number",
                value=record["serial_number"],
                source=self.source,
                observed_at=utc_now(),
                confidence=1.0,
            )
        ]


@dataclass
class FakeSoftwareConnector:
    source: SourceSystem = SourceSystem.INTUNE

    def record_id(self, record: dict) -> str:
        return str(record["id"])

    async def fetch(self, since: datetime | None) -> AsyncIterator[dict]:
        yield {"id": "app-1", "device_id": "dev-1", "name": "Acrobat Reader"}

    def to_raw_installs(self, record: dict) -> list[RawInstall]:
        return [
            RawInstall(
                device_source_id=record["device_id"],
                source=self.source,
                raw_name=record["name"],
                observed_at=utc_now(),
            )
        ]

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        return []


async def test_ingest_persists_projected_device_record_not_raw_payload(stores) -> None:
    """`ingest()` must write `to_device_record()`'s output to `source_records`,
    not the connector's raw record -- that projection is what lets the
    already-tested Resolver read live data with zero changes."""
    connector = FakeDeviceConnector()
    stats = await ingest(connector, stores)

    assert stats.fetched == 3
    assert stats.device_records == 2  # the unkeyable third record is skipped
    assert stats.facts == 2

    persisted = await stores.source_records.get(SourceSystem.INTUNE, "dev-1")
    assert persisted["serial_number"] == "SN001"
    assert persisted["hostname"] == "host-1"
    assert "id" not in persisted  # the raw vendor shape, not the projection


async def test_ingest_records_a_source_record_even_for_the_unkeyable_row(stores) -> None:
    """A record `to_device_record` refuses to project is still evidence -- it
    is persisted as the raw payload rather than silently dropped."""
    connector = FakeDeviceConnector()
    await ingest(connector, stores)

    raw = await stores.source_records.get(SourceSystem.INTUNE, "dev-3")
    assert raw == {"id": "dev-3", "serial_number": None, "hostname": None}


async def test_ingest_projects_raw_installs(stores) -> None:
    stats = await ingest(FakeSoftwareConnector(), stores)
    assert stats.raw_installs == 1

    installs = await stores.raw_installs.all()
    assert installs[0].raw_name == "Acrobat Reader"
    assert installs[0].device_source_id == "dev-1"


async def test_ingest_counts_errors_without_aborting_the_sweep(stores) -> None:
    @dataclass
    class FlakyConnector:
        source: SourceSystem = SourceSystem.JAMF

        async def fetch(self, since):
            yield {"id": "ok-1", "serial_number": "SN010"}
            yield {"id": "bad-1"}  # triggers to_device_record raising below
            yield {"id": "ok-2", "serial_number": "SN011"}

        def to_device_record(self, record: dict) -> dict | None:
            if record["id"] == "bad-1":
                raise ValueError("boom")
            return {
                "hostname": None,
                "serial_number": record["serial_number"],
                "hardware_uuid": None,
                "mac_addresses": [],
                "manufacturer": None,
                "model": None,
                "assigned_user_email": None,
                "cost_center": None,
                "asset_tag": None,
                "purchase_date": None,
                "last_seen_at": utc_now().isoformat(),
            }

        def to_facts(self, record: dict) -> list[ProvenancedFact]:
            return []

    stats = await ingest(FlakyConnector(), stores)
    assert stats.fetched == 3
    assert stats.errors == 1
    assert stats.device_records == 2


async def test_retry_policy_backs_off_on_429_then_succeeds() -> None:
    attempts = {"n": 0}

    class FakeResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code
            self.headers: dict[str, str] = {}

    async def flaky_call() -> FakeResponse:
        attempts["n"] += 1
        return FakeResponse(429 if attempts["n"] < 3 else 200)

    policy = RetryPolicy(max_attempts=5, base_delay_seconds=0.001, max_delay_seconds=0.01)
    response = await policy.call(flaky_call)
    assert response.status_code == 200
    assert attempts["n"] == 3


async def test_retry_policy_gives_up_after_max_attempts() -> None:
    class FakeResponse:
        status_code = 503
        headers: dict[str, str] = {}

    policy = RetryPolicy(max_attempts=2, base_delay_seconds=0.001, max_delay_seconds=0.01)
    response = await policy.call(lambda: _immediate(FakeResponse()))
    assert response.status_code == 503


async def _immediate(value):
    return value
