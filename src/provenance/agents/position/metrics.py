"""Position's metric mathematics. PRD §6.3.

Pure functions: no store, no broker, no LLM. PRD §6.3 draws the line here --
"the metric mathematics must be code, not model output" -- so every number an
`EffectiveLicensePosition` reports traces back to one of these functions, not
to a prompt. `PositionTools`/`PositionAgent` do the fetching and
orchestration; this module only reasons over what is already in hand, the
same split `steward/dormancy.py` and `resolver/matching.py` use.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from provenance.models.assets import Asset
from provenance.models.entitlements import Entitlement, LicenseMetric
from provenance.models.software import RawInstall

#: Illustrative PVU-per-core figures, not IBM's published table -- that table
#: is proprietary and outside this project's scope. Enough to make the
#: sub-capacity coverage-gap math exercise a realistic multiplier.
PVU_PER_CORE: dict[str, int] = {
    "x86": 70,
    "power": 100,
    "default": 100,
}

SEAT_METRICS = frozenset(
    {LicenseMetric.NAMED_USER, LicenseMetric.CONCURRENT_USER, LicenseMetric.SUBSCRIPTION_SEAT}
)
PROCESSOR_METRICS = frozenset(
    {
        LicenseMetric.IBM_PVU,
        LicenseMetric.PER_CORE,
        LicenseMetric.PER_SOCKET,
        LicenseMetric.ORACLE_PROCESSOR,
    }
)


@dataclass(frozen=True)
class HostSpec:
    """A minimal stand-in for a per-host inventory record.

    No hypervisor/ILMT connector exists in this codebase yet -- the
    processor-metric math PRD §6.3 asks for needs core counts nothing else
    here models, so this is Position-internal bookkeeping rather than a
    cross-agent contract, the same status `resolver/matching.py::SourceRecord`
    has relative to the shared models.

    `is_executing` marks the host actually running the workload right now;
    `pvu_consumption` uses it to distinguish "just this host" (sub-capacity
    eligible) from "every host in the cluster" (not eligible).
    """

    asset_id: str
    cores: int
    processor_family: str | None = None
    is_executing: bool = True


@dataclass(frozen=True)
class IlmtReport:
    """A minimal stand-in for an ILMT sub-capacity report.

    "No report on file" is the honest default coverage state absent a real
    ILMT connector; `check_ilmt_coverage` treats a host with no report the
    same as a host whose report says uncovered -- silence is not coverage.
    """

    asset_id: str
    covered: bool
    report_date: datetime | None = None


def _matched_assets(
    installs: list[RawInstall], assets: list[Asset], title_id: str
) -> list[Asset]:
    """Assets with at least one normalized install of `title_id`.

    `Asset.source_record_ids` is how an install's `(source, device_source_id)`
    maps back to the asset that owns it -- there is no direct foreign key on
    `RawInstall`.
    """
    by_record: dict[tuple[str, str], Asset] = {}
    for asset in assets:
        for source, record_id in asset.source_record_ids.items():
            by_record[(str(source), record_id)] = asset

    matched: dict[str, Asset] = {}
    for install in installs:
        if install.normalized_title_id != title_id or install.normalization_status != "normalized":
            continue
        asset = by_record.get((str(install.source), install.device_source_id))
        if asset is not None:
            matched[asset.asset_id] = asset
    return list(matched.values())


def effective_consumption(
    metric: LicenseMetric,
    installs: list[RawInstall],
    assets: list[Asset],
    entitlement: Entitlement,
) -> float:
    """Metric-aware consumption. NOT an install count.

    Processor metrics (`IBM_PVU`, `PER_CORE`, `PER_SOCKET`,
    `ORACLE_PROCESSOR`) are out of scope here -- they need host/core data
    that `installs`/`assets` do not carry. Callers use `pvu_consumption` over
    `HostSpec` data for those instead; raising rather than silently
    approximating keeps a processor-metric position from quietly being an
    install count wearing a different label.
    """
    if metric in PROCESSOR_METRICS:
        raise ValueError(
            f"{metric} is a processor metric; effective_consumption has no host/core data to "
            "work from -- call pvu_consumption over HostSpec data instead"
        )

    matched = _matched_assets(installs, assets, entitlement.title_id)

    if metric in SEAT_METRICS:
        # No seat-per-title usage data exists for CMDB-managed titles (that
        # exists for SaaS seats, which Steward owns) -- distinct assigned
        # humans among the installed assets is a reasonable proxy, not a
        # true named-user count.
        person_ids = {a.assigned_person_id for a in matched if a.assigned_person_id}
        return float(len(person_ids))

    # PER_DEVICE and any other device-shaped metric: distinct assets with a
    # normalized install.
    return float(len(matched))


def pvu_consumption(hosts: list[HostSpec], sub_capacity_eligible: bool) -> float:
    """PVU = cores * pvu_per_core[processor_family].

    If not sub-capacity eligible, count ALL cores in the eligible cluster,
    not only the host currently executing the workload -- a coverage gap
    silently reverts affected hosts to full capacity, an 8-15x multiplier
    with no deployment change (PRD §6.3).
    """
    eligible_hosts = [h for h in hosts if h.is_executing] if sub_capacity_eligible else hosts
    return float(
        sum(
            h.cores * PVU_PER_CORE.get(h.processor_family or "default", PVU_PER_CORE["default"])
            for h in eligible_hosts
        )
    )


def check_ilmt_coverage(
    hosts: list[HostSpec], reports: list[IlmtReport], sub_capacity_eligible: bool
) -> list[str]:
    """Sub-capacity eligibility requires: approved hypervisor, ILMT deployed
    with no coverage gaps, quarterly reports retained 2 years. A gap
    silently reverts affected hosts to full capacity -- an 8-15x multiplier
    with no deployment change. Returns warning strings.

    Not sub-capacity eligible means the coverage question does not apply --
    the entitlement is already priced at full capacity, so there is nothing
    to warn about.
    """
    if not sub_capacity_eligible:
        return []

    covered_ids = {r.asset_id for r in reports if r.covered}
    return [
        f"host {host.asset_id} has no ILMT coverage report on file; sub-capacity eligibility "
        "requires quarterly reports retained 2 years -- treating this host as full-capacity "
        "licensed until a report is on file"
        for host in hosts
        if host.asset_id not in covered_ids
    ]


def apply_product_use_rights(entitlement: Entitlement, raw_consumption: float) -> float:
    """Downgrade rights: an entitlement for vN may cover an installed vN-1.
    Bundled CALs reduce a NAMED_USER raw count directly. Multiplexing: shared
    service accounts do not reduce the named-user count for backend access
    (nothing here inflates consumption to compensate, since no multiplexing
    signal exists in the seeded data).

    Downgrade/upgrade rights are read but not counted against real data: no
    lower/higher-edition install linkage exists in this estate, so applying
    them would fake coverage rather than compute it. Documented as a known
    simplification rather than faked -- PRD §6.3's acceptance criterion for
    the seeded downgrade case only asks for a sane, non-negative position,
    not real downgrade counting.
    """
    consumption = raw_consumption
    if entitlement.metric == LicenseMetric.NAMED_USER and entitlement.bundled_cal_count:
        consumption = max(0.0, consumption - entitlement.bundled_cal_count)
    return consumption


__all__ = [
    "PROCESSOR_METRICS",
    "PVU_PER_CORE",
    "SEAT_METRICS",
    "HostSpec",
    "IlmtReport",
    "apply_product_use_rights",
    "check_ilmt_coverage",
    "effective_consumption",
    "pvu_consumption",
]
