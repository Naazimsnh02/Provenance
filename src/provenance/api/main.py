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

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from provenance.api import deps
from provenance.api.routes_agents import router as agents_router
from provenance.api.routes_attestor import router as attestor_router
from provenance.api.routes_ledger import router as ledger_router
from provenance.api.routes_proposals import router as proposals_router
from provenance.broker import ActionBroker, sweep_grace_windows
from provenance.config import REPO_ROOT, get_settings
from provenance.gateway import AgentGateway
from provenance.observability.tracing import configure_tracing
from provenance.store import Stores

logger = logging.getLogger(__name__)

# Shared with `config.py` so the wheel/container layout is resolved in exactly
# one place -- two answers to "where is the repo root" is one too many.
WEB_DIR = REPO_ROOT / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    # Before the broker: the broker opens a span per proposal, and a span opened
    # against the no-op provider stays non-recording for its whole life.
    traced = configure_tracing(settings.google_cloud_project)

    stores = Stores.build(settings)
    broker = ActionBroker(stores, settings=settings)
    gateway = AgentGateway(stores, broker)
    app.state.settings = settings
    app.state.stores = stores
    app.state.broker = broker
    app.state.gateway = gateway

    # Publishing the registry makes the fleet discoverable from the data rather
    # than only from a Python import -- including the five stubs. A publish
    # failure must not take the API down: the registry in `agents/registry.py`
    # is the authority the broker actually reads, and this is its projection.
    try:
        published = await gateway.publish_registry()
        logger.info("published %d agent registry entries", published)
    except Exception:  # noqa: BLE001
        logger.exception("agent registry publication failed; continuing")

    logger.info(
        "provenance API up: store_backend=%s dry_run=%s model_armor=%s cloud_trace=%s",
        settings.store_backend,
        settings.dry_run,
        type(gateway.screener).__name__,
        traced,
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
    """Liveness. PRD §9 names this path, so it stays.

    Note that it is **not reachable on Cloud Run**: the Google Front End answers
    `/healthz` itself and the request never arrives at the container (verified
    against the deployed service -- `/healthz/`, `/readyz` and every other path
    reach the app and log; `/healthz` alone does not). Use `/livez` for any
    probe or uptime check that runs against the deployed URL.
    """
    return {"status": "ok"}


@app.get("/livez")
async def livez() -> dict[str, str]:
    """The same check on a path Cloud Run's frontend does not intercept.

    Deliberately outside `/api`, so it needs no API key: a liveness probe that
    requires a shared secret fails for the wrong reason when the secret rotates.
    """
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
async def ingest_source(
    source: str,
    stores: Stores = Depends(deps.get_stores),
    _: None = Depends(deps.require_api_key),
) -> dict[str, object]:
    """Phase 2 connector ingestion (PRD §8, §12), reachable without shell
    access to the deployed service -- the same reason `/internal/sweep/grace`
    exists as a route rather than only a local script.

    Every source runs against a fixture shaped like the real vendor API
    (`connectors/demo.py`) except ServiceNow, which runs against the real
    instance when `SERVICENOW_INSTANCE_URL` is configured -- see that
    module's docstring for why fixtures, not a second simplified code path,
    stand in for the missing Intune/Jamf/Entra/SCCM/Okta credentials.
    `source="all"` runs every one of them in a single call.
    """
    from provenance.connectors.base import ingest as run_ingest
    from provenance.connectors.demo import build_demo_sources

    sources = {s.label: s for s in build_demo_sources()}
    # Live ServiceNow answers to its actual PRD §8 SourceSystem names too,
    # not only the demo-source labels above.
    aliases = {
        "servicenow": "servicenow_ci",
        "sccm": "sccm_devices",
        "intune": "intune_devices",
        "jamf": "jamf_devices",
    }
    if source == "all":
        targets = list(sources.values())
    else:
        key = aliases.get(source, source)
        target = sources.get(key)
        if target is None:
            raise HTTPException(
                404, f"unknown source {source!r}; known sources: {sorted(sources)} or 'all'"
            )
        targets = [target]

    report: dict[str, object] = {}
    for demo_source in targets:
        stats = await run_ingest(demo_source.connector, stores)
        report[demo_source.label] = {
            "live": demo_source.live,
            "fetched": stats.fetched,
            "device_records": stats.device_records,
            "raw_installs": stats.raw_installs,
            "facts": stats.facts,
            "errors": stats.errors,
        }
    return report


@app.get("/", include_in_schema=False)
async def landing_page() -> FileResponse:
    """Serve the product story ahead of the operational console."""
    return FileResponse(WEB_DIR / "landing.html")


@app.get("/demo", include_in_schema=False)
async def demo() -> FileResponse:
    """Serve the operational console separately from the product landing page."""
    return FileResponse(WEB_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    """Serve browser favicon."""
    return FileResponse(WEB_DIR / "logo.png")


# Mounted last: Starlette matches routes in registration order, so the /api
# and /internal routes above are matched before this catch-all ever sees a
# request. Serves the single-page demo UI at the Cloud Run root URL.
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
