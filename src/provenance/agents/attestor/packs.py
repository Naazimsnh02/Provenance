"""Pure evidence-pack assembly, over an already-fetched ledger slice. PRD §6.8.

Each `assemble_*` function takes what `AttestorTools.query_ledger` already
fetched and turns it into findings; no store access happens here, so pack
content is unit-testable against a plain `list[LedgerEntry]`, no stores/broker
required -- the same split Resolver's `matching.py` and Custody's
`invariants.py` use.
"""

from __future__ import annotations

from provenance.models.attestor import EvidencePack, PackType
from provenance.models.ledger import LedgerEntry, LedgerOutcome

_INVENTORY_ACTION_KINDS = frozenset(
    {
        "cmdb.ci.merge",
        "cmdb.ci.split",
        "cmdb.field.correct",
        "cmdb.ci.retire",
        "asset.link_purchase",
    }
)
_CUSTODY_ACTION_KINDS = frozenset({"custody.record_event", "disposal.authorize"})
_EXCEPTION_OUTCOMES = frozenset(
    {LedgerOutcome.REFUSED, LedgerOutcome.FAILED, LedgerOutcome.ROLLED_BACK}
)


def assemble_elp_publisher(publisher: str, entries: list[LedgerEntry]) -> EvidencePack:
    scoped = [e for e in entries if e.action_kind == "elp.recompute"]
    findings = [
        f"{e.ts.isoformat()}: {e.outcome} elp.recompute by {e.actor} (tier {e.tier})"
        for e in scoped
    ]
    return EvidencePack(
        pack_type=PackType.ELP_PUBLISHER,
        scope={"publisher": publisher},
        ledger_entry_ids=[e.entry_id for e in scoped],
        summary=f"{len(scoped)} elp.recompute ledger entr{'y' if len(scoped) == 1 else 'ies'} "
        f"for {publisher}",
        findings=findings or ["no elp.recompute entries found in scope"],
    )


def assemble_sox_sod(entries: list[LedgerEntry]) -> EvidencePack:
    """PRD §6.8 acceptance criteria: demonstrate no proposer approved its own
    proposal. The broker already refuses this at submit time (PRD §3.3) --
    this pack is the *evidence* that the refusal held, not a second
    enforcement."""
    approvals = [e for e in entries if e.outcome == LedgerOutcome.APPROVED]
    violations = [e for e in approvals if e.actor == e.agent_id]
    findings = [
        f"VIOLATION: {e.entry_id} (proposal {e.proposal_id}) approved by its own "
        f"proposer {e.actor}"
        for e in violations
    ] or [
        f"no segregation-of-duties violations found across {len(approvals)} approval(s): "
        "every approver differed from the proposing agent"
    ]
    return EvidencePack(
        pack_type=PackType.SOX_SOD,
        ledger_entry_ids=[e.entry_id for e in entries],
        summary=f"{len(violations)} SoD violation(s) found across {len(entries)} ledger entries",
        findings=findings,
    )


def assemble_reconciliation_summary(entries: list[LedgerEntry]) -> EvidencePack:
    by_outcome: dict[str, int] = {}
    for e in entries:
        by_outcome[str(e.outcome)] = by_outcome.get(str(e.outcome), 0) + 1
    findings = [f"{outcome}: {count}" for outcome, count in sorted(by_outcome.items())]
    return EvidencePack(
        pack_type=PackType.RECONCILIATION_SUMMARY,
        ledger_entry_ids=[e.entry_id for e in entries],
        summary=f"{len(entries)} ledger entries reconciled across {len(by_outcome)} outcome(s)",
        findings=findings or ["no ledger entries found in scope"],
    )


def assemble_chain_of_custody(entries: list[LedgerEntry]) -> EvidencePack:
    scoped = [e for e in entries if e.action_kind in _CUSTODY_ACTION_KINDS]
    findings = [f"{e.ts.isoformat()}: {e.outcome} {e.action_kind} by {e.actor}" for e in scoped]
    return EvidencePack(
        pack_type=PackType.CHAIN_OF_CUSTODY,
        ledger_entry_ids=[e.entry_id for e in scoped],
        summary=f"{len(scoped)} custody/disposal ledger entries in scope",
        findings=findings or ["no custody or disposal entries found in scope"],
    )


def assemble_exception_narrative(entries: list[LedgerEntry]) -> EvidencePack:
    scoped = [e for e in entries if e.outcome in _EXCEPTION_OUTCOMES]
    findings = [
        f"{e.ts.isoformat()}: {e.outcome} {e.action_kind} ({e.reasoning_trace})" for e in scoped
    ]
    return EvidencePack(
        pack_type=PackType.EXCEPTION_NARRATIVE,
        ledger_entry_ids=[e.entry_id for e in scoped],
        summary=f"{len(scoped)} refused/failed/rolled-back entries in scope",
        findings=findings or ["no exceptions found in scope"],
    )


def assemble_iso27001_a59(entries: list[LedgerEntry]) -> EvidencePack:
    """A.5.9 -- inventory of information and other associated assets."""
    scoped = [e for e in entries if e.action_kind in _INVENTORY_ACTION_KINDS]
    findings = [f"{e.ts.isoformat()}: {e.outcome} {e.action_kind} by {e.actor}" for e in scoped]
    return EvidencePack(
        pack_type=PackType.ISO27001_A59,
        ledger_entry_ids=[e.entry_id for e in scoped],
        summary=f"{len(scoped)} asset-inventory ledger entries in scope (ISO 27001 A.5.9)",
        findings=findings or ["no asset-inventory entries found in scope"],
    )


_ASSEMBLERS = {
    PackType.ELP_PUBLISHER: lambda scope, entries: assemble_elp_publisher(
        scope.get("publisher", ""), entries
    ),
    PackType.SOX_SOD: lambda scope, entries: assemble_sox_sod(entries),
    PackType.RECONCILIATION_SUMMARY: (
        lambda scope, entries: assemble_reconciliation_summary(entries)
    ),
    PackType.CHAIN_OF_CUSTODY: lambda scope, entries: assemble_chain_of_custody(entries),
    PackType.EXCEPTION_NARRATIVE: lambda scope, entries: assemble_exception_narrative(entries),
    PackType.ISO27001_A59: lambda scope, entries: assemble_iso27001_a59(entries),
}


def assemble_pack(pack_type: PackType, scope: dict, entries: list[LedgerEntry]) -> EvidencePack:
    return _ASSEMBLERS[pack_type](scope, entries)


__all__ = [
    "assemble_chain_of_custody",
    "assemble_elp_publisher",
    "assemble_exception_narrative",
    "assemble_iso27001_a59",
    "assemble_pack",
    "assemble_reconciliation_summary",
    "assemble_sox_sod",
]
