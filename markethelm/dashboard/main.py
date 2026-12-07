"""
FastAPI backend for the MarketHelm dashboard.
"""

# Logging, sys.path and .env must be set up before the imports below (see _bootstrap).
try:
    from markethelm.dashboard import _bootstrap
except ImportError:  # run as a script from markethelm/dashboard: repo root not on sys.path yet
    import _bootstrap

import math
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import List, Optional

import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

import markethelm.alerts.alert_worker as alert_worker
import markethelm.dashboard.services.data_loader as data_loader
import markethelm.storage.database as storage_database
import markethelm.storage.health as storage_health
import markethelm.storage.market_refresh as market_refresh_store
from markethelm.core.logger import get_logger
from markethelm.core.market_refresh import MarketRefreshSettings, market_refresh_enabled
from markethelm.core.paths import warn_about_legacy_cwd_data
from markethelm.dashboard.api import (
    alerts,
    auth,
    history,
    legal,
    market,
    onboarding,
    paper_trading,
    projections,
    refresh,
    stocks,
)
from markethelm.dashboard.api.market import get_market_summary
from markethelm.dashboard.auth import require_user_id
from markethelm.dashboard.observability import ObservabilityMiddleware, prometheus_metrics
from markethelm.dashboard.rate_limit import RateLimitMiddleware

logger = get_logger(__name__)

# Source-checkout root found by _bootstrap (None for a pip install).
REPO_ROOT = _bootstrap.REPO_ROOT


def _coerce_startup_triggered(raw) -> int:
    """Coerce startup triggered count; Inf/NaN must not log as a real trigger."""

    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, float) and not math.isfinite(raw):
        return 0
    try:
        return int(raw or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _startup_alert_check() -> None:
    try:
        result = alert_worker.run_check_once()
        triggered = _coerce_startup_triggered(result.get("triggered", 0))
        if triggered:
            logger.info("Startup alert check triggered %s watch(es)", triggered)
    except Exception as exc:
        logger.warning("Startup alert check failed: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        storage_database.init_database()
    except Exception as exc:
        logger.warning("Database init skipped: %s", exc)
    warn_about_legacy_cwd_data()
    threading.Thread(target=_startup_alert_check, daemon=True).start()
    yield


app = FastAPI(
    title="MarketHelm API",
    description="API for stock market data, projections, and recommendations",
    version="0.5.0",
    lifespan=lifespan,
)

# CORS configuration for local development
DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:3002",
    "http://localhost:3003",
    "http://localhost:3004",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def parse_cors_origins(
    raw: str,
    defaults: Optional[List[str]] = None,
) -> List[str]:
    """Parse CORS_ORIGINS for credentialed middleware.

    Wildcards, non-http(s) schemes, and control/whitespace-tainted values are
    rejected so a bad deploy env cannot broaden browser credential access.
    Falls back to defaults when nothing valid remains.
    """
    fallback = list(defaults) if defaults is not None else list(DEFAULT_CORS_ORIGINS)
    accepted: List[str] = []
    for part in str(raw or "").split(","):
        origin = part.strip()
        if not origin:
            continue
        if origin == "*":
            logger.warning(
                "Ignoring CORS origin %r — wildcard is incompatible with " "allow_credentials=True",
                origin,
            )
            continue
        if any(ch.isspace() or ord(ch) < 32 for ch in origin):
            logger.warning(
                "Ignoring CORS origin with whitespace/control characters: %r",
                origin,
            )
            continue
        lower = origin.lower()
        if not (lower.startswith("http://") or lower.startswith("https://")):
            logger.warning(
                "Ignoring CORS origin %r — only http(s) origins are allowed",
                origin,
            )
            continue
        accepted.append(origin)
    return accepted or fallback


origins = parse_cors_origins(os.getenv("CORS_ORIGINS", ""))

app.add_middleware(RateLimitMiddleware)
app.add_middleware(ObservabilityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(market.router, prefix="/api/market", tags=["Market"])
app.include_router(projections.router, prefix="/api/projections", tags=["Projections"])
app.include_router(stocks.router, prefix="/api/stocks", tags=["Stocks"])
app.include_router(refresh.router, prefix="/api", tags=["Refresh"])
app.include_router(history.router, prefix="/api/history", tags=["History"])
app.include_router(alerts.router, prefix="/api/alerts", tags=["Alerts"])
app.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
app.include_router(legal.router, prefix="/api/legal", tags=["Legal"])
app.include_router(onboarding.router, prefix="/api/onboarding", tags=["Onboarding"])
app.include_router(paper_trading.router, prefix="/api/paper", tags=["Paper trading"])


@app.get("/health")
async def health():
    """Health check endpoint"""
    return {"status": "healthy"}


@app.get("/health/live")
async def health_live():
    return {"status": "healthy", "service": "api"}


@app.get("/health/ready")
async def health_ready():
    if not storage_database.database_enabled():
        return {"status": "ready", "database": "disabled"}

    database = storage_health.database_health()
    payload = {
        "status": "ready" if database["ok"] else "not_ready",
        "database": database,
        "worker": None,
    }
    if database["ok"]:
        try:
            payload["worker"] = storage_health.latest_worker_heartbeat()
        except Exception:
            payload["worker"] = None
    if not database["ok"]:
        return JSONResponse(payload, status_code=503)
    return payload


@app.get("/health/worker")
async def health_worker():
    if not storage_database.database_enabled():
        return {"status": "disabled"}

    health = storage_health.worker_health(
        stale_after_seconds=alert_worker.resolve_interval_seconds() * 2 + 30
    )
    payload = {"status": "healthy" if health["ok"] else "unhealthy", **health}
    if not health["ok"]:
        return JSONResponse(payload, status_code=503)
    return payload


@app.get("/health/market-data")
async def health_market_data():
    if not market_refresh_enabled():
        return {"status": "disabled"}
    try:
        result = market_refresh_store.market_data_health(
            market_refresh_store.utc_now(), MarketRefreshSettings.from_env()
        )
    except Exception:
        result = {"ok": False, "reason": "collector_health_unavailable"}
    payload = {"status": "healthy" if result["ok"] else "unhealthy", **result}
    return JSONResponse(payload, status_code=200 if result["ok"] else 503)


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return PlainTextResponse(prometheus_metrics(), media_type="text/plain; version=0.0.4")


@app.get("/api/data-info")
async def data_info(_user_id: Optional[str] = Depends(require_user_id)):
    """Data status: path, latest date, and whether we need to fetch for the most recent trading day.

    Hosted mode requires auth so anonymous clients cannot read data_dir / fetch
    readiness. File mode (``require_user_id`` → ``None``) stays open.
    """

    try:
        loader = data_loader.get_data_loader()
        target_trading_day = data_loader.get_most_recent_trading_day()
        return {
            "data_dir": str(loader.data_dir),
            "latest_date": loader.get_latest_date(),
            "target_trading_day": target_trading_day,
            "needs_fetch": loader.needs_fetch_for_latest_trading_day(),
            "available_dates": loader.get_available_dates()[:5],
        }
    except (ValueError, OSError):
        # Unreadable data dirs / glob failures during status probes must map to
        # 404 so App autofetch does not treat them as hard 500 boot failures.
        raise HTTPException(status_code=404, detail="No data available.")


@app.get("/api/summary")
async def api_summary():
    """Market summary (AI or demo)."""
    return await get_market_summary()


_STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX = _STATIC_DIR / "index.html"
_ASSETS_DIR = _STATIC_DIR / "assets"


def _top_level_static_file(path: str) -> Path | None:
    """A file Vite copied from public/ to the bundle root, such as favicon.svg."""
    name = path.lstrip("/")
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    candidate = _INDEX.parent / name
    return candidate if candidate.is_file() else None


class SpaFallbackMiddleware(BaseHTTPMiddleware):
    """Serve bundle-root files, and index.html for unknown GET routes so deep links work."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        if response.status_code != 404 or request.method != "GET" or not _INDEX.is_file():
            return response
        path = request.url.path
        if path.startswith("/api/") or path.startswith("/assets/"):
            return response
        static_file = _top_level_static_file(path)
        if static_file is not None:
            return FileResponse(static_file)
        last = PurePosixPath(path)
        if last.suffix or last.name.startswith("."):
            # A missing file must stay a 404, not an HTML page under a .svg/.json URL.
            return response
        accept = request.headers.get("accept", "*/*")
        wants_html = path == "/" or "text/html" in accept or "*/*" in accept
        if wants_html:
            return FileResponse(_INDEX)
        return response


if _STATIC_DIR.is_dir() and _INDEX.is_file():
    if _ASSETS_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=_ASSETS_DIR), name="spa-assets")

    @app.get("/", include_in_schema=False)
    async def spa_index():
        return FileResponse(_INDEX)

    app.add_middleware(SpaFallbackMiddleware)
else:

    @app.get("/")
    async def root():
        """Health check when SPA bundle is not present (e.g. dev without frontend build)."""
        return {
            "status": "healthy",
            "service": "MarketHelm API",
            "version": "0.5.0",
            "spa": False,
        }


if __name__ == "__main__":
    reload = os.getenv("UVICORN_RELOAD", "").lower() in {"1", "true", "yes"}
    uvicorn.run(
        "markethelm.dashboard.main:app", host="0.0.0.0", port=8000, reload=reload, log_config=None
    )
