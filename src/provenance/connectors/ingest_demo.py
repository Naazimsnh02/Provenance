"""`make demo-ingest` -- run every Phase 2 connector (fixtures where there
are no credentials, the live PDI for ServiceNow) and then run the Resolver
over exactly what landed, so the funnel and the merge proposals are visible
in the ledger and the demo UI without touching Intune, Jamf, Entra, SCCM or
Okta for real.

This does not replace `make seed` -- it is a second, smaller estate that
proves the *connector* path (`connectors/*.py` -> `source_records` ->
Resolver) rather than the synthetic-seed path (`seed/generate.py` writes
`source_records` directly). Running both is fine; they use disjoint asset
identity (the demo fixtures' serials/hostnames don't collide with the seed's
`SN######XXXX` pattern).
"""

from __future__ import annotations

import asyncio
import sys

from provenance.agents.base import Trigger
from provenance.agents.registry import FLEET
from provenance.agents.resolver.agent import DEVICE_SOURCES, ResolverAgent
from provenance.agents.resolver.matching import SourceRecord
from provenance.broker import ActionBroker
from provenance.config import Settings, get_settings
from provenance.connectors.base import ingest
from provenance.connectors.demo import (
    SERVICENOW_ASSET_ROWS,
    SERVICENOW_CI_ROWS,
    build_demo_sources,
    demo_settings,
    servicenow_transport,
)
from provenance.connectors.servicenow import (
    ServiceNowAssetConnector,
    ServiceNowAuth,
    ServiceNowCiConnector,
    ServiceNowClient,
)
from provenance.models.facts import SourceSystem
from provenance.store import Stores

#: The live PDI carries ServiceNow's own out-of-box demo CMDB data (thousands
#: of unrelated CIs) alongside whatever this project has written to it.
#: Capped so `demo-ingest` stays fast and its output stays about this
#: project's fixtures, not a dump of ServiceNow's stock catalogue. A full,
#: unbounded live sweep is `make ingest-servicenow`.
_LIVE_SERVICENOW_LIMIT = 200

#: Resolver's own scheduled sweep only reads DEVICE_SOURCES (Intune, Jamf,
#: Entra, ServiceNow CI) -- SCCM is not in that tuple, a real Phase 1 gap
#: (see connectors/entra.py and implementation_plan.md's Phase 2 status
#: note). This demo passes an explicit record batch instead of relying on
#: the default sweep, precisely so SCCM's fixture is included and the gap is
#: demonstrated rather than silently worked around.
_DEMO_DEVICE_SOURCES: tuple[SourceSystem, ...] = (*DEVICE_SOURCES, SourceSystem.SCCM)


def _dry_run_settings(base: Settings) -> Settings:
    """Ingestion is data-plane read+persist and is never gated by DRY_RUN
    (same as `make seed`); the Resolver *proposals* that follow, however,
    are real actions, and this script runs them under DRY_RUN so `make
    demo-ingest` is safe to run against a shared Firestore project."""
    return base.model_copy(update={"dry_run": True})


async def _load_all_device_records(stores: Stores) -> list[SourceRecord]:
    records: list[SourceRecord] = []
    for source in _DEMO_DEVICE_SOURCES:
        rows = await stores.backend.query(("source_records", str(source), "records"))
        for row in rows:
            record_id = row.get("record_id")
            payload = row.get("record") or {}
            if not record_id:
                continue
            records.append(SourceRecord.from_payload(source, record_id, payload))
    return records


async def main() -> int:
    settings = _dry_run_settings(get_settings())
    stores = Stores.build(settings)
    try:
        sources = build_demo_sources(settings)
        print("=== Provenance Phase 2 demo ingest ===")
        for demo_source in sources:
            limit = _LIVE_SERVICENOW_LIMIT if demo_source.live else None
            stats = await ingest(demo_source.connector, stores, limit=limit)
            kind = "LIVE" if demo_source.live else "demo fixture"
            print(
                f"{demo_source.label:16s} [{kind:12s}] fetched={stats.fetched:3d} "
                f"device_records={stats.device_records:3d} raw_installs={stats.raw_installs:3d} "
                f"facts={stats.facts:3d} errors={stats.errors:3d}"
            )

        if any(s.live for s in sources):
            # The live PDI's own CMDB is a stock demo catalogue with no
            # reason to contain this project's hero device -- also ingest
            # the ServiceNow fixture rows so the cross-source merge story
            # (prod-fin-014, correlated by serial across every source) holds
            # even when ServiceNow is genuinely live. Labeled distinctly so
            # the report never implies the live instance has this data.
            fixture_transport = servicenow_transport(SERVICENOW_CI_ROWS, SERVICENOW_ASSET_ROWS)
            fixture_settings = demo_settings(settings).model_copy(
                update={
                    "servicenow_instance_url": "https://demo.service-now.example",
                    "servicenow_client_id": "demo-client",
                    "servicenow_client_secret": "demo-secret",
                }
            )
            fixture_client = ServiceNowClient(
                auth=ServiceNowAuth(settings=fixture_settings, transport=fixture_transport),
                transport=fixture_transport,
            )
            for label, connector in (
                ("servicenow_ci_fixture", ServiceNowCiConnector(client=fixture_client)),
                ("servicenow_asset_fixture", ServiceNowAssetConnector(client=fixture_client)),
            ):
                stats = await ingest(connector, stores)
                print(
                    f"{label:16s} [demo fixture] fetched={stats.fetched:3d} "
                    f"device_records={stats.device_records:3d} facts={stats.facts:3d} "
                    f"errors={stats.errors:3d}  (supplements the live query above)"
                )

        records = await _load_all_device_records(stores)
        print(f"\n{len(records)} device source records loaded across "
              f"{[s.value for s in _DEMO_DEVICE_SOURCES]}")

        broker = ActionBroker(stores, settings=settings, fleet=FLEET)
        resolver = ResolverAgent(stores, broker, settings=settings)
        proposals = await resolver.run(Trigger("manual", {"records": records}))

        stats = resolver.last_run_stats
        print("\n=== Resolver funnel ===")
        print(f"candidate_pairs        {stats.candidate_pairs}")
        print(f"deterministic_merges   {stats.deterministic_merges}")
        print(f"auto_merged_high_score {stats.auto_merged_high_score}")
        print(f"discarded_low_score    {stats.discarded_low_score}")
        print(f"llm_calls              {stats.llm_calls}  (budget: <= 15% of candidate_pairs)")
        print(f"proposals_emitted      {stats.proposals_emitted}")

        merges = [p for p in proposals if p.action_kind == "cmdb.ci.merge"]
        print(f"\n{len(merges)} merge proposal(s):")
        for p in merges:
            print(f"  {p.status.value:10s} {p.rationale}")

        print(
            "\nKnown gap, demonstrated on purpose: the Entra fixture "
            "(prod-fin-014, azureADDeviceId shared with its Intune record) "
            "never appears in a candidate pair above -- "
            "block_candidates() does not block on azure_ad_device_id. "
            "It remains a separate, unmerged asset. See connectors/entra.py."
        )
        return 0
    finally:
        await stores.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
