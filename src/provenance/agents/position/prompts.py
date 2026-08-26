"""Position has no LLM stage for the recompute path -- PRD §6.3: "the metric
mathematics must be code, not model output." This module holds the natural-
language rationale text so `tools.py` stays free of string formatting, the
same split `steward/prompts.py::suspension_rationale` uses.
"""

from __future__ import annotations

from provenance.models.entitlements import EffectiveLicensePosition


def recompute_rationale(elp: EffectiveLicensePosition) -> str:
    gap_note = (
        f"; {len(elp.coverage_warnings)} ILMT coverage warning(s) raised"
        if elp.coverage_warnings
        else ""
    )
    return (
        f"recomputed {elp.metric} position for {elp.publisher}/{elp.title_id}: entitled "
        f"{elp.entitled_quantity:g}, effective consumption {elp.effective_consumption:g}, "
        f"position {elp.position:g}{gap_note}"
    )


__all__ = ["recompute_rationale"]
