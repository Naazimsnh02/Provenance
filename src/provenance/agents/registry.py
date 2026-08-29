"""The declared scope of every agent in the fleet.

This is the broker's independent copy of what each agent is allowed to do. An
agent also declares `risk_ceiling` and `allowed_action_kinds` on itself, and the
broker ignores that declaration entirely — it looks the agent up here instead.
Trusting a proposal's own account of what its author may do would make the
scoping decorative.

All eight agents are registered and built.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Plane = Literal["data", "action", "governance"]
BuildState = Literal["built", "stub"]


@dataclass(frozen=True)
class AgentDescriptor:
    agent_id: str
    agent_version: str
    plane: Plane
    risk_ceiling: int
    allowed_action_kinds: frozenset[str]
    build_state: BuildState
    summary: str
    write_scope: frozenset[str] = field(default_factory=frozenset)
    """Collections this agent's executors may write. Agent Identity (1H) is
    configured from this: Normalizer writes normalization tables and nothing
    else; Custody authorizes pickups but never touches entitlements."""
    tracks_funnel: bool = False
    """Whether this agent's `.run()` sets `self.last_run_stats` (a
    `FunnelStats`) -- Custody reports `last_audit_gaps` instead and Attestor
    reports neither, so the console's funnel card should not claim either of
    them "hasn't run yet" when the truth is they never will."""

    @property
    def identity(self) -> str:
        return f"{self.agent_id}@{self.agent_version}"

    def may_emit(self, action_kind: str) -> bool:
        return action_kind in self.allowed_action_kinds


FLEET: dict[str, AgentDescriptor] = {
    # ---------------- data plane ----------------
    "resolver": AgentDescriptor(
        agent_id="resolver",
        agent_version="1.0.0",
        plane="data",
        risk_ceiling=1,
        allowed_action_kinds=frozenset(
            {
                "cmdb.ci.merge",
                "cmdb.ci.split",
                "cmdb.field.correct",
                "cmdb.ci.retire",
                "asset.link_purchase",
                "cmdb.servicenow.correct",
            }
        ),
        build_state="built",
        summary="Cross-source identity resolution over the reconciliation residual.",
        write_scope=frozenset({"assets", "assets/*/facts"}),
        tracks_funnel=True,
    ),
    "normalizer": AgentDescriptor(
        agent_id="normalizer",
        agent_version="1.0.0",
        plane="data",
        risk_ceiling=0,
        allowed_action_kinds=frozenset({"software.normalize.map"}),
        build_state="built",
        summary="Software identity for the long tail no catalogue commits to.",
        write_scope=frozenset({"raw_installs", "software_titles"}),
        tracks_funnel=True,
    ),
    "position": AgentDescriptor(
        agent_id="position",
        agent_version="1.0.0",
        plane="data",
        risk_ceiling=2,
        allowed_action_kinds=frozenset({"elp.recompute", "purchase.order.place"}),
        build_state="built",
        summary="Effective license position: metric-aware consumption over installs and "
        "host data, with product-use-rights and coverage checks.",
        write_scope=frozenset({"elp"}),
        tracks_funnel=True,
    ),
    # ---------------- action plane ----------------
    "lifecycle": AgentDescriptor(
        agent_id="lifecycle",
        agent_version="1.0.0",
        plane="action",
        risk_ceiling=2,
        allowed_action_kinds=frozenset(
            {
                "provisioning.request.open",
                "hardware.stock.reserve",
                "recovery.chase.open",
                "saas.seat.suspend",
                "saas.seat.revoke",
                "device.wipe",
            }
        ),
        build_state="built",
        summary="Joiner / mover / leaver lifecycle, including rehire and "
        "contractor-to-FTE transitions.",
        write_scope=frozenset({"seats", "assets"}),
        tracks_funnel=True,
    ),
    "steward": AgentDescriptor(
        agent_id="steward",
        agent_version="1.0.0",
        plane="action",
        risk_ceiling=2,
        allowed_action_kinds=frozenset(
            {"saas.seat.suspend", "license.reclaim_paid", "cmdb.ci.retire"}
        ),
        build_state="built",
        summary="Utilisation and reclaim: suspends idle seats with a rollback window.",
        write_scope=frozenset({"seats", "assets"}),
        tracks_funnel=True,
    ),
    "renewal": AgentDescriptor(
        agent_id="renewal",
        agent_version="1.0.0",
        plane="action",
        risk_ceiling=2,
        allowed_action_kinds=frozenset(
            {"renewal.draft", "vendor.email.send", "purchase.order.place"}
        ),
        build_state="built",
        summary="Contract and vendor cycle: decision-window scan, deterministic "
        "renewal recommendation, and a per-vendor negotiation memory.",
        write_scope=frozenset({"contracts", "negotiation_memory"}),
        tracks_funnel=True,
    ),
    "custody": AgentDescriptor(
        agent_id="custody",
        agent_version="1.0.0",
        plane="action",
        risk_ceiling=2,
        allowed_action_kinds=frozenset({"custody.record_event", "disposal.authorize"}),
        build_state="built",
        summary="Disposal and chain of custody, including the deregistration invariant.",
        write_scope=frozenset({"custody_events", "assets"}),
    ),
    # ---------------- governance plane ----------------
    "attestor": AgentDescriptor(
        agent_id="attestor",
        agent_version="1.0.0",
        plane="governance",
        risk_ceiling=0,
        allowed_action_kinds=frozenset({"evidence.assemble"}),
        build_state="built",
        summary="Evidence assembly over the ledger for audit-ready attestations.",
        write_scope=frozenset({"evidence_packs"}),
    ),
}


class UnknownAgentError(KeyError):
    """A proposal arrived from an agent that is not in the registry.

    Refused rather than defaulted: an unregistered agent has no declared scope,
    so there is nothing to validate it against, and admitting it would let any
    caller invent an identity that passes every check by having none.
    """

    def __init__(self, agent_id: str) -> None:
        super().__init__(agent_id)
        self.agent_id = agent_id

    def __str__(self) -> str:
        return f"agent {self.agent_id!r} is not published in the agent registry"


def get_agent(agent_id: str) -> AgentDescriptor:
    try:
        return FLEET[agent_id]
    except KeyError as exc:
        raise UnknownAgentError(agent_id) from exc


def registry_entries() -> list[dict[str, object]]:
    """Serialisable rows for `agent_registry/{agent_id}` (published in 1H)."""
    return [
        {
            "agent_id": d.agent_id,
            "agent_version": d.agent_version,
            "plane": d.plane,
            "risk_ceiling": d.risk_ceiling,
            "allowed_action_kinds": sorted(d.allowed_action_kinds),
            "write_scope": sorted(d.write_scope),
            "build_state": d.build_state,
            "summary": d.summary,
            "tracks_funnel": d.tracks_funnel,
        }
        for d in sorted(FLEET.values(), key=lambda d: d.agent_id)
    ]
