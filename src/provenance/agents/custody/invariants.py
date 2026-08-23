"""Custody invariants, over an already-fetched chain. PRD §4.2 and §6.7.

`AssetRepository.assert_deregistration_allowed()` (`store/repositories.py`) is
the authoritative, store-backed enforcement -- it is what actually blocks a
`DISPOSED -> DEREGISTERED` transition for every caller, agent or otherwise.
The pure function here is the same rule expressed over a plain
`list[CustodyEvent]` so the Custody agent's tools (and this module's tests)
can reason about a chain without a store round-trip, and so a refusal can be
surfaced to the agent/API caller *before* the repository call, with the same
wording. Both sides must never disagree about what "allowed" means; if they
ever do, the repository wins.

`find_chain_gaps()` is agent-only -- there is no repository equivalent because
nothing blocks on it, it is reporting: PRD §6.7's acceptance criteria asks
only that a seeded broken chain (e.g. a missing `in_transit` between
collection and vendor receipt) is *detected and reported*, not that anything
refuses because of it.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.models.custody import CUSTODY_CHAIN_ORDER, CustodyEvent, CustodyEventKind
from provenance.store.repositories import InvariantViolation


def assert_deregistration_allowed(chain: list[CustodyEvent]) -> None:
    """Raise unless `chain` contains a `destruction_certified` event with a
    non-null `certificate_ref`. Mirrors PRD §6.7's `assert_deregistration_allowed`."""
    if not any(event.certifies_destruction for event in chain):
        raise InvariantViolation(
            "deregistration refused: no CustodyEvent of kind 'destruction_certified' "
            "with a certificate_ref exists in this chain"
        )


@dataclass(frozen=True)
class ChainGap:
    """A well-formed chain skipped a step between two events it does have."""

    after: CustodyEventKind
    before: CustodyEventKind
    missing: tuple[CustodyEventKind, ...]


def find_chain_gaps(chain: list[CustodyEvent]) -> list[ChainGap]:
    """Steps in `CUSTODY_CHAIN_ORDER` skipped between the earliest and latest
    step the chain actually reached.

    Only reasons about kinds that participate in the canonical order
    (`resold` and `recycled` are terminal alternates to `destruction_certified`
    and are not scored for gaps). A chain with fewer than two ordered events
    has nothing to compare, so it reports no gaps -- an early-stage chain
    (just `collected`, say) is incomplete, not broken.
    """
    present = sorted(
        i for i, kind in enumerate(CUSTODY_CHAIN_ORDER)
        if any(e.kind == kind for e in chain)
    )
    gaps: list[ChainGap] = []
    for a, b in zip(present, present[1:], strict=False):
        if b - a > 1:
            gaps.append(
                ChainGap(
                    after=CUSTODY_CHAIN_ORDER[a],
                    before=CUSTODY_CHAIN_ORDER[b],
                    missing=CUSTODY_CHAIN_ORDER[a + 1 : b],
                )
            )
    return gaps


__all__ = ["ChainGap", "assert_deregistration_allowed", "find_chain_gaps"]
