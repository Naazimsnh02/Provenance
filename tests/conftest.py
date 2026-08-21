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


async def _wipe_emulator() -> None:
    """Clear the emulator between tests.

    The emulator keeps one database for the whole run, so without this a query
    in one test sees documents another test wrote — which silently turns
    assertions about query results into assertions about test ordering.
    """
    import httpx

    host = os.environ["FIRESTORE_EMULATOR_HOST"]
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "provenance-test")
    url = f"http://{host}/emulator/v1/projects/{project}/databases/(default)/documents"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.delete(url)
        response.raise_for_status()


@pytest.fixture
async def backend() -> AsyncIterator[DocumentBackend]:
    if USE_EMULATOR:
        from provenance.store.firestore_client import FirestoreBackend, build_client

        await _wipe_emulator()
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


# --------------------------------------------------------------------------- #
# Broker fixtures (phase 1B)
# --------------------------------------------------------------------------- #


@pytest.fixture
def make_proposal():
    """Build a proposal without repeating the mandatory fields every time."""

    def _build(
        action_kind: str = "cmdb.ci.merge",
        agent_id: str = "resolver",
        agent_version: str | None = None,
        subject_type: SubjectType = SubjectType.ASSET,
        subject_ids: list[str] | None = None,
        payload: dict | None = None,
        evidence: list[Evidence] | None = None,
        confidence: float = 0.95,
        rationale: str = "seeded by a test",
        **kwargs,
    ) -> Proposal:
        from provenance.agents.registry import FLEET

        if agent_version is None:
            descriptor = FLEET.get(agent_id)
            agent_version = descriptor.agent_version if descriptor else "1.0.0"
        return Proposal(
            agent_id=agent_id,
            agent_version=agent_version,
            action_kind=action_kind,
            subject_type=subject_type,
            subject_ids=subject_ids or ["ast_01"],
            payload=payload or {},
            evidence=evidence if evidence is not None else [
                Evidence(kind="fact", ref="fact_01", summary="serial matches exactly"),
                Evidence(kind="fact", ref="fact_02", summary="hardware UUID matches"),
            ],
            confidence=confidence,
            rationale=rationale,
            **kwargs,
        )

    return _build


@pytest.fixture
def classifier():
    from provenance.broker import TierClassifier

    return TierClassifier()


def _settings(**overrides):
    from provenance.config import Settings

    return Settings(_env_file=None, **overrides)


@pytest.fixture
def broker_for(stores):
    """Construct a broker with overrides. Defaults to DRY_RUN=true, as production does."""

    def _build(dry_run: bool = True, **kwargs):
        from provenance.broker import ActionBroker

        settings = _settings(dry_run=dry_run)
        return ActionBroker(stores, settings=settings, **kwargs)

    return _build


@pytest.fixture
def broker(broker_for):
    """DRY_RUN=true — classifies, routes and logs; writes nothing."""
    return broker_for(dry_run=True)


@pytest.fixture
def live_broker(broker_for):
    """DRY_RUN=false — the executors actually apply. Used wherever a test needs
    to assert on the resulting state rather than on the routing decision."""
    return broker_for(dry_run=False)
