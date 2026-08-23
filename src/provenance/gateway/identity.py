"""Agent Identity: per-agent write scoping, enforced at the document layer.

`agents/registry.py` declares a `write_scope` for every agent -- Normalizer
writes normalization tables and nothing else; Custody authorizes pickups but
never touches entitlements. Until something *enforces* that declaration it is a
comment. This module is the enforcement.

`ScopedBackend` wraps a `DocumentBackend` and refuses any write whose collection
path is outside the wrapping agent's scope. Reads are unrestricted: the whole
premise of the fleet is that agents reason over the same shared estate, and a
read has no blast radius. Writes are the thing that needs an identity.

**Why here rather than in the executors.** An executor could check its own
scope, but then the check lives in the same code that wants to write, and a new
executor added later simply would not have it. Wrapping the backend means a
write outside scope is impossible to express: there is no unscoped path to
reach for, because the executor was never handed one.

The broker keeps the *unscoped* stores for its own ledger and proposal writes.
That is the point of the split -- an agent cannot write the ledger that records
what it did, and the ledger append path is not reachable from any agent scope.
"""

from __future__ import annotations

from typing import Any

from provenance.agents.registry import AgentDescriptor
from provenance.store import Stores
from provenance.store.backend import DocumentBackend, Filter, OrderBy


class ScopeViolation(PermissionError):
    """An agent's executor tried to write outside its declared `write_scope`.

    A hard failure, not a warning. The broker catches it, marks the proposal
    failed and appends a ledger entry -- so an out-of-scope write attempt is
    itself an audit event rather than a silently dropped operation.
    """

    def __init__(self, agent_identity: str, pattern: str, scope: frozenset[str]) -> None:
        super().__init__(
            f"{agent_identity} is not scoped to write {pattern!r}; its registry "
            f"entry allows {sorted(scope) or '[]'}"
        )
        self.agent_identity = agent_identity
        self.pattern = pattern
        self.scope = scope


def collection_pattern(path: tuple[str, ...]) -> str:
    """Reduce a document path to the scope pattern it belongs to.

    A path alternates collection and document ids, so the collections sit at the
    even indices and the ids at the odd ones. Ids become `*` because a scope is
    about *which collections* an agent may write, never which specific rows --
    "Resolver may write assets" is a scope; "Resolver may write asset a17" is an
    access-control list, and the fleet does not have per-row owners.

        ("assets", "a1")                     -> "assets"
        ("assets", "a1", "facts", "f1")      -> "assets/*/facts"
    """
    return "/*/".join(path[::2])


class ScopedBackend:
    """A `DocumentBackend` that only writes where its agent is allowed to.

    Implements the same Protocol as the backend it wraps, so everything
    downstream -- repositories, `Stores`, executors -- is unchanged and unaware.
    """

    def __init__(self, inner: DocumentBackend, descriptor: AgentDescriptor) -> None:
        self._inner = inner
        self._descriptor = descriptor

    @property
    def descriptor(self) -> AgentDescriptor:
        return self._descriptor

    # -- the guard -----------------------------------------------------------

    def _authorize(self, path: tuple[str, ...]) -> None:
        pattern = collection_pattern(path)
        if pattern not in self._descriptor.write_scope:
            raise ScopeViolation(self._descriptor.identity, pattern, self._descriptor.write_scope)

    # -- reads pass through --------------------------------------------------

    async def get(self, path: tuple[str, ...]) -> dict[str, Any] | None:
        return await self._inner.get(path)

    async def query(
        self,
        collection_path: tuple[str, ...],
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        return await self._inner.query(collection_path, filters, order_by, limit)

    # -- writes are authorized first -----------------------------------------

    async def create(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        self._authorize(path)
        await self._inner.create(path, data)

    async def set(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        self._authorize(path)
        await self._inner.set(path, data)

    async def update(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        self._authorize(path)
        await self._inner.update(path, data)

    async def delete(self, path: tuple[str, ...]) -> None:
        self._authorize(path)
        await self._inner.delete(path)

    async def close(self) -> None:
        """Deliberately a no-op.

        The wrapped backend is shared with the broker and every other agent's
        scoped view. Closing it because one agent's view went out of use would
        take the whole process down with it; the owner of the real backend
        (`Stores.build`) closes it, and only it.
        """
        return None


def scoped_stores(stores: Stores, descriptor: AgentDescriptor) -> Stores:
    """A `Stores` whose writes are confined to one agent's declared scope."""
    return Stores.from_backend(ScopedBackend(stores.backend, descriptor))


__all__ = ["ScopeViolation", "ScopedBackend", "collection_pattern", "scoped_stores"]
