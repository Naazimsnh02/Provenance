"""PRD §9 -- attestor routes.

`POST /api/attestor/packs` runs the Attestor agent through the same
gateway/broker path every other agent uses (`evidence.assemble` is a
governed T0 proposal, not a bespoke write) and returns the assembled pack.
`GET /api/attestor/packs/{pack_id}` reads back whatever that proposal's
executor persisted. `fmt="md"` renders the pack as a scannable Markdown
document (the shape an evidence pack export actually needs to be handed to a
reviewer); `fmt="json"` returns the model as-is.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from provenance.agents.attestor.agent import AttestorAgent
from provenance.agents.base import Trigger
from provenance.api.deps import get_gateway, get_stores
from provenance.gateway import AgentGateway
from provenance.models.attestor import EvidencePack
from provenance.store import Stores

router = APIRouter(prefix="/api/attestor", tags=["attestor"])


class PackRequest(BaseModel):
    pack_type: str = "reconciliation_summary"
    scope: dict = {}
    agent_id: str | None = None
    action_kind: str | None = None
    limit: int = 500


@router.post("/packs")
async def create_pack(
    body: PackRequest,
    stores: Stores = Depends(get_stores),
    gateway: AgentGateway = Depends(get_gateway),
) -> EvidencePack:
    agent = AttestorAgent(stores, gateway)
    proposals = await agent.run(
        Trigger(
            kind="manual",
            payload={
                "pack_type": body.pack_type,
                "scope": body.scope,
                "agent_id": body.agent_id,
                "action_kind": body.action_kind,
                "limit": body.limit,
            },
        )
    )
    pack_payload = proposals[0].payload["pack"]
    return EvidencePack.model_validate(pack_payload)


def _to_markdown(pack: EvidencePack) -> str:
    lines = [
        f"# Evidence pack: {pack.pack_type.value}",
        f"_generated {pack.generated_at.isoformat()}_",
        "",
        f"**Scope:** {pack.scope or 'none'}",
        "",
        f"**Summary:** {pack.summary}",
        "",
        "## Findings",
    ]
    lines.extend(f"- {finding}" for finding in pack.findings)
    lines.append("")
    lines.append(f"## Cited ledger entries ({len(pack.ledger_entry_ids)})")
    lines.extend(f"- {entry_id}" for entry_id in pack.ledger_entry_ids)
    return "\n".join(lines)


@router.get("/packs/{pack_id}")
async def get_pack(
    pack_id: str, fmt: str = "json", stores: Stores = Depends(get_stores)
) -> EvidencePack | str:
    pack = await stores.evidence_packs.get(pack_id)
    if pack is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown evidence pack {pack_id}")
    if fmt == "md":
        return _to_markdown(pack)
    return pack
