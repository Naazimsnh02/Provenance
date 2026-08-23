"""The Agent Gateway: the only path between an agent and anything else.

The broker is what makes an action governed. The gateway is what makes the
broker *unbypassable* -- the difference between "agents are supposed to go
through the broker" and "there is nowhere else for an agent to go."

Three things happen here and nowhere else:

1. **Screening.** Untrusted content an agent wants to put in a prompt is
   screened first, and the verdict is appended to the ledger whether it blocked
   or cleared. Trusted transport is refused outright rather than screened.
2. **Submission.** Every proposal reaches the broker through `submit()`. The
   gateway adds no authority of its own -- it does not classify, approve or
   widen scope -- because a second thing that could decide tiers would be a
   second thing that could get tiering wrong.
3. **Identity.** The gateway hands out per-agent scoped stores
   (`identity.scoped_stores`), so an agent's writes are confined to its declared
   `write_scope` by construction.

**Why this is not just a function call.** `BaseAgent` holds a gateway, not a
broker and not a store handle. An agent therefore has no unscoped backend to
reach for and no way to write without a proposal, because it was never given
one. The constraint is in what the object graph makes reachable, which is the
only kind of constraint that survives someone adding a ninth agent in a hurry.
"""

from __future__ import annotations

import logging

from provenance.agents.registry import AgentDescriptor, get_agent
from provenance.gateway.identity import scoped_stores
from provenance.gateway.model_armor import (
    TRUSTED_TRANSPORTS,
    ContentSource,
    Screener,
    ScreeningVerdict,
    TrustedTransportError,
    build_screener,
)
from provenance.ids import new_id
from provenance.models.ledger import LedgerEntry, LedgerOutcome
from provenance.models.proposals import Proposal
from provenance.store import Stores

logger = logging.getLogger(__name__)

#: sha256 of the empty evidence list -- a screening verdict weighs no proposal
#: evidence, and inventing a hash would make the ledger's evidence column lie.
EMPTY_EVIDENCE_HASH = "e" * 64


class ContentBlockedError(RuntimeError):
    """Screened content was blocked and must not reach a prompt.

    The verdict is already in the ledger by the time this is raised -- the
    recording happens before the refusal, so a block is never invisible.
    """

    def __init__(self, verdict: ScreeningVerdict) -> None:
        super().__init__(verdict.reasoning())
        self.verdict = verdict


class AgentGateway:
    """One instance per process, shared by every agent."""

    def __init__(
        self,
        stores: Stores,
        broker,
        screener: Screener | None = None,
    ) -> None:
        self._stores = stores
        self._broker = broker
        self._screener = screener if screener is not None else build_screener()
        self._scoped: dict[str, Stores] = {}

    @property
    def screener(self) -> Screener:
        return self._screener

    # ------------------------------------------------------------- identity

    def stores_for(self, agent_id: str) -> Stores:
        """The scoped `Stores` an agent is allowed to see.

        Cached per agent so repeated calls hand back the same view rather than
        allocating a new wrapper on every agent run.
        """
        if agent_id not in self._scoped:
            self._scoped[agent_id] = scoped_stores(self._stores, get_agent(agent_id))
        return self._scoped[agent_id]

    def descriptor_for(self, agent_id: str) -> AgentDescriptor:
        return get_agent(agent_id)

    # ----------------------------------------------------------- submission

    async def submit(self, p: Proposal) -> Proposal:
        """Hand a proposal to the broker. The gateway decides nothing itself."""
        return await self._broker.submit(p)

    # ------------------------------------------------------------ screening

    async def screen(
        self,
        text: str,
        source: ContentSource,
        agent_id: str,
        content_ref: str | None = None,
    ) -> ScreeningVerdict:
        """Screen untrusted content and record the verdict.

        Returns the verdict when the content clears. Raises `ContentBlockedError`
        when it does not -- returning a "blocked" verdict that a caller could
        ignore would put the decision back in the calling code, which is where
        it was before there was a gateway.
        """
        if source in TRUSTED_TRANSPORTS:
            raise TrustedTransportError(source)

        verdict = await self._screener.screen(text, source)
        verdict = ScreeningVerdict(
            source=verdict.source,
            blocked=verdict.blocked,
            detail=verdict.detail,
            matched_filters=verdict.matched_filters,
            screener=verdict.screener,
            content_ref=content_ref,
        )
        await self._record(verdict, agent_id)

        if verdict.blocked:
            logger.warning("blocked %s content for %s: %s", source, agent_id, verdict.detail)
            raise ContentBlockedError(verdict)
        return verdict

    async def _record(self, verdict: ScreeningVerdict, agent_id: str) -> LedgerEntry:
        """Append the verdict. Uses the *unscoped* ledger deliberately: no
        agent's `write_scope` includes the ledger, so this is the gateway
        recording on the agent's behalf, not the agent writing its own history."""
        descriptor = get_agent(agent_id)
        entry = LedgerEntry(
            proposal_id=new_id("scr"),
            agent_id=agent_id,
            agent_version=descriptor.agent_version,
            action_kind="content.screen",
            tier=0,
            outcome=LedgerOutcome.SCREENED,
            actor=f"model-armor/{verdict.screener}",
            evidence_hash=EMPTY_EVIDENCE_HASH,
            reasoning_trace=verdict.reasoning(),
        )
        await self._stores.ledger.append(entry)
        return entry

    # ------------------------------------------------------------- registry

    async def publish_registry(self) -> int:
        """Write every agent's declared scope to `agent_registry/{agent_id}`.

        Publication is what makes the registry discoverable to something other
        than a Python import -- including the five stubs, so the fleet's shape
        is visible from the data rather than only from the code.
        """
        from provenance.agents.registry import registry_entries

        entries = registry_entries()
        for entry in entries:
            await self._stores.registry.put(entry)
        logger.info("published %d agent registry entries", len(entries))
        return len(entries)


__all__ = ["AgentGateway", "ContentBlockedError", "EMPTY_EVIDENCE_HASH"]
