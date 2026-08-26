"""Okta connector -- `/api/v1/logs`, aggregated to last-login per app. PRD §8.

Dormancy signal, in the confidence order PRD §6.5 documents: direct vendor
usage API > SSO last-login (this connector, and Entra sign-in logs) > OAuth
grant activity > licence assignment with no signal at all. Steward is built,
but it currently reads seeded `usage_signals` rather than this connector's
output -- this connector's facts have nowhere to land yet. It exists so the
signal is being collected ahead of that wiring, not read by anything today.

Respects the documented rate limit: a single API token gets up to 50% of the
org-wide `/api/v1/logs` bucket, so `RetryPolicy` backing off on 429 with
`Retry-After` is not optional here the way it is defensive elsewhere.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from provenance.config import Settings, get_settings
from provenance.connectors.base import RetryPolicy
from provenance.ids import ensure_utc, utc_now
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType


class OktaAuthError(RuntimeError):
    pass


def _parse_okta_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


@dataclass
class OktaConnector:
    source: SourceSystem = field(default=SourceSystem.OKTA, init=False)
    settings: Settings = field(default_factory=get_settings)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    event_filter: str = 'eventType eq "user.authentication.sso"'
    transport: httpx.BaseTransport | None = None
    """Injectable for tests and demo mode; `None` uses the real network."""

    def record_id(self, record: dict) -> str:
        return str(record.get("uuid"))

    async def fetch(self, since: datetime | None = None) -> AsyncIterator[dict]:
        if not (self.settings.okta_domain and self.settings.okta_api_token):
            raise OktaAuthError("OKTA_DOMAIN/OKTA_API_TOKEN are not configured")
        headers = {
            "Authorization": f"SSWS {self.settings.okta_api_token}",
            "Accept": "application/json",
        }
        url = f"https://{self.settings.okta_domain}/api/v1/logs"
        params: dict[str, str] | None = {"filter": self.event_filter, "limit": "1000"}
        if since is not None:
            params["since"] = ensure_utc(since).isoformat()

        async with httpx.AsyncClient(timeout=30.0, transport=self.transport) as client:
            while url:
                response = await self.retry.call(
                    lambda u=url, p=params: client.get(u, params=p, headers=headers)
                )
                response.raise_for_status()
                for record in response.json():
                    yield record
                url = _next_link(response.headers.get("Link"))
                params = None  # the next-page URL already carries its query string

    def to_facts(self, record: dict) -> list[ProvenancedFact]:
        actor = record.get("actor") or {}
        target = (record.get("target") or [{}])[0]
        email = actor.get("alternateId")
        app_label = target.get("displayName") or target.get("alternateId")
        published = _parse_okta_time(record.get("published")) or utc_now()
        if not email or not app_label:
            return []
        return [
            ProvenancedFact(
                subject_type=SubjectType.SEAT,
                # provisional key; Steward would resolve this to a seat_id
                subject_id=f"{email}:{app_label}",
                attribute="usage.last_sso_login",
                value=published.isoformat(),
                source=self.source,
                source_record_id=record.get("uuid"),
                observed_at=published,
                confidence=1.0,
            )
        ]


def _next_link(link_header: str | None) -> str | None:
    """Okta paginates via RFC 5988 `Link` headers, not a body cursor."""
    if not link_header:
        return None
    for part in link_header.split(","):
        segment = part.strip()
        if segment.endswith('rel="next"'):
            start = segment.find("<")
            end = segment.find(">")
            if start != -1 and end != -1:
                return segment[start + 1 : end]
    return None


__all__ = ["OktaAuthError", "OktaConnector"]
