"""The Custody agent's tool surface. PRD §6.7.

`record_custody_event` (T0) and `propose_disposal_authorization` (T2) are the
two tools that reach the broker -- Custody's only two action kinds. The four
read tools are plain queries or, for `verify_vendor_certification`, a lookup
against a small roster rather than a live registry integration (no vendor
certification API is in scope for the hackathon build; the roster mirrors the
five ITAD vendors PRD §11's seed data uses).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from provenance.agents.custody.invariants import ChainGap, find_chain_gaps
from provenance.models.assets import Asset
from provenance.models.custody import CustodyEvent, VendorCertification
from provenance.models.facts import SubjectType
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]

#: Vendors known to be certified, and under which scheme. PRD §6.7 names R2v3,
#: e-Stewards and NAID AAA as the recognised schemes; this roster mirrors the
#: five ITAD vendors PRD §11's seed data names.
VENDOR_CERTIFICATIONS: dict[str, VendorCertification] = {
    "Iron Mountain": VendorCertification.NAID_AAA,
    "Sims Lifecycle Services": VendorCertification.R2V3,
    "ERI": VendorCertification.E_STEWARDS,
    "Redemtech": VendorCertification.R2V3,
    "Arrow ITAD": VendorCertification.NAID_AAA,
}


@dataclass(frozen=True)
class CertificationStatus:
    vendor: str
    certified: bool
    certification: VendorCertification | None = None


@dataclass
class CustodyTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def get_assets_awaiting_disposal(self) -> list[Asset]:
        return await self.stores.assets.awaiting_disposal()

    async def get_assets_in_disposal_pipeline(self) -> list[Asset]:
        """Everything between collection and deregistration -- what the
        scheduled chain audit walks. See `AssetRepository.in_disposal_pipeline`
        for why `AWAITING_DISPOSAL` alone is not enough."""
        return await self.stores.assets.in_disposal_pipeline()

    async def get_custody_chain(self, asset_id: str) -> list[CustodyEvent]:
        return await self.stores.custody.for_asset(asset_id)

    async def find_chain_gaps(self, asset_id: str) -> list[ChainGap]:
        chain = await self.get_custody_chain(asset_id)
        return find_chain_gaps(chain)

    async def verify_vendor_certification(self, vendor: str) -> CertificationStatus:
        certification = VENDOR_CERTIFICATIONS.get(vendor)
        return CertificationStatus(
            vendor=vendor, certified=certification is not None, certification=certification
        )

    # -- write tools ------------------------------------------------------------

    async def record_custody_event(self, asset_id: str, event: CustodyEvent) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="custody.record_event",
            subject_type=SubjectType.ASSET,
            subject_ids=[asset_id],
            payload={"event": event.model_dump(mode="json")},
            evidence=[
                Evidence(
                    kind="document",
                    ref=f"custody_event:{event.event_id}",
                    summary=f"{event.kind} recorded by {event.actor}"
                    + (f" ({event.vendor})" if event.vendor else ""),
                    observed_at=event.occurred_at,
                )
            ],
            confidence=1.0,
            rationale=f"custodian {event.actor} recorded {event.kind} for {asset_id}",
        )
        return await self.emit(proposal)

    async def propose_disposal_authorization(
        self,
        asset_ids: list[str],
        vendor: str,
        rationale: str,
        evidence: list[Evidence],
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="disposal.authorize",
            subject_type=SubjectType.ASSET,
            subject_ids=asset_ids,
            payload={"vendor": vendor},
            evidence=evidence,
            confidence=1.0,
            rationale=rationale,
        )
        return await self.emit(proposal)


__all__ = ["CertificationStatus", "CustodyTools", "EmitFn", "VENDOR_CERTIFICATIONS"]
