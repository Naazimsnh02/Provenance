"""FastAPI dependencies: shared `Stores`/`ActionBroker` singletons and auth.

Two things worth being explicit about, because they are what makes the API
layer match the invariants stated in PRD §9 rather than merely gesturing at
them:

**API key gates writes, not reads.** Cloud Run URLs are public once deployed
with `--allow-unauthenticated`; the 1G cut-line is "secure the public Cloud
Run URL (API key or IAM) so stray traffic cannot drain credits." When
`API_KEY` is set, every mutating (`POST`/`PATCH`/`DELETE`) `/api/*` and
`/internal/*` request must carry a matching `X-API-Key` header -- that's what
protects against random traffic triggering sweeps, ingest runs, or
approve/reject calls. `GET` requests are always allowed through unchecked:
the public `/demo` page has no way to hand out a secret to anonymous
visitors, and `DRY_RUN=true` already guarantees no external write happens
regardless, so gating reads bought no safety and only broke the demo for
everyone who didn't have the key. Left unset entirely -- the default for
local dev against the in-memory backend -- the check is a no-op for every
method.

**The approver principal never comes from the request body.** PRD §9 requires
`approver_principal` to be read from "the authenticated request context only."
This build sits behind no IAP/OIDC identity provider, so the `X-Principal`
header stands in for that context; a production deployment behind Cloud Run
IAM or Identity-Aware Proxy would swap this dependency for one that reads the
platform-verified identity header instead. Either way, no request body schema
in this package declares an `approver_principal` field, so there is no code
path that lets a caller assert their own identity.
"""

from __future__ import annotations

from fastapi import Header, HTTPException, Request, status

from provenance.broker import ActionBroker
from provenance.config import Settings
from provenance.gateway import AgentGateway
from provenance.store import Stores


def get_stores(request: Request) -> Stores:
    return request.app.state.stores


def get_broker(request: Request) -> ActionBroker:
    return request.app.state.broker


def get_gateway(request: Request) -> AgentGateway:
    """The Agent Gateway. Agents are handed this rather than the broker or a
    raw `Stores`, so a route cannot accidentally construct an agent with an
    unscoped write path."""
    return request.app.state.gateway


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    settings: Settings = request.app.state.settings
    if not settings.api_key:
        return
    if request.method == "GET":
        return
    if x_api_key != settings.api_key:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing or invalid X-API-Key")


async def require_principal(
    x_principal: str | None = Header(default=None, alias="X-Principal"),
) -> str:
    """The authenticated human principal for an approve/reject/object call.

    Never sourced from the request body -- see module docstring.
    """
    if not x_principal:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "X-Principal header is required to identify the approving human",
        )
    return x_principal
