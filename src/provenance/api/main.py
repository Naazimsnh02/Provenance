"""FastAPI entrypoint. PRD §9. Cloud Run runs `provenance.api.main:app`.

Startup builds exactly one `Stores` and one `ActionBroker` and hangs them on
`app.state` -- every route reaches them via `deps.get_stores` / `.get_broker`,
so there is exactly one broker deciding tiers for the life of the process,
the same way `broker.py`'s docstring says there must be exactly one path from
a proposal to a write.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from provenance.api import deps
from provenance.api.routes_agents import router as agents_router
from provenance.api.routes_attestor import router as attestor_router
from provenance.api.routes_ledger import router as ledger_router
from provenance.api.routes_proposals import router as proposals_router
from provenance.broker import ActionBroker, sweep_grace_windows
from provenance.config import get_settings
from provenance.store import Stores

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
WEB_DIR = REPO_ROOT / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    stores = Stores.build(settings)
    broker = ActionBroker(stores, settings=settings)
    app.state.settings = settings
    app.state.stores = stores
    app.state.broker = broker
    logger.info(
        "provenance API up: store_backend=%s dry_run=%s",
        settings.store_backend,
        settings.dry_run,
    )
    yield
    await stores.close()


app = FastAPI(title="Provenance", version="0.1.0", lifespan=lifespan)

# Permissive by design: the surface is gated by X-API-Key (deps.require_api_key)
# when API_KEY is set, not by origin -- the demo UI may be served from a
# different origin than the API during local development.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(proposals_router, dependencies=[Depends(deps.require_api_key)])
app.include_router(ledger_router, dependencies=[Depends(deps.require_api_key)])
app.include_router(agents_router, dependencies=[Depends(deps.require_api_key)])
app.include_router(attestor_router, dependencies=[Depends(deps.require_api_key)])


@app.post("/internal/sweep/grace")
async def sweep_grace(
    broker: ActionBroker = Depends(deps.get_broker),
    stores: Stores = Depends(deps.get_stores),
    _: None = Depends(deps.require_api_key),
) -> dict[str, object]:
    """Cloud Scheduler -> here, every 15 minutes (PRD §7)."""
    report = await sweep_grace_windows(broker, stores)
    return {
        "swept_at": report.swept_at.isoformat(),
        "rolled_back": report.rolled_back,
        "settled": report.settled,
        "failed": report.failed,
        "summary": report.summary(),
    }


@app.post("/internal/ingest/{source}")
async def ingest(source: str, _: None = Depends(deps.require_api_key)) -> None:
    """Connectors against real Intune/Jamf/Entra/ServiceNow/etc. are Phase 2
    scope (PRD §8, §12) -- Phase 1 seeds synthetic source records directly via
    `make seed`. The route is registered because PRD §9 lists it in the API
    surface; it answers honestly with 501 rather than faking an ingest."""
    raise HTTPException(
        501,
        f"connector for {source!r} is Phase 2 scope (PRD §8, §12); Phase 1 "
        "seeds synthetic source_records directly via `make seed`",
    )


# Mounted last: Starlette matches routes in registration order, so the /api
# and /internal routes above are matched before this catch-all ever sees a
# request. Serves the single-page demo UI at the Cloud Run root URL.
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
