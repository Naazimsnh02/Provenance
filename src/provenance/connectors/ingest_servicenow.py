"""`make ingest-servicenow` -- pull `cmdb_ci` + `alm_asset` from the live
instance and report what landed.

This is the one connector Phase 2 has credentials for, so it is the one with
a standalone entry point rather than only library code exercised by tests:
running this against the dev PDI is how "is the ServiceNow credential
sufficient" gets answered by evidence rather than by reading the auth code.
"""

from __future__ import annotations

import asyncio
import sys

from provenance.config import get_settings
from provenance.connectors.base import ingest
from provenance.connectors.servicenow import ServiceNowAssetConnector, ServiceNowCiConnector
from provenance.store import Stores


async def main() -> int:
    settings = get_settings()
    if not settings.servicenow_instance_url:
        print("SERVICENOW_INSTANCE_URL is not configured; nothing to ingest.")
        return 1

    stores = Stores.build(settings)
    try:
        ci_stats = await ingest(ServiceNowCiConnector(), stores)
        asset_stats = await ingest(ServiceNowAssetConnector(), stores)
    finally:
        await stores.close()

    for label, stats in (("cmdb_ci", ci_stats), ("alm_asset", asset_stats)):
        print(
            f"{label:12s} fetched={stats.fetched:4d} device_records={stats.device_records:4d} "
            f"facts={stats.facts:4d} errors={stats.errors:4d}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
