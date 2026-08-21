"""Executors for Custody's two action kinds.

`disposal.authorize` is T2: it never executes without a named human approval,
and the repository's deregistration invariant still applies underneath it. An
approval authorises the disposal; it does not waive the requirement for a
destruction certificate.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.assets import AssetLifecycleState
from provenance.models.custody import CustodyEvent
from provenance.models.proposals import Proposal


class RecordCustodyEventExecutor(BaseExecutor):
    """`custody.record_event` (T0) — append one link to the chain of custody."""

    action_kind = "custody.record_event"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        chain = await self._stores.custody.for_asset(p.subject_ids[0])
        return {"chain_length": len(chain), "kinds": [e.kind for e in chain]}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        raw_event = p.payload.get("event")
        if not raw_event:
            raise ExecutorError("custody.record_event requires payload.event")

        event = CustodyEvent.model_validate({**raw_event, "asset_id": asset_id})

        existing = await self._stores.custody.for_asset(asset_id)
        duplicate = any(
            e.kind == event.kind and e.occurred_at == event.occurred_at for e in existing
        )
        if duplicate:
            # The custody audit runs on a schedule; the same collection event
            # arriving twice must not lengthen the chain.
            return ExecutionResult(
                ok=True,
                detail=f"custody event {event.kind} at {event.occurred_at.isoformat()} "
                "already recorded",
                extra={"idempotent_skip": True},
            )

        await self._stores.custody.put(event)
        chain = await self._stores.custody.for_asset(asset_id)
        return ExecutionResult(
            ok=True,
            detail=f"recorded {event.kind} for {asset_id}",
            after_state={"chain_length": len(chain), "kinds": [e.kind for e in chain]},
        )


class DisposalAuthorizationExecutor(BaseExecutor):
    """`disposal.authorize` (T2) — release assets to an ITAD vendor.

    Runs only after a named human approves. The lifecycle move it makes is
    `AWAITING_DISPOSAL -> DISPOSED`; the further move to `DEREGISTERED` stays
    gated on a destruction certificate, and no approval unlocks it.
    """

    action_kind = "disposal.authorize"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        states = {}
        for asset_id in p.subject_ids:
            asset = await self._stores.assets.get(asset_id)
            states[asset_id] = str(asset.lifecycle_state) if asset else None
        return {"lifecycle_states": states, "vendor": p.payload.get("vendor")}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        vendor = p.payload.get("vendor")
        if not vendor:
            raise ExecutorError("disposal.authorize requires payload.vendor")

        moved: list[str] = []
        skipped: list[str] = []
        for asset_id in p.subject_ids:
            asset = await self._stores.assets.get(asset_id)
            if asset is None:
                raise ExecutorError(f"disposal.authorize cannot resolve asset {asset_id}")
            if asset.lifecycle_state is AssetLifecycleState.DISPOSED:
                skipped.append(asset_id)
                continue
            await self._stores.assets.transition_lifecycle(
                asset_id, AssetLifecycleState.DISPOSED
            )
            moved.append(asset_id)

        return ExecutionResult(
            ok=True,
            detail=f"authorized disposal of {len(moved)} asset(s) to {vendor}"
            + (f"; {len(skipped)} already disposed" if skipped else ""),
            after_state={"disposed": moved, "already_disposed": skipped, "vendor": vendor},
            extra={"idempotent_skip": not moved},
        )
