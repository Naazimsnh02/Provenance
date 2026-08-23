"""`cmdb.servicenow.correct` (T1) -- the Phase 2 ServiceNow write-back.

CLAUDE.md is explicit that ServiceNow stays the system of record: Provenance
reads the same sources, resolves what ServiceNow parked, and writes
corrections back with rationale attached, and no ServiceNow schema change is
ever required. This executor is that write: it PATCHes an existing field on
an existing `cmdb_ci` or `alm_asset` record via the Table API (the
real-time, single-record mechanism -- Import Sets are for staged bulk loads,
which a one-record correction is not) and carries the rationale in
`work_notes`, a journal field every ServiceNow instance already has.

Tiered T1, not T0: this is the one action kind in the fleet whose "external
system" is a system of record outside Provenance's own Firestore project, so
a wrong correction is not something a re-run of `cmdb.field.correct` quietly
fixes -- it needs the same execute-now-with-a-reversible-window shape as
`cmdb.ci.retire`. The rollback token carries the prior value, exactly as
`RetireExecutor` carries the prior lifecycle state, so `_revert` writes it
back rather than guessing what "before" was.

Like every other executor, `DRY_RUN` is enforced by `BaseExecutor.execute()`
and never checked here -- `_apply` is only ever called when it is safe to
call.
"""

from __future__ import annotations

import json
from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.connectors.servicenow import ServiceNowClient
from provenance.models.proposals import Proposal

_ALLOWED_TABLES = frozenset({"cmdb_ci", "alm_asset"})


class ServiceNowWritebackExecutor(BaseExecutor):
    action_kind = "cmdb.servicenow.correct"

    def __init__(self, stores, settings=None, client: ServiceNowClient | None = None) -> None:
        super().__init__(stores, settings)
        self._client = client or ServiceNowClient()

    def _spec(self, p: Proposal) -> tuple[str, str, str, str]:
        table = p.payload.get("table")
        sys_id = p.payload.get("sys_id")
        field = p.payload.get("field")
        value = p.payload.get("value")
        if table not in _ALLOWED_TABLES:
            raise ExecutorError(
                f"cmdb.servicenow.correct requires payload.table in {sorted(_ALLOWED_TABLES)}"
            )
        if not sys_id or not field or value is None:
            raise ExecutorError(
                "cmdb.servicenow.correct requires payload.sys_id, payload.field, payload.value"
            )
        return table, str(sys_id), str(field), str(value)

    @staticmethod
    def _token(table: str, sys_id: str, field: str, previous_value: Any) -> str:
        return json.dumps(
            {"table": table, "sys_id": sys_id, "field": field, "previous_value": previous_value}
        )

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        table, sys_id, field, _ = self._spec(p)
        record = await self._client.get_record(table, sys_id, fields=[field])
        current = record.get(field)
        return {"table": table, "sys_id": sys_id, "field": field, "value": current}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        table, sys_id, field, value = self._spec(p)
        before = await self._capture(p)
        previous_value = before["value"] if before else None

        if previous_value == value:
            return ExecutionResult(
                ok=True,
                detail=f"{table}/{sys_id}.{field} already reads {value!r}; no PATCH sent",
                extra={"idempotent_skip": True},
                rollback_token=self._token(table, sys_id, field, previous_value),
            )

        rationale = p.rationale
        await self._client.patch_record(
            table,
            sys_id,
            {field: value, "work_notes": f"Provenance correction ({p.proposal_id}): {rationale}"},
        )
        return ExecutionResult(
            ok=True,
            detail=f"{table}/{sys_id}.{field} corrected from {previous_value!r} to {value!r}",
            after_state={"table": table, "sys_id": sys_id, "field": field, "value": value},
            rollback_token=self._token(table, sys_id, field, previous_value),
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        try:
            spec = json.loads(token)
            table, sys_id, field = spec["table"], spec["sys_id"], spec["field"]
            previous_value = spec["previous_value"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ExecutorError(
                f"rollback token {token!r} does not carry a ServiceNow correction spec"
            ) from exc

        if previous_value is None:
            # There was no prior value to restore -- clearing the field is the
            # closest honest rollback of "we wrote a value where none existed".
            previous_value = ""

        await self._client.patch_record(
            table,
            sys_id,
            {
                field: previous_value,
                "work_notes": f"Provenance rollback ({p.proposal_id}): objection registered "
                "inside the grace window",
            },
        )
        return ExecutionResult(
            ok=True,
            detail=f"{table}/{sys_id}.{field} rolled back to {previous_value!r}",
            after_state={"table": table, "sys_id": sys_id, "field": field, "value": previous_value},
        )


__all__ = ["ServiceNowWritebackExecutor"]
