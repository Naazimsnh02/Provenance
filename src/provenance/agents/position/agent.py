"""The Position agent. PRD §6.3.

`run()` reads `trigger.payload`:

- `publisher` (optional) -- scope the recompute to one publisher's commercial
  titles, matching PRD §6.3's `get_elp(publisher) -> EffectiveLicensePosition`
  tool signature. Omitted, Position recomputes for every commercial
  `SoftwareTitle` that has at least one `Entitlement`.

For each `(title, entitlement)` pair Position computes a fresh
`EffectiveLicensePosition`: metric-aware consumption
(`metrics.py::effective_consumption` for device/seat metrics,
`metrics.py::pvu_consumption` for processor metrics over a synthetic host
cluster -- no real hypervisor/ILMT connector exists yet), product-use-rights
adjustments, and an ILMT sub-capacity coverage check where relevant. Every
call made along the way is recorded on `EffectiveLicensePosition.assumptions`,
which the model itself refuses to construct empty (PRD §4.4) -- this agent
just makes sure what lands there is genuinely useful, not filler.

Position is "mostly deterministic" (PRD §6.3): the metric mathematics is code
throughout, so `elp.recompute` (T0) is the only action kind this build emits.
`purchase.order.place` stays declared in `agents/registry.py` but ungoverned
by any tool here -- Phase 1's acceptance criteria for Position only cover the
recompute path, and Appendix A lists that action kind as jointly owned by
Lifecycle and Renewal, neither of which is built in Phase 1 either.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.position.metrics import (
    PROCESSOR_METRICS,
    SEAT_METRICS,
    apply_product_use_rights,
    check_ilmt_coverage,
    effective_consumption,
    pvu_consumption,
)
from provenance.agents.position.tools import PositionTools, synthetic_hosts, synthetic_ilmt_reports
from provenance.models.assets import Asset
from provenance.models.entitlements import EffectiveLicensePosition, Entitlement, LicenseMetric
from provenance.models.proposals import Proposal
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.store import Stores

#: Confidence dips when an ILMT coverage gap forces a full-capacity fallback
#: -- the number is still defensible, just less certain than a clean
#: sub-capacity read.
_CONFIDENCE_CLEAN = 0.9
_CONFIDENCE_COVERAGE_GAP = 0.6


@dataclass
class FunnelStats:
    entitlements_scanned: int = 0
    elps_computed: int = 0
    coverage_warnings_raised: int = 0
    proposals_emitted: int = 0


class PositionAgent(BaseAgent):
    agent_id = "position"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = PositionTools(
            stores=self.stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None

    async def run(self, trigger: Trigger) -> list[Proposal]:
        stats = FunnelStats()
        publisher = trigger.payload.get("publisher")
        titles = await self._tools.get_commercial_titles(publisher)

        proposals: list[Proposal] = []
        for title in titles:
            entitlements = await self._tools.get_entitlements_for_title(title.title_id)
            if not entitlements:
                continue

            installs = await self._tools.get_normalized_installs_for_title(title.title_id)
            assets = await self._tools.get_assets_for_installs(installs)

            for entitlement in entitlements:
                stats.entitlements_scanned += 1
                elp = self._compute_elp(title, entitlement, installs, assets)
                stats.elps_computed += 1
                if elp.coverage_warnings:
                    stats.coverage_warnings_raised += 1

                proposal = await self._tools.propose_recompute(elp)
                proposals.append(proposal)
                stats.proposals_emitted += 1

        self.last_run_stats = stats
        return proposals

    # ------------------------------------------------------------- compute

    def _compute_elp(
        self,
        title: SoftwareTitle,
        entitlement: Entitlement,
        installs: list[RawInstall],
        assets: list[Asset],
    ) -> EffectiveLicensePosition:
        matching_installs = [
            i
            for i in installs
            if i.normalized_title_id == entitlement.title_id
            and i.normalization_status == "normalized"
        ]
        assumptions: list[str] = []
        coverage_warnings: list[str] = []

        if entitlement.metric in PROCESSOR_METRICS:
            hosts = synthetic_hosts(entitlement, len(matching_installs))
            reports = synthetic_ilmt_reports(hosts)
            raw_consumption = pvu_consumption(hosts, entitlement.sub_capacity_eligible)
            coverage_warnings = check_ilmt_coverage(
                hosts, reports, entitlement.sub_capacity_eligible
            )
            assumptions.append(
                f"no hypervisor/ILMT connector exists yet; derived {len(hosts)} synthetic "
                f"host(s) from {len(matching_installs)} normalized install(s) to exercise the "
                "PVU/sub-capacity math (PRD §6.3)"
            )
            if coverage_warnings:
                assumptions.append(
                    "ILMT coverage gap detected; consumption reflects the affected hosts "
                    "reverting to full-capacity licensing, not the sub-capacity read"
                )
        else:
            raw_consumption = effective_consumption(
                entitlement.metric, installs, assets, entitlement
            )
            if entitlement.metric in SEAT_METRICS:
                assumptions.append(
                    "counted distinct assigned people among assets with a normalized install "
                    "(a proxy: no seat-per-title usage data exists for CMDB-managed titles)"
                )
            else:
                assumptions.append("counted distinct assets with a normalized install")

        consumption = apply_product_use_rights(entitlement, raw_consumption)
        if entitlement.metric == LicenseMetric.NAMED_USER and entitlement.bundled_cal_count:
            assumptions.append(
                f"subtracted {entitlement.bundled_cal_count} bundled CAL seat(s) from the raw "
                "named-user count per the entitlement's product-use rights"
            )

        if entitlement.downgrade_rights:
            assumptions.append(
                "entitlement carries downgrade rights; no lower-edition install linkage exists "
                "in this estate, so no downgrade credit is applied -- a known simplification, "
                "not a false shortfall"
            )
        if entitlement.upgrade_rights:
            assumptions.append(
                "entitlement carries upgrade rights, read but not counted against real data"
            )

        position = entitlement.quantity - consumption
        confidence = _CONFIDENCE_COVERAGE_GAP if coverage_warnings else _CONFIDENCE_CLEAN

        return EffectiveLicensePosition(
            publisher=title.publisher,
            title_id=title.title_id,
            metric=entitlement.metric,
            entitled_quantity=entitlement.quantity,
            effective_consumption=consumption,
            raw_install_count=len(matching_installs),
            position=position,
            assumptions=assumptions,
            coverage_warnings=coverage_warnings,
            confidence=confidence,
        )


__all__ = ["FunnelStats", "PositionAgent"]
