"""Executor for Attestor's one action kind. PRD §6.8.

`evidence.assemble` is T0: the agent already computed the pack (`packs.py` is
pure, no store access), so this executor's only job is to persist what the
proposal's payload already carries. There is no `audit.response.submit`
executor and there never will be -- Attestor is not scoped to emit that
action kind at all (`AttestorTools` has no tool that builds one), and it is
T3 regardless, so the broker refuses it before any executor would run.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.attestor import EvidencePack
from provenance.models.proposals import Proposal


class AssembleEvidencePackExecutor(BaseExecutor):
    """`evidence.assemble` (T0) — persist the pack the agent already built."""

    action_kind = "evidence.assemble"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        pack_id = p.subject_ids[0]
        existing = await self._stores.evidence_packs.get(pack_id)
        return {"existed": existing is not None}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        raw_pack = p.payload.get("pack")
        if not raw_pack:
            raise ExecutorError("evidence.assemble requires payload.pack")

        pack = EvidencePack.model_validate(raw_pack)
        await self._stores.evidence_packs.put(pack)
        return ExecutionResult(
            ok=True,
            detail=f"assembled {pack.pack_type} evidence pack {pack.pack_id} "
            f"({len(pack.ledger_entry_ids)} ledger entries cited)",
            after_state={"pack_id": pack.pack_id, "pack_type": str(pack.pack_type)},
        )


__all__ = ["AssembleEvidencePackExecutor"]
