"""`POST /internal/ingest/{source}` -- Phase 2 connector ingestion reachable
without shell access to the deployed service. Forces the in-memory backend
and no ServiceNow instance so this test is hermetic regardless of what
`.env` in the environment running it happens to carry.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("STORE_BACKEND", "memory")
    monkeypatch.setenv("SERVICENOW_INSTANCE_URL", "")
    monkeypatch.setenv("API_KEY", "")
    from provenance.config import reset_config_cache

    reset_config_cache()
    from provenance.api.main import app

    with TestClient(app) as c:
        yield c
    reset_config_cache()


def test_ingest_okta_runs_the_fixture_connector(client: TestClient) -> None:
    response = client.post("/internal/ingest/okta")
    assert response.status_code == 200
    body = response.json()
    assert body["okta"]["live"] is False
    assert body["okta"]["fetched"] >= 1
    assert body["okta"]["errors"] == 0


def test_ingest_unknown_source_is_404(client: TestClient) -> None:
    response = client.post("/internal/ingest/not-a-real-source")
    assert response.status_code == 404


def test_ingest_all_runs_every_connector(client: TestClient) -> None:
    response = client.post("/internal/ingest/all")
    assert response.status_code == 200
    body = response.json()
    assert "entra" in body
    assert "servicenow_ci" in body
    assert all(v["errors"] == 0 for v in body.values())


def test_ingest_alias_intune_maps_to_intune_devices(client: TestClient) -> None:
    response = client.post("/internal/ingest/intune")
    assert response.status_code == 200
    assert "intune_devices" in response.json()
