"""The Renewal agent's tool surface. PRD §6.6.

`propose_renewal_draft` (T1) is what `RenewalAgent.run()`'s default
contract-calendar sweep emits. `propose_vendor_email` (T2) has no natural
place in that sweep -- PRD §6.6's acceptance criterion is "no vendor
communication leaves the system without T2 approval," not "every sweep
sends mail" -- so it is callable directly (from a test or a future
negotiation-runtime caller) rather than wired into `run()`.

`get_utilisation_summary` takes a `Contract` object rather than a bare
`contract_id`, unlike the PRD's literal `get_utilisation_summary(contract_id)`
signature: `RenewalAgent.run()` already holds the `Contract` for every
in-window candidate (whether fetched from the store or supplied as a test
override that was never persisted), and re-deriving it from an id would
require a store round trip that a manual-override contract cannot satisfy.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

from provenance.agents.renewal.prompts import draft_rationale
from provenance.config import Settings, get_settings
from provenance.ids import utc_now
from provenance.models.contracts import Contract
from provenance.models.entitlements import EffectiveLicensePosition
from provenance.models.facts import SubjectType
from provenance.models.proposals import Evidence, Proposal
from provenance.models.renewal import (
    NegotiationEvent,
    NegotiationMemory,
    Recommendation,
    UtilisationSummary,
)
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]


@dataclass
class RenewalTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn
    settings: Settings = field(default_factory=get_settings)

    # -- read tools -----------------------------------------------------------

    async def get_contracts_in_window(self, days_ahead: int = 120) -> list[Contract]:
        """Contracts whose decision window is already open.

        `ContractRepository.ending_before` filters on `end_date`, not the
        `decision_window_opens_at` formula, so it is used here only as a
        cheap upper-bound prefilter (nothing past `days_ahead` out could be
        in-window yet); the actual window test is the model's own property,
        applied in Python so the two can never drift apart.
        """
        now = utc_now()
        cutoff = now + timedelta(days=days_ahead)
        candidates = await self.stores.contracts.ending_before(cutoff, limit=None)
        return [c for c in candidates if c.decision_window_opens_at <= now < c.end_date]

    async def get_utilisation_summary(self, contract: Contract) -> UtilisationSummary:
        seats = (
            await self.stores.seats.query(filters=[("title_id", "in", contract.title_ids)])
            if contract.title_ids
            else []
        )
        active = sum(1 for s in seats if s.status == "active")
        entitled = contract.seat_count if contract.seat_count is not None else len(seats)
        return UtilisationSummary(
            contract_id=contract.contract_id,
            seats_entitled=entitled,
            seats_active=active,
            seats_dormant=max(entitled - active, 0),
        )

    async def get_elps_for_contract(self, contract: Contract) -> list[EffectiveLicensePosition]:
        """Every ELP Position has computed for a title on this contract.

        Contracts carry `title_ids`, not `publisher` -- each title is looked
        up to find its publisher, then `ElpRepository.for_publisher` is
        queried and the result filtered back down to this contract's titles,
        since a publisher's ELPs may span titles outside this one contract.
        """
        title_ids = set(contract.title_ids)
        publishers: set[str] = set()
        for title_id in title_ids:
            title = await self.stores.titles.get(title_id)
            if title is not None:
                publishers.add(title.publisher)

        elps: list[EffectiveLicensePosition] = []
        seen_elp_ids: set[str] = set()
        for publisher in publishers:
            for elp in await self.stores.elp.for_publisher(publisher):
                if elp.title_id in title_ids and elp.elp_id not in seen_elp_ids:
                    seen_elp_ids.add(elp.elp_id)
                    elps.append(elp)
        return elps

    async def get_negotiation_memory(self, vendor: str) -> NegotiationMemory:
        existing = await self.stores.negotiation_memory.get(vendor)
        return existing or NegotiationMemory(vendor=vendor)

    async def record_negotiation_event(
        self, vendor: str, event: NegotiationEvent
    ) -> NegotiationMemory:
        return await self.stores.negotiation_memory.record_event(vendor, event)

    # -- write tools ------------------------------------------------------------

    async def propose_renewal_draft(
        self, contract: Contract, recommendation: Recommendation
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="renewal.draft",
            subject_type=SubjectType.CONTRACT,
            subject_ids=[contract.contract_id],
            payload={"recommendation": recommendation.model_dump(mode="json")},
            evidence=[
                Evidence(
                    kind="computation",
                    ref=f"renewal.renewal_recommendation:{contract.contract_id}",
                    summary=recommendation.rationale,
                )
            ],
            confidence=0.85,
            rationale=draft_rationale(contract, recommendation),
        )
        return await self.emit(proposal)

    async def propose_vendor_email(
        self, contract: Contract, subject: str, body: str, vendor: str | None = None
    ) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="vendor.email.send",
            subject_type=SubjectType.CONTRACT,
            subject_ids=[contract.contract_id],
            payload={
                "vendor": vendor or contract.vendor,
                "subject": subject,
                "body": body,
            },
            evidence=[],
            confidence=0.9,
            rationale=f"vendor email to {vendor or contract.vendor} re contract "
            f"{contract.contract_id}: {subject}",
        )
        return await self.emit(proposal)


__all__ = ["EmitFn", "RenewalTools"]
