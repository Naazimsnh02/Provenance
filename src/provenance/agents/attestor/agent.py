"""The Attestor agent. PRD §6.8.

`run()` reads `trigger.payload`:

- `pack_type` (required) -- one of `PackType`'s six values.
- `scope` (optional) -- forwarded to the assembler (e.g. `{"publisher": "IBM"}`
  for `elp_publisher`) and also used to build the ledger query.
- `agent_id`, `action_kind`, `since`, `until` (all optional) -- narrow the
  ledger slice the pack is built from. Omitting all four assembles from the
  whole ledger, which is what the demo's default "assemble a reconciliation
  summary" run does.

Attestor is triggered on demand (PRD §6.8: "T0 for assembly"); there is no
scheduled sweep, because there is no queue of stale packs to work through --
every call assembles fresh from whatever the ledger holds right now.
"""

from __future__ import annotations

from provenance.agents.attestor.tools import AttestorTools
from provenance.agents.base import BaseAgent, Trigger
from provenance.models.attestor import PackType
from provenance.models.proposals import Proposal
from provenance.store import Stores


class AttestorAgent(BaseAgent):
    agent_id = "attestor"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = AttestorTools(
            stores=self.stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )

    async def run(self, trigger: Trigger) -> list[Proposal]:
        raw_pack_type = trigger.payload.get("pack_type", PackType.RECONCILIATION_SUMMARY.value)
        pack_type = PackType(raw_pack_type)
        scope: dict = trigger.payload.get("scope") or {}

        entries = await self._tools.query_ledger(
            agent_id=trigger.payload.get("agent_id"),
            action_kind=trigger.payload.get("action_kind"),
            since=trigger.payload.get("since"),
            until=trigger.payload.get("until"),
            limit=trigger.payload.get("limit", 500),
        )
        proposal = await self._tools.propose_assemble_pack(pack_type, scope, entries)
        return [proposal]


__all__ = ["AttestorAgent"]
