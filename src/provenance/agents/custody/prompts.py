"""Custody's rationale text. PRD §6.7.

Custody has no LLM stage -- the six tools in `tools.py` are deterministic
lookups and governed writes, and the disposal decision they gate on
(certified vendor, no chain gap) is a rule, not a judgment call. These
templates exist so every proposal's `rationale` reads the same way a model's
would: specific, evidence-naming, human-readable in the ledger trace -- without
spending an inference call on a question code can already answer.
"""

from __future__ import annotations

from provenance.agents.custody.invariants import ChainGap


def disposal_authorization_rationale(
    asset_ids: list[str], vendor: str, certification: str
) -> str:
    return (
        f"{len(asset_ids)} asset(s) awaiting disposal are being released to "
        f"{vendor}, certified under {certification}. Custody chain tracking "
        "continues after release; deregistration remains blocked until a "
        "destruction_certified event with a certificate_ref is recorded."
    )


def chain_gap_report(asset_id: str, gaps: list[ChainGap]) -> str:
    described = "; ".join(
        f"missing {', '.join(gap.missing)} between {gap.after} and {gap.before}"
        for gap in gaps
    )
    return f"asset {asset_id} custody chain has a gap: {described}"


def uncertified_vendor_rationale(vendor: str) -> str:
    return (
        f"{vendor} is not on the verified certification roster (R2v3 / e-Stewards / "
        "NAID AAA); disposal authorization withheld pending certification."
    )


__all__ = ["chain_gap_report", "disposal_authorization_rationale", "uncertified_vendor_rationale"]
