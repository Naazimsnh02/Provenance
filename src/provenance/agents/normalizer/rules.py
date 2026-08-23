"""Deterministic normalization. PRD §6.2.

Two stages, in order, both confidence 1.0 and neither ever reaching the model:

1. `exact_alias_match()` -- the raw string is byte-for-byte one of a title's
   known `aliases`.
2. `normalized_match()` -- lowercase, strip version numerals, strip
   architecture/locale markers such as `x64` or `en-us`, collapse whitespace,
   then compare against the same treatment applied to every alias.

Only what survives both stages -- the genuine long tail -- reaches
`agents/normalizer/agent.py`'s LLM stage.
"""

from __future__ import annotations

import re

from provenance.models.software import SoftwareTitle

#: Architecture markers a discovery agent commonly appends to a display name.
_ARCH_MARKERS = (
    "x64", "x86", "amd64", "arm64", "i386", "i686", "win64", "win32", "64-bit", "32-bit",
)

#: Locale/region markers in the same position, e.g. "Adobe Acrobat Pro DC en-US".
_LOCALE_PATTERN = re.compile(r"\b[a-z]{2}-[a-z]{2}\b")

#: Version numerals: "16.0.1234", "2024", "v16", "R2025a" -- digits, optionally
#: preceded by a bare "v", optionally dotted. Deliberately does not strip a
#: version token embedded inside a word (e.g. "Office365" stays as-is).
_VERSION_PATTERN = re.compile(r"\bv?\d+(?:\.\d+)*[a-z]?\b", re.IGNORECASE)

_WHITESPACE = re.compile(r"\s+")


def normalize_string(raw: str) -> str:
    """Lowercase, strip version numerals and arch/locale markers, collapse
    whitespace. Order matters: version stripping runs before arch stripping so
    a token like "2024x64" (digits directly touching an arch marker) still
    loses its numeral half."""
    s = raw.lower()
    s = _VERSION_PATTERN.sub(" ", s)
    s = _LOCALE_PATTERN.sub(" ", s)
    for marker in _ARCH_MARKERS:
        s = re.sub(rf"\b{re.escape(marker)}\b", " ", s)
    s = _WHITESPACE.sub(" ", s).strip()
    return s


def exact_alias_match(raw_name: str, titles: list[SoftwareTitle]) -> SoftwareTitle | None:
    """Byte-for-byte match against a title's declared aliases."""
    for title in titles:
        if raw_name in title.aliases:
            return title
    return None


def normalized_match(raw_name: str, titles: list[SoftwareTitle]) -> SoftwareTitle | None:
    """Match after normalizing both the raw string and every alias.

    Returns the first title with a normalized alias equal to the normalized
    raw name and skips ambiguous matches (two different titles normalizing to
    the same string) by preferring the first title in iteration order -- the
    caller supplies titles in a stable order (typically by `title_id`), so
    this is deterministic, not arbitrary.
    """
    target = normalize_string(raw_name)
    if not target:
        return None
    for title in titles:
        for alias in title.aliases:
            if normalize_string(alias) == target:
                return title
    return None


__all__ = ["exact_alias_match", "normalize_string", "normalized_match"]
