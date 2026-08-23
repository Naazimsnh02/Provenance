"""The executor registry: `action_kind -> executor`.

Only the action kinds Phase 1 actually builds appear here. That is deliberate.
An action kind with a tier in `risk_policy.yaml` but no executor is *governed
but unimplemented*: the broker classifies it, records the proposal, and reports
that no executor is registered. It never invents a write.

The two hard-blocked action kinds (`proposal.self_approve`, `ledger.mutate`) and
the two T3 kinds (`audit.response.submit`, `contract.sign`) have no entry here
and never will. `assert_no_executor_above_tier_one` is the test that keeps it
that way — the absence is the control, so something has to defend it.
"""

from __future__ import annotations

from provenance.broker.executor import ActionExecutor
from provenance.broker.executors.cmdb import (
    FieldCorrectionExecutor,
    LinkPurchaseExecutor,
    MergeExecutor,
    RetireExecutor,
    SplitExecutor,
)
from provenance.broker.executors.custody import (
    DisposalAuthorizationExecutor,
    RecordCustodyEventExecutor,
)
from provenance.broker.executors.servicenow import ServiceNowWritebackExecutor
from provenance.broker.executors.software import NormalizeMapExecutor
from provenance.config import Settings

EXECUTOR_CLASSES = (
    # T0 — Resolver
    FieldCorrectionExecutor,
    MergeExecutor,
    SplitExecutor,
    LinkPurchaseExecutor,
    # T0 — Normalizer
    NormalizeMapExecutor,
    # T0 — Custody
    RecordCustodyEventExecutor,
    # T1 — Resolver / Steward
    RetireExecutor,
    # T1 — Resolver, Phase 2: writes a correction back to ServiceNow itself
    ServiceNowWritebackExecutor,
    # T2 — Custody, executes only after a named human approves
    DisposalAuthorizationExecutor,
)

#: Action kinds that are refused outright and must never gain an executor.
#: Kept as data so the guard test cannot drift from the tier table.
NEVER_EXECUTABLE = frozenset(
    {
        "audit.response.submit",
        "contract.sign",
        "proposal.self_approve",
        "ledger.mutate",
    }
)


def build_registry(stores, settings: Settings | None = None) -> dict[str, ActionExecutor]:
    """Instantiate one executor per implemented action kind."""
    registry: dict[str, ActionExecutor] = {}
    for cls in EXECUTOR_CLASSES:
        if cls.action_kind in NEVER_EXECUTABLE:
            raise RuntimeError(
                f"{cls.__name__} claims action_kind {cls.action_kind!r}, which is "
                "refused by policy and must have no execution path"
            )
        registry[cls.action_kind] = cls(stores, settings)
    return registry


__all__ = [
    "EXECUTOR_CLASSES",
    "NEVER_EXECUTABLE",
    "DisposalAuthorizationExecutor",
    "FieldCorrectionExecutor",
    "LinkPurchaseExecutor",
    "MergeExecutor",
    "NormalizeMapExecutor",
    "RecordCustodyEventExecutor",
    "RetireExecutor",
    "ServiceNowWritebackExecutor",
    "SplitExecutor",
    "build_registry",
]
