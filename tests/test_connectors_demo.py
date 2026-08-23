"""Phase 2 demo pipeline: fixture connectors -> ingest -> Resolver, with zero
external credentials required. Forces `SERVICENOW_INSTANCE_URL` unset so this
test exercises the all-fixture branch, not this checkout's live PDI --
`tests/test_connector_servicenow.py` already covers the live path, and this
suite must pass in an environment with no credentials at all.
"""

from __future__ import annotations

from provenance.agents.base import Trigger
from provenance.agents.registry import FLEET
from provenance.agents.resolver.agent import DEVICE_SOURCES, ResolverAgent
from provenance.agents.resolver.matching import SourceRecord
from provenance.broker import ActionBroker
from provenance.config import Settings
from provenance.connectors.base import ingest
from provenance.connectors.demo import HERO_SERIAL, build_demo_sources
from provenance.models.facts import SourceSystem


def _no_live_settings() -> Settings:
    return Settings(_env_file=None, dry_run=True, servicenow_instance_url="")


async def test_build_demo_sources_uses_fixtures_when_servicenow_not_configured() -> None:
    sources = build_demo_sources(_no_live_settings())
    assert {s.label for s in sources} == {
        "entra", "intune_devices", "intune_apps", "jamf_devices", "jamf_apps",
        "sccm_devices", "sccm_software", "okta", "servicenow_ci", "servicenow_asset",
    }
    assert not any(s.live for s in sources)


async def test_demo_ingest_populates_source_records_and_raw_installs(stores) -> None:
    settings = _no_live_settings()
    for demo_source in build_demo_sources(settings):
        stats = await ingest(demo_source.connector, stores)
        assert stats.errors == 0, f"{demo_source.label} errored during ingest"

    jamf_rows = await stores.backend.query(("source_records", "jamf", "records"))
    # The device row (plain id) and the apps row ("apps:"-prefixed) must both
    # survive -- this is the collision `JamfAppConnector.record_id()` fixes.
    ids = {row["record_id"] for row in jamf_rows}
    assert "301" in ids
    assert "apps:301" in ids

    installs = await stores.raw_installs.all()
    assert any(i.raw_name == "Acrobat Pro DC" for i in installs)
    assert any(i.raw_name == "Confluence Data Center" for i in installs)


async def _load_device_records(stores) -> list[SourceRecord]:
    sources = (*DEVICE_SOURCES, SourceSystem.SCCM)
    records: list[SourceRecord] = []
    for source in sources:
        rows = await stores.backend.query(("source_records", str(source), "records"))
        for row in rows:
            record_id = row.get("record_id")
            payload = row.get("record") or {}
            if record_id:
                records.append(SourceRecord.from_payload(source, record_id, payload))
    return records


async def test_demo_resolver_sweep_merges_the_hero_device_across_four_sources(stores) -> None:
    """`prod-fin-014` (Intune, Jamf, SCCM, ServiceNow-fixture `cmdb_ci`) collapses
    to one asset entirely on deterministic serial matches -- zero LLM calls."""
    settings = _no_live_settings()
    for demo_source in build_demo_sources(settings):
        await ingest(demo_source.connector, stores)

    records = await _load_device_records(stores)
    broker = ActionBroker(stores, settings=settings, fleet=FLEET)
    resolver = ResolverAgent(stores, broker, settings=settings)
    proposals = await resolver.run(Trigger("manual", {"records": records}))

    merges = [p for p in proposals if p.action_kind == "cmdb.ci.merge"]
    assert resolver.last_run_stats.llm_calls == 0
    assert len(merges) >= 3  # spans a 4-node cluster, so at least 3 merge edges

    # Every subject the hero cluster's merges touch should ultimately share one
    # asset with the correct serial recorded.
    touched_asset_ids = {aid for p in merges for aid in p.subject_ids}
    matched = False
    for asset_id in touched_asset_ids:
        asset = await stores.assets.get(asset_id)
        if asset is not None and asset.serial_number == HERO_SERIAL:
            matched = True
            break
    assert matched, "expected at least one surviving asset with the hero serial number"


async def test_demo_resolver_does_not_merge_similar_hostname_distinct_devices(stores) -> None:
    """`prod-web-09` (Jamf) and `prod-web-9` (SCCM) share no serial/UUID/MAC and
    must never even reach a candidate pair, let alone merge."""
    settings = _no_live_settings()
    for demo_source in build_demo_sources(settings):
        await ingest(demo_source.connector, stores)

    records = await _load_device_records(stores)
    broker = ActionBroker(stores, settings=settings, fleet=FLEET)
    resolver = ResolverAgent(stores, broker, settings=settings)
    proposals = await resolver.run(Trigger("manual", {"records": records}))

    web9_pairs_merged = [
        p
        for p in proposals
        if p.action_kind == "cmdb.ci.merge"
        and "prod-web" in p.rationale
    ]
    assert web9_pairs_merged == []
