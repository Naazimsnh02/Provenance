"""The 15-minute grace-window sweeper.

Cloud Scheduler → `POST /internal/sweep/grace`, every 15 minutes.

Tier 1 is the claim no surveyed vendor ships: act now, reversibly, and let a
human veto inside a window instead of blocking on one before anything happens.
That only works if the window actually closes and objections actually reverse —
which is this file.

Two populations, and the order matters:

1. **Objected.** An objection is a veto; it wins regardless of the clock. Swept
   first so that an objection registered seconds before the deadline is not
   overtaken by the same run settling it.
2. **Expired with no objection.** The window closed, the action stands, and the
   ledger records that it settled rather than leaving it ambiguous forever.

The sweep is idempotent: it only picks up proposals in `AUTO_EXECUTED`, and
handling one moves it out of that status, so a re-run finds nothing to do.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from provenance.broker.broker import ActionBroker
from provenance.ids import utc_now
from provenance.models.proposals import Proposal, ProposalStatus

logger = logging.getLogger(__name__)

SWEEPER_PRINCIPAL = "broker@grace-sweeper"


@dataclass
class SweepReport:
    swept_at: datetime
    rolled_back: list[str] = field(default_factory=list)
    settled: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.rolled_back) + len(self.settled) + len(self.failed)

    def summary(self) -> str:
        return (
            f"swept {self.total} T1 proposal(s) at {self.swept_at.isoformat()}: "
            f"{len(self.rolled_back)} rolled back, {len(self.settled)} settled, "
            f"{len(self.failed)} failed"
        )


async def sweep_grace_windows(
    broker: ActionBroker,
    stores,
    now: datetime | None = None,
    limit: int = 200,
) -> SweepReport:
    """Settle expired T1 windows and roll back objected ones."""
    reference = now or utc_now()
    report = SweepReport(swept_at=reference)

    handled: set[str] = set()

    # -- 1. objections first: a veto beats the clock -------------------------
    for p in await stores.proposals.objected(limit=limit):
        if p.status is not ProposalStatus.AUTO_EXECUTED:
            continue
        handled.add(p.proposal_id)
        await _roll_back(broker, p, report)

    # -- 2. windows that closed quietly --------------------------------------
    for p in await stores.proposals.due_for_sweep(now=reference, limit=limit):
        if p.proposal_id in handled or p.status is not ProposalStatus.AUTO_EXECUTED:
            continue
        if p.objection_registered:
            # Belt and braces: the objected() query above should have caught it,
            # but a settle here would be unrecoverable, so re-check.
            await _roll_back(broker, p, report)
            continue
        settled = await broker.settle(p)
        report.settled.append(settled.proposal_id)

    if report.total:
        logger.info(report.summary())
    return report


async def _roll_back(broker: ActionBroker, p: Proposal, report: SweepReport) -> None:
    actor = p.objected_by or SWEEPER_PRINCIPAL
    result = await broker.rollback(p, actor, reason="objection registered in grace window")
    if result.status is ProposalStatus.ROLLED_BACK:
        report.rolled_back.append(result.proposal_id)
    else:
        report.failed.append(result.proposal_id)
