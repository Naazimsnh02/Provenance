"""The Custody agent. PRD §6.7.

`run()` handles three distinct triggers against one `trigger.payload` shape
each, since Custody's three jobs don't share an input:

1. **`custody_events`** -- a batch of handoff events arriving from a vendor
   feed or a manual entry (an asset was collected, sanitized, certified
   destroyed...). Each becomes one `custody.record_event` proposal (T0).
2. **`disposal_batch`** -- `{"vendor": ..., "asset_ids": [...]}`, a release
   decision. Withheld locally (no proposal emitted) unless the vendor is on
   the certification roster; assets whose existing chain already has a gap
   are excluded from the batch rather than blocking the rest. What survives
   both checks becomes one `disposal.authorize` proposal (T2 -- a named human
   still has to approve it; this only decides what reaches that gate).
3. **Neither present** -- the scheduled custody-chain audit: every asset
   `AWAITING_DISPOSAL` is checked for a chain gap and the result is recorded
   on `self.last_audit_gaps` for the demo/API to surface. This trigger writes
   nothing; PRD §6.7's acceptance criteria asks that a broken chain be
   *detected and reported*, not acted on.

The deregistration invariant itself is never re-implemented here -- it is
enforced at the repository (`AssetRepository.assert_deregistration_allowed`,
called from `transition_lifecycle`) and independently expressed as a pure
function in `invariants.py`. Custody's job is upstream of that: get the
custody trail recorded and the disposal decision governed so the invariant
has evidence to check when someone eventually asks for deregistration.
"""

from __future__ import annotations

from typing import Any

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.custody.invariants import ChainGap
from provenance.agents.custody.prompts import disposal_authorization_rationale
from provenance.agents.custody.tools import CustodyTools
from provenance.models.custody import CustodyEvent
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores


class CustodyAgent(BaseAgent):
    agent_id = "custody"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = CustodyTools(
            stores=stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_audit_gaps: dict[str, list[ChainGap]] | None = None

    # ------------------------------------------------------------------ run

    async def run(self, trigger: Trigger) -> list[Proposal]:
        events_payload = trigger.payload.get("custody_events")
        disposal_batch = trigger.payload.get("disposal_batch")

        if events_payload is None and disposal_batch is None:
            self.last_audit_gaps = await self._audit_awaiting_disposal()
            return []

        proposals: list[Proposal] = []
        if events_payload:
            for item in events_payload:
                proposals.append(await self._record_event(item))
        if disposal_batch:
            proposal = await self._authorize_disposal(disposal_batch)
            if proposal is not None:
                proposals.append(proposal)
        return proposals

    # ------------------------------------------------------------- events

    async def _record_event(self, item: dict[str, Any]) -> Proposal:
        asset_id = item["asset_id"]
        raw_event = item["event"]
        event = (
            raw_event
            if isinstance(raw_event, CustodyEvent)
            else CustodyEvent.model_validate({**raw_event, "asset_id": asset_id})
        )
        return await self._tools.record_custody_event(asset_id, event)

    # ----------------------------------------------------------- disposal

    async def _authorize_disposal(self, batch: dict[str, Any]) -> Proposal | None:
        vendor = batch.get("vendor")
        asset_ids: list[str] = list(batch.get("asset_ids") or [])
        if not vendor or not asset_ids:
            return None

        status = await self._tools.verify_vendor_certification(vendor)
        if not status.certified:
            # Withheld, not refused-and-logged: no proposal ever existed to
            # refuse. The certification gate lives here, before the broker,
            # because it is Custody's own scope check -- the broker has no
            # opinion on ITAD vendor certification.
            return None

        ready_ids: list[str] = []
        for asset_id in asset_ids:
            gaps = await self._tools.find_chain_gaps(asset_id)
            if not gaps:
                ready_ids.append(asset_id)
        if not ready_ids:
            return None

        evidence = [
            Evidence(
                kind="computation",
                ref="custody.verify_vendor_certification",
                summary=f"{vendor} certified under {status.certification}",
            )
        ]
        rationale = disposal_authorization_rationale(ready_ids, vendor, str(status.certification))
        return await self._tools.propose_disposal_authorization(
            ready_ids, vendor, rationale, evidence
        )

    # --------------------------------------------------------------- audit

    async def _audit_awaiting_disposal(self) -> dict[str, list[ChainGap]]:
        assets = await self._tools.get_assets_in_disposal_pipeline()
        report: dict[str, list[ChainGap]] = {}
        for asset in assets:
            gaps = await self._tools.find_chain_gaps(asset.asset_id)
            if gaps:
                report[asset.asset_id] = gaps
        return report


__all__ = ["CustodyAgent"]
