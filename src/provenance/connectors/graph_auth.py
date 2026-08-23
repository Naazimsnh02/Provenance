"""Shared OAuth2 client-credentials token cache for Microsoft Graph.

Entra and Intune are two Graph endpoints behind one app registration and one
scope (`https://graph.microsoft.com/.default`). Caching the token here means a
sweep that ingests both in the same process mints one token, not two thirty
seconds apart, and means both connectors fail the same, diagnosable way when
`ENTRA_TENANT_ID`/`ENTRA_CLIENT_ID`/`ENTRA_CLIENT_SECRET` are not configured.

**A documented gotcha, not resolved here.** Graph's `managedDevices` list
requires `DeviceManagementManagedDevices.Read.All`, which Microsoft documents
as an application-permission scope -- but several tenants only honour it
under delegated consent. This module always requests the client-credentials
(app-only) token; if a tenant rejects `managedDevices` under it, that shows up
as a 403 from `IntuneConnector.fetch()`, not a silent empty page, and the fix
is tenant-side admin consent, not a connector change.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from provenance.config import Settings, get_settings

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"

#: Refresh this many seconds before expiry, so a token never goes stale mid-page.
_EXPIRY_SKEW_SECONDS = 30.0


class GraphAuthError(RuntimeError):
    """Either the app registration is not configured, or Azure AD refused it."""


@dataclass
class GraphTokenCache:
    settings: Settings = field(default_factory=get_settings)
    transport: httpx.BaseTransport | None = None
    _token: str | None = field(default=None, init=False, repr=False)
    _expires_at: float = field(default=0.0, init=False, repr=False)

    async def token(self) -> str:
        if self._token and time.monotonic() < self._expires_at - _EXPIRY_SKEW_SECONDS:
            return self._token

        if not (
            self.settings.entra_tenant_id
            and self.settings.entra_client_id
            and self.settings.entra_client_secret
        ):
            raise GraphAuthError(
                "ENTRA_TENANT_ID/ENTRA_CLIENT_ID/ENTRA_CLIENT_SECRET are not configured; "
                "Entra and Intune connectors have no credentials to point at a real tenant"
            )

        url = f"https://login.microsoftonline.com/{self.settings.entra_tenant_id}/oauth2/v2.0/token"
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            response = await client.post(
                url,
                data={
                    "client_id": self.settings.entra_client_id,
                    "client_secret": self.settings.entra_client_secret,
                    "scope": GRAPH_SCOPE,
                    "grant_type": "client_credentials",
                },
            )
        if response.status_code != 200:
            raise GraphAuthError(
                f"Graph token request failed: {response.status_code} {response.text}"
            )
        payload = response.json()
        self._token = payload["access_token"]
        self._expires_at = time.monotonic() + float(payload.get("expires_in", 3600))
        return self._token


__all__ = ["GRAPH_BASE", "GRAPH_SCOPE", "GraphAuthError", "GraphTokenCache"]
