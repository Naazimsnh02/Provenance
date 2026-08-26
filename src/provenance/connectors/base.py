"""Source connectors -- the ingestion boundary. PRD §8, Phase 2.

`SourceConnector` is the contract PRD §8 specifies literally: `fetch()` yields
raw vendor records, `to_facts()` turns one into `ProvenancedFact`s. In
practice the fleet's two existing consumers read a narrower shape than that:
the Resolver (`agents/resolver/agent.py::_load_records`) reads
`source_records/{source}/records/{id}` as the flat payload
`agents.resolver.matching.SourceRecord.from_payload` expects (`hostname`,
`serial_number`, `hardware_uuid`, `mac_addresses`, ...), and the Normalizer
reads `raw_installs` directly as `RawInstall` rows. Neither goes through
`ProvenancedFact` today -- Position/Lifecycle/Steward are built, but they
read their own typed models (`elp`, `seats`, `usage_signals`) rather than
facts on non-asset subjects, so nothing consumes `to_facts()`'s output yet.

So a connector here does three things, not one:

1. `to_device_record()` (optional) projects one vendor record into the flat
   shape the Resolver already reads. `ingest()` persists *that* projection to
   `source_records`, not the vendor's raw shape -- so the existing,
   already-tested Resolver runs against live data completely unmodified.
2. `to_raw_installs()` (optional) projects into `RawInstall` rows for a
   software-bearing source (Intune `detectedApps`, Jamf's installed-apps
   array, SCCM's `v_GS_INSTALLED_SOFTWARE`).
3. `to_facts()` is on every connector because PRD §8 specifies it and because
   it is what a future non-asset-subject consumer would re-derive facts from.
   `ingest()` calls it and counts what it returns, but nothing downstream
   reads those facts yet -- that is honest scope, not a shortcut: the
   repository path that would consume them only exists for assets
   (`AssetRepository.append_fact`, not `PersonRepository`).
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

from provenance.models.facts import ProvenancedFact, SourceSystem
from provenance.store import Stores

logger = logging.getLogger(__name__)


class SourceConnector(Protocol):
    """PRD §8's literal contract."""

    source: SourceSystem

    async def fetch(self, since: datetime | None) -> AsyncIterator[dict]: ...

    def to_facts(self, record: dict) -> list[ProvenancedFact]: ...


@dataclass
class RetryPolicy:
    """Exponential backoff with jitter, honouring `Retry-After` when a source sends one.

    Every REST connector shares this rather than hand-rolling its own retry
    loop: Graph throttling and Okta's documented per-token rate limit
    (`/api/v1/logs` at up to 50% of the org bucket) both show up as a 429 with
    a `Retry-After` header, and a shared policy is one thing to get right
    instead of several.
    """

    max_attempts: int = 5
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    retry_statuses: frozenset[int] = field(
        default_factory=lambda: frozenset({429, 500, 502, 503, 504})
    )

    async def call(self, do: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
        attempt = 0
        while True:
            attempt += 1
            response = await do()
            if response.status_code not in self.retry_statuses or attempt >= self.max_attempts:
                return response
            delay = self._delay(response, attempt)
            logger.warning(
                "retrying after HTTP %d (attempt %d/%d, sleeping %.1fs)",
                response.status_code,
                attempt,
                self.max_attempts,
                delay,
            )
            await asyncio.sleep(delay)

    def _delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return float(retry_after)
            except ValueError:
                pass
        base = min(self.max_delay_seconds, self.base_delay_seconds * 2 ** (attempt - 1))
        return base * (0.5 + random.random())  # jitter: avoid a thundering herd on retry


@dataclass
class IngestStats:
    """The connector-sweep analogue of the Resolver's `FunnelStats` -- what a
    pilot run reports, not a debug artefact."""

    source: SourceSystem
    fetched: int = 0
    device_records: int = 0
    raw_installs: int = 0
    facts: int = 0
    errors: int = 0


def _fallback_record_id(record: dict[str, Any], index: int, source: SourceSystem) -> str:
    for key in ("id", "sys_id", "deviceId", "udid", "serialNumber", "serial_number"):
        value = record.get(key)
        if value:
            return str(value)
    return f"{source.value}-{index}"


async def ingest(
    connector: SourceConnector,
    stores: Stores,
    *,
    since: datetime | None = None,
    limit: int | None = None,
) -> IngestStats:
    """`fetch -> project -> persist`, for one connector, one sweep.

    Model Armor never enters this path. Every connector this module ships is
    Intune, Jamf, Entra, SCCM, Okta or ServiceNow structured API/DB output --
    trusted transport by the rule in `gateway/model_armor.py`. A connector
    over free text (a vendor email inbox, an HRIS notes field) would need
    `AgentGateway.screen()` before anything it read touched a prompt; Phase 2
    does not build one, because there are no credentials to point it at a
    real system with free text worth screening.
    """
    stats = IngestStats(source=connector.source)
    record_id_fn = getattr(connector, "record_id", None)
    to_device_record = getattr(connector, "to_device_record", None)
    to_raw_installs = getattr(connector, "to_raw_installs", None)

    index = 0
    async for raw in connector.fetch(since):
        if limit is not None and index >= limit:
            break
        index += 1
        stats.fetched += 1
        record_id = (
            str(record_id_fn(raw))
            if callable(record_id_fn)
            else _fallback_record_id(raw, index, connector.source)
        )

        try:
            device_payload = to_device_record(raw) if callable(to_device_record) else None
            persisted = device_payload if device_payload is not None else raw
            await stores.source_records.put(connector.source, record_id, persisted)
            if device_payload is not None:
                stats.device_records += 1

            if callable(to_raw_installs):
                for install in to_raw_installs(raw):
                    await stores.raw_installs.put(install)
                    stats.raw_installs += 1

            stats.facts += len(connector.to_facts(raw))
        except Exception:
            stats.errors += 1
            logger.exception("connector %s failed on record %s", connector.source, record_id)

    return stats


__all__ = ["IngestStats", "RetryPolicy", "SourceConnector", "ingest"]
