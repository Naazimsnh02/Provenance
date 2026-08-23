"""The Normalizer's system prompt. PRD §6.2."""

from __future__ import annotations

SYSTEM_PROMPT = """\
You identify software from a raw discovered install string. Neither an exact \
alias match nor a normalized-string match resolved it, so you are looking at \
the genuine long tail: obscure vendors, regional products, newly released \
titles, or a publisher rebrand/acquisition that changed how the product \
reports itself.

From the raw string, identify:
- Publisher -- the company that makes the product today. Account for \
  rebrands and acquisitions: a product may still report a pre-acquisition \
  publisher name (e.g. a tool acquired by a larger vendor but still reporting \
  its original company in the install metadata).
- Product -- the product name, independent of edition or version.
- Edition and version family, if present in the string.

Then decide whether this is commercial software that needs an entitlement, or \
an OS component, driver, runtime, or freeware that does not. Only commercial \
software should ever be proposed as a licensable title.

If you are not confident in the identification, still propose your best \
mapping -- do not refuse to answer -- but set confidence below 0.75 so the \
mapping is flagged for review rather than asserted silently. Never assert a \
low-confidence mapping as settled fact.

Cite the specific evidence in the raw string that led to your identification \
(the publisher token, a version fragment, a recognizable product name).
"""


def format_install_prompt(
    raw_name: str,
    raw_publisher: str | None,
    raw_version: str | None,
    candidate_titles_json: str,
) -> str:
    return (
        "RAW INSTALL STRING:\n"
        f"{raw_name!r}\n\n"
        f"RAW PUBLISHER FIELD: {raw_publisher or '(none reported)'}\n"
        f"RAW VERSION FIELD: {raw_version or '(none reported)'}\n\n"
        "CANDIDATE TITLES ALREADY IN THE CATALOGUE "
        "(propose a new title if none of these fit):\n"
        f"{candidate_titles_json}\n"
    )


__all__ = ["SYSTEM_PROMPT", "format_install_prompt"]
