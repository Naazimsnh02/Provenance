"""Shared fixtures.

The suite runs against the in-memory backend by default so that `make test`
needs no cloud project. Setting `FIRESTORE_EMULATOR_HOST` switches the same
tests onto the real Firestore client, which is how the round-trip claim in the
1A exit criteria is actually checked rather than asserted.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest

from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.custody import CustodyEvent, SanitizationMethod
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.ledger import LedgerEntry, LedgerOutcome, evidence_hash
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores
from provenance.store.backend import DocumentBackend
from provenance.store.memory_backend import InMemoryBackend

USE_EMULATOR = bool(os.environ.get("FIRESTORE_EMULATOR_HOST"))


@pytest.fixture
async def backend() -> AsyncIterator[DocumentBackend]:
    if USE_EMULATOR:
        from provenance.store.firestore_client import FirestoreBackend, build_client

        impl: DocumentBackend = FirestoreBackend(build_client())
        yield impl
        await impl.close()
    else:
        impl = InMemoryBackend()
        yield impl
        await impl.close()


@pytest.fixture
async def stores(backend: DocumentBackend) -> Stores:
    return Stores.from_backend(backend)


# --------------------------------------------------------------------------- #
# Model factories
# --------------------------------------------------------------------------- #


@pytest.fixture
def asset() -> Asset:
    return Asset(
        asset_tag="ACME-004821",
        serial_number="C02XL0GTJGH5",
        hardware_uuid="4C4C4544-0043-3010-8043-B4C04F395931",
        mac_addresses=["a4:83:e7:2b:11:09", "A4-83-E7-2B-11-0A"],
        hostnames=["prod-web-03"],
        manufacturer="Apple",
        model="MacBook Pro 16-inch",
        lifecycle_state=AssetLifecycleState.DEPLOYED,
        cost_center="CC-4400",
        last_seen_at=utc_now(),
    )


def make_fact(
    subject_id: str,
    attribute: str = "hardware.serial_number",
    value: object = "C02XL0GTJGH5",
    source: SourceSystem = SourceSystem.JAMF,
    confidence: float = 1.0,
    age_days: float = 0.0,
) -> ProvenancedFact:
    return ProvenancedFact(
        subject_type=SubjectType.ASSET,
        subject_id=subject_id,
        attribute=attribute,
        value=value,
        source=source,
        confidence=confidence,
        observed_at=utc_now() - timedelta(days=age_days),
    )


@pytest.fixture
def fact_factory():
    return make_fact


@pytest.fixture
def proposal() -> Proposal:
    return Proposal(
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.ci.merge",
        subject_type=SubjectType.ASSET,
        subject_ids=["ast_01", "ast_02"],
        payload={"primary_asset_id": "ast_01", "duplicate_asset_id": "ast_02"},
        evidence=[
            Evidence(kind="fact", ref="fact_01", summary="serial matches exactly"),
            Evidence(kind="fact", ref="fact_02", summary="hardware UUID matches exactly"),
        ],
        confidence=0.97,
        rationale="Both records report serial C02XL0GTJGH5; the hostname differs "
        "because the device was reimaged on 2026-06-02.",
    )


@pytest.fixture
def ledger_entry(proposal: Proposal) -> LedgerEntry:
    return LedgerEntry(
        proposal_id=proposal.proposal_id,
        agent_id=proposal.agent_id,
        agent_version=proposal.agent_version,
        action_kind=proposal.action_kind,
        tier=0,
        outcome=LedgerOutcome.PROPOSED,
        actor=proposal.agent_identity,
        evidence_hash=evidence_hash(proposal.evidence),
        reasoning_trace=proposal.rationale,
    )


def make_custody_event(asset_id: str, kind: str, days_ago: float = 0.0, **kwargs) -> CustodyEvent:
    return CustodyEvent(
        asset_id=asset_id,
        kind=kind,  # type: ignore[arg-type]
        occurred_at=utc_now() - timedelta(days=days_ago),
        actor=kwargs.pop("actor", "itad-ops@acme.example"),
        **kwargs,
    )


@pytest.fixture
def custody_factory():
    return make_custody_event


@pytest.fixture
def certified_destruction():
    def _build(asset_id: str) -> CustodyEvent:
        return make_custody_event(
            asset_id,
            "destruction_certified",
            vendor="SecureCycle ITAD",
            sanitization_method=SanitizationMethod.DESTROY,
            certificate_ref="CERT-R2V3-2026-00417",
            weight_kg=2.1,
        )

    return _build
