"""Attestor acceptance criteria. PRD §6.8.

`packs.py` is pure (no store/broker) and is tested directly against plain
`LedgerEntry` lists. The agent-level tests drive `AttestorAgent.run()` against
`live_broker` so the resulting `EvidencePack` document can be asserted on, not
just the routing decision -- the same split every other built agent's test
module uses.
"""

from __future__ import annotations

from provenance.agents.attestor.agent import AttestorAgent
from provenance.agents.attestor.packs import assemble_pack, assemble_sox_sod
from provenance.agents.base import Trigger
from provenance.ids import utc_now
from provenance.models.attestor import EvidencePack, PackType
from provenance.models.ledger import LedgerEntry, LedgerOutcome
from provenance.models.proposals import ProposalStatus

NOW = utc_now()


def _entry(**overrides) -> LedgerEntry:
    defaults = dict(
        proposal_id="prp_1",
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.ci.merge",
        tier=0,
        outcome=LedgerOutcome.EXECUTED,
        actor="resolver@1.0.0",
        evidence_hash="deadbeef",
        reasoning_trace="deterministic serial match",
        ts=NOW,
    )
    defaults.update(overrides)
    return LedgerEntry(**defaults)


# --------------------------------------------------------------------------- #
# Pure assembly -- no store
# --------------------------------------------------------------------------- #


def test_assemble_sox_sod_finds_no_violation_when_approver_differs_from_agent():
    entries = [_entry(outcome=LedgerOutcome.APPROVED, actor="alice@example.com")]
    pack = assemble_sox_sod(entries)
    assert pack.pack_type is PackType.SOX_SOD
    assert "0 SoD violation" in pack.summary


def test_assemble_sox_sod_flags_actor_matching_agent_id():
    entries = [_entry(outcome=LedgerOutcome.APPROVED, actor="resolver")]
    pack = assemble_sox_sod(entries)
    assert "1 SoD violation" in pack.summary
    assert any("VIOLATION" in f for f in pack.findings)


def test_assemble_pack_dispatches_by_type():
    entries = [_entry(action_kind="elp.recompute", agent_id="position")]
    pack = assemble_pack(PackType.ELP_PUBLISHER, {"publisher": "IBM"}, entries)
    assert pack.scope == {"publisher": "IBM"}
    assert len(pack.ledger_entry_ids) == 1


# --------------------------------------------------------------------------- #
# Agent-level -- through the broker
# --------------------------------------------------------------------------- #


async def test_attestor_assembles_pack_and_persists_it(stores, live_broker):
    ledger_entry = _entry()
    await stores.ledger.append(ledger_entry)

    agent = AttestorAgent(stores, live_broker)
    proposals = await agent.run(
        Trigger(kind="manual", payload={"pack_type": "reconciliation_summary"})
    )

    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.action_kind == "evidence.assemble"
    assert proposal.status == ProposalStatus.EXECUTED

    pack_id = proposal.subject_ids[0]
    pack = await stores.evidence_packs.get(pack_id)
    assert pack is not None
    assert isinstance(pack, EvidencePack)
    assert ledger_entry.entry_id in pack.ledger_entry_ids


async def test_attestor_pack_confidence_is_never_zero(stores, live_broker):
    """PRD §6.8: assembly must always cite something reviewable, even an empty
    ledger -- `assemble_reconciliation_summary` reports zero entries rather
    than refusing to produce a pack."""
    agent = AttestorAgent(stores, live_broker)
    proposals = await agent.run(
        Trigger(kind="manual", payload={"pack_type": "reconciliation_summary"})
    )
    assert proposals[0].confidence == 1.0
