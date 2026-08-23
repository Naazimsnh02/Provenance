"""`cmdb.servicenow.correct` (T1) -- the Phase 2 write-back executor.

Two layers: a mocked `ServiceNowClient` proves the before/after/rollback
contract deterministically (no network, runs in every `make test`); the live
tests at the bottom run the same executor against the real dev PDI end to
end, correcting a `short_description` field and rolling it back, so the
write-back mechanism is demonstrated working, not just unit-tested against a
fake.
"""

from __future__ import annotations

import json

import pytest

from provenance.broker.executor import ExecutorError
from provenance.broker.executors.servicenow import ServiceNowWritebackExecutor
from provenance.config import Settings, get_settings
from provenance.connectors.servicenow import ServiceNowClient


class FakeServiceNowClient:
    def __init__(self, initial: dict[str, str]) -> None:
        self.records = dict(initial)
        self.patches: list[dict] = []

    async def get_record(self, table, sys_id, fields=None):
        return {"sys_id": sys_id, **{f: self.records.get(f) for f in (fields or [])}}

    async def patch_record(self, table, sys_id, fields):
        self.patches.append({"table": table, "sys_id": sys_id, **fields})
        for k, v in fields.items():
            if k != "work_notes":
                self.records[k] = v
        return {"sys_id": sys_id, **fields}


def _dry_run_settings() -> Settings:
    return Settings(_env_file=None, dry_run=True)


def _live_settings() -> Settings:
    return Settings(_env_file=None, dry_run=False)


@pytest.fixture
def fake_client() -> FakeServiceNowClient:
    return FakeServiceNowClient({"serial_number": "OLD-SERIAL-01"})


async def test_dry_run_never_calls_patch(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _dry_run_settings(), client=fake_client)
    proposal = _proposal()
    result = await executor.execute(proposal)
    assert result.dry_run is True
    assert fake_client.patches == []


async def test_live_mode_patches_and_carries_rationale(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _live_settings(), client=fake_client)
    proposal = _proposal()
    result = await executor.execute(proposal)

    assert result.ok
    assert fake_client.records["serial_number"] == "NEW-SERIAL-02"
    assert fake_client.patches[0]["work_notes"].startswith("Provenance correction")
    assert proposal.rationale in fake_client.patches[0]["work_notes"]


async def test_idempotent_reexecution_skips_the_patch(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _live_settings(), client=fake_client)
    proposal = _proposal()
    await executor.execute(proposal)
    first_patch_count = len(fake_client.patches)

    second = await executor.execute(proposal)
    assert second.ok
    assert len(fake_client.patches) == first_patch_count  # no second PATCH


async def test_rollback_restores_the_previous_value(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _live_settings(), client=fake_client)
    proposal = _proposal()
    result = await executor.execute(proposal)

    rollback = await executor.rollback(proposal, result.rollback_token)
    assert fake_client.records["serial_number"] == "OLD-SERIAL-01"
    assert "rollback" in fake_client.patches[-1]["work_notes"].lower()
    assert rollback.ok


async def test_rollback_token_survives_json_round_trip(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _live_settings(), client=fake_client)
    result = await executor.execute(_proposal())
    spec = json.loads(result.rollback_token)
    assert spec == {
        "table": "cmdb_ci",
        "sys_id": "sys_id_001",
        "field": "serial_number",
        "previous_value": "OLD-SERIAL-01",
    }


async def test_missing_payload_fields_raise(stores, fake_client) -> None:
    executor = ServiceNowWritebackExecutor(stores, _live_settings(), client=fake_client)
    from provenance.models.facts import SubjectType
    from provenance.models.proposals import Proposal

    bad = Proposal(
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.servicenow.correct",
        subject_type=SubjectType.ASSET,
        subject_ids=["ast_01"],
        payload={"table": "cmdb_ci"},  # missing sys_id/field/value
        confidence=0.9,
        rationale="incomplete on purpose",
    )
    with pytest.raises(ExecutorError):
        await executor.execute(bad)


def _proposal():
    from provenance.models.facts import SubjectType
    from provenance.models.proposals import Proposal

    return Proposal(
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.servicenow.correct",
        subject_type=SubjectType.ASSET,
        subject_ids=["ast_01"],
        payload={
            "table": "cmdb_ci",
            "sys_id": "sys_id_001",
            "field": "serial_number",
            "value": "NEW-SERIAL-02",
        },
        confidence=0.9,
        rationale="Resolver: hardware_uuid matches Intune record HW-4471, "
        "ServiceNow's serial is stale by 41 days.",
    )


# --------------------------------------------------------------------------- #
# Live: the same executor against the real dev PDI.
# --------------------------------------------------------------------------- #

pytestmark_live = pytest.mark.skipif(
    not get_settings().servicenow_instance_url,
    reason="SERVICENOW_INSTANCE_URL not configured; no live instance to test against",
)


@pytestmark_live
async def test_live_writeback_corrects_and_rolls_back_a_real_record(stores) -> None:
    """Picks a real `cmdb_ci` row, corrects `short_description` through the
    executor, confirms the live GET reflects it, then rolls back and confirms
    the original value is restored. This is the write-back mechanism proven
    end to end, not asserted from a mock."""
    client = ServiceNowClient()
    rows = [row async for row in client.query("cmdb_ci", fields=["sys_id", "short_description"])]
    assert rows, "the dev PDI has no cmdb_ci rows to test against"
    target = rows[0]
    sys_id = target["sys_id"]
    original = target.get("short_description") or ""

    from provenance.models.facts import SubjectType
    from provenance.models.proposals import Proposal

    proposal = Proposal(
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.servicenow.correct",
        subject_type=SubjectType.ASSET,
        subject_ids=["ast_live_test"],
        payload={
            "table": "cmdb_ci",
            "sys_id": sys_id,
            "field": "short_description",
            "value": "provenance-phase2-writeback-test",
        },
        confidence=0.9,
        rationale="Phase 2 live write-back smoke test (tests/test_broker_servicenow_writeback.py).",
    )

    executor = ServiceNowWritebackExecutor(stores, _live_settings())
    result = await executor.execute(proposal)
    assert result.ok

    after = await client.get_record("cmdb_ci", sys_id, fields=["short_description"])
    assert after["short_description"] == "provenance-phase2-writeback-test"

    rollback = await executor.rollback(proposal, result.rollback_token)
    assert rollback.ok

    restored = await client.get_record("cmdb_ci", sys_id, fields=["short_description"])
    assert (restored.get("short_description") or "") == original
