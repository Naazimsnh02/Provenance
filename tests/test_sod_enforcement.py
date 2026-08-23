"""PRD §15 — segregation of duties, enforced at the API layer (1G exit gate).

`broker.py::_assert_segregation` already enforces SoD for any caller; these
tests exercise it through the real HTTP surface (`api/routes_proposals.py`)
so that the *API* -- not just the broker -- is proven to read the approver
from the authenticated request context and never from the request body.
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from provenance.api.deps import get_broker, get_stores
from provenance.api.main import app
from provenance.broker import ActionBroker
from provenance.config import Settings
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.proposals import ProposalStatus
from provenance.store import Stores
from provenance.store.ledger_store import FORBIDDEN_METHOD_NAMES, LedgerStore


@pytest.fixture
async def client(stores: Stores):
    """The real app, wired to the test's in-memory `stores` fixture instead of
    whatever `lifespan()` would build -- no lifespan event ever fires under
    `ASGITransport`, so `app.state.settings` is set here explicitly."""
    app.state.settings = Settings(_env_file=None, dry_run=False)
    broker = ActionBroker(stores, settings=app.state.settings)
    app.dependency_overrides[get_stores] = lambda: stores
    app.dependency_overrides[get_broker] = lambda: broker
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


async def _awaiting_approval_proposal(stores: Stores) -> tuple[str, str]:
    """A live T2 `disposal.authorize` proposal from `custody@1.0.0`, submitted
    straight through the broker (bypassing the agent layer, which is not
    under test here)."""
    asset = await stores.assets.put(
        Asset(lifecycle_state=AssetLifecycleState.AWAITING_DISPOSAL)
    )
    from provenance.agents.registry import FLEET
    from provenance.models.facts import SubjectType
    from provenance.models.proposals import Evidence, Proposal

    descriptor = FLEET["custody"]
    proposal = Proposal(
        agent_id="custody",
        agent_version=descriptor.agent_version,
        action_kind="disposal.authorize",
        subject_type=SubjectType.ASSET,
        subject_ids=[asset.asset_id],
        payload={"vendor": "SecureCycle ITAD"},
        evidence=[Evidence(kind="fact", ref="fact_01", summary="vendor certified R2v3")],
        confidence=0.95,
        rationale="Vendor certified, chain intact; releasing for pickup.",
    )
    broker: ActionBroker = app.dependency_overrides[get_broker]()
    submitted = await broker.submit(proposal)
    assert submitted.status is ProposalStatus.AWAITING_APPROVAL
    return submitted.proposal_id, submitted.agent_identity


async def test_agent_cannot_approve_own_proposal(stores: Stores, client: AsyncClient) -> None:
    proposal_id, agent_identity = await _awaiting_approval_proposal(stores)

    response = await client.post(
        f"/api/proposals/{proposal_id}/approve",
        headers={"X-Principal": agent_identity},
    )

    assert response.status_code == 403
    still_waiting = await stores.proposals.get(proposal_id)
    assert still_waiting is not None
    assert still_waiting.status is ProposalStatus.AWAITING_APPROVAL


async def test_approving_without_a_principal_header_is_unauthorized(
    stores: Stores, client: AsyncClient
) -> None:
    proposal_id, _ = await _awaiting_approval_proposal(stores)

    response = await client.post(f"/api/proposals/{proposal_id}/approve")

    assert response.status_code == 401


async def test_approver_principal_taken_from_auth_context(
    stores: Stores, client: AsyncClient
) -> None:
    """Even if a caller tries to smuggle an identity into the body, the
    recorded approver is the one from `X-Principal` -- the request schema
    (`DecisionRequest`) has no `approver_principal` field to smuggle it into."""
    proposal_id, _ = await _awaiting_approval_proposal(stores)
    named_human = "priya.nair@acme.example"

    response = await client.post(
        f"/api/proposals/{proposal_id}/approve",
        headers={"X-Principal": named_human},
        json={"reason": "chain intact, certificate on file",
              "approver_principal": "someone-else@acme.example"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["approver_principal"] == named_human
    assert body["status"] == ProposalStatus.EXECUTED.value

    chain = await stores.ledger.for_proposal(proposal_id)
    approval_entries = [e for e in chain if e.outcome.value == "approved"]
    assert len(approval_entries) == 1
    assert approval_entries[0].actor == named_human


async def test_rejecting_is_also_segregated_and_ledgered(
    stores: Stores, client: AsyncClient
) -> None:
    proposal_id, agent_identity = await _awaiting_approval_proposal(stores)

    self_reject = await client.post(
        f"/api/proposals/{proposal_id}/reject",
        headers={"X-Principal": agent_identity},
    )
    assert self_reject.status_code == 403

    response = await client.post(
        f"/api/proposals/{proposal_id}/reject",
        headers={"X-Principal": "priya.nair@acme.example"},
        json={"reason": "certificate looks forged"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == ProposalStatus.REJECTED.value

    chain = await stores.ledger.for_proposal(proposal_id)
    assert chain[-1].outcome.value == "rejected"
    assert chain[-1].actor == "priya.nair@acme.example"


async def test_approving_an_unknown_proposal_is_404(client: AsyncClient) -> None:
    response = await client.post(
        "/api/proposals/prp_does_not_exist/approve",
        headers={"X-Principal": "priya.nair@acme.example"},
    )
    assert response.status_code == 404


async def test_approving_a_proposal_not_awaiting_approval_is_409(
    stores: Stores, client: AsyncClient
) -> None:
    proposal_id, _ = await _awaiting_approval_proposal(stores)
    await client.post(
        f"/api/proposals/{proposal_id}/approve",
        headers={"X-Principal": "priya.nair@acme.example"},
    )

    replay = await client.post(
        f"/api/proposals/{proposal_id}/approve",
        headers={"X-Principal": "priya.nair@acme.example"},
    )
    assert replay.status_code == 409


# --------------------------------------------------------------------------- #
# The ledger itself -- no update/delete path, at the interface level.
# --------------------------------------------------------------------------- #


def test_ledger_has_no_update_or_delete_path() -> None:
    public_methods = {
        name
        for name in dir(LedgerStore)
        if not name.startswith("_") and callable(getattr(LedgerStore, name))
    }
    forbidden_present = public_methods & FORBIDDEN_METHOD_NAMES
    assert not forbidden_present, (
        f"LedgerStore exposes mutating method(s) {forbidden_present}; the "
        "ledger must be append-only at the interface, not just by convention"
    )
