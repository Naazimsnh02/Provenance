"""PRD §9 -- read routes over the provenance substrate: the decision ledger,
resolved asset state and custody, and ELP.

Grouped in one file because they are all reads over what the fleet has
already recorded, not a proposal's lifecycle (`routes_proposals.py`) or an
agent trigger (`routes_agents.py`). This is the view the ledger's own
docstring calls "the audit deliverable, not debug telemetry" -- the demo's
ledger-scroll beat is `GET /api/ledger` with nothing hidden.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status

from provenance.api.deps import get_stores
from provenance.models.assets import Asset
from provenance.models.custody import CustodyEvent
from provenance.models.entitlements import EffectiveLicensePosition
from provenance.models.facts import ProvenancedFact
from provenance.models.ledger import LedgerEntry
from provenance.store import Stores

router = APIRouter(tags=["ledger"])


@router.get("/api/ledger", response_model=list[LedgerEntry])
async def query_ledger(
    since: datetime | None = None,
    until: datetime | None = None,
    agent_id: str | None = None,
    action_kind: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    stores: Stores = Depends(get_stores),
) -> list[LedgerEntry]:
    return await stores.ledger.query(
        agent_id=agent_id,
        action_kind=action_kind,
        since=since,
        until=until,
        limit=limit,
    )


@router.get("/api/assets/{asset_id}", response_model=Asset)
async def get_asset(asset_id: str, stores: Stores = Depends(get_stores)) -> Asset:
    asset = await stores.assets.get(asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown asset {asset_id}")
    return asset


@router.get("/api/assets/{asset_id}/facts", response_model=list[ProvenancedFact])
async def get_asset_facts(
    asset_id: str,
    attribute: str | None = None,
    stores: Stores = Depends(get_stores),
) -> list[ProvenancedFact]:
    return await stores.assets.get_facts(asset_id, attribute=attribute)


@router.get("/api/assets/{asset_id}/custody", response_model=list[CustodyEvent])
async def get_asset_custody(
    asset_id: str, stores: Stores = Depends(get_stores)
) -> list[CustodyEvent]:
    return await stores.custody.for_asset(asset_id)


@router.get("/api/elp", response_model=list[EffectiveLicensePosition])
async def get_elp(
    publisher: str,
    stores: Stores = Depends(get_stores),
) -> list[EffectiveLicensePosition]:
    """Returns whatever ELP records exist. Position (`elp.recompute`, T0)
    writes these when it runs; publishers it hasn't run against yet simply
    have none, rather than a fabricated computation standing in."""
    return await stores.elp.for_publisher(publisher)
