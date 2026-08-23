"""The Resolver's tool surface. PRD §6.1.

Four of these (`propose_merge`, `propose_split`, `propose_field_correction`)
end in a `Proposal` -- they build one and hand it to `emit`, which is the
agent's own scope-checked path to the broker. `flag_contested` is the odd one
out by design: it returns `None`, not a `Proposal`, because a contested flag
is not an action with a risk tier -- it is a direct write to the Resolver's
own data-plane state (`identity_contested`) that blocks every future
action-plane proposal against that asset at the broker's identity floor
(PRD §3.2). Wiring it through the broker would give it a tier it does not
have and cannot need.

The four read tools are plain queries; nothing here decides anything on their
own. Bundled as one dataclass rather than free functions so a fake with a
canned `emit` can stand in for tests without touching Firestore or the broker.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from provenance.models.assets import Asset
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.ledger import LedgerEntry
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]


@dataclass
class ResolverTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def get_asset_facts(
        self, asset_id: str, attribute: str | None = None
    ) -> list[ProvenancedFact]:
        return await self.stores.assets.get_facts(
            asset_id, attribute=attribute, include_superseded=False
        )

    async def get_source_record(
        self, source: SourceSystem, record_id: str
    ) -> dict[str, Any] | None:
        return await self.stores.source_records.get(source, record_id)

    async def get_lifecycle_history(self, asset_id: str) -> list[LedgerEntry]:
        """Every ledger entry for a proposal that named this asset, oldest first."""
        proposals = await self.stores.proposals.query(
            filters=[("subject_ids", "array_contains", asset_id)],
            order_by=[("created_at", "asc")],
        )
        history: list[LedgerEntry] = []
        for p in proposals:
            history.extend(await self.stores.ledger.for_proposal(p.proposal_id))
        return history

    async def search_similar_assets(
        self,
        serial_fragment: str | None = None,
        hostname: str | None = None,
        mac: str | None = None,
        limit: int = 10,
    ) -> list[Asset]:
        candidates = await self.stores.assets.all()
        normalized_mac = (
            mac.replace(":", "").replace("-", "").replace(".", "").upper() if mac else None
        )
        matches: list[Asset] = []
        for a in candidates:
            if (
                serial_fragment
                and a.serial_number
                and serial_fragment.lower() in a.serial_number.lower()
            ):
                matches.append(a)
                continue
            if hostname and any(hostname.lower() in h.lower() for h in a.hostnames):
                matches.append(a)
                continue
            if normalized_mac and normalized_mac in a.mac_addresses:
                matches.append(a)
                continue
        return matches[:limit]

    # -- write tools ------------------------------------------------------------

    async def propose_merge(
        self,
        primary_asset_id: str,
        duplicate_asset_id: str,
        rationale: str,
        evidence: list[Evidence],
        confidence: float,
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="cmdb.ci.merge",
            subject_type=SubjectType.ASSET,
            subject_ids=[primary_asset_id, duplicate_asset_id],
            payload={
                "primary_asset_id": primary_asset_id,
                "duplicate_asset_id": duplicate_asset_id,
            },
            evidence=evidence,
            confidence=confidence,
            rationale=rationale,
        )
        return await self.emit(proposal)

    async def propose_split(
        self,
        asset_id: str,
        split_spec: dict[str, Any],
        rationale: str,
        evidence: list[Evidence],
        confidence: float,
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="cmdb.ci.split",
            subject_type=SubjectType.ASSET,
            subject_ids=[asset_id],
            payload={"split_spec": split_spec},
            evidence=evidence,
            confidence=confidence,
            rationale=rationale,
        )
        return await self.emit(proposal)

    async def propose_field_correction(
        self,
        asset_id: str,
        attribute: str,
        value: Any,
        rationale: str,
        evidence: list[Evidence],
        confidence: float = 1.0,
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="cmdb.field.correct",
            subject_type=SubjectType.ASSET,
            subject_ids=[asset_id],
            payload={"attribute": attribute, "value": value},
            evidence=evidence,
            confidence=confidence,
            rationale=rationale,
        )
        return await self.emit(proposal)

    async def flag_contested(self, asset_id: str, reason: str, confidence: float = 0.0) -> None:
        """Mark identity contested. No `Proposal`, no tier -- see module docstring."""
        await self.stores.assets.mark_contested(asset_id, confidence)


__all__ = ["EmitFn", "ResolverTools"]
