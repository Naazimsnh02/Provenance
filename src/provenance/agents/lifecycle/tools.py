"""The Lifecycle agent's tool surface. PRD §6.4.

`get_role_bundle` is a RAG call over a policy corpus in the full PRD design;
`_ROLE_BUNDLES` here is a small static table standing in for that, the same
scale-down `custody/tools.py::VENDOR_CERTIFICATIONS` uses for a roster that
would otherwise be a live registry integration.

`hold_with_reason` deliberately does not build a `Proposal`: PRD §6.4's tool
signature returns `None`, and there is no natural place to persist a "hold"
flag on the shared `Person` model (adding one would be a schema change no
other agent needs). The result is collected onto `LifecycleAgent.last_run_holds`
instead, the same agent-instance-local-state pattern
`CustodyAgent.last_audit_gaps` and `AttestorAgent`'s absence of any note-write
already establish for "this needs to be visible to the demo/API, but it is
not a governed action."
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from provenance.agents.lifecycle.chase import CHASE_SCHEDULE
from provenance.agents.lifecycle.prompts import (
    chase_rationale,
    joiner_rationale,
    write_off_rationale,
)
from provenance.models.assets import Asset
from provenance.models.facts import SubjectType
from provenance.models.lifecycle import RoleBundle
from provenance.models.people import Person, Seat
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]

#: Illustrative standard bundles, keyed by department. A department absent
#: here falls back to `_DEFAULT_BUNDLE` rather than refusing to provision --
#: an unrecognised department should degrade to a generic laptop-and-email
#: bundle, not block a joiner outright.
_ROLE_BUNDLES: dict[str, RoleBundle] = {
    "Engineering": RoleBundle(
        role="engineer",
        department="Engineering",
        title_ids=["ttl_seed_27"],
        hardware_sku="Lenovo ThinkPad X1 Carbon",
        notes="dev laptop + GitHub Enterprise seat",
    ),
    "Sales": RoleBundle(
        role="account_executive",
        department="Sales",
        title_ids=["ttl_seed_12"],
        hardware_sku="Dell Latitude 5420",
        notes="laptop + Salesforce seat",
    ),
    "Finance": RoleBundle(
        role="analyst",
        department="Finance",
        title_ids=["ttl_seed_00"],
        hardware_sku="Dell OptiPlex 7090",
        notes="desktop + Office 365",
    ),
    "IT": RoleBundle(
        role="it_staff",
        department="IT",
        title_ids=["ttl_seed_10"],
        hardware_sku="Lenovo ThinkPad T14",
        notes="laptop + Slack, elevated access requested separately (never bundled)",
    ),
}
_DEFAULT_BUNDLE = RoleBundle(
    role="general",
    department=None,
    title_ids=["ttl_seed_10"],
    hardware_sku="Dell Latitude 5420",
    notes="generic bundle -- department not in the standard-bundle table",
)


@dataclass(frozen=True)
class HoldResult:
    person_id: str
    outcome: str
    reason: str


@dataclass
class LifecycleTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def get_person(self, person_id: str) -> Person | None:
        return await self.stores.people.get(person_id)

    async def get_assigned_assets(self, person_id: str) -> list[Asset]:
        return await self.stores.assets.query(filters=[("assigned_person_id", "==", person_id)])

    async def get_assigned_seats(self, person_id: str) -> list[Seat]:
        return await self.stores.seats.query(filters=[("person_id", "==", person_id)])

    def get_role_bundle(self, department: str | None) -> RoleBundle:
        if department and department in _ROLE_BUNDLES:
            return _ROLE_BUNDLES[department]
        return _DEFAULT_BUNDLE

    # -- non-proposal write: a hold is a note, not a governed action ----------

    def hold_with_reason(self, person_id: str, outcome: str, reason: str) -> HoldResult:
        return HoldResult(person_id=person_id, outcome=outcome, reason=reason)

    # -- write tools ------------------------------------------------------------

    async def propose_recovery_chase(self, person: Person, reason: str) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="recovery.chase.open",
            subject_type=SubjectType.PERSON,
            subject_ids=[person.person_id],
            payload={
                "person_id": person.person_id,
                "schedule": [
                    {"day": s.day, "kind": s.kind, "description": s.description}
                    for s in CHASE_SCHEDULE
                ],
            },
            evidence=[
                Evidence(
                    kind="fact",
                    ref=f"person:{person.person_id}",
                    summary=reason,
                )
            ],
            confidence=0.95,
            rationale=chase_rationale(person, reason),
        )
        return await self.emit(proposal)

    async def propose_device_wipe(self, person: Person, asset: Asset, days_idle: float) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="device.wipe",
            subject_type=SubjectType.ASSET,
            subject_ids=[asset.asset_id],
            payload={"asset_id": asset.asset_id, "person_id": person.person_id},
            evidence=[],
            confidence=0.9,
            rationale=write_off_rationale(person, days_idle, "device.wipe"),
        )
        return await self.emit(proposal)

    async def propose_seat_revoke(self, person: Person, seat: Seat, days_idle: float) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="saas.seat.revoke",
            subject_type=SubjectType.SEAT,
            subject_ids=[seat.seat_id],
            payload={"seat_id": seat.seat_id, "person_id": person.person_id},
            evidence=[],
            confidence=0.9,
            rationale=write_off_rationale(person, days_idle, "saas.seat.revoke"),
        )
        return await self.emit(proposal)

    async def propose_hardware_reserve(self, person: Person, bundle: RoleBundle) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="hardware.stock.reserve",
            subject_type=SubjectType.PERSON,
            subject_ids=[person.person_id],
            payload={"person_id": person.person_id, "hardware_sku": bundle.hardware_sku},
            evidence=[],
            confidence=0.9,
            rationale=joiner_rationale(person, bundle.role),
        )
        return await self.emit(proposal)

    async def propose_provisioning_request(self, person: Person, bundle: RoleBundle) -> Proposal:
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="provisioning.request.open",
            subject_type=SubjectType.PERSON,
            subject_ids=[person.person_id],
            payload={"person_id": person.person_id, "title_ids": bundle.title_ids},
            evidence=[],
            confidence=0.9,
            rationale=joiner_rationale(person, bundle.role),
        )
        return await self.emit(proposal)

    async def propose_seat_suspend(self, person: Person, seat: Seat, reason: str) -> Proposal:
        """Reuses `saas.seat.suspend` -- the same action kind (and executor)
        Steward already owns. A mover's dropped access is always suspended,
        never revoked (PRD §6.4: "never revoke on a mover without a grace
        window"); Lifecycle simply has no `propose_seat_revoke`-for-movers
        path to reach for."""
        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="saas.seat.suspend",
            subject_type=SubjectType.SEAT,
            subject_ids=[seat.seat_id],
            payload={"seat_id": seat.seat_id, "person_id": person.person_id},
            evidence=[],
            confidence=0.85,
            rationale=reason,
        )
        return await self.emit(proposal)


__all__ = ["EmitFn", "HoldResult", "LifecycleTools"]
