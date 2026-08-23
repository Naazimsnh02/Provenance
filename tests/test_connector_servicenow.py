"""ServiceNow is the one Phase 2 connector this checkout has credentials for
(`.env`'s `SERVICENOW_*`, a Personal Developer Instance). These tests are
skipped, not faked, when the instance URL is not configured -- a mocked
ServiceNow response would not answer "are these credentials actually
sufficient", which is the question this suite exists to answer.

`test_broker_servicenow_writeback.py` covers the write-back executor's
before/after/rollback logic against a mocked `ServiceNowClient`; the tests
here cover the connector's read path and auth against the real instance.
"""

from __future__ import annotations

import pytest

from provenance.config import get_settings
from provenance.connectors.base import ingest
from provenance.connectors.servicenow import (
    ServiceNowAssetConnector,
    ServiceNowAuth,
    ServiceNowCiConnector,
    ServiceNowClient,
)

pytestmark = pytest.mark.skipif(
    not get_settings().servicenow_instance_url,
    reason="SERVICENOW_INSTANCE_URL not configured; no live instance to test against",
)


async def test_oauth_client_credentials_issues_a_token() -> None:
    """Confirms the `.env` OAuth app registration actually authenticates
    against the live instance -- not just that it is present."""
    auth = ServiceNowAuth()
    assert auth.uses_oauth, "expected SERVICENOW_CLIENT_ID/SECRET to be set in this checkout"
    headers = await auth.headers()
    assert headers["Authorization"].startswith("Bearer ")


async def test_basic_auth_fallback_also_authenticates() -> None:
    """The username/password pair must work independently of the OAuth
    client, since production instances may only issue one or the other."""
    settings = get_settings()
    auth = ServiceNowAuth(settings=settings.model_copy(update={"servicenow_client_id": ""}))
    assert not auth.uses_oauth
    client = ServiceNowClient(auth=auth)
    rows = [row async for row in client.query("sys_user", fields=["sys_id"], limit=1)]
    assert len(rows) <= 1  # a 401 would have raised before this line


async def test_cmdb_ci_connector_reads_the_live_table() -> None:
    connector = ServiceNowCiConnector()
    rows = []
    async for record in connector.fetch(None):
        rows.append(record)
        if len(rows) >= 5:
            break
    assert all("sys_id" in r for r in rows)


async def test_alm_asset_connector_reads_the_live_table() -> None:
    connector = ServiceNowAssetConnector()
    rows = []
    async for record in connector.fetch(None):
        rows.append(record)
        if len(rows) >= 5:
            break
    assert all("sys_id" in r for r in rows)


async def test_ingest_cmdb_ci_against_the_live_instance(stores) -> None:
    """End-to-end: the live instance's own demo `cmdb_ci` rows land in
    `source_records/` in the shape the Resolver already reads."""
    stats = await ingest(ServiceNowCiConnector(), stores, limit=10)
    assert stats.fetched > 0
    assert stats.errors == 0
