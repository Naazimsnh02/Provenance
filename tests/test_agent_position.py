"""Position acceptance criteria. PRD §6.3.

`metrics.py` is pure (no store/broker) and tested directly against plain
`RawInstall`/`Asset`/`Entitlement`/`HostSpec` objects. The agent-level tests
drive `PositionAgent.run()` against `live_broker`, seeding titles,
entitlements, installs and assets directly through `stores` rather than the
seed generator, so each case is deterministic regardless of what a seed run
produced -- the same pattern `test_agent_steward.py` uses.
"""

from __future__ import annotations

from datetime import timedelta

from provenance.agents.base import Trigger
from provenance.agents.position.agent import PositionAgent
from provenance.agents.position.metrics import (
    HostSpec,
    IlmtReport,
    apply_product_use_rights,
    check_ilmt_coverage,
    effective_consumption,
    pvu_consumption,
)
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.entitlements import Entitlement, LicenseMetric
from provenance.models.facts import SourceSystem
from provenance.models.proposals import ProposalStatus
from provenance.models.software import RawInstall, SoftwareTitle

NOW = utc_now()


def _entitlement(**overrides) -> Entitlement:
    defaults = dict(
        entitlement_id="ent_1",
        title_id="ttl_1",
        metric=LicenseMetric.PER_DEVICE,
        quantity=100.0,
        effective_from=NOW - timedelta(days=300),
        effective_to=NOW + timedelta(days=300),
    )
    defaults.update(overrides)
    return Entitlement(**defaults)


def _asset(asset_id: str, person_id: str | None = None, record_id: str | None = None) -> Asset:
    return Asset(
        asset_id=asset_id,
        lifecycle_state=AssetLifecycleState.DEPLOYED,
        assigned_person_id=person_id,
        source_record_ids={SourceSystem.INTUNE: record_id or asset_id},
    )


def _install(title_id: str, device_source_id: str, raw_install_id: str) -> RawInstall:
    return RawInstall(
        raw_install_id=raw_install_id,
        device_source_id=device_source_id,
        source=SourceSystem.INTUNE,
        raw_name="Some Title",
        observed_at=NOW - timedelta(days=5),
        normalized_title_id=title_id,
        normalization_status="normalized",
    )


# --------------------------------------------------------------------------- #
# Pure metric math -- no store
# --------------------------------------------------------------------------- #


def test_effective_consumption_per_device_counts_distinct_assets():
    ent = _entitlement(metric=LicenseMetric.PER_DEVICE)
    assets = [_asset("ast_1"), _asset("ast_2")]
    installs = [
        _install("ttl_1", "ast_1", "rin_1"),
        _install("ttl_1", "ast_1", "rin_2"),  # same asset, second install: not double counted
        _install("ttl_1", "ast_2", "rin_3"),
    ]
    assert effective_consumption(LicenseMetric.PER_DEVICE, installs, assets, ent) == 2.0


def test_effective_consumption_named_user_counts_distinct_assigned_people():
    ent = _entitlement(metric=LicenseMetric.NAMED_USER)
    assets = [
        _asset("ast_1", person_id="per_1"),
        _asset("ast_2", person_id="per_1"),  # same person, two devices
        _asset("ast_3", person_id="per_2"),
        _asset("ast_4", person_id=None),  # unassigned: excluded
    ]
    installs = [
        _install("ttl_1", "ast_1", "rin_1"),
        _install("ttl_1", "ast_2", "rin_2"),
        _install("ttl_1", "ast_3", "rin_3"),
        _install("ttl_1", "ast_4", "rin_4"),
    ]
    assert effective_consumption(LicenseMetric.NAMED_USER, installs, assets, ent) == 2.0


def test_effective_consumption_refuses_processor_metrics():
    ent = _entitlement(metric=LicenseMetric.IBM_PVU)
    try:
        effective_consumption(LicenseMetric.IBM_PVU, [], [], ent)
    except ValueError as exc:
        assert "pvu_consumption" in str(exc)
    else:
        raise AssertionError("expected effective_consumption to refuse a processor metric")


def test_pvu_consumption_sub_capacity_eligible_counts_only_executing_host():
    hosts = [
        HostSpec(asset_id="h1", cores=8, processor_family="x86", is_executing=True),
        HostSpec(asset_id="h2", cores=8, processor_family="x86", is_executing=False),
    ]
    assert pvu_consumption(hosts, sub_capacity_eligible=True) == 8 * 70
    assert pvu_consumption(hosts, sub_capacity_eligible=False) == 16 * 70


def test_check_ilmt_coverage_fires_a_warning_when_no_report_exists():
    hosts = [HostSpec(asset_id="h1", cores=8, processor_family="x86")]
    warnings = check_ilmt_coverage(hosts, reports=[], sub_capacity_eligible=True)
    assert len(warnings) == 1
    assert "h1" in warnings[0]


def test_check_ilmt_coverage_clean_when_reports_cover_every_host():
    hosts = [HostSpec(asset_id="h1", cores=8, processor_family="x86")]
    reports = [IlmtReport(asset_id="h1", covered=True)]
    assert check_ilmt_coverage(hosts, reports, sub_capacity_eligible=True) == []


def test_check_ilmt_coverage_is_a_no_op_when_not_sub_capacity_eligible():
    hosts = [HostSpec(asset_id="h1", cores=8, processor_family="x86")]
    assert check_ilmt_coverage(hosts, reports=[], sub_capacity_eligible=False) == []


def test_apply_product_use_rights_subtracts_bundled_cals():
    ent = _entitlement(metric=LicenseMetric.NAMED_USER, bundled_cal_count=25)
    assert apply_product_use_rights(ent, 30.0) == 5.0


def test_apply_product_use_rights_floors_at_zero():
    ent = _entitlement(metric=LicenseMetric.NAMED_USER, bundled_cal_count=25)
    assert apply_product_use_rights(ent, 10.0) == 0.0


def test_apply_product_use_rights_is_a_no_op_without_bundled_cals():
    ent = _entitlement(metric=LicenseMetric.PER_DEVICE)
    assert apply_product_use_rights(ent, 42.0) == 42.0


# --------------------------------------------------------------------------- #
# Agent-level -- through the broker
# --------------------------------------------------------------------------- #


async def test_position_computed_elp_always_has_non_empty_assumptions(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Acme Corp", product="Acme Suite")
    )
    await stores.entitlements.put(_entitlement())

    agent = PositionAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"publisher": "Acme Corp"}))

    assert len(proposals) == 1
    elp = proposals[0].payload["elp"]
    assert len(elp["assumptions"]) > 0


async def test_position_ilmt_gap_scenario_raises_coverage_warnings(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_ibm", publisher="IBM", product="WebSphere")
    )
    await stores.entitlements.put(
        _entitlement(
            entitlement_id="ent_seed_ilmt_gap",
            title_id="ttl_ibm",
            metric=LicenseMetric.IBM_PVU,
            quantity=70.0,
            sub_capacity_eligible=True,
        )
    )

    agent = PositionAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"publisher": "IBM"}))

    assert len(proposals) == 1
    elp = proposals[0].payload["elp"]
    assert len(elp["coverage_warnings"]) > 0
    assert agent.last_run_stats.coverage_warnings_raised == 1


async def test_position_bundled_cal_scenario_subtracts_from_named_user_count(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_ws", publisher="Microsoft", product="Windows Server")
    )
    await stores.entitlements.put(
        _entitlement(
            entitlement_id="ent_seed_bundled_cal",
            title_id="ttl_ws",
            metric=LicenseMetric.NAMED_USER,
            quantity=100.0,
            bundled_cal_count=25,
        )
    )

    people = [f"per_{i}" for i in range(30)]
    for i, person_id in enumerate(people):
        asset_id = f"ast_{i}"
        await stores.assets.put(_asset(asset_id, person_id=person_id))
        await stores.raw_installs.put(_install("ttl_ws", asset_id, f"rin_{i}"))

    agent = PositionAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"publisher": "Microsoft"}))

    assert len(proposals) == 1
    elp = proposals[0].payload["elp"]
    assert elp["effective_consumption"] == 5.0


async def test_position_run_emits_and_executes_a_t0_recompute_proposal(stores, live_broker):
    await stores.titles.put(
        SoftwareTitle(title_id="ttl_1", publisher="Acme Corp", product="Acme Suite")
    )
    await stores.entitlements.put(_entitlement())
    await stores.assets.put(_asset("ast_1"))
    await stores.raw_installs.put(_install("ttl_1", "ast_1", "rin_1"))

    agent = PositionAgent(stores, live_broker)
    proposals = await agent.run(Trigger(kind="manual", payload={"publisher": "Acme Corp"}))

    assert len(proposals) == 1
    assert proposals[0].action_kind == "elp.recompute"
    assert proposals[0].status == ProposalStatus.EXECUTED

    positions = await stores.elp.for_publisher("Acme Corp")
    assert len(positions) == 1
    assert positions[0].effective_consumption == 1.0
    assert positions[0].entitled_quantity == 100.0
