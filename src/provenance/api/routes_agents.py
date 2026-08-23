"""PRD §9 -- manual agent triggers, plus the published fleet registry.

`GET /api/agents` is not in the PRD's literal route list but belongs in this
file by the same logic as everything else in it: the fleet's shape -- three
agents built, five honestly registered as `stub` -- is exactly what
`agents/registry.py` already exposes via `registry_entries()`, and the demo
UI needs a fleet view to render that honestly rather than only in the video.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from provenance.agents.base import Trigger, TriggerKind
from provenance.agents.custody.agent import CustodyAgent
from provenance.agents.normalizer.agent import NormalizerAgent
from provenance.agents.registry import FLEET, registry_entries
from provenance.agents.resolver.agent import ResolverAgent
from provenance.api.deps import get_gateway, get_stores
from provenance.gateway import AgentGateway
from provenance.models.proposals import Proposal
from provenance.store import Stores

router = APIRouter(prefix="/api/agents", tags=["agents"])

#: Only the Phase 1 built agents are runnable. Everything else in `FLEET` is
#: `stub` and answers 501 rather than being silently absent from this map.
_BUILT: dict[str, type] = {
    "resolver": ResolverAgent,
    "normalizer": NormalizerAgent,
    "custody": CustodyAgent,
}


class RunRequest(BaseModel):
    trigger_kind: TriggerKind = "manual"
    payload: dict[str, Any] = {}


@router.get("")
async def list_agents() -> list[dict[str, object]]:
    return registry_entries()


class RunResponse(BaseModel):
    proposals: list[Proposal]
    funnel: dict[str, Any] | None = None
    """`FunnelStats` off the agent's own run, when it tracks one (Resolver,
    Normalizer). This is the 0:30/1:15 demo beat -- candidate pairs -> blocked
    -> deterministic -> residual -> human queue -- surfaced without a second
    query, since the counters live only on the agent instance that just ran."""
    custody_chain_gaps: dict[str, list[dict[str, Any]]] | None = None
    """Custody's scheduled audit trigger (no `custody_events`/`disposal_batch`
    in the payload) writes nothing and reports gaps on `last_audit_gaps`
    instead -- surfaced here for the same reason as `funnel`."""


@router.post("/{agent_id}/run", response_model=RunResponse)
async def run_agent(
    agent_id: str,
    body: RunRequest = RunRequest(),
    stores: Stores = Depends(get_stores),
    gateway: AgentGateway = Depends(get_gateway),
) -> RunResponse:
    descriptor = FLEET.get(agent_id)
    if descriptor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown agent {agent_id}")

    agent_cls = _BUILT.get(agent_id)
    if agent_cls is None:
        raise HTTPException(
            501,
            f"{agent_id} is specified in the PRD ({descriptor.summary}) but not "
            "built in Phase 1 -- registered as a stub, not faked",
        )

    # The gateway, not the broker: the agent then reads through its scoped
    # stores and has no unscoped write path to reach for.
    agent = agent_cls(stores, gateway)
    proposals = await agent.run(Trigger(kind=body.trigger_kind, payload=body.payload))

    funnel = None
    stats = getattr(agent, "last_run_stats", None)
    if stats is not None:
        funnel = dataclasses.asdict(stats)
        if hasattr(stats, "llm_residual_ratio"):
            funnel["llm_residual_ratio"] = stats.llm_residual_ratio

    chain_gaps = None
    gaps = getattr(agent, "last_audit_gaps", None)
    if gaps is not None:
        chain_gaps = {
            asset_id: [dataclasses.asdict(gap) for gap in asset_gaps]
            for asset_id, asset_gaps in gaps.items()
        }

    return RunResponse(proposals=proposals, funnel=funnel, custody_chain_gaps=chain_gaps)
