"""The append-only Decision Ledger repository.

This class exposes `append()` and read methods. It has no update path and no
delete path, and it never will -- that absence is the point. `infra/firestore.rules`
denies `update` and `delete` on the `ledger` collection for every principal
including service accounts, so the interface and the storage layer say the same
thing. A rule without a matching interface invites a caller to reach around it;
an interface without a matching rule invites a caller to open a raw client.

`test_ledger_has_no_update_or_delete_path` asserts this by introspection, so
adding a mutating method breaks the build rather than quietly shipping.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from provenance.models.ledger import LedgerEntry
from provenance.store.backend import DocumentBackend, Filter, OrderBy

LEDGER_COLLECTION = "ledger"

#: Method names that must never appear on this class. Enforced by test.
FORBIDDEN_METHOD_NAMES = frozenset(
    {
        "update",
        "delete",
        "set",
        "put",
        "patch",
        "modify",
        "remove",
        "overwrite",
        "upsert",
        "amend",
        "purge",
        "truncate",
    }
)


class LedgerAppendError(RuntimeError):
    """An append failed. Never swallowed: a decision that could not be recorded
    is a decision that must not be treated as taken."""


class LedgerStore:
    """Append and read. Nothing else."""

    def __init__(self, backend: DocumentBackend) -> None:
        self._backend = backend

    async def append(self, entry: LedgerEntry) -> LedgerEntry:
        """Write one entry. Fails if `entry_id` is already taken.

        Uses `create`, not `set`: a replayed write with an existing id raises
        rather than overwriting history.
        """
        try:
            await self._backend.create(
                (LEDGER_COLLECTION, entry.entry_id),
                entry.model_dump(mode="json"),
            )
        except Exception as exc:
            raise LedgerAppendError(
                f"could not append ledger entry {entry.entry_id} "
                f"for proposal {entry.proposal_id}"
            ) from exc
        return entry

    async def get(self, entry_id: str) -> LedgerEntry | None:
        raw = await self._backend.get((LEDGER_COLLECTION, entry_id))
        return LedgerEntry.model_validate(raw) if raw else None

    async def for_proposal(self, proposal_id: str, limit: int | None = None) -> list[LedgerEntry]:
        """Every entry for one proposal, oldest first -- the reasoning chain."""
        return await self._query(
            filters=[("proposal_id", "==", proposal_id)],
            order_by=[("ts", "asc")],
            limit=limit,
        )

    async def for_agent(self, agent_id: str, limit: int | None = 100) -> list[LedgerEntry]:
        return await self._query(
            filters=[("agent_id", "==", agent_id)],
            order_by=[("ts", "desc")],
            limit=limit,
        )

    async def query(
        self,
        agent_id: str | None = None,
        action_kind: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = 100,
    ) -> list[LedgerEntry]:
        """The read behind `GET /api/ledger` and Attestor's `query_ledger`."""
        filters: list[Filter] = []
        if agent_id:
            filters.append(("agent_id", "==", agent_id))
        if action_kind:
            filters.append(("action_kind", "==", action_kind))
        if since:
            filters.append(("ts", ">=", since.isoformat()))
        if until:
            filters.append(("ts", "<=", until.isoformat()))
        return await self._query(filters=filters, order_by=[("ts", "desc")], limit=limit)

    async def _query(
        self,
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int | None = None,
    ) -> list[LedgerEntry]:
        rows: list[dict[str, Any]] = await self._backend.query(
            (LEDGER_COLLECTION,), filters=filters, order_by=order_by, limit=limit
        )
        return [LedgerEntry.model_validate(row) for row in rows]
