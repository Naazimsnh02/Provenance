"""Demo-mode connectors -- proves the Phase 2 pipeline without any of Intune,
Jamf, Entra, SCCM or Okta credentials.

Every connector here is the *real* connector class from `connectors/entra.py`
etc. -- same `to_device_record`, same `to_facts`, same `ingest()` call site --
with only the transport swapped: an `httpx.MockTransport` standing in for the
network (Entra, Intune, Jamf, Okta) or a list of rows standing in for the
ODBC connection (SCCM, via `SccmDeviceConnector.rows`). Nothing about the
mapping logic differs in demo mode; only the bytes on the wire are canned.
This is not a second, simplified code path to keep in sync -- it is a
fixture harness around the one real path, which is why every REST connector
in `connectors/` carries a `transport: httpx.BaseTransport | None` field
(injectable, defaults to the real network) rather than this module
subclassing or monkeypatching anything.

The fixtures describe one small estate designed to demonstrate the funnel,
not just populate it:

* **`prod-fin-014`** carries the same serial number across Intune, Jamf,
  SCCM and ServiceNow's `cmdb_ci` -- a four-source deterministic merge, no
  model call. It also has an Entra `/devices` record sharing its
  `azureADDeviceId` with the Intune record -- and stays a *separate,
  unmerged* asset, because `agents/resolver/matching.py::block_candidates()`
  never opens a block on `azure_ad_device_id` (documented in
  `connectors/entra.py`). Demoing this honestly, rather than picking fixture
  data that hides it, is the point: it is a real Phase 2 finding, and
  `connectors/ingest_demo.py` calls it out by name in its report.
* **`prod-ops-027`** exists in only Intune and SCCM -- the PRD §11 "two of
  four sources" case, reached this time through connector ingestion instead
  of the synthetic seed.
* **`prod-web-09`** (Jamf) and **`prod-web-9`** (SCCM) are two distinct
  machines with similar hostnames and unrelated serials -- they must not
  merge, and with no shared serial/UUID/MAC the weighted score never clears
  the discard floor, so this is decided without a model call either.

Software fixtures use raw strings that are exact aliases in the seeded
catalogue (`make seed`'s `COMMERCIAL_TITLES`) -- "Acrobat Pro DC", "Photoshop
CC", "Confluence Data Center" -- so a Normalizer demo run after `make seed`
also resolves with zero model calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from provenance.config import Settings, get_settings
from provenance.connectors.entra import EntraConnector
from provenance.connectors.graph_auth import GraphTokenCache
from provenance.connectors.intune import IntuneAppConnector, IntuneDeviceConnector
from provenance.connectors.jamf import JamfAppConnector, JamfDeviceConnector, JamfTokenCache
from provenance.connectors.okta import OktaConnector
from provenance.connectors.sccm import SccmDeviceConnector, SccmSoftwareConnector
from provenance.connectors.servicenow import (
    ServiceNowAssetConnector,
    ServiceNowAuth,
    ServiceNowCiConnector,
    ServiceNowClient,
)

_NOW = datetime.now(UTC)


def _iso(days_ago: float = 0.0) -> str:
    return (_NOW - timedelta(days=days_ago)).isoformat()


def _epoch_millis(days_ago: float = 0.0) -> int:
    return int((_NOW - timedelta(days=days_ago)).timestamp() * 1000)


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

HERO_AZURE_DEVICE_ID = "11111111-2222-3333-4444-555555555501"
HERO_SERIAL = "C02XL0DM0014"
HERO_MAC = "AA:BB:CC:11:22:33"

ENTRA_DEVICES = [
    {
        "id": "entra-obj-001",
        "deviceId": HERO_AZURE_DEVICE_ID,
        "displayName": "prod-fin-014",
        "operatingSystem": "MacOS",
        "trustType": "AzureAd",
        "approximateLastSignInDateTime": _iso(0.2),
    },
]

INTUNE_MANAGED_DEVICES = [
    {
        "id": "intune-dev-001",
        "serialNumber": HERO_SERIAL,
        "azureADDeviceId": HERO_AZURE_DEVICE_ID,
        "deviceName": "prod-fin-014",
        "manufacturer": "Apple",
        "model": "MacBook Pro 16-inch",
        "wiFiMacAddress": HERO_MAC,
        "userPrincipalName": "morgan.lee@acme.example",
        "lastSyncDateTime": _iso(0.1),
        "managedDeviceOwnerType": "company",
    },
    {
        "id": "intune-dev-002",
        "serialNumber": "SN-OPS-027-A",
        "azureADDeviceId": "22222222-3333-4444-5555-666666666602",
        "deviceName": "prod-ops-027",
        "manufacturer": "Dell",
        "model": "Latitude 7440",
        "wiFiMacAddress": "AA:BB:CC:22:22:22",
        "userPrincipalName": "priya.nair@acme.example",
        "lastSyncDateTime": _iso(0.3),
        "managedDeviceOwnerType": "company",
    },
]

INTUNE_DETECTED_APPS = [
    {
        "id": "intune-app-001",
        "displayName": "Acrobat Pro DC",
        "publisher": "Adobe",
        "version": "24.1.0",
        "managedDevices": [{"id": "intune-dev-001"}],
    },
]

_JAMF_HERO = {
    "id": "301",
    "udid": "9F3B2C10-AAAA-BBBB-CCCC-000000000001",
    "general": {
        "name": "prod-fin-014", "assetTag": "AT-FIN-014", "lastContactTime": _epoch_millis(0.15),
    },
    "hardware": {
        "serialNumber": HERO_SERIAL, "model": "MacBook Pro 16-inch", "macAddress": HERO_MAC,
    },
    "userAndLocation": {"email": "morgan.lee@acme.example", "departmentId": "CC-FIN"},
    "operatingSystem": {"version": "15.1"},
}
_JAMF_WEB09 = {
    "id": "302",
    "udid": "9F3B2C10-AAAA-BBBB-CCCC-000000000002",
    "general": {
        "name": "prod-web-09", "assetTag": "AT-WEB-009", "lastContactTime": _epoch_millis(0.4),
    },
    "hardware": {
        "serialNumber": "JAMF-WEB-09-SN", "model": "Mac mini", "macAddress": "AA:BB:CC:33:33:33",
    },
    "userAndLocation": {"email": None, "departmentId": "CC-INFRA"},
    "operatingSystem": {"version": "14.6"},
}
#: `computers-inventory?section=GENERAL,HARDWARE,USER_AND_LOCATION` shape (no `applications`).
JAMF_COMPUTERS_DEVICE_SECTION = [_JAMF_HERO, _JAMF_WEB09]
#: `computers-inventory?section=GENERAL,APPLICATIONS` shape.
_HERO_APPS = [{"name": "Photoshop CC", "version": "25.0", "path": "/Applications"}]
JAMF_COMPUTERS_APPS_SECTION = [
    {**_JAMF_HERO, "applications": _HERO_APPS},
    {**_JAMF_WEB09, "applications": []},
]

SCCM_DEVICE_ROWS = [
    {
        "resource_id": 16777501,
        "hostname": "PROD-FIN-014",
        "serial_number": HERO_SERIAL,
        "manufacturer": "Apple",
        "model": "MacBook Pro 16-inch",
        "mac_address": HERO_MAC,
    },
    {
        "resource_id": 16777527,
        "hostname": "PROD-OPS-027",
        "serial_number": "SN-OPS-027-A",
        "manufacturer": "Dell",
        "model": "Latitude 7440",
        "mac_address": "AA:BB:CC:22:22:22",
    },
    {
        "resource_id": 16777509,
        "hostname": "PROD-WEB-9",
        "serial_number": "SCCM-WEB-9-SN",  # unrelated to prod-web-09's Jamf serial on purpose
        "manufacturer": "Lenovo",
        "model": "ThinkCentre M70q",
        "mac_address": "AA:BB:CC:44:44:44",
    },
]

SCCM_SOFTWARE_ROWS = [
    {
        "resource_id": 16777501,
        "product_name": "Confluence Data Center",
        "product_version": "9.2.0",
        "publisher": "Atlassian",
    },
]

OKTA_LOG_EVENTS = [
    {
        "uuid": "okta-evt-001",
        "published": _iso(1.0),
        "eventType": "user.authentication.sso",
        "actor": {"alternateId": "morgan.lee@acme.example", "displayName": "Morgan Lee"},
        "target": [{"displayName": "Zoom Workplace", "alternateId": "zoom-app"}],
    },
]

SERVICENOW_CI_ROWS = [
    {
        "sys_id": "cmdb0000000000000000000000fin14",
        "name": "prod-fin-014",
        "serial_number": HERO_SERIAL,
        "asset_tag": "AT-FIN-014",
        "mac_address": HERO_MAC,
        "manufacturer": "Apple",
        "model_id": {"value": "model_sys_id_mbp16"},
    },
]

SERVICENOW_ASSET_ROWS = [
    {
        "sys_id": "alm00000000000000000000000fin14",
        "serial_number": HERO_SERIAL,
        "asset_tag": "AT-FIN-014",
        "install_status": "1",
        "assigned_to": {"value": "sys_id_morgan_lee"},
    },
]


# --------------------------------------------------------------------------- #
# Mock transports
# --------------------------------------------------------------------------- #


def _json(payload: object, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, json=payload)


def _not_found(path: str) -> httpx.Response:
    return _json({"error": f"no demo fixture for {path}"}, status_code=404)


def graph_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            return _json({"access_token": "demo-graph-token", "expires_in": 3600})
        if path.endswith("/devices"):
            return _json({"value": ENTRA_DEVICES})
        if path.endswith("/deviceManagement/managedDevices"):
            return _json({"value": INTUNE_MANAGED_DEVICES})
        if path.endswith("/deviceManagement/detectedApps"):
            return _json({"value": INTUNE_DETECTED_APPS})
        return _not_found(path)

    return httpx.MockTransport(handler)


def jamf_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/oauth/token"):
            return _json({"access_token": "demo-jamf-token", "expires_in": 1800})
        if path.endswith("/api/v1/computers-inventory"):
            if int(request.url.params.get("page", "0")) > 0:
                return _json({"results": []})
            section = request.url.params.get("section", "")
            rows = (
                JAMF_COMPUTERS_APPS_SECTION
                if "APPLICATIONS" in section
                else JAMF_COMPUTERS_DEVICE_SECTION
            )
            return _json({"results": rows})
        return _not_found(path)

    return httpx.MockTransport(handler)


def okta_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/v1/logs"):
            return _json(OKTA_LOG_EVENTS)
        return _not_found(request.url.path)

    return httpx.MockTransport(handler)


def servicenow_transport(ci_rows: list[dict], asset_rows: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth_token.do"):
            return _json({"access_token": "demo-servicenow-token", "expires_in": 1800})
        if path.endswith("/api/now/table/cmdb_ci"):
            return _json({"result": ci_rows})
        if path.endswith("/api/now/table/alm_asset"):
            return _json({"result": asset_rows})
        return _not_found(path)

    return httpx.MockTransport(handler)


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #


def demo_settings(base: Settings | None = None) -> Settings:
    """Non-empty dummy config so every connector's own "are credentials
    configured" guard passes before its mock transport is ever reached --
    the same guard a real deployment relies on to fail loudly, exercised
    honestly rather than bypassed."""
    base = base or get_settings()
    return base.model_copy(
        update={
            "entra_tenant_id": "demo-tenant",
            "entra_client_id": "demo-client",
            "entra_client_secret": "demo-secret",
            "jamf_base_url": "https://demo.jamfcloud.example",
            "jamf_client_id": "demo-client",
            "jamf_client_secret": "demo-secret",
            "okta_domain": "demo.okta.example",
            "okta_api_token": "demo-token",
        }
    )


@dataclass
class DemoSource:
    label: str
    connector: object
    live: bool
    """Whether this connector hits a real network/DB, or a fixture."""


def build_demo_sources(settings: Settings | None = None) -> list[DemoSource]:
    """Every Phase 2 source, ready to `ingest()`.

    ServiceNow uses the real connector against the real instance when
    `SERVICENOW_INSTANCE_URL` is configured; every other source always uses
    its fixture, because this environment has no credentials for them. That
    split is the honest answer to "does this prove the connectors work":
    five of seven run against fixtures shaped like the real API; two run
    against a real system.
    """
    settings = settings or get_settings()
    demo = demo_settings(settings)

    graph_tp = graph_transport()
    jamf_tp = jamf_transport()
    graph_tokens = GraphTokenCache(demo, transport=graph_tp)
    jamf_tokens = JamfTokenCache(demo, transport=jamf_tp)

    sources: list[DemoSource] = [
        DemoSource(
            "entra",
            EntraConnector(settings=demo, token_cache=graph_tokens, transport=graph_tp),
            live=False,
        ),
        DemoSource(
            "intune_devices",
            IntuneDeviceConnector(
                settings=demo, token_cache=graph_tokens, transport=graph_tp
            ),
            live=False,
        ),
        DemoSource(
            "intune_apps",
            IntuneAppConnector(
                settings=demo, token_cache=graph_tokens, transport=graph_tp
            ),
            live=False,
        ),
        DemoSource(
            "jamf_devices",
            JamfDeviceConnector(settings=demo, token_cache=jamf_tokens, transport=jamf_tp),
            live=False,
        ),
        DemoSource(
            "jamf_apps",
            JamfAppConnector(settings=demo, token_cache=jamf_tokens, transport=jamf_tp),
            live=False,
        ),
        DemoSource(
            "sccm_devices", SccmDeviceConnector(settings=demo, rows=SCCM_DEVICE_ROWS), live=False
        ),
        DemoSource(
            "sccm_software",
            SccmSoftwareConnector(settings=demo, rows=SCCM_SOFTWARE_ROWS),
            live=False,
        ),
        DemoSource("okta", OktaConnector(settings=demo, transport=okta_transport()), live=False),
    ]

    if settings.servicenow_instance_url:
        sources.append(DemoSource("servicenow_ci", ServiceNowCiConnector(), live=True))
        sources.append(DemoSource("servicenow_asset", ServiceNowAssetConnector(), live=True))
    else:
        sn_transport = servicenow_transport(SERVICENOW_CI_ROWS, SERVICENOW_ASSET_ROWS)
        sn_demo = demo.model_copy(
            update={
                "servicenow_instance_url": "https://demo.service-now.example",
                "servicenow_client_id": "demo-client",
                "servicenow_client_secret": "demo-secret",
            }
        )
        auth = ServiceNowAuth(settings=sn_demo, transport=sn_transport)
        client = ServiceNowClient(auth=auth, transport=sn_transport)
        sources.append(
            DemoSource("servicenow_ci", ServiceNowCiConnector(client=client), live=False)
        )
        sources.append(
            DemoSource("servicenow_asset", ServiceNowAssetConnector(client=client), live=False)
        )

    return sources


__all__ = [
    "HERO_AZURE_DEVICE_ID",
    "HERO_MAC",
    "HERO_SERIAL",
    "DemoSource",
    "build_demo_sources",
    "demo_settings",
]
