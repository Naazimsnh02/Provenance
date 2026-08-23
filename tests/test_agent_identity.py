"""Agent Identity: per-agent write scoping is enforced, not declared.

`agents/registry.py` says Normalizer writes normalization tables and nothing
else, and that Custody authorizes pickups but never touches entitlements. These
tests are what make those sentences load-bearing. Without them `write_scope` is
a docstring that happens to be typed as a frozenset.

The important case is `test_out_of_scope_write_is_recorded_not_dropped`: a
blocked write has to become a ledger entry, because a control nobody can audit
is indistinguishable from no control.
"""

from __future__ import annotations

import dataclasses

import pytest

from provenance.agents.registry import FLEET, get_agent
from provenance.gateway import ScopedBackend, ScopeViolation, collection_pattern, scoped_stores
from provenance.models.ledger import LedgerOutcome
from provenance.models.proposals import ProposalStatus

# --------------------------------------------------------------------------- #
# The path -> pattern reduction
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (("assets", "ast_01"), "assets"),
        (("assets", "ast_01", "facts", "fct_01"), "assets/*/facts"),
        (("raw_installs", "ri_01"), "raw_installs"),
        (("ledger", "led_01"), "ledger"),
    ],
)
def test_document_path_reduces_to_its_collection_pattern(path, expected) -> None:
    assert collection_pattern(path) == expected


def test_document_ids_do_not_widen_or_narrow_a_scope() -> None:
    """Scope is about collections, never rows. Two different assets must reduce
    to the same pattern, or an agent scoped to `assets` would be scoped to
    whichever asset it happened to write first."""
    assert collection_pattern(("assets", "ast_01")) == collection_pattern(("assets", "ast_99"))


# --------------------------------------------------------------------------- #
# The backend guard
# --------------------------------------------------------------------------- #


async def test_normalizer_may_write_its_own_tables(stores) -> None:
    scoped = ScopedBackend(stores.backend, get_agent("normalizer"))
    await scoped.set(("raw_installs", "ri_01"), {"raw_name": "Acrobat"})
    assert await stores.backend.get(("raw_installs", "ri_01")) is not None


async def test_normalizer_may_not_write_entitlements(stores) -> None:
    scoped = ScopedBackend(stores.backend, get_agent("normalizer"))
    with pytest.raises(ScopeViolation) as exc:
        await scoped.set(("entitlements", "ent_01"), {"metric": "PVU"})
    assert "normalizer@1.0.0" in str(exc.value)
    assert await stores.backend.get(("entitlements", "ent_01")) is None


async def test_custody_may_not_write_entitlements(stores) -> None:
    """The CLAUDE.md claim, asserted: Custody authorizes pickups but never
    touches entitlements."""
    scoped = ScopedBackend(stores.backend, get_agent("custody"))
    await scoped.set(("custody_events", "cev_01"), {"kind": "collection"})
    with pytest.raises(ScopeViolation):
        await scoped.set(("entitlements", "ent_01"), {"metric": "PVU"})


async def test_no_agent_may_write_the_ledger(stores) -> None:
    """The ledger records what agents did; an agent that could write it could
    write its own history. No `write_scope` in the fleet includes it."""
    for agent_id in FLEET:
        scoped = ScopedBackend(stores.backend, get_agent(agent_id))
        with pytest.raises(ScopeViolation):
            await scoped.create(("ledger", "led_forged"), {"outcome": "executed"})


async def test_no_agent_may_write_the_agent_registry(stores) -> None:
    """An agent that could write `agent_registry` could widen its own scope and
    then pass every subsequent check legitimately."""
    for agent_id in FLEET:
        scoped = ScopedBackend(stores.backend, get_agent(agent_id))
        with pytest.raises(ScopeViolation):
            await scoped.set(("agent_registry", agent_id), {"risk_ceiling": 3})


async def test_every_write_verb_is_guarded(stores) -> None:
    """`create`, `set`, `update` and `delete` all reach the same guard. A verb
    that skipped it would be a hole shaped exactly like the one this exists to
    close."""
    scoped = ScopedBackend(stores.backend, get_agent("normalizer"))
    for call in (
        scoped.create(("entitlements", "e1"), {}),
        scoped.set(("entitlements", "e1"), {}),
        scoped.update(("entitlements", "e1"), {}),
        scoped.delete(("entitlements", "e1")),
    ):
        with pytest.raises(ScopeViolation):
            await call


async def test_reads_are_never_scoped(stores) -> None:
    """Agents reason over the shared estate; a read has no blast radius."""
    await stores.backend.set(("entitlements", "ent_01"), {"metric": "PVU"})
    scoped = ScopedBackend(stores.backend, get_agent("normalizer"))
    assert await scoped.get(("entitlements", "ent_01")) == {"metric": "PVU"}
    assert await scoped.query(("entitlements",)) != []


async def test_closing_a_scoped_view_does_not_close_the_shared_backend(stores) -> None:
    """Every agent's view wraps one real backend. If closing a view closed it,
    the first agent to finish would take the process down with it."""
    scoped = ScopedBackend(stores.backend, get_agent("resolver"))
    await scoped.close()
    await stores.backend.set(("assets", "ast_01"), {"asset_tag": "still-open"})
    assert await stores.backend.get(("assets", "ast_01")) is not None


# --------------------------------------------------------------------------- #
# End to end, through the broker
# --------------------------------------------------------------------------- #


async def test_executors_run_against_the_proposing_agents_scope(
    stores, live_broker, make_proposal, asset
) -> None:
    """The scoped view is what the executor actually gets -- the guard is not
    merely constructible, it is on the live write path."""
    await stores.assets.put(asset)
    p = await live_broker.submit(
        make_proposal(
            action_kind="cmdb.field.correct",
            subject_ids=[asset.asset_id],
            payload={
                "attribute": "hardware.serial_number",
                "value": "C02XL0GTJGH5",
                "source": "intune",
            },
        )
    )
    assert p.status is ProposalStatus.EXECUTED


async def test_out_of_scope_write_is_recorded_not_dropped(
    stores, live_broker, make_proposal, asset, monkeypatch
) -> None:
    """A scope violation must mark the proposal failed *and* append a ledger
    entry. Blocking the write is half the control; recording that it was
    blocked is the half an auditor can actually see."""
    await stores.assets.put(asset)

    # Narrow Resolver to nothing, so its own executor's write is out of scope.
    monkeypatch.setitem(
        FLEET, "resolver", dataclasses.replace(FLEET["resolver"], write_scope=frozenset())
    )

    p = await live_broker.submit(
        make_proposal(
            action_kind="cmdb.field.correct",
            subject_ids=[asset.asset_id],
            payload={
                "attribute": "hardware.serial_number",
                "value": "NEW-SERIAL",
                "source": "intune",
            },
        )
    )

    assert p.status is ProposalStatus.FAILED
    assert "not scoped to write" in (p.failure_reason or "")

    entries = await stores.ledger.for_proposal(p.proposal_id)
    assert any(e.outcome is LedgerOutcome.FAILED for e in entries), (
        "a blocked write must leave a ledger entry, not vanish"
    )


async def test_scoped_stores_wraps_every_repository(stores) -> None:
    """`scoped_stores` must scope the whole `Stores`, not the two repositories
    someone remembered. A repository built over the raw backend would be an
    unscoped side door."""
    scoped = scoped_stores(stores, get_agent("normalizer"))
    for name in ("assets", "people", "entitlements", "contracts", "seats", "elp"):
        repo = getattr(scoped, name)
        assert isinstance(repo._backend, ScopedBackend), f"{name} is not scoped"
