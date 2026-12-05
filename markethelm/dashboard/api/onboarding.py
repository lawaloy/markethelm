"""First-run onboarding: data source, first collection, first watch.

Works in local single-user mode (no auth, state in ``~/.markethelm``) and hosted
account mode (per-user state in the database). Step completion is derived from
real state on every request, so the guide cannot drift from what the app has.
"""

from __future__ import annotations

import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

import markethelm.dashboard.services.data_loader as data_loader
import markethelm.storage.onboarding as onboarding_store
from markethelm.alerts.alert_paths import update_user_env_vars
from markethelm.cli.alerts_commands import _load_env
from markethelm.dashboard.api import alerts as alerts_api
from markethelm.dashboard.api import refresh as refresh_api
from markethelm.dashboard.auth import require_user_id
from markethelm.services.api_client import check_finnhub_access, is_placeholder_api_key
from markethelm.storage.database import database_enabled
from markethelm.utils.tickers import normalize_ticker

router = APIRouter()

_PROJECT_ROOT = Path(refresh_api.__file__).parent.parent.parent.parent
# One verification per key per minute keeps repeated clicks off the provider quota.
# Keyed by the key itself: it lives only in process memory, next to os.environ.
_VERIFY_CACHE_SECONDS = 60
_verify_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
_verify_lock = threading.Lock()
# Keys Finnhub refused, so the guide keeps the key form open until one works.
_rejected_keys: set[str] = set()
MAX_API_KEY_LENGTH = 128


class DataSourceStep(BaseModel):
    done: bool
    provider: str = "finnhub"
    key_configured: bool
    # The configured key was refused by the provider at its last check.
    key_rejected: bool = False
    # Only local single-user installs may save a key from the browser; hosted keys
    # are operator secrets set in the server environment.
    can_configure: bool


class CollectionStep(BaseModel):
    done: bool
    latest_date: Optional[str] = None
    needs_fetch: bool = True
    refresh: Dict[str, Any] = Field(default_factory=dict)


class WatchStep(BaseModel):
    done: bool
    active_watches: int = 0


class OnboardingSteps(BaseModel):
    data_source: DataSourceStep
    first_collection: CollectionStep
    first_watch: WatchStep


class OnboardingStatus(BaseModel):
    mode: Literal["local", "account"]
    show: bool
    dismissed: bool
    completed: bool
    current_step: Optional[Literal["data_source", "first_collection", "first_watch"]] = None
    steps: OnboardingSteps


class DismissRequest(BaseModel):
    dismissed: bool


class DataSourceRequest(BaseModel):
    api_key: str = Field(..., min_length=1, max_length=MAX_API_KEY_LENGTH)


class VerifyResponse(BaseModel):
    ok: bool
    code: str
    message: str


class FirstWatchRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=16)
    operator: Literal["less_than", "greater_than"]
    value: float


def _configured_key() -> str:
    """A usable key from the environment or project .env; placeholders count as missing."""
    env_key = (os.getenv("FINNHUB_API_KEY") or "").strip()
    if not is_placeholder_api_key(env_key):
        return env_key
    dotenv_key = refresh_api._finnhub_key_from_dotenv(_PROJECT_ROOT) or ""
    return "" if is_placeholder_api_key(dotenv_key) else dotenv_key


def _latest_data() -> tuple[Optional[str], bool]:
    try:
        loader = data_loader.get_data_loader()
        return loader.get_latest_date(), loader.needs_fetch_for_latest_trading_day()
    except (ValueError, OSError):
        return None, True


def _refresh_snapshot() -> Dict[str, Any]:
    status = refresh_api.refresh_status
    return {
        "is_running": bool(status.get("is_running")),
        "last_status": status.get("last_status"),
        "progress": status.get("progress"),
        "error_code": status.get("error_code"),
        "started_at": status.get("started_at"),
        "last_refresh": status.get("last_refresh"),
    }


def build_status(user_id: Optional[str]) -> OnboardingStatus:
    key = _configured_key()
    key_configured = bool(key)
    with _verify_lock:
        key_rejected = key_configured and key in _rejected_keys
    latest_date, needs_fetch = _latest_data()
    active_watches = alerts_api.active_watch_count(user_id)

    steps = OnboardingSteps(
        data_source=DataSourceStep(
            # Saved data means a source worked before, even if the key moved since.
            done=(key_configured and not key_rejected) or latest_date is not None,
            key_configured=key_configured,
            key_rejected=key_rejected,
            can_configure=not database_enabled(),
        ),
        first_collection=CollectionStep(
            done=latest_date is not None,
            latest_date=latest_date,
            needs_fetch=needs_fetch,
            refresh=_refresh_snapshot(),
        ),
        first_watch=WatchStep(done=active_watches > 0, active_watches=active_watches),
    )
    state = onboarding_store.get_state(user_id)
    all_done = steps.data_source.done and steps.first_collection.done and steps.first_watch.done
    if all_done and not state["completed_at"]:
        state = onboarding_store.mark_completed(user_id)
    current = next(
        (
            name
            for name, step in (
                ("data_source", steps.data_source),
                ("first_collection", steps.first_collection),
                ("first_watch", steps.first_watch),
            )
            if not step.done
        ),
        None,
    )
    completed = bool(state["completed_at"])
    dismissed = bool(state["dismissed_at"])
    return OnboardingStatus(
        mode="account" if database_enabled() else "local",
        show=not completed and not dismissed,
        dismissed=dismissed,
        completed=completed,
        current_step=current,
        steps=steps,
    )


@router.get("", response_model=OnboardingStatus)
async def get_onboarding(user_id: Optional[str] = Depends(require_user_id)) -> OnboardingStatus:
    return await run_in_threadpool(build_status, user_id)


@router.put("", response_model=OnboardingStatus)
async def put_onboarding(
    body: DismissRequest, user_id: Optional[str] = Depends(require_user_id)
) -> OnboardingStatus:
    """Dismiss (or reopen) the guide. Dismissal persists per account or install."""
    await run_in_threadpool(onboarding_store.set_dismissed, user_id, body.dismissed)
    return await run_in_threadpool(build_status, user_id)


@router.put("/data-source", response_model=VerifyResponse)
async def put_data_source(
    body: DataSourceRequest, user_id: Optional[str] = Depends(require_user_id)
) -> VerifyResponse:
    """Local installs only: save the Finnhub key to ~/.markethelm/.env, then verify it."""
    if database_enabled():
        raise HTTPException(
            status_code=403,
            detail="The market data key is managed by the server operator in hosted mode.",
        )
    api_key = body.api_key.strip()
    if not api_key or any(ch.isspace() or ord(ch) < 32 or ch == "=" for ch in api_key):
        raise HTTPException(status_code=400, detail="Enter the API key without spaces.")
    try:
        await run_in_threadpool(update_user_env_vars, {"FINNHUB_API_KEY": api_key})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # The refresh child inherits this process environment.
    os.environ["FINNHUB_API_KEY"] = api_key
    return VerifyResponse(**await run_in_threadpool(_verify, api_key))


def _verify(api_key: str) -> Dict[str, Any]:
    if not api_key:
        return check_finnhub_access(api_key)
    now = time.monotonic()
    with _verify_lock:
        cached = _verify_cache.get(api_key)
        if cached and now - cached[0] < _VERIFY_CACHE_SECONDS:
            return cached[1]
    result = check_finnhub_access(api_key)
    with _verify_lock:
        if result["code"] == "unauthorized":
            if len(_rejected_keys) > 32:
                _rejected_keys.clear()
            _rejected_keys.add(api_key)
        elif result["ok"]:
            _rejected_keys.discard(api_key)
    # Never cache network blips; a retry should actually retry.
    if result["code"] != "unreachable":
        with _verify_lock:
            if len(_verify_cache) > 32:
                _verify_cache.clear()
            _verify_cache[api_key] = (now, result)
    return result


@router.post("/verify-data-source", response_model=VerifyResponse)
async def verify_data_source(
    _user_id: Optional[str] = Depends(require_user_id),
) -> VerifyResponse:
    """Check that a key is configured and the provider accepts it."""
    return VerifyResponse(**await run_in_threadpool(_verify, _configured_key()))


def _first_watch(user_id: Optional[str], body: FirstWatchRequest) -> Dict[str, Any]:
    symbol = normalize_ticker(body.symbol)
    if not symbol:
        raise HTTPException(status_code=400, detail="Enter a valid stock symbol.")
    if not math.isfinite(body.value) or body.value <= 0:
        raise HTTPException(status_code=400, detail="Enter a price greater than zero.")
    _load_env()
    exists, raw = alerts_api._load_raw_config(user_id)
    config = alerts_api._normalize_config(raw if exists else None)
    value = round(float(body.value), 4)
    for alert in config["alerts"]:
        condition = alert.get("condition") if isinstance(alert, dict) else None
        if (
            isinstance(condition, dict)
            and condition.get("type") == "price_threshold"
            and normalize_ticker(condition.get("symbol")) == symbol
            and condition.get("operator") == body.operator
            and condition.get("value") == value
        ):
            raise HTTPException(status_code=409, detail="You already have this watch.")
    slug = "".join(ch if ch.isalnum() else "_" for ch in f"{symbol}_{body.operator}_{value}")
    alert = {
        "id": slug.lower().strip("_")[:40] or "price_alert",
        "name": f"{symbol} price alert",
        "enabled": True,
        "condition": {
            "type": "price_threshold",
            "symbol": symbol,
            "operator": body.operator,
            "value": value,
        },
        # In-app history first; email and webhook delivery are set up in Helmtower.
        "notifications": ["log"],
        "cooldown_minutes": 60,
    }
    config["alerts"] = [*config["alerts"], alert]
    alerts_api._save_raw_config(user_id, config)
    return alert


@router.post("/first-watch")
async def create_first_watch(
    body: FirstWatchRequest, user_id: Optional[str] = Depends(require_user_id)
) -> Dict[str, Any]:
    alert = await run_in_threadpool(_first_watch, user_id, body)
    status = await run_in_threadpool(build_status, user_id)
    return {"alert": alert, "status": status.model_dump()}
