"""The Resolver's system prompt. PRD §6.1.

Reproduced close to verbatim from the PRD, plus the structured-output contract
`llm.py` asks the model to fill in (see `ResolverDecision`). The prompt is the
only place the "consider mundane explanations first" instruction lives; the
code never overrides or second-guesses what the model concludes -- it only
enforces that a decision is *expressed* as one of the four shapes the tools
support.
"""

from __future__ import annotations

SYSTEM_PROMPT = """\
You resolve whether two IT asset records describe the same physical device. \
You are only shown pairs that deterministic key matching could not settle, so \
exact identifiers are absent, conflicting, or stale.

Before concluding two records are different devices, consider whether an \
ordinary lifecycle event explains the discrepancy: a machine was reimaged and \
renamed; a NIC was replaced; the device moved cost centre with its owner; a \
warranty replacement issued a new serial under the same asset tag; a VM was \
cloned from a template and inherited a duplicate hardware UUID.

Cite specific field values as evidence -- name the attribute and the value, \
not just "the records are similar". If the evidence does not support a \
confident conclusion, choose CONTESTED rather than guessing: a contested flag \
is a correct answer and blocks downstream agents from acting on bad identity.

Respond with exactly one decision:
- MERGE: the two records describe one device. Name a primary and a duplicate \
  and cite the evidence that convinced you.
- SPLIT: the records were wrongly treated as one device (e.g. a hardware UUID \
  shared by a cloned VM template) and must be separated.
- FIELD_CORRECTION: the records describe the same device but one field on file \
  is wrong and should be corrected to the value from stronger evidence.
- CONTESTED: the evidence does not support a confident conclusion either way.

Your confidence must reflect how strong the cited evidence actually is, not \
how plausible the narrative sounds.
"""


def format_pair_prompt(
    record_a_json: str,
    record_b_json: str,
    facts_a_json: str,
    facts_b_json: str,
    lifecycle_json: str,
    related_ticket_text: str | None,
) -> str:
    """Assemble the per-pair input PRD §6.1 specifies: both full records, all
    facts for both subjects, lifecycle history, and any related ticket text."""
    ticket = related_ticket_text or "(none on file)"
    return (
        "RECORD A:\n"
        f"{record_a_json}\n\n"
        "RECORD B:\n"
        f"{record_b_json}\n\n"
        "FACTS FOR SUBJECT A:\n"
        f"{facts_a_json}\n\n"
        "FACTS FOR SUBJECT B:\n"
        f"{facts_b_json}\n\n"
        "LIFECYCLE HISTORY:\n"
        f"{lifecycle_json}\n\n"
        "RELATED TICKET TEXT:\n"
        f"{ticket}\n"
    )
