"""The Renewal agent. PRD §6.6.

`run()` reads `trigger.payload`:

- `contracts` (optional test override, like Resolver's `records`/Steward's
  `seats`) -- a list of `Contract` (or dicts); skips the store query, so a
  test can drive a contract that was never persisted.
- `days_ahead` (optional, default 120) -- only used when `contracts` is not
  given, to bound the calendar scan.
- `vendor_email_text` / `vendor_email_ref` (optional) -- inbound vendor mail
  is PRD §6.6's second trigger. When present, the text is screened through
  `self.gateway.screen(..., ContentSource.VENDOR_EMAIL, agent_id="renewal")`
  before this run does anything else with it; `ContentBlockedError` is left
  to propagate, matching how the rest of the fleet treats a blocked
  injection attempt -- catching and swallowing it would be the one failure
  mode screening exists to prevent. When no gateway is attached (a bare
  broker, e.g. a unit test), the screening step is skipped rather than
  crashing a test-only invocation, per `BaseAgent.gateway`'s docstring.

For each in-window contract: build a `UtilisationSummary` from
`stores.seats`, gather the relevant `EffectiveLicensePosition`s Position has
already computed, call `renewal_recommendation` (pure, `recommendation.py`),
and propose a `renewal.draft` (T1). `vendor.email.send` (T2) has no natural
place in this sweep -- see `tools.py`'s module docstring -- so it is
exercised directly via `RenewalTools.propose_vendor_email`, not from `run()`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.renewal.recommendation import renewal_recommendation
from provenance.agents.renewal.tools import RenewalTools
from provenance.gateway.model_armor import ContentSource
from provenance.ids import utc_now
from provenance.models.contracts import Contract
from provenance.models.proposals import Proposal
from provenance.store import Stores


@dataclass
class FunnelStats:
    contracts_scanned: int = 0
    in_window: int = 0
    recommendations_by_outcome: dict[str, int] = field(default_factory=dict)
    proposals_emitted: int = 0


class RenewalAgent(BaseAgent):
    agent_id = "renewal"

    def __init__(self, stores: Stores, broker) -> None:
        super().__init__(stores, broker)
        self._tools = RenewalTools(
            stores=self.stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None

    async def run(self, trigger: Trigger) -> list[Proposal]:
        stats = FunnelStats()

        vendor_email_text = trigger.payload.get("vendor_email_text")
        if vendor_email_text:
            if self.gateway is not None:
                await self.gateway.screen(
                    vendor_email_text, ContentSource.VENDOR_EMAIL, agent_id=self.agent_id
                )
            # else: no gateway attached (bare-broker test/manual run) -- the
            # honest reading of "nothing enforced identity here" is to use
            # the text as-is rather than crash a test-only invocation.

        raw_contracts = trigger.payload.get("contracts")
        if raw_contracts is not None:
            contracts = [
                c if isinstance(c, Contract) else Contract.model_validate(c) for c in raw_contracts
            ]
            in_window = [c for c in contracts if self._in_window(c)]
        else:
            contracts = []
            in_window = await self._tools.get_contracts_in_window(
                days_ahead=trigger.payload.get("days_ahead", 120)
            )
        stats.contracts_scanned = len(contracts) if raw_contracts is not None else len(in_window)
        stats.in_window = len(in_window)

        proposals: list[Proposal] = []
        for contract in in_window:
            utilisation = await self._tools.get_utilisation_summary(contract)
            elps = await self._tools.get_elps_for_contract(contract)
            recommendation = renewal_recommendation(contract, elps, utilisation)
            stats.recommendations_by_outcome[recommendation.outcome] = (
                stats.recommendations_by_outcome.get(recommendation.outcome, 0) + 1
            )

            proposal = await self._tools.propose_renewal_draft(contract, recommendation)
            proposals.append(proposal)
            stats.proposals_emitted += 1

        self.last_run_stats = stats
        return proposals

    @staticmethod
    def _in_window(contract: Contract) -> bool:
        now = utc_now()
        return contract.decision_window_opens_at <= now < contract.end_date


__all__ = ["FunnelStats", "RenewalAgent"]
