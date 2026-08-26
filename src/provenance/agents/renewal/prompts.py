"""Renewal has no LLM stage for the recommendation itself -- PRD §6.6's math
is code (`recommendation.py`), same rule Position and Steward already
apply to their own outputs. This module holds the natural-language text so
`tools.py` stays free of string formatting, the same split
`steward/prompts.py` and `position/prompts.py` use.
"""

from __future__ import annotations

from provenance.models.contracts import Contract
from provenance.models.renewal import Recommendation


def draft_rationale(contract: Contract, recommendation: Recommendation) -> str:
    return (
        f"contract {contract.contract_id} ({contract.vendor}) enters its decision window "
        f"{contract.decision_window_opens_at.date()}, ends {contract.end_date.date()}: "
        f"{recommendation.outcome} recommended, ${recommendation.delta_usd:,.2f}/yr -- "
        f"{recommendation.rationale}"
    )


def vendor_email_body(contract: Contract, recommendation: Recommendation) -> str:
    """A deterministic template, not a drafted email -- PRD §6.6 scopes the
    math as code; this build does not add an LLM drafting stage for the
    email body either, so a caller supplying its own subject/body is the
    primary path and this is a reasonable default for a direct tool call."""
    return (
        f"Hello {contract.vendor} team,\n\n"
        f"As contract {contract.contract_id} approaches its {contract.end_date.date()} "
        f"end date, our internal review recommends: {recommendation.outcome.replace('_', ' ')} "
        f"(estimated impact ${recommendation.delta_usd:,.2f}/yr).\n\n"
        f"{recommendation.rationale}\n\n"
        "We would like to discuss terms ahead of the renewal deadline.\n\n"
        "Regards,\nProvenance (on behalf of IT Asset Management)"
    )


__all__ = ["draft_rationale", "vendor_email_body"]
