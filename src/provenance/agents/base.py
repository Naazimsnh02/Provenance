"""The common agent contract. PRD §6.

Every agent in the fleet -- built or stub -- is shaped the same way: it reads,
it reasons, and it emits `Proposal`s through `emit()`. Nothing else. `emit()`
checks the proposal against this object's own declared scope before handing it
to the broker, but that check is a fast local guard, not the authority: the
broker independently re-validates `allowed_action_kinds` and `risk_ceiling`
against `agents.registry.FLEET` and never trusts what an agent says about
itself. An agent that could widen its own scope by asserting a wider one would
make the registry decorative.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from provenance.agents.registry import AgentDescriptor, get_agent
from provenance.models.proposals import Proposal
from provenance.store import Stores

TriggerKind = Literal["scheduled_sweep", "pubsub_delta", "backlog_sweep", "manual"]


@dataclass(frozen=True)
class Trigger:
    """What woke the agent up, and anything the caller wants to hand it.

    `payload` is deliberately untyped: a scheduled sweep needs nothing, a
    Pub/Sub delta might carry the specific record ids that changed, and a
    manual/test trigger might carry a whole batch. Each agent documents what
    it reads out of its own trigger payload.
    """

    kind: TriggerKind
    payload: dict[str, Any] = field(default_factory=dict)


class AgentScopeError(RuntimeError):
    """An agent tried to emit an action kind outside its own declared scope.

    Raised before the proposal ever reaches the broker. The broker would also
    catch this (it re-checks independently), but failing fast here means a
    bug in an agent's own logic shows up at the call site instead of as a
    refused proposal three layers away.
    """


class BaseAgent(ABC):
    """PRD §6 common contract.

    `agent_id` is a class attribute so the registry lookup in `__init__` does
    not depend on construction order; `agent_version`, `plane`, `risk_ceiling`
    and `allowed_action_kinds` are read from the agent's own `AgentDescriptor`
    rather than duplicated on the instance, so there is exactly one place
    (`agents/registry.py`) where an agent's scope is declared.
    """

    agent_id: ClassVar[str]

    def __init__(self, stores: Stores, broker) -> None:
        """`broker` may be an `ActionBroker` or an `AgentGateway`.

        Both expose `submit()`, which is all an agent needs. When it is a
        gateway -- the production path, built in `api/main.py` -- the agent's
        stores are swapped for the gateway's *scoped* view, so its writes are
        confined to its registry `write_scope` without the agent participating
        in its own confinement. Tests and single-agent scripts may still pass a
        bare broker; they then run unscoped, which is the honest reading of
        "nothing enforced identity here."
        """
        self.descriptor: AgentDescriptor = get_agent(self.agent_id)
        self._gateway = broker if hasattr(broker, "stores_for") else None
        self._stores = self._gateway.stores_for(self.agent_id) if self._gateway else stores
        self._broker = broker

    @property
    def stores(self) -> Stores:
        return self._stores

    @property
    def gateway(self):
        """The gateway, when one was supplied.

        `None` means no screening path is available -- an agent that needs to
        read untrusted content must check for that rather than assume, because
        silently skipping Model Armor is the one failure mode screening exists
        to prevent.
        """
        return self._gateway

    @property
    def agent_version(self) -> str:
        return self.descriptor.agent_version

    @property
    def plane(self) -> str:
        return self.descriptor.plane

    @property
    def risk_ceiling(self) -> int:
        return self.descriptor.risk_ceiling

    @property
    def allowed_action_kinds(self) -> frozenset[str]:
        return self.descriptor.allowed_action_kinds

    @property
    def agent_identity(self) -> str:
        return self.descriptor.identity

    @abstractmethod
    async def run(self, trigger: Trigger) -> list[Proposal]:
        """Do the work for one trigger and return every proposal emitted."""

    async def emit(self, p: Proposal) -> Proposal:
        if p.action_kind not in self.allowed_action_kinds:
            raise AgentScopeError(
                f"{self.agent_id} may not emit {p.action_kind}; its registry "
                f"entry allows {sorted(self.allowed_action_kinds)}"
            )
        return await self._broker.submit(p)
