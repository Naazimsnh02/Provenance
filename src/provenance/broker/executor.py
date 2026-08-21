"""The executor contract.

Executors are the **only** code in Provenance permitted to write to an external
system. Agents emit proposals; the broker classifies and routes; an executor is
the last link and the narrowest one.

Two rules are structural rather than remembered:

* **`DRY_RUN` is honoured by construction.** `BaseExecutor.execute()` is not
  overridden by subclasses — they implement `_apply()`, which the base method
  only calls when `dry_run` is false. An executor therefore cannot forget to
  check the flag, because it never sees it. This is what makes the Phase 2
  read-only pilot safe.
* **Before/after state is captured by the caller of `_apply`,** not by each
  subclass, so no executor can write a ledger entry with half the picture.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from provenance.config import Settings, get_settings
from provenance.models.proposals import Proposal


@dataclass(frozen=True)
class ExecutionResult:
    ok: bool
    detail: str
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    dry_run: bool = False
    rollback_token: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def failure(cls, detail: str, before_state: dict[str, Any] | None = None) -> ExecutionResult:
        return cls(ok=False, detail=detail, before_state=before_state)


class ExecutorError(RuntimeError):
    """An executor could not complete.

    Always surfaced: NFR §14 requires a failure to mark the proposal failed and
    append a ledger entry. A dropped executor error is an action whose outcome
    nobody can reconstruct.
    """


@runtime_checkable
class ActionExecutor(Protocol):
    """PRD §7. One executor per action kind."""

    action_kind: str

    async def execute(self, p: Proposal) -> ExecutionResult: ...

    async def rollback(self, p: Proposal, token: str) -> ExecutionResult: ...


class BaseExecutor(ABC):
    """Implements the DRY_RUN gate and state capture once, for everyone."""

    action_kind: str

    def __init__(self, stores, settings: Settings | None = None) -> None:
        self._stores = stores
        self._settings = settings or get_settings()

    @property
    def dry_run(self) -> bool:
        return self._settings.dry_run

    # -- the public surface, deliberately not abstract -----------------------

    async def execute(self, p: Proposal) -> ExecutionResult:
        before = await self._capture(p)
        if self.dry_run:
            # The broker still classifies, routes, and writes the ledger entry.
            # Only the write to the world is withheld — which is exactly what a
            # read-only pilot needs in order to measure proposal precision.
            return ExecutionResult(
                ok=True,
                detail=f"DRY_RUN: {self.action_kind} not applied",
                before_state=before,
                after_state=before,
                dry_run=True,
            )
        result = await self._apply(p)
        after = await self._capture(p)
        return ExecutionResult(
            ok=result.ok,
            detail=result.detail,
            before_state=before,
            after_state=result.after_state if result.after_state is not None else after,
            rollback_token=result.rollback_token,
            extra=result.extra,
        )

    async def rollback(self, p: Proposal, token: str) -> ExecutionResult:
        before = await self._capture(p)
        if self.dry_run:
            return ExecutionResult(
                ok=True,
                detail=f"DRY_RUN: {self.action_kind} rollback not applied",
                before_state=before,
                after_state=before,
                dry_run=True,
            )
        result = await self._revert(p, token)
        after = await self._capture(p)
        return ExecutionResult(
            ok=result.ok,
            detail=result.detail,
            before_state=before,
            after_state=result.after_state if result.after_state is not None else after,
            extra=result.extra,
        )

    # -- what subclasses implement -------------------------------------------

    @abstractmethod
    async def _apply(self, p: Proposal) -> ExecutionResult:
        """Do the thing. Must be idempotent: re-running a sweep must not
        duplicate work (NFR §14)."""

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        """Undo it. Only T1 executors need this; T0 actions are reversible by
        being re-proposed, and T2 actions are irreversible by definition."""
        raise ExecutorError(f"{self.action_kind} declares no rollback path")

    @abstractmethod
    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        """Snapshot the subject state, for the ledger's before/after."""
