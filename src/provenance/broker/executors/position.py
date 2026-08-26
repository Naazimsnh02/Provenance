"""Executor for Position's one action kind. PRD §6.3.

`elp.recompute` is T0: the agent already computed the position deterministically
(`agents/position/metrics.py` is pure, no store access), so this executor's
only job is to persist what the proposal's payload already carries -- the same
shape `AssembleEvidencePackExecutor` uses for `evidence.assemble`.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.entitlements import EffectiveLicensePosition
from provenance.models.proposals import Proposal


class RecomputeElpExecutor(BaseExecutor):
    """`elp.recompute` (T0) -- persist the effective license position the
    agent already computed."""

    action_kind = "elp.recompute"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        raw = p.payload.get("elp") or {}
        elp_id = raw.get("elp_id")
        if not elp_id:
            return None
        existing = await self._stores.elp.get(elp_id)
        return {"existed": existing is not None}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        raw_elp = p.payload.get("elp")
        if not raw_elp:
            raise ExecutorError("elp.recompute requires payload.elp")

        elp = EffectiveLicensePosition.model_validate(raw_elp)
        await self._stores.elp.put(elp)
        return ExecutionResult(
            ok=True,
            detail=f"recomputed {elp.metric} position for {elp.publisher}/{elp.title_id}: "
            f"position {elp.position:g}",
            after_state={
                "elp_id": elp.elp_id,
                "position": elp.position,
                "coverage_warnings": elp.coverage_warnings,
            },
        )


__all__ = ["RecomputeElpExecutor"]
