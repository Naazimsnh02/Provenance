"""The Position agent's tool surface. PRD §6.3.

`propose_recompute` is the one tool that reaches the broker -- `elp.recompute`
(T0). Everything upstream is a read or a pure computation (`metrics.py`);
Position has no LLM stage in this build, since PRD §6.3 draws the line at
"the metric mathematics must be code, not model output" and there is no other
judgment call in scope for Phase 1 (no `explain_variance`/`draft_assumptions`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from provenance.agents.position.metrics import HostSpec, IlmtReport
from provenance.models.assets import Asset
from provenance.models.entitlements import EffectiveLicensePosition, Entitlement
from provenance.models.facts import SubjectType
from provenance.models.proposals import Evidence, Proposal
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]

#: Synthetic cluster size bounds. No hypervisor/ILMT inventory connector
#: exists in this codebase (Phase 2 scope, not built here); this stand-in
#: gives the sub-capacity coverage-gap math something concrete to run
#: against without pretending it is real ILMT inventory.
_MIN_SYNTHETIC_HOSTS = 3
_MAX_SYNTHETIC_HOSTS = 5
_SYNTHETIC_CORES_PER_HOST = 8


def synthetic_hosts(entitlement: Entitlement, install_count: int) -> list[HostSpec]:
    """Derive a small deterministic synthetic cluster from the entitlement's
    own install count, clearly a stand-in for real hypervisor/ILMT inventory.
    Only the first host is marked executing, so a non-eligible entitlement's
    "count every core in the cluster" behaviour has more than one host to
    actually widen against.
    """
    host_count = max(
        _MIN_SYNTHETIC_HOSTS, min(_MAX_SYNTHETIC_HOSTS, install_count or _MIN_SYNTHETIC_HOSTS)
    )
    return [
        HostSpec(
            asset_id=f"synthetic-host-{entitlement.entitlement_id}-{i}",
            cores=_SYNTHETIC_CORES_PER_HOST,
            processor_family="x86",
            is_executing=(i == 0),
        )
        for i in range(host_count)
    ]


def synthetic_ilmt_reports(hosts: list[HostSpec]) -> list[IlmtReport]:
    """No coverage report exists for any synthetic host -- the honest default
    absent a real ILMT connector, and exactly what should trip the coverage
    warning for a sub-capacity-eligible entitlement."""
    return []


@dataclass
class PositionTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def get_commercial_titles(self, publisher: str | None = None) -> list[SoftwareTitle]:
        filters: list[tuple[str, str, object]] = [("is_commercial", "==", True)]
        if publisher:
            filters.append(("publisher", "==", publisher))
        return await self.stores.titles.query(filters=filters)

    async def get_entitlements_for_title(self, title_id: str) -> list[Entitlement]:
        return await self.stores.entitlements.for_title(title_id)

    async def get_normalized_installs_for_title(self, title_id: str) -> list[RawInstall]:
        return await self.stores.raw_installs.query(
            filters=[
                ("normalized_title_id", "==", title_id),
                ("normalization_status", "==", "normalized"),
            ]
        )

    async def get_assets_for_installs(self, installs: list[RawInstall]) -> list[Asset]:
        matched: dict[str, Asset] = {}
        for install in installs:
            for asset in await self.stores.assets.by_source_record(
                install.source, install.device_source_id
            ):
                matched[asset.asset_id] = asset
        return list(matched.values())

    async def get_elp(self, publisher: str) -> EffectiveLicensePosition | None:
        """PRD §6.3's `get_elp(publisher)` tool -- the most recent computed
        position for a publisher, when one has already been recomputed."""
        positions = await self.stores.elp.for_publisher(publisher, limit=1)
        return positions[0] if positions else None

    # -- write tools ------------------------------------------------------------

    async def propose_recompute(self, elp: EffectiveLicensePosition) -> Proposal:
        from provenance.agents.position.prompts import recompute_rationale

        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="elp.recompute",
            subject_type=SubjectType.ENTITLEMENT,
            subject_ids=[elp.title_id],
            payload={"elp": elp.model_dump(mode="json")},
            evidence=[
                Evidence(
                    kind="computation",
                    ref=f"position.effective_consumption:{elp.title_id}:{elp.metric}",
                    summary=f"{len(elp.assumptions)} assumption(s) applied",
                )
            ],
            confidence=elp.confidence,
            rationale=recompute_rationale(elp),
        )
        return await self.emit(proposal)


__all__ = ["EmitFn", "PositionTools", "synthetic_hosts", "synthetic_ilmt_reports"]
