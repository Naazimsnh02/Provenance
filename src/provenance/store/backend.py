"""The narrow document interface every repository is written against.

Two implementations: `FirestoreBackend` for Cloud Run and the emulator, and
`InMemoryBackend` for tests and `STORE_BACKEND=memory` local runs. Repositories
never import `google.cloud.firestore` directly, which keeps the test suite --
including the append-only ledger tests -- runnable with no cloud dependency
while the production path stays genuinely Firestore.

A document `path` is a tuple of alternating collection and document ids:
`("assets", asset_id)` or `("assets", asset_id, "facts", fact_id)`.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

#: Firestore query operators this layer supports. Deliberately a subset: every
#: one is expressible against the composite indexes declared in
#: `infra/firestore.indexes.json`.
FilterOp = Literal["==", "!=", "<", "<=", ">", ">=", "in", "not-in", "array_contains"]

#: (field_path, op, value). `field_path` may be dotted.
Filter = tuple[str, FilterOp, Any]

#: (field_path, "asc" | "desc")
OrderBy = tuple[str, Literal["asc", "desc"]]


class DocumentExistsError(RuntimeError):
    """Raised by `create()` when the document id is already taken.

    The ledger relies on this: `append()` uses `create()`, so a replayed write
    with the same entry id fails loudly instead of overwriting history.
    """

    def __init__(self, path: tuple[str, ...]) -> None:
        super().__init__(f"document already exists at {'/'.join(path)}")
        self.path = path


class DocumentNotFoundError(KeyError):
    def __init__(self, path: tuple[str, ...]) -> None:
        super().__init__("/".join(path))
        self.path = path


@runtime_checkable
class DocumentBackend(Protocol):
    """Async document store. Every method takes a full document or collection path."""

    async def get(self, path: tuple[str, ...]) -> dict[str, Any] | None: ...

    async def create(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        """Write, failing with `DocumentExistsError` if the id is taken."""

    async def set(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        """Write, replacing any existing document."""

    async def update(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        """Merge fields into an existing document."""

    async def delete(self, path: tuple[str, ...]) -> None: ...

    async def query(
        self,
        collection_path: tuple[str, ...],
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]: ...

    async def close(self) -> None: ...
