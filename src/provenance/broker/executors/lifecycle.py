"""Executors for Lifecycle's action kinds. PRD §6.4.

`saas.seat.suspend` has no executor here -- Steward's `SeatSuspendExecutor`
(`broker/executors/steward.py`) already owns that action kind, and one
executor serves every agent allowed to emit it (see the comment at the top
of `broker/executors/steward.py`). Lifecycle's mover path reuses it as-is.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.assets import AssetLifecycleState
from provenance.models.proposals import Proposal


class RecoveryChaseExecutor(BaseExecutor):
    """`recovery.chase.open` (T1) -- no ticketing system in scope; the chase
    schedule itself is the record, echoed into `after_state`. Withdrawal on
    rollback is a no-op the same way `RenewalDraftExecutor`'s is."""

    action_kind = "recovery.chase.open"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        return {"person_id": p.payload.get("person_id")}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        schedule = p.payload.get("schedule")
        if not schedule:
            raise ExecutorError("recovery.chase.open requires payload.schedule")
        return ExecutionResult(
            ok=True,
            detail=f"opened recovery chase for {p.payload.get('person_id')} "
            f"({len(schedule)}-step schedule)",
            after_state={"person_id": p.payload.get("person_id"), "steps": len(schedule)},
            rollback_token=str(p.payload.get("person_id")),
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        return ExecutionResult(ok=True, detail="recovery chase withdrawn")


class ProvisioningRequestExecutor(BaseExecutor):
    """`provisioning.request.open` (T1) -- no ITSM integration in scope."""

    action_kind = "provisioning.request.open"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        return {"person_id": p.payload.get("person_id")}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        person_id = p.payload.get("person_id")
        if not person_id:
            raise ExecutorError("provisioning.request.open requires payload.person_id")
        return ExecutionResult(
            ok=True,
            detail=f"opened provisioning request for {person_id}",
            after_state={"person_id": person_id, "title_ids": p.payload.get("title_ids", [])},
            rollback_token=str(person_id),
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        return ExecutionResult(ok=True, detail="provisioning request withdrawn")


class HardwareStockReserveExecutor(BaseExecutor):
    """`hardware.stock.reserve` (T1) -- no warehouse/stock system in scope."""

    action_kind = "hardware.stock.reserve"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        return {"person_id": p.payload.get("person_id")}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        person_id = p.payload.get("person_id")
        if not person_id:
            raise ExecutorError("hardware.stock.reserve requires payload.person_id")
        return ExecutionResult(
            ok=True,
            detail=f"reserved {p.payload.get('hardware_sku')} for {person_id}",
            after_state={"person_id": person_id, "hardware_sku": p.payload.get("hardware_sku")},
            rollback_token=str(person_id),
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        return ExecutionResult(ok=True, detail="hardware reservation released")


class SeatRevokeExecutor(BaseExecutor):
    """`saas.seat.revoke` (T2) -- irreversible offboarding step, distinct
    from Steward's `license.reclaim_paid` (which is a utilisation reclaim,
    not an offboarding one) even though both land the seat in `revoked`."""

    action_kind = "saas.seat.revoke"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        seat = await self._stores.seats.get(p.subject_ids[0])
        return {"status": seat.status} if seat else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        seat_id = p.subject_ids[0]
        seat = await self._stores.seats.get(seat_id)
        if seat is None:
            raise ExecutorError(f"saas.seat.revoke cannot resolve seat {seat_id}")

        if seat.status == "revoked":
            return ExecutionResult(
                ok=True, detail=f"{seat_id} already revoked", extra={"idempotent_skip": True}
            )

        await self._stores.seats.put(seat.model_copy(update={"status": "revoked"}))
        return ExecutionResult(
            ok=True, detail=f"revoked seat {seat_id}", after_state={"status": "revoked"}
        )


class DeviceWipeExecutor(BaseExecutor):
    """`device.wipe` (T2) -- moves the asset to `RECOVERY_PENDING`: wiped (in
    this build's honest sense of "authorized for wipe, no MDM wipe command
    integration exists") and awaiting physical return, the same state a
    genuine leaver's un-recovered hardware sits in until Custody's disposal
    pipeline or a future recovery event moves it further."""

    action_kind = "device.wipe"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        asset = await self._stores.assets.get(p.subject_ids[0])
        return {"lifecycle_state": str(asset.lifecycle_state)} if asset else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        asset = await self._stores.assets.get(asset_id)
        if asset is None:
            raise ExecutorError(f"device.wipe cannot resolve asset {asset_id}")

        if asset.lifecycle_state is AssetLifecycleState.RECOVERY_PENDING:
            return ExecutionResult(
                ok=True,
                detail=f"{asset_id} already recovery_pending",
                extra={"idempotent_skip": True},
            )

        await self._stores.assets.transition_lifecycle(
            asset_id, AssetLifecycleState.RECOVERY_PENDING
        )
        return ExecutionResult(
            ok=True,
            detail=f"wiped and flagged {asset_id} for recovery",
            after_state={"lifecycle_state": str(AssetLifecycleState.RECOVERY_PENDING)},
        )


__all__ = [
    "DeviceWipeExecutor",
    "HardwareStockReserveExecutor",
    "ProvisioningRequestExecutor",
    "RecoveryChaseExecutor",
    "SeatRevokeExecutor",
]
