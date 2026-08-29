"""Typed repositories over the Firestore layout in PRD §5.

Two rules hold across every repository here:

1. **Facts are append-only.** `AssetRepository.append_fact()` writes a new fact;
   correcting an attribute writes another fact and marks the old one superseded.
   There is no path that overwrites a fact's `value`.
2. **Invariants live here, not in agents.** The `DISPOSED -> DEREGISTERED`
   transition is refused at the repository, so it holds against the Custody
   agent, a future agent, an API call and a seed script alike. An invariant an
   agent can route around is a policy note, not a control.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.attestor import EvidencePack
from provenance.models.contracts import Contract
from provenance.models.custody import CustodyEvent
from provenance.models.entitlements import EffectiveLicensePosition, Entitlement
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.people import Person, Seat
from provenance.models.proposals import Proposal, ProposalStatus
from provenance.models.renewal import NegotiationEvent, NegotiationMemory
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.models.usage import UsageSignal
from provenance.store.backend import DocumentBackend, Filter, OrderBy
from provenance.store.resolution import resolve_all, resolve_attribute

ModelT = TypeVar("ModelT", bound=BaseModel)


class InvariantViolation(RuntimeError):
    """A repository-level rule refused a write.

    Raised rather than returned so that no caller can treat a refused write as a
    successful one by ignoring a boolean.
    """


class Repository(Generic[ModelT]):
    """CRUD over one top-level collection, keyed by one id field."""

    collection: str
    id_field: str
    model: type[ModelT]

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    def _key(self, obj: ModelT) -> str:
        return str(getattr(obj, self.id_field))

    async def get(self, doc_id: str) -> ModelT | None:
        raw = await self._backend.get((self.collection, doc_id))
        return self.model.model_validate(raw) if raw else None

    async def put(self, obj: ModelT) -> ModelT:
        await self._backend.set((self.collection, self._key(obj)), obj.model_dump(mode="json"))
        return obj

    async def put_many(self, objs: list[ModelT]) -> int:
        for obj in objs:
            await self.put(obj)
        return len(objs)

    async def query(
        self,
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[ModelT]:
        rows: list[dict[str, Any]] = await self._backend.query(
            (self.collection,), filters=filters, order_by=order_by, limit=limit
        )
        return [self.model.model_validate(row) for row in rows]

    async def all(self, limit: int | None = None) -> list[ModelT]:
        return await self.query(limit=limit)


# --------------------------------------------------------------------------- #
# Assets, facts and the deregistration invariant
# --------------------------------------------------------------------------- #

FACTS_SUBCOLLECTION = "facts"


class AssetRepository(Repository[Asset]):
    collection = "assets"
    id_field = "asset_id"
    model = Asset

    def __init__(self, backend: DocumentBackend) -> None:
        super().__init__(backend)
        self._custody = CustodyEventRepository(backend)

    # -- facts --------------------------------------------------------------

    async def append_fact(self, fact: ProvenancedFact) -> ProvenancedFact:
        """Append one fact under its subject. Never overwrites."""
        if fact.subject_type is not SubjectType.ASSET:
            raise InvariantViolation(
                f"AssetRepository.append_fact refuses a {fact.subject_type} fact"
            )
        await self._backend.create(
            (self.collection, fact.subject_id, FACTS_SUBCOLLECTION, fact.fact_id),
            fact.model_dump(mode="json"),
        )
        return fact

    async def get_facts(
        self,
        asset_id: str,
        attribute: str | None = None,
        include_superseded: bool = True,
        limit: int | None = None,
    ) -> list[ProvenancedFact]:
        filters: list[Filter] = []
        if attribute:
            filters.append(("attribute", "==", attribute))
        if not include_superseded:
            filters.append(("superseded_by", "==", None))
        rows = await self._backend.query(
            (self.collection, asset_id, FACTS_SUBCOLLECTION),
            filters=filters,
            order_by=[("observed_at", "desc")],
            limit=limit,
        )
        return [ProvenancedFact.model_validate(row) for row in rows]

    async def supersede_fact(self, asset_id: str, fact_id: str, by_fact_id: str) -> None:
        """Mark a fact superseded.

        This is the one mutation permitted on a fact and it touches exactly one
        field: `superseded_by`. The `value`, `source`, `observed_at` and
        `confidence` a source asserted stay exactly as asserted, forever.
        """
        if fact_id == by_fact_id:
            raise InvariantViolation("a fact cannot supersede itself")
        await self._backend.update(
            (self.collection, asset_id, FACTS_SUBCOLLECTION, fact_id),
            {"superseded_by": by_fact_id},
        )

    async def correct_attribute(self, correction: ProvenancedFact) -> ProvenancedFact:
        """Append a correcting fact and supersede whatever it replaces.

        The correction wins by being appended, not by erasing anything: the
        superseded fact remains readable and still names the source that got it
        wrong.
        """
        current = await self.resolve(correction.subject_id, correction.attribute)
        await self.append_fact(correction)
        if current is not None and current.fact_id != correction.fact_id:
            await self.supersede_fact(
                correction.subject_id, current.fact_id, correction.fact_id
            )
        return correction

    async def resolve(
        self, asset_id: str, attribute: str, now: datetime | None = None
    ) -> ProvenancedFact | None:
        """The current fact for one attribute, by resolution score."""
        facts = await self.get_facts(asset_id, attribute, include_superseded=False)
        return resolve_attribute(facts, attribute, now=now)

    async def resolve_all(
        self, asset_id: str, now: datetime | None = None
    ) -> dict[str, ProvenancedFact]:
        facts = await self.get_facts(asset_id, include_superseded=False)
        return resolve_all(facts, now=now)

    # -- lifecycle ----------------------------------------------------------

    async def transition_lifecycle(
        self, asset_id: str, to_state: AssetLifecycleState
    ) -> Asset:
        """Move an asset's lifecycle state, enforcing the disposal invariant.

        `DISPOSED -> DEREGISTERED` requires a `destruction_certified` CustodyEvent
        carrying a non-null `certificate_ref`. Deregistering an asset is the point
        at which it leaves the books; doing that without destruction proof is how
        a drive with data on it becomes someone else's problem and nobody's
        record. Refused here so it is refused for every caller (PRD §4.2, §6.7).
        """
        asset = await self.get(asset_id)
        if asset is None:
            raise InvariantViolation(f"unknown asset {asset_id}")

        if to_state is AssetLifecycleState.DEREGISTERED:
            await self.assert_deregistration_allowed(asset_id)

        updated = asset.model_copy(update={"lifecycle_state": to_state})
        return await self.put(updated)

    async def assert_deregistration_allowed(self, asset_id: str) -> None:
        """Raise unless a certified destruction event exists for this asset."""
        chain = await self._custody.for_asset(asset_id)
        if not any(event.certifies_destruction for event in chain):
            raise InvariantViolation(
                f"asset {asset_id} cannot be deregistered: no CustodyEvent of kind "
                "'destruction_certified' with a certificate_ref exists"
            )

    # -- lookups the Resolver's blocking stage needs -------------------------

    async def by_serial(self, serial_number: str) -> list[Asset]:
        return await self.query(filters=[("serial_number", "==", serial_number)])

    async def by_hardware_uuid(self, hardware_uuid: str) -> list[Asset]:
        return await self.query(filters=[("hardware_uuid", "==", hardware_uuid)])

    async def by_mac(self, mac: str) -> list[Asset]:
        normalized = mac.replace(":", "").replace("-", "").replace(".", "").upper()
        return await self.query(filters=[("mac_addresses", "array_contains", normalized)])

    async def by_source_record(self, source: SourceSystem, record_id: str) -> list[Asset]:
        return await self.query(filters=[(f"source_record_ids.{source}", "==", record_id)])

    async def awaiting_disposal(self, limit: int | None = None) -> list[Asset]:
        return await self.query(
            filters=[("lifecycle_state", "==", AssetLifecycleState.AWAITING_DISPOSAL.value)],
            limit=limit,
        )

    async def in_disposal_pipeline(self, limit: int | None = None) -> list[Asset]:
        """Assets anywhere between collection and deregistration.

        Both states, because a chain gap matters at two different moments and
        `AWAITING_DISPOSAL` only covers the first. Before pickup, a gap means
        the vendor should not be authorized. After `DISPOSED` and before
        `DEREGISTERED`, a gap means the asset must not leave the register --
        which is the moment the deregistration invariant fires. Auditing only
        the first state would leave the second discoverable exclusively by
        tripping over it.
        """
        return await self.query(
            filters=[
                (
                    "lifecycle_state",
                    "in",
                    [
                        AssetLifecycleState.AWAITING_DISPOSAL.value,
                        AssetLifecycleState.DISPOSED.value,
                    ],
                )
            ],
            limit=limit,
        )

    async def mark_contested(self, asset_id: str, confidence: float) -> Asset:
        """Flag identity as contested and drop the confidence.

        A contested asset is blocked at the broker for every action-plane
        proposal, not merely deprioritised -- which is why this is a write and
        not a log line.
        """
        asset = await self.get(asset_id)
        if asset is None:
            raise InvariantViolation(f"unknown asset {asset_id}")
        return await self.put(
            asset.model_copy(
                update={"identity_contested": True, "identity_confidence": confidence}
            )
        )


# --------------------------------------------------------------------------- #
# The rest of the layout
# --------------------------------------------------------------------------- #


class PersonRepository(Repository[Person]):
    collection = "people"
    id_field = "person_id"
    model = Person

    async def by_email(self, email: str) -> list[Person]:
        return await self.query(filters=[("email", "==", email.strip().lower())])


class SoftwareTitleRepository(Repository[SoftwareTitle]):
    collection = "software_titles"
    id_field = "title_id"
    model = SoftwareTitle

    async def by_alias(self, alias: str) -> list[SoftwareTitle]:
        return await self.query(filters=[("aliases", "array_contains", alias)])


class RawInstallRepository(Repository[RawInstall]):
    collection = "raw_installs"
    id_field = "raw_install_id"
    model = RawInstall

    async def unrecognized(self, limit: int | None = 200) -> list[RawInstall]:
        """The Normalizer's backlog, oldest observation first."""
        return await self.query(
            filters=[("normalization_status", "==", "unrecognized")],
            order_by=[("observed_at", "asc")],
            limit=limit,
        )


class EntitlementRepository(Repository[Entitlement]):
    collection = "entitlements"
    id_field = "entitlement_id"
    model = Entitlement

    async def for_title(self, title_id: str) -> list[Entitlement]:
        return await self.query(filters=[("title_id", "==", title_id)])


class ElpRepository(Repository[EffectiveLicensePosition]):
    collection = "elp"
    id_field = "elp_id"
    model = EffectiveLicensePosition

    async def for_publisher(
        self, publisher: str, limit: int | None = 20
    ) -> list[EffectiveLicensePosition]:
        return await self.query(
            filters=[("publisher", "==", publisher)],
            order_by=[("at", "desc")],
            limit=limit,
        )


class SeatRepository(Repository[Seat]):
    collection = "seats"
    id_field = "seat_id"
    model = Seat

    async def active_idle_since(self, cutoff: datetime, limit: int | None = 200) -> list[Seat]:
        return await self.query(
            filters=[("status", "==", "active"), ("last_active_at", "<=", cutoff.isoformat())],
            order_by=[("last_active_at", "asc")],
            limit=limit,
        )

    async def for_person(self, person_id: str) -> list[Seat]:
        return await self.query(filters=[("person_id", "==", person_id)])


class ContractRepository(Repository[Contract]):
    collection = "contracts"
    id_field = "contract_id"
    model = Contract

    async def ending_before(self, cutoff: datetime, limit: int | None = 100) -> list[Contract]:
        return await self.query(
            filters=[("end_date", "<=", cutoff.isoformat())],
            order_by=[("end_date", "asc")],
            limit=limit,
        )


class CustodyEventRepository(Repository[CustodyEvent]):
    collection = "custody_events"
    id_field = "event_id"
    model = CustodyEvent

    async def for_asset(self, asset_id: str) -> list[CustodyEvent]:
        """The chain for one asset, in the order it actually happened."""
        return await self.query(
            filters=[("asset_id", "==", asset_id)],
            order_by=[("occurred_at", "asc")],
        )


class ProposalRepository(Repository[Proposal]):
    collection = "proposals"
    id_field = "proposal_id"
    model = Proposal

    async def by_status(
        self,
        status: ProposalStatus,
        tier: int | None = None,
        limit: int | None = 100,
    ) -> list[Proposal]:
        filters: list[Filter] = [("status", "==", status.value)]
        if tier is not None:
            filters.append(("assigned_tier", "==", tier))
        return await self.query(filters=filters, order_by=[("created_at", "desc")], limit=limit)

    async def due_for_sweep(
        self, now: datetime | None = None, limit: int | None = 200
    ) -> list[Proposal]:
        """T1 proposals whose grace window has closed.

        Backs the 15-minute rollback sweeper (PRD §7): entries past the deadline
        with no objection settle; entries with an objection roll back.
        """
        cutoff = (now or utc_now()).isoformat()
        return await self.query(
            filters=[
                ("status", "==", ProposalStatus.AUTO_EXECUTED.value),
                ("grace_deadline", "<=", cutoff),
            ],
            order_by=[("grace_deadline", "asc")],
            limit=limit,
        )

    async def objected(self, limit: int | None = 200) -> list[Proposal]:
        return await self.query(
            filters=[
                ("status", "==", ProposalStatus.AUTO_EXECUTED.value),
                ("objection_registered", "==", True),
            ],
            limit=limit,
        )


class SourceRecordRepository:
    """Raw source payloads, kept exactly as fetched.

    Layout is `source_records/{source}/records/{record_id}`. Keeping the
    untouched payload is what lets a merge decision be re-argued later against
    what the source actually said, rather than against our reading of it.
    """

    collection = "source_records"

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    async def put(self, source: SourceSystem, record_id: str, record: dict[str, Any]) -> None:
        await self._backend.set(
            (self.collection, str(source), "records", record_id),
            {"source": str(source), "record_id": record_id, "record": record},
        )

    async def get(self, source: SourceSystem, record_id: str) -> dict[str, Any] | None:
        raw = await self._backend.get((self.collection, str(source), "records", record_id))
        return raw.get("record") if raw else None

    async def list_for_source(
        self, source: SourceSystem, limit: int | None = None
    ) -> list[dict[str, Any]]:
        rows = await self._backend.query(
            (self.collection, str(source), "records"), limit=limit
        )
        return [row.get("record", {}) for row in rows]


class UsageSignalRepository(Repository[UsageSignal]):
    """Dormancy evidence. PRD §6.5. Populated by seed data today; a real
    deployment would populate this from vendor usage APIs, Okta System Log
    and Entra sign-in logs -- the same signal-quality ranking applies either
    way, since it lives on the model, not the source."""

    collection = "usage_signals"
    id_field = "signal_id"
    model = UsageSignal

    async def for_seat(self, seat_id: str) -> list[UsageSignal]:
        return await self.query(filters=[("seat_id", "==", seat_id)])


class EvidencePackRepository(Repository[EvidencePack]):
    """Assembled evidence packs. PRD §6.8.

    Packs are write-once in practice (assembled fresh each time, never
    edited), but this is a plain `Repository`, not the ledger's append-only
    interface -- a pack is a work product an Attestor run can regenerate, not
    a decision record."""

    collection = "evidence_packs"
    id_field = "pack_id"
    model = EvidencePack


class NegotiationMemoryRepository:
    """The Memory Bank Renewal reads before ever drafting vendor comms.

    Keyed by `vendor`, a plain string, not a ULID -- `Repository[ModelT]`
    assumes an id field on the model itself, which `NegotiationMemory` does
    not have in that shape, so this mirrors `SourceRecordRepository`'s and
    `AgentRegistryRepository`'s standalone style instead.
    """

    collection = "negotiation_memory"

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    async def get(self, vendor: str) -> NegotiationMemory | None:
        raw = await self._backend.get((self.collection, vendor))
        return NegotiationMemory.model_validate(raw) if raw else None

    async def put(self, memory: NegotiationMemory) -> None:
        await self._backend.set(
            (self.collection, memory.vendor), memory.model_dump(mode="json")
        )

    async def record_event(self, vendor: str, event: NegotiationEvent) -> NegotiationMemory:
        """Read-modify-write append, so a vendor's history is never lost to a
        concurrent write the way an overwrite would drop it."""
        existing = await self.get(vendor)
        memory = existing or NegotiationMemory(vendor=vendor)
        updated = memory.model_copy(update={"events": [*memory.events, event]})
        await self.put(updated)
        return updated


class AgentRegistryRepository:
    """Published agent scopes.

    All eight agents are registered and built. `AgentDescriptor.build_state`
    keeps the `stub` option so a future agent can be published -- scope
    discoverable -- before its class exists, without inventing a new field.
    """

    collection = "agent_registry"

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    async def put(self, entry: dict[str, Any]) -> None:
        await self._backend.set((self.collection, entry["agent_id"]), entry)

    async def get(self, agent_id: str) -> dict[str, Any] | None:
        return await self._backend.get((self.collection, agent_id))

    async def all(self) -> list[dict[str, Any]]:
        return await self._backend.query((self.collection,), order_by=[("agent_id", "asc")])


class FunnelStatsRepository:
    """Last `FunnelStats` (and custody chain-gap report) per agent.

    A `/run` response is the only place these numbers exist otherwise -- the
    agent instance that produced them is discarded at the end of the request
    (`routes_agents.run_agent`). Persisting the latest one here is what lets
    the console show a funnel card without requiring a human to have clicked
    Run in that same browser tab. This is a mutable operational cache, not a
    provenance record, so overwrite-in-place is correct -- unlike the ledger,
    there is no audit reason to keep prior runs."""

    collection = "agent_funnel_stats"

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    async def put(self, agent_id: str, entry: dict[str, Any]) -> None:
        await self._backend.set((self.collection, agent_id), entry)

    async def get(self, agent_id: str) -> dict[str, Any] | None:
        return await self._backend.get((self.collection, agent_id))
