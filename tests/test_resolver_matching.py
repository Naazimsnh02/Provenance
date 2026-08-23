"""Resolver acceptance criteria. PRD §6.1, plan §1D.

The deterministic stage (`matching.py`) is tested directly with no store and
no broker. The full-agent tests exercise `ResolverAgent.run()` against the
in-memory backend with `live_broker` (DRY_RUN=false) so the resulting `Asset`
documents can be asserted on, not just the proposals. The LLM residual stage
is exercised through a fake `ResolverLlm` -- no test in this file makes a
network call or needs a Gemini credential.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from provenance.agents.base import Trigger
from provenance.agents.resolver.agent import ResolverAgent
from provenance.agents.resolver.llm import PairContext, ResolverDecision
from provenance.agents.resolver.matching import (
    SourceRecord,
    block_candidates,
    candidate_pairs,
    deterministic_match,
    score_pair,
)
from provenance.ids import utc_now
from provenance.models.assets import AssetLifecycleState
from provenance.models.facts import SourceSystem

NOW = utc_now()


def record(
    source: SourceSystem,
    record_id: str,
    *,
    hostname: str | None = None,
    serial_number: str | None = None,
    hardware_uuid: str | None = None,
    mac_addresses: tuple[str, ...] = (),
    manufacturer: str | None = "Dell",
    model: str | None = "Latitude 5420",
    assigned_user_email: str | None = None,
    asset_tag: str | None = None,
    purchase_date=None,
    last_seen_at=None,
) -> SourceRecord:
    return SourceRecord(
        source=source,
        record_id=record_id,
        hostname=hostname,
        serial_number=serial_number,
        hardware_uuid=hardware_uuid,
        mac_addresses=mac_addresses,
        manufacturer=manufacturer,
        model=model,
        assigned_user_email=assigned_user_email,
        asset_tag=asset_tag,
        purchase_date=purchase_date or (NOW - timedelta(days=100)),
        last_seen_at=last_seen_at or NOW,
    )


class FakeLlm:
    """Returns a canned decision regardless of input; records what it saw."""

    def __init__(self, decision: ResolverDecision) -> None:
        self.decision = decision
        self.calls: list[PairContext] = []

    async def decide(self, ctx: PairContext) -> ResolverDecision:
        self.calls.append(ctx)
        return self.decision


# --------------------------------------------------------------------------- #
# Deterministic stage -- no store, no broker
# --------------------------------------------------------------------------- #


def test_exact_serial_match_bypasses_llm():
    a = record(SourceSystem.INTUNE, "i1", serial_number="SN1", hardware_uuid="U1")
    b = record(SourceSystem.JAMF, "j1", serial_number="SN1", hardware_uuid="U1")
    result = deterministic_match(a, b)
    assert result.is_match
    assert result.confidence == 1.0
    assert "serial_number" in result.matched_keys


def test_no_shared_key_is_not_a_deterministic_match():
    a = record(SourceSystem.INTUNE, "i1", serial_number="SN1")
    b = record(SourceSystem.JAMF, "j1", serial_number="SN2")
    result = deterministic_match(a, b)
    assert not result.is_match


def test_block_candidates_reduces_candidate_pairs():
    """1,000 unrelated records blocked by serial should produce zero pairs;
    grouping is what keeps the pairwise stage from being all-against-all."""
    records = [
        record(SourceSystem.INTUNE, f"i{i}", serial_number=f"SN{i}", manufacturer=None, model=None)
        for i in range(1000)
    ]
    blocks = block_candidates(records)
    assert candidate_pairs(blocks) == []


def test_shared_serial_and_mac_does_not_double_count_the_pair():
    a = record(SourceSystem.INTUNE, "i1", serial_number="SN1", mac_addresses=("AABBCCDDEEFF",))
    b = record(SourceSystem.JAMF, "j1", serial_number="SN1", mac_addresses=("AABBCCDDEEFF",))
    blocks = block_candidates([a, b])
    pairs = candidate_pairs(blocks)
    assert len(pairs) == 1


def test_similar_hostname_distinct_devices_score_low():
    """Two genuinely distinct devices that happen to have similar hostnames
    and the same manufacturer/model (so they block together) must not score
    anywhere near the auto-merge threshold."""
    close_date = NOW - timedelta(days=100)
    a = record(
        SourceSystem.INTUNE,
        "i1",
        hostname="prod-web-03",
        serial_number="SNAAA111",
        hardware_uuid="UAAA111",
        purchase_date=close_date,
    )
    b = record(
        SourceSystem.SERVICENOW_CI,
        "s1",
        hostname="prod-web-04",
        serial_number="SNBBB222",
        hardware_uuid="UBBB222",
        purchase_date=close_date,
    )
    assert not deterministic_match(a, b).is_match
    score = score_pair(a, b)
    assert score < 0.45


def test_rma_replacement_is_not_silently_merged_or_discarded():
    """Same hardware_uuid, different serial: a contradiction between two
    strong keys, floored into the residual band rather than auto-merged or
    dropped."""
    a = record(SourceSystem.SERVICENOW_CI, "s1", serial_number="OLD1", hardware_uuid="U1")
    b = record(SourceSystem.SERVICENOW_CI, "s2", serial_number="NEW1", hardware_uuid="U1")
    det = deterministic_match(a, b)
    assert not det.is_match
    assert "hardware_uuid" in det.matched_keys
    assert "serial_number" in det.conflicting_keys
    score = score_pair(a, b)
    assert 0.45 <= score < 0.92


# --------------------------------------------------------------------------- #
# Full agent -- in-memory store, live (non-dry-run) broker
# --------------------------------------------------------------------------- #


@pytest.fixture
def resolver(stores, live_broker):
    return ResolverAgent(
        stores,
        live_broker,
        llm=FakeLlm(
            ResolverDecision(action="CONTESTED", confidence=0.5, rationale="unused by default")
        ),
    )


async def _run(resolver: ResolverAgent, records: list[SourceRecord]):
    return await resolver.run(Trigger(kind="manual", payload={"records": records}))


async def test_four_hostname_conventions_collapse_to_one_asset(stores, resolver):
    serial, uuid = "SN-CONV-1", "UUID-CONV-1"
    records = [
        record(
            SourceSystem.INTUNE,
            "i1",
            hostname="prod-web-03",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
        record(
            SourceSystem.JAMF,
            "j1",
            hostname="web-server-prod-3",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
        record(
            SourceSystem.ENTRA,
            "e1",
            hostname="PROD-WEB-03.acme.com",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
        record(
            SourceSystem.SERVICENOW_CI,
            "c1",
            hostname="prod-web-03",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
    ]
    proposals = await _run(resolver, records)
    assert proposals, "expected at least one merge proposal"
    assert all(p.action_kind == "cmdb.ci.merge" for p in proposals)

    all_assets = await stores.assets.all()
    ours = [a for a in all_assets if a.serial_number == serial]
    survivors = [a for a in ours if a.lifecycle_state is not AssetLifecycleState.DEREGISTERED]
    assert len(survivors) == 1
    assert len(ours) == 4  # nothing deleted -- duplicates retired, not removed


async def test_similar_hostnames_stay_separate_assets(stores, resolver):
    close_date = NOW - timedelta(days=100)
    records = [
        record(
            SourceSystem.INTUNE,
            "i1",
            hostname="prod-web-03",
            serial_number="SNAAA111",
            hardware_uuid="UAAA111",
            purchase_date=close_date,
        ),
        record(
            SourceSystem.SERVICENOW_CI,
            "s1",
            hostname="prod-web-04",
            serial_number="SNBBB222",
            hardware_uuid="UBBB222",
            purchase_date=close_date,
        ),
    ]
    proposals = await _run(resolver, records)
    assert proposals == []

    all_assets = await stores.assets.all()
    survivors = [a for a in all_assets if a.lifecycle_state is not AssetLifecycleState.DEREGISTERED]
    assert len(survivors) == 2


async def test_reimaged_device_merges_citing_serial(stores, resolver):
    serial, uuid = "SN-REIMAGE-1", "UUID-REIMAGE-1"
    old = record(
        SourceSystem.SERVICENOW_CI,
        "c1",
        hostname="legacy-web-07",
        serial_number=serial,
        hardware_uuid=uuid,
        last_seen_at=NOW - timedelta(days=200),
    )
    new = record(
        SourceSystem.INTUNE,
        "i1",
        hostname="prod-web-07",
        serial_number=serial,
        hardware_uuid=uuid,
    )
    proposals = await _run(resolver, [old, new])
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.action_kind == "cmdb.ci.merge"
    assert len(proposal.evidence) >= 2
    assert any("serial_number" in e.summary for e in proposal.evidence)

    all_assets = await stores.assets.all()
    survivors = [
        a
        for a in all_assets
        if a.serial_number == serial and a.lifecycle_state is not AssetLifecycleState.DEREGISTERED
    ]
    assert len(survivors) == 1


async def test_every_merge_proposal_carries_at_least_two_evidence_items(stores, resolver):
    serial, uuid = "SN-MULTI-1", "UUID-MULTI-1"
    records = [
        record(
            SourceSystem.INTUNE,
            "i1",
            hostname="prod-app-01",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
        record(
            SourceSystem.JAMF,
            "j1",
            hostname="prod-app-01",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
        record(
            SourceSystem.ENTRA,
            "e1",
            hostname="prod-app-01",
            serial_number=serial,
            hardware_uuid=uuid,
        ),
    ]
    proposals = await _run(resolver, records)
    assert proposals
    for p in proposals:
        assert len(p.evidence) >= 2


async def test_cloned_vm_uuid_reaches_the_llm_and_split_is_dispatched(stores, live_broker):
    llm = FakeLlm(
        ResolverDecision(
            action="SPLIT",
            confidence=0.8,
            rationale="Same hardware_uuid but distinct serials: a VM cloned from a template.",
            cited_evidence=["hardware_uuid matches", "serial_number differs"],
        )
    )
    resolver = ResolverAgent(stores, live_broker, llm=llm)
    shared_uuid = "UUID-CLONE-1"
    a = record(
        SourceSystem.INTUNE,
        "i1",
        hostname="vm-clone-a",
        serial_number="SNA",
        hardware_uuid=shared_uuid,
    )
    b = record(
        SourceSystem.JAMF,
        "j1",
        hostname="vm-clone-b",
        serial_number="SNB",
        hardware_uuid=shared_uuid,
    )

    proposals = await _run(resolver, [a, b])
    assert llm.calls, "the contradictory pair should have reached the LLM"
    assert len(proposals) == 1
    assert proposals[0].action_kind == "cmdb.ci.split"
    assert resolver.last_run_stats.llm_calls == 1
    assert resolver.last_run_stats.llm_splits == 1


async def test_contested_llm_decision_flags_both_assets_and_emits_no_proposal(stores, live_broker):
    llm = FakeLlm(
        ResolverDecision(
            action="CONTESTED",
            confidence=0.5,
            rationale="Evidence does not support a confident conclusion either way.",
        )
    )
    resolver = ResolverAgent(stores, live_broker, llm=llm)
    a = record(SourceSystem.INTUNE, "i1", serial_number="OLDX", hardware_uuid="UX")
    b = record(SourceSystem.SERVICENOW_CI, "s1", serial_number="NEWX", hardware_uuid="UX")

    proposals = await _run(resolver, [a, b])
    assert proposals == []
    assert resolver.last_run_stats.llm_contested == 1

    all_assets = await stores.assets.all()
    contested = [x for x in all_assets if x.identity_contested]
    assert len(contested) == 2


# --------------------------------------------------------------------------- #
# NFR §14 cost budget, on the actual seed generator's device corpus
# --------------------------------------------------------------------------- #


def test_llm_residual_budget_on_seeded_devices():
    """At most 15% of blocked pairs may ever reach the model.

    Runs purely at the matching layer (no store, no broker) against the same
    device generator `make seed` uses, so this exercises the real seeded mess
    rather than a hand-picked sample.
    """
    from provenance.config import get_settings
    from provenance.seed.generate import generate_devices, generate_people

    settings = get_settings()
    people = generate_people()
    devices = generate_devices(people)
    records = [
        SourceRecord.from_payload(rec.source, rec.record_id, rec.payload) for rec in devices.records
    ]

    blocks = block_candidates(records)
    pairs = candidate_pairs(blocks)

    llm_calls = 0
    for a, b in pairs:
        if deterministic_match(a, b).is_match:
            continue
        score = score_pair(a, b)
        if score >= settings.resolver_auto_merge_threshold:
            continue
        if score < settings.resolver_discard_threshold:
            continue
        llm_calls += 1

    assert pairs, "expected the seeded corpus to produce candidate pairs"
    ratio = llm_calls / len(pairs)
    assert ratio <= 0.15, f"{llm_calls}/{len(pairs)} = {ratio:.1%} of blocked pairs reached the LLM"
