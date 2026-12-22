"""Account-scoped, read-only views of verified simulated trading activity."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from .database import get_connection
from .paper_execution import PaperStateMismatch, _clock, _money, _replay, _session
from .paper_trading import PaperAccountNotFound, _timestamp


def _begin_read(conn: Any) -> None:
    # SQLite pins a read snapshot; PostgreSQL locks only this account row below.
    # BEGIN IMMEDIATE would take the database-wide writer mutex in PostgreSQL.
    if getattr(conn, "backend", "sqlite") == "sqlite":
        conn.execute("BEGIN")


def _read_account(conn: Any, user_id: str) -> Any | None:
    """Read account state without creating a paper account on a GET request."""
    if not isinstance(user_id, str) or not user_id.strip():
        raise PaperAccountNotFound("A valid account is required")
    if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise PaperAccountNotFound("Account not found")
    query = "SELECT * FROM paper_accounts WHERE user_id = ?"
    if getattr(conn, "backend", "sqlite") == "postgresql":
        query += " FOR SHARE"
    return conn.execute(query, (user_id,)).fetchone()


def _read_unfunded(conn: Any, user_id: str, account: Any | None) -> bool:
    if account is None:
        return True
    if account["starting_cash"] is not None:
        return False
    has_positions = conn.execute(
        "SELECT 1 FROM paper_positions WHERE user_id = ? LIMIT 1", (user_id,)
    ).fetchone()
    has_orders = conn.execute(
        "SELECT 1 FROM paper_orders WHERE user_id = ? LIMIT 1", (user_id,)
    ).fetchone()
    if (
        _money(account["cash"]) != 0
        or _money(account["reserved_cash"]) != 0
        or _money(account["gross_exposure"]) != 0
        or _money(account["realized_loss_today"]) != 0
        or account["trading_enabled"] != 0
        or account["kill_switch"] != 1
        or has_positions
        or has_orders
    ):
        raise PaperStateMismatch("Unfunded paper account has state")
    return True


def read_paper_portfolio(user_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Return a tenant-scoped, verified portfolio without mutating fresh accounts."""
    observed_at = _clock(now)
    with get_connection() as conn:
        _begin_read(conn)
        account = _read_account(conn, user_id)
        if _read_unfunded(conn, user_id, account):
            return {
                "state": "not_started",
                "trading_enabled": False,
                "kill_switch": True,
                "starting_cash": None,
                "cash": None,
                "gross_exposure": None,
                "realized_loss_today": None,
                "as_of": None,
                "positions": [],
            }
        cash, positions, loss, session = _replay(conn, user_id, account)
        as_of = _timestamp(account["portfolio_verified_at"])
        if as_of is None:
            raise PaperStateMismatch("Paper portfolio verification time is missing")
        return {
            "state": "funded",
            "trading_enabled": account["trading_enabled"] == 1,
            "kill_switch": account["kill_switch"] != 0,
            "starting_cash": str(_money(account["starting_cash"])),
            "cash": str(cash),
            "gross_exposure": str(
                sum(
                    (entry["quantity"] * entry["mark_price"] for entry in positions.values()),
                    Decimal("0"),
                )
            ),
            "realized_loss_today": str(loss if session == _session(observed_at) else Decimal("0")),
            "as_of": as_of.isoformat(),
            "positions": [
                {
                    "symbol": symbol,
                    "quantity": str(entry["quantity"]),
                    "average_cost": str(entry["average_cost"]),
                    "last_mark_price": str(entry["mark_price"]),
                    "last_mark_at": entry["mark_at"].isoformat(),
                }
                for symbol, entry in sorted(positions.items())
            ],
        }


def list_paper_orders(user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent simulated fills after verifying the user's fill ledger."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    with get_connection() as conn:
        _begin_read(conn)
        account = _read_account(conn, user_id)
        if _read_unfunded(conn, user_id, account):
            return []
        _replay(conn, user_id, account)
        rows = conn.execute(
            """SELECT o.order_id, o.proposal_id, o.symbol, o.side, o.quantity,
                      o.reference_price, o.quote_at, o.strategy_version,
                      o.placed_at, o.status, f.price AS fill_price,
                      f.filled_at, f.realized_pnl
               FROM paper_orders o JOIN paper_fills f
                 ON f.user_id = o.user_id AND f.order_id = o.order_id
               WHERE o.user_id = ? ORDER BY f.id DESC LIMIT ?""",
            (user_id, limit),
        ).fetchall()
        return [
            {
                "order_id": row["order_id"],
                "proposal_id": row["proposal_id"],
                "symbol": row["symbol"],
                "side": row["side"],
                "quantity": row["quantity"],
                "reference_price": row["reference_price"],
                "quote_at": row["quote_at"],
                "strategy_version": row["strategy_version"],
                "placed_at": row["placed_at"],
                "status": row["status"],
                "fill": {
                    "price": row["fill_price"],
                    "filled_at": row["filled_at"],
                    "realized_pnl": row["realized_pnl"],
                },
            }
            for row in rows
        ]
