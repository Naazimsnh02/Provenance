"""PRD §9 -- attestor routes.

Attestor is specified but deliberately not built in Phase 1 (PRD §12):
publishing a real evidence pack and having a compliance reviewer mark it up is
Phase 2 scope, against real data. These routes are registered because PRD §9
lists them in the API surface, and they answer honestly with 501 rather than
fabricating a pack -- the same posture the stub registry entries take.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/attestor", tags=["attestor"])

_NOT_BUILT = (
    "attestor is specified in PRD §6.8 but not built in Phase 1; evidence "
    "packs are Phase 2 scope, published against a real, compliance-reviewed "
    "sample (PRD §12)"
)


class PackRequest(BaseModel):
    pack_type: str
    scope: dict = {}


@router.post("/packs")
async def create_pack(body: PackRequest) -> None:
    raise HTTPException(501, _NOT_BUILT)


@router.get("/packs/{pack_id}")
async def get_pack(pack_id: str, fmt: str = "json") -> None:
    raise HTTPException(501, _NOT_BUILT)
