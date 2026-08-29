"""Persistence. PRD §5.

`Stores` is the single object the broker, the agents and the API are handed.
Constructing repositories one at a time at call sites is how a stray raw client
gets opened next to the ledger; there is one assembly point instead.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.config import Settings
from provenance.store.backend import (
    DocumentBackend,
    DocumentExistsError,
    DocumentNotFoundError,
)
from provenance.store.firestore_client import FirestoreBackend, build_backend, build_client
from provenance.store.ledger_store import LedgerStore
from provenance.store.memory_backend import InMemoryBackend
from provenance.store.repositories import (
    AgentRegistryRepository,
    AssetRepository,
    ContractRepository,
    CustodyEventRepository,
    ElpRepository,
    EntitlementRepository,
    EvidencePackRepository,
    FunnelStatsRepository,
    InvariantViolation,
    NegotiationMemoryRepository,
    PersonRepository,
    ProposalRepository,
    RawInstallRepository,
    SeatRepository,
    SoftwareTitleRepository,
    SourceRecordRepository,
    UsageSignalRepository,
)
from provenance.store.resolution import fact_score, recency_decay, resolve_all, resolve_attribute


@dataclass(frozen=True)
class Stores:
    """Every repository, over one backend."""

    backend: DocumentBackend
    assets: AssetRepository
    people: PersonRepository
    titles: SoftwareTitleRepository
    raw_installs: RawInstallRepository
    entitlements: EntitlementRepository
    elp: ElpRepository
    seats: SeatRepository
    contracts: ContractRepository
    custody: CustodyEventRepository
    proposals: ProposalRepository
    source_records: SourceRecordRepository
    registry: AgentRegistryRepository
    ledger: LedgerStore
    evidence_packs: EvidencePackRepository
    usage_signals: UsageSignalRepository
    negotiation_memory: NegotiationMemoryRepository
    funnel_stats: FunnelStatsRepository

    @classmethod
    def from_backend(cls, backend: DocumentBackend) -> Stores:
        return cls(
            backend=backend,
            assets=AssetRepository(backend),
            people=PersonRepository(backend),
            titles=SoftwareTitleRepository(backend),
            raw_installs=RawInstallRepository(backend),
            entitlements=EntitlementRepository(backend),
            elp=ElpRepository(backend),
            seats=SeatRepository(backend),
            contracts=ContractRepository(backend),
            custody=CustodyEventRepository(backend),
            proposals=ProposalRepository(backend),
            source_records=SourceRecordRepository(backend),
            registry=AgentRegistryRepository(backend),
            ledger=LedgerStore(backend),
            evidence_packs=EvidencePackRepository(backend),
            usage_signals=UsageSignalRepository(backend),
            negotiation_memory=NegotiationMemoryRepository(backend),
            funnel_stats=FunnelStatsRepository(backend),
        )

    @classmethod
    def build(cls, settings: Settings | None = None) -> Stores:
        """Assemble against whatever `STORE_BACKEND` names."""
        return cls.from_backend(build_backend(settings))

    async def close(self) -> None:
        await self.backend.close()


__all__ = [
    "AgentRegistryRepository",
    "AssetRepository",
    "ContractRepository",
    "CustodyEventRepository",
    "DocumentBackend",
    "DocumentExistsError",
    "DocumentNotFoundError",
    "ElpRepository",
    "EntitlementRepository",
    "EvidencePackRepository",
    "FirestoreBackend",
    "FunnelStatsRepository",
    "InMemoryBackend",
    "InvariantViolation",
    "LedgerStore",
    "NegotiationMemoryRepository",
    "PersonRepository",
    "ProposalRepository",
    "RawInstallRepository",
    "SeatRepository",
    "SoftwareTitleRepository",
    "SourceRecordRepository",
    "Stores",
    "UsageSignalRepository",
    "build_backend",
    "build_client",
    "fact_score",
    "recency_decay",
    "resolve_all",
    "resolve_attribute",
]
