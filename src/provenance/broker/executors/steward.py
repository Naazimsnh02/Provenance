"""Executors for Steward's two write action kinds. PRD §6.5.

`cmdb.ci.retire` (T1) is also in Steward's scope but reuses
`broker/executors/cmdb.py::RetireExecutor` -- one executor per action kind,
regardless of how many agents may emit it.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.proposals import Proposal

_SEAT_STATUSES = frozenset({"active", "suspended", "revoked"})


class SeatSuspendExecutor(BaseExecutor):
    """`saas.seat.suspend` (T1) — suspend with a rollback window, not a
    survey-and-wait cycle. The rollback token carries the prior status so an
    objection inside the grace window restores exactly what was there."""

    action_kind = "saas.seat.suspend"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        seat = await self._stores.seats.get(p.subject_ids[0])
        return {"status": seat.status} if seat else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        seat_id = p.subject_ids[0]
        seat = await self._stores.seats.get(seat_id)
        if seat is None:
            raise ExecutorError(f"saas.seat.suspend cannot resolve seat {seat_id}")

        if seat.status == "suspended":
            return ExecutionResult(
                ok=True,
                detail=f"{seat_id} already suspended",
                rollback_token=p.rollback_token,
                extra={"idempotent_skip": True},
            )

        previous = seat.status
        await self._stores.seats.put(seat.model_copy(update={"status": "suspended"}))
        return ExecutionResult(
            ok=True,
            detail=f"suspended seat {seat_id} (was {previous})",
            after_state={"status": "suspended"},
            rollback_token=previous,
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        seat_id = p.subject_ids[0]
        seat = await self._stores.seats.get(seat_id)
        if seat is None:
            raise ExecutorError(f"saas.seat.suspend rollback cannot resolve seat {seat_id}")
        if token not in _SEAT_STATUSES:
            raise ExecutorError(f"rollback token {token!r} is not a seat status; refusing to guess")

        if seat.status == token:
            return ExecutionResult(
                ok=True,
                detail=f"{seat_id} already back at {token}",
                extra={"idempotent_skip": True},
            )

        await self._stores.seats.put(seat.model_copy(update={"status": token}))
        return ExecutionResult(
            ok=True, detail=f"rolled seat {seat_id} back to {token}", after_state={"status": token}
        )


class LicenseReclaimExecutor(BaseExecutor):
    """`license.reclaim_paid` (T2) — irreversible: the seat is released back
    to the pool, not merely suspended. Only reachable after a named human
    approves."""

    action_kind = "license.reclaim_paid"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        seat = await self._stores.seats.get(p.subject_ids[0])
        return {"status": seat.status} if seat else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        seat_id = p.subject_ids[0]
        seat = await self._stores.seats.get(seat_id)
        if seat is None:
            raise ExecutorError(f"license.reclaim_paid cannot resolve seat {seat_id}")

        if seat.status == "revoked":
            return ExecutionResult(
                ok=True,
                detail=f"{seat_id} already revoked/reclaimed",
                extra={"idempotent_skip": True},
            )

        monthly = p.payload.get("monthly_cost_usd") or seat.monthly_cost_usd or 0.0
        await self._stores.seats.put(seat.model_copy(update={"status": "revoked"}))
        return ExecutionResult(
            ok=True,
            detail=f"reclaimed seat {seat_id}, ${monthly:.2f}/mo recovered",
            after_state={"status": "revoked", "monthly_cost_usd": monthly},
        )


__all__ = ["LicenseReclaimExecutor", "SeatSuspendExecutor"]
