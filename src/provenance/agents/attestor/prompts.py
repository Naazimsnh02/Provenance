"""Attestor has no LLM stage. PRD §6.8 draws the line at submission, not
reasoning: assembly is deterministic aggregation over the ledger, so there is
nothing for a model to decide. This module exists only to hold the one piece
of natural-language text Attestor produces -- the proposal rationale -- so
`agent.py` stays free of string formatting.
"""

from __future__ import annotations

from provenance.models.attestor import PackType


def assembly_rationale(pack_type: PackType, entry_count: int, scope: dict) -> str:
    scope_desc = ", ".join(f"{k}={v}" for k, v in scope.items()) if scope else "no scope filter"
    return (
        f"assembled {pack_type.value} evidence pack from {entry_count} ledger "
        f"entr{'y' if entry_count == 1 else 'ies'} ({scope_desc}); assembly only, "
        f"never submitted -- audit.response.submit is refused (T3)"
    )


__all__ = ["assembly_rationale"]
