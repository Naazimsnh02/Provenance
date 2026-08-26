"""PRD §9 -- manual agent triggers, plus the published fleet registry.

`GET /api/agents` is not in the PRD's literal route list but belongs in this
file by the same logic as everything else in it: the fleet's shape is
exactly what `agents/registry.py` already exposes via `registry_entries()`,
and the demo UI needs a fleet view to render that rather than only in the
video. All eight agents are `built` as of this file; `_BUILT` stays a
separate map (not just a `build_state` filter over `FLEET`) so a future
agent added to the registry before its class exists still 404s cleanly
through `FLEET.get()` rather than crashing on an import that isn't there yet.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from provenance.agents.attestor.agent import AttestorAgent
from provenance.agents.base import Trigger, TriggerKind
from provenance.agents.custody.agent import CustodyAgent
from provenance.agents.lifecycle.agent import LifecycleAgent
from provenance.agents.normalizer.agent import NormalizerAgent
from provenance.agents.position.agent import PositionAgent
from provenance.agents.registry import FLEET, registry_entries
from provenance.agents.renewal.agent import RenewalAgent
from provenance.agents.resolver.agent import ResolverAgent
from provenance.agents.steward.agent import StewardAgent
from provenance.api.deps import get_gateway, get_stores
from provenance.gateway import AgentGateway
from provenance.models.proposals import Proposal
from provenance.store import Stores

router = APIRouter(prefix="/api/agents", tags=["agents"])

#: Agents runnable via this route. All eight agents in `FLEET` are `built`
#: and present here; a future agent registered before its class exists
#: would answer 501 rather than being silently absent from this map.
_BUILT: dict[str, type] = {
    "resolver": ResolverAgent,
    "normalizer": NormalizerAgent,
    "custody": CustodyAgent,
    "attestor": AttestorAgent,
    "steward": StewardAgent,
    "position": PositionAgent,
    "renewal": RenewalAgent,
    "lifecycle": LifecycleAgent,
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
            f"{agent_id} is registered ({descriptor.summary}) but has no runnable "
            "implementation",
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
