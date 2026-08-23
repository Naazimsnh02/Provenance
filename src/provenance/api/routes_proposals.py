"""PRD §9 -- proposal lifecycle routes.

Every mutating route funnels straight into `ActionBroker.approve` /
`.reject` / `.register_objection`, which is where segregation of duties is
actually enforced (`broker.py::_assert_segregation`). The 403/404/409
mapping below exists so an invariant already enforced one layer down also
produces the right HTTP status -- not so it is re-enforced here.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from provenance.api.deps import get_broker, get_stores, require_principal
from provenance.broker import ActionBroker, BrokerError, SelfApprovalError
from provenance.models.proposals import Proposal, ProposalStatus
from provenance.store import Stores

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


class DecisionRequest(BaseModel):
    """Deliberately has no `approver_principal` field. See `api/deps.py`."""

    reason: str = ""


@router.get("", response_model=list[Proposal])
async def list_proposals(
    status_: ProposalStatus | None = Query(default=None, alias="status"),
    tier: int | None = Query(default=None, ge=0, le=3),
    agent_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    stores: Stores = Depends(get_stores),
) -> list[Proposal]:
    filters = []
    if status_ is not None:
        filters.append(("status", "==", status_.value))
    if tier is not None:
        filters.append(("assigned_tier", "==", tier))
    if agent_id is not None:
        filters.append(("agent_id", "==", agent_id))
    return await stores.proposals.query(
        filters=filters, order_by=[("created_at", "desc")], limit=limit
    )


@router.get("/{proposal_id}", response_model=Proposal)
async def get_proposal(proposal_id: str, stores: Stores = Depends(get_stores)) -> Proposal:
    p = await stores.proposals.get(proposal_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown proposal {proposal_id}")
    return p


async def _require_proposal(proposal_id: str, stores: Stores) -> Proposal:
    p = await stores.proposals.get(proposal_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown proposal {proposal_id}")
    return p


@router.post("/{proposal_id}/approve", response_model=Proposal)
async def approve_proposal(
    proposal_id: str,
    body: DecisionRequest = DecisionRequest(),
    principal: str = Depends(require_principal),
    broker: ActionBroker = Depends(get_broker),
    stores: Stores = Depends(get_stores),
) -> Proposal:
    await _require_proposal(proposal_id, stores)
    try:
        return await broker.approve(proposal_id, principal)
    except SelfApprovalError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except BrokerError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/{proposal_id}/reject", response_model=Proposal)
async def reject_proposal(
    proposal_id: str,
    body: DecisionRequest = DecisionRequest(),
    principal: str = Depends(require_principal),
    broker: ActionBroker = Depends(get_broker),
    stores: Stores = Depends(get_stores),
) -> Proposal:
    await _require_proposal(proposal_id, stores)
    try:
        return await broker.reject(proposal_id, principal, body.reason)
    except SelfApprovalError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except BrokerError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/{proposal_id}/object", response_model=Proposal)
async def object_to_proposal(
    proposal_id: str,
    body: DecisionRequest = DecisionRequest(),
    principal: str = Depends(require_principal),
    broker: ActionBroker = Depends(get_broker),
    stores: Stores = Depends(get_stores),
) -> Proposal:
    """A T1 rollback trigger (PRD §9): objects to an executed T1 action inside
    its grace window and rolls it back immediately."""
    await _require_proposal(proposal_id, stores)
    try:
        return await broker.register_objection(proposal_id, principal, body.reason)
    except BrokerError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
