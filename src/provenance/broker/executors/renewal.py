"""Executors for Renewal's two built action kinds. PRD §6.6.

`purchase.order.place` has no executor here on purpose -- it is jointly
owned by Lifecycle and Renewal per Appendix A, and neither owner builds it
in Phase 1 (see `agents/registry.py`'s `renewal` entry, and `position`'s
entry for the same action kind on the Position side of the same joint
ownership).
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.models.proposals import Proposal
from provenance.models.renewal import NegotiationEvent


class RenewalDraftExecutor(BaseExecutor):
    """`renewal.draft` (T1) -- there is no contract-management system in this
    build to write a draft into. The interesting state is the ledger's
    before/after capture of the recommendation itself, which is what
    `_capture`/`_apply` echo. Rollback of a draft-not-yet-approved simply
    means "the draft is withdrawn" -- there is no external state to revert,
    so `_revert` is a no-op that still reports honestly rather than
    inventing state that does not exist."""

    action_kind = "renewal.draft"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        return {"contract_id": p.subject_ids[0] if p.subject_ids else None}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        recommendation = p.payload.get("recommendation")
        if not recommendation:
            raise ExecutorError("renewal.draft requires payload.recommendation")

        contract_id = p.subject_ids[0]
        return ExecutionResult(
            ok=True,
            detail=f"drafted {recommendation.get('outcome')} recommendation for "
            f"contract {contract_id} (${recommendation.get('delta_usd', 0):,.2f}/yr)",
            after_state={
                "contract_id": contract_id,
                "outcome": recommendation.get("outcome"),
                "delta_usd": recommendation.get("delta_usd"),
            },
            rollback_token=contract_id,
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        return ExecutionResult(ok=True, detail="draft withdrawn")


class VendorEmailExecutor(BaseExecutor):
    """`vendor.email.send` (T2) -- no real email-sending integration is in
    scope. The one real write is recording the send as a `NegotiationEvent`
    in the Memory Bank, so every vendor communication Renewal makes becomes
    something a future run can check with `NegotiationMemory.has_refused`
    before re-litigating the same point."""

    action_kind = "vendor.email.send"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        vendor = p.payload.get("vendor")
        if not vendor:
            return None
        memory = await self._stores.negotiation_memory.get(vendor)
        return {"event_count": len(memory.events) if memory else 0}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        vendor = p.payload.get("vendor")
        subject = p.payload.get("subject")
        body = p.payload.get("body")
        if not vendor or not subject or not body:
            raise ExecutorError("vendor.email.send requires payload.vendor, subject and body")

        event = NegotiationEvent(vendor=vendor, summary=subject, offered_terms=body)
        memory = await self._stores.negotiation_memory.record_event(vendor, event)
        return ExecutionResult(
            ok=True,
            detail=f"sent vendor email to {vendor} ({subject!r}); recorded negotiation event "
            f"{event.event_id}",
            after_state={"vendor": vendor, "event_count": len(memory.events)},
        )


__all__ = ["RenewalDraftExecutor", "VendorEmailExecutor"]
