"""In-memory `DocumentBackend`.

Used by the test suite and by `STORE_BACKEND=memory` for a laptop run with no
GCP project. It reproduces the Firestore semantics the repositories depend on --
create-fails-if-exists, dotted field paths, filter-then-order-then-limit -- and
nothing else.

It does not reproduce Firestore's *index requirement*, so a query that works
here can still be rejected in production. That is what
`infra/firestore.indexes.json` and the emulator run are for; this backend is a
convenience, not a substitute.
"""

from __future__ import annotations

import asyncio
import copy
from typing import Any

from provenance.store.backend import (
    DocumentExistsError,
    Filter,
    FilterOp,
    OrderBy,
)


def _resolve(doc: dict[str, Any], field_path: str) -> Any:
    """Read a dotted field path, returning None for any missing segment."""
    current: Any = doc
    for segment in field_path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def _matches(value: Any, op: FilterOp, operand: Any) -> bool:
    if op == "==":
        return value == operand
    if op == "!=":
        return value != operand
    if op == "in":
        return value in operand
    if op == "not-in":
        return value not in operand
    if op == "array_contains":
        return isinstance(value, list) and operand in value
    # Ordered comparisons: Firestore excludes documents whose field is absent
    # or is of an incomparable type rather than raising.
    if value is None:
        return False
    try:
        if op == "<":
            return value < operand
        if op == "<=":
            return value <= operand
        if op == ">":
            return value > operand
        if op == ">=":
            return value >= operand
    except TypeError:
        return False
    raise ValueError(f"unsupported filter operator {op!r}")


class _SortKey:
    """Total ordering across mixed and missing values, so `order_by` never raises."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value

    def _rank(self) -> tuple[int, Any]:
        v = self.value
        if v is None:
            return (0, 0)
        if isinstance(v, bool):
            return (1, int(v))
        if isinstance(v, int | float):
            return (2, v)
        if isinstance(v, str):
            return (3, v)
        return (4, str(v))

    def __lt__(self, other: _SortKey) -> bool:
        a, b = self._rank(), other._rank()
        if a[0] != b[0]:
            return a[0] < b[0]
        return bool(a[1] < b[1])

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _SortKey) and self._rank() == other._rank()


class InMemoryBackend:
    """A dict of `path -> document`, guarded by a lock so concurrent agent
    sweeps in tests interleave the way they would against Firestore."""

    def __init__(self) -> None:
        self._docs: dict[tuple[str, ...], dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    async def get(self, path: tuple[str, ...]) -> dict[str, Any] | None:
        async with self._lock:
            doc = self._docs.get(path)
            return copy.deepcopy(doc) if doc is not None else None

    async def create(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        async with self._lock:
            if path in self._docs:
                raise DocumentExistsError(path)
            self._docs[path] = copy.deepcopy(data)

    async def set(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        async with self._lock:
            self._docs[path] = copy.deepcopy(data)

    async def update(self, path: tuple[str, ...], data: dict[str, Any]) -> None:
        async with self._lock:
            existing = self._docs.get(path)
            if existing is None:
                raise KeyError("/".join(path))
            existing.update(copy.deepcopy(data))

    async def delete(self, path: tuple[str, ...]) -> None:
        async with self._lock:
            self._docs.pop(path, None)

    async def query(
        self,
        collection_path: tuple[str, ...],
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        depth = len(collection_path)
        async with self._lock:
            rows = [
                copy.deepcopy(doc)
                for path, doc in self._docs.items()
                if len(path) == depth + 1 and path[:depth] == collection_path
            ]

        for field_path, op, operand in filters or []:
            rows = [row for row in rows if _matches(_resolve(row, field_path), op, operand)]

        for field_path, direction in reversed(order_by or []):
            rows.sort(
                key=lambda row, fp=field_path: _SortKey(_resolve(row, fp)),
                reverse=(direction == "desc"),
            )

        if limit is not None:
            rows = rows[:limit]
        return rows

    async def close(self) -> None:
        return None

    # -- test affordances ---------------------------------------------------

    async def count(self, collection_path: tuple[str, ...]) -> int:
        return len(await self.query(collection_path))

    async def clear(self) -> None:
        async with self._lock:
            self._docs.clear()
