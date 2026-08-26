"""The Attestor agent's tool surface. PRD §6.8.

`propose_assemble_pack` is the one tool that reaches the broker --
`evidence.assemble` (T0). Assembly itself is pure computation over an
already-queried ledger slice (`packs.py`); nothing here needs an LLM, because
PRD §6.8 draws the line at submission, not reasoning, and assembly has no
judgment call to make.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from provenance.agents.attestor.packs import assemble_pack
from provenance.agents.attestor.prompts import assembly_rationale
from provenance.models.attestor import EvidencePack, PackType
from provenance.models.facts import SubjectType
from provenance.models.ledger import LedgerEntry
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]

#: Evidence citations are capped, not omitted -- a pack backed by thousands of
#: ledger entries still needs a bounded `Proposal.evidence` list; the pack's
#: own `ledger_entry_ids` carries the full set.
_MAX_CITED_EVIDENCE = 20


@dataclass
class AttestorTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def query_ledger(
        self,
        agent_id: str | None = None,
        action_kind: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = 500,
    ) -> list[LedgerEntry]:
        return await self.stores.ledger.query(
            agent_id=agent_id, action_kind=action_kind, since=since, until=until, limit=limit
        )

    async def get_pack(self, pack_id: str) -> EvidencePack | None:
        return await self.stores.evidence_packs.get(pack_id)

    # -- write tools ------------------------------------------------------------

    async def propose_assemble_pack(
        self, pack_type: PackType, scope: dict, entries: list[LedgerEntry]
    ) -> Proposal:
        pack = assemble_pack(pack_type, scope, entries)
        evidence = [
            Evidence(kind="fact", ref=f"ledger:{entry_id}", summary="cited in evidence pack")
            for entry_id in pack.ledger_entry_ids[:_MAX_CITED_EVIDENCE]
        ]
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="evidence.assemble",
            subject_type=SubjectType.EVIDENCE_PACK,
            subject_ids=[pack.pack_id],
            payload={"pack": pack.model_dump(mode="json")},
            evidence=evidence,
            confidence=1.0,
            rationale=assembly_rationale(pack_type, len(entries), scope),
        )
        return await self.emit(proposal)


__all__ = ["AttestorTools", "EmitFn"]
