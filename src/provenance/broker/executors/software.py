"""Executor for the Normalizer's single action kind."""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.proposals import Proposal


class NormalizeMapExecutor(BaseExecutor):
    """`software.normalize.map` (T0) — bind a raw install to a software title.

    Below `NORMALIZER_MIN_CONFIDENCE` the mapping is written as `partial` with a
    review flag rather than `normalized`. A quiet low-confidence assertion is
    worse than an open backlog item: the backlog is visible, and a wrong mapping
    silently distorts every downstream entitlement count.
    """

    action_kind = "software.normalize.map"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        install = await self._stores.raw_installs.get(p.subject_ids[0])
        if install is None:
            return None
        return {
            "raw_install_id": install.raw_install_id,
            "raw_name": install.raw_name,
            "normalized_title_id": install.normalized_title_id,
            "normalization_status": install.normalization_status,
        }

    async def _apply(self, p: Proposal) -> ExecutionResult:
        raw_install_id = p.subject_ids[0]
        title_id = p.payload.get("title_id")
        install = await self._stores.raw_installs.get(raw_install_id)
        if install is None:
            raise ExecutorError(
                f"software.normalize.map cannot resolve raw install {raw_install_id}"
            )

        needs_review = p.confidence < self._settings.normalizer_min_confidence
        status = "partial" if needs_review else "normalized"

        if (
            install.normalized_title_id == title_id
            and install.normalization_status == status
        ):
            return ExecutionResult(
                ok=True,
                detail=f"{raw_install_id} already mapped to {title_id}",
                extra={"idempotent_skip": True},
            )

        updated = install.model_copy(
            update={"normalized_title_id": title_id, "normalization_status": status}
        )
        await self._stores.raw_installs.put(updated)

        detail = f"{install.raw_name!r} -> {title_id}"
        if needs_review:
            detail += (
                f" (confidence {p.confidence:.2f} below "
                f"{self._settings.normalizer_min_confidence:.2f}: flagged for review)"
            )

        return ExecutionResult(
            ok=True,
            detail=detail,
            after_state={
                "raw_install_id": raw_install_id,
                "normalized_title_id": title_id,
                "normalization_status": status,
                "review_flagged": needs_review,
            },
            extra={"review_flagged": needs_review},
        )
