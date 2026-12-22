"""Authenticated, read-only paper-trading activity."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool

from markethelm.dashboard.auth import require_user_id
from markethelm.storage.database import database_enabled
from markethelm.storage.paper_activity import list_paper_orders, read_paper_portfolio
from markethelm.storage.paper_execution import PaperStateMismatch
from markethelm.storage.paper_trading import PaperAccountNotFound, list_paper_risk_decisions

router = APIRouter()


def _paper_user(user_id: str | None) -> str:
    if not database_enabled():
        raise HTTPException(status_code=404, detail="Paper trading requires an account database.")
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user_id


def _paper_read_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PaperAccountNotFound):
        return HTTPException(status_code=401, detail="Authentication required.")
    return HTTPException(
        status_code=409,
        detail="Paper account state could not be verified.",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/decisions")
async def get_paper_decisions(
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    user_id: str | None = Depends(require_user_id),
) -> dict:
    """Expose only the signed-in account's recorded paper risk decisions."""
    account_id = _paper_user(user_id)
    rows = await run_in_threadpool(list_paper_risk_decisions, account_id, limit=limit)
    response.headers["Cache-Control"] = "no-store"
    return {
        "decisions": [
            {**row, "notional": str(row["notional"]) if row["notional"] is not None else None}
            for row in rows
        ]
    }


@router.get("/portfolio")
async def get_paper_portfolio(
    response: Response,
    user_id: str | None = Depends(require_user_id),
) -> dict:
    """Show one account's verified simulated cash and positions."""
    account_id = _paper_user(user_id)
    try:
        portfolio = await run_in_threadpool(read_paper_portfolio, account_id)
    except (PaperAccountNotFound, PaperStateMismatch) as exc:
        raise _paper_read_error(exc) from exc
    response.headers["Cache-Control"] = "no-store"
    return portfolio


@router.get("/orders")
async def get_paper_orders(
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    user_id: str | None = Depends(require_user_id),
) -> dict:
    """Show recent simulated orders and fills for the signed-in account."""
    account_id = _paper_user(user_id)
    try:
        orders = await run_in_threadpool(list_paper_orders, account_id, limit=limit)
    except (PaperAccountNotFound, PaperStateMismatch) as exc:
        raise _paper_read_error(exc) from exc
    response.headers["Cache-Control"] = "no-store"
    return {"orders": orders}
