"""Trusted, immediate-fill paper orders with transactional ledger reconciliation.

This is an accounting simulator: fills use the supplied reference price with no
slippage or fees. It never sends an order to a broker or places a live trade.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from markethelm.trading.risk import PortfolioSnapshot, RiskDecision, TradeProposal, evaluate_risk
from markethelm.utils.tickers import normalize_ticker

from .database import get_connection
from .paper_trading import (
    DuplicateProposal,
    _account_row,
    _audit_input,
    _limits,
    _timestamp,
)


class PaperStateMismatch(RuntimeError):
    """Stored state differs from the immutable fill ledger; execution stops."""


@dataclass(frozen=True)
class PaperOrderResult:
    decision: RiskDecision
    order_id: str | None


def _money(value: Any) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PaperStateMismatch("Invalid paper account amount") from exc
    if not amount.is_finite():
        raise PaperStateMismatch("Non-finite paper account amount")
    return amount


def _clock(value: datetime | None) -> datetime:
    now = value or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now


def _session(now: datetime) -> str:
    return now.astimezone(ZoneInfo("America/New_York")).date().isoformat()


def _replay(
    conn: Any, user_id: str, account: Any
) -> tuple[Decimal, dict[str, dict[str, Any]], Decimal, str | None]:
    """Rebuild cash and positions from fills, then compare every stored balance."""
    if account["starting_cash"] is None:
        raise PaperStateMismatch("Paper account has not been funded through the simulator")
    cash = _money(account["starting_cash"])
    if cash <= 0:
        raise PaperStateMismatch("Invalid starting cash")
    positions: dict[str, dict[str, Any]] = {}
    loss = Decimal("0")
    session: str | None = None
    rows = conn.execute(
        """SELECT f.*, o.proposal_id, o.symbol AS order_symbol, o.side AS order_side,
                  o.quantity AS order_quantity, o.reference_price, o.status,
                  d.approved AS decision_approved
           FROM paper_fills f JOIN paper_orders o
             ON o.user_id = f.user_id AND o.order_id = f.order_id
           JOIN paper_risk_decisions d
             ON d.user_id = o.user_id AND d.proposal_id = o.proposal_id
           WHERE f.user_id = ? ORDER BY f.id""",
        (user_id,),
    ).fetchall()
    order_count = conn.execute(
        "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (user_id,)
    ).fetchone()["n"]
    if order_count != len(rows):
        raise PaperStateMismatch("Paper order and fill counts disagree")
    for row in rows:
        filled_at = _timestamp(row["filled_at"])
        if filled_at is None or row["status"] != "filled" or row["decision_approved"] != 1:
            raise PaperStateMismatch("Invalid paper fill")
        this_session = _session(filled_at)
        if this_session != session:
            loss = Decimal("0")
            session = this_session
        symbol, side = row["symbol"], row["side"]
        quantity, price = _money(row["quantity"]), _money(row["price"])
        if (
            symbol != row["order_symbol"]
            or side != row["order_side"]
            or quantity != _money(row["order_quantity"])
            or price != _money(row["reference_price"])
            or quantity <= 0
            or price <= 0
        ):
            raise PaperStateMismatch("Paper order and fill disagree")
        try:
            marks = json.loads(row["marks_json"])
        except (ValueError, TypeError) as exc:
            raise PaperStateMismatch("Invalid fill marks") from exc
        current = positions.get(symbol, {"quantity": Decimal("0"), "average_cost": Decimal("0")})
        held, cost = current["quantity"], current["average_cost"]
        if side == "BUY":
            if cash < quantity * price:
                raise PaperStateMismatch("Fill overspent paper cash")
            cash -= quantity * price
            positions[symbol] = {
                "quantity": held + quantity,
                "average_cost": (held * cost + quantity * price) / (held + quantity),
            }
            pnl = Decimal("0")
        elif side == "SELL":
            if held < quantity:
                raise PaperStateMismatch("Fill oversold paper position")
            cash += quantity * price
            pnl = quantity * (price - cost)
            remaining = held - quantity
            if remaining:
                positions[symbol]["quantity"] = remaining
            else:
                del positions[symbol]
            loss += max(-pnl, Decimal("0"))
        else:
            raise PaperStateMismatch("Invalid paper fill side")
        if pnl != _money(row["realized_pnl"]):
            raise PaperStateMismatch("Fill realized P&L disagrees")
        if not isinstance(marks, dict) or set(marks) != set(positions):
            raise PaperStateMismatch("Fill marks do not cover positions")
        for ticker, mark in marks.items():
            if normalize_ticker(ticker) != ticker or not isinstance(mark, dict):
                raise PaperStateMismatch("Invalid fill mark")
            mark_price = _money(mark.get("price"))
            mark_at = _timestamp(mark.get("at"))
            if mark_price <= 0 or mark_at is None:
                raise PaperStateMismatch("Invalid fill mark")
            positions[ticker]["mark_price"] = mark_price
            positions[ticker]["mark_at"] = mark_at
    gross = sum(
        (entry["quantity"] * entry["mark_price"] for entry in positions.values()),
        Decimal("0"),
    )
    stored_session = account["loss_session"]
    stored_loss = loss if stored_session == session else Decimal("0")
    if (
        cash != _money(account["cash"])
        or gross != _money(account["gross_exposure"])
        or _money(account["reserved_cash"]) != 0
        or _money(account["realized_loss_today"]) != stored_loss
        or (session is not None and stored_session != session)
    ):
        raise PaperStateMismatch("Paper account balances differ from fill ledger")
    stored = conn.execute("SELECT * FROM paper_positions WHERE user_id = ?", (user_id,)).fetchall()
    if {row["symbol"] for row in stored} != set(positions):
        raise PaperStateMismatch("Paper positions differ from fill ledger")
    for row in stored:
        expected = positions[row["symbol"]]
        if (
            _money(row["quantity"]) != expected["quantity"]
            or _money(row["average_cost"]) != expected["average_cost"]
            or _money(row["mark_price"]) != expected["mark_price"]
            or _timestamp(row["mark_at"]) != expected["mark_at"]
        ):
            raise PaperStateMismatch("Paper position differs from fill ledger")
    return cash, positions, loss, session


def fund_paper_account(
    user_id: str, starting_cash: Decimal, *, now: datetime | None = None
) -> None:
    """Fund a fresh, empty simulator account. Trusted backend setup only."""
    funded_at = _clock(now)
    amount = _money(starting_cash)
    if amount <= 0:
        raise ValueError("starting_cash must be positive")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _account_row(conn, user_id)
        rows = conn.execute(
            "SELECT COUNT(*) AS n FROM paper_positions WHERE user_id = ?", (user_id,)
        ).fetchone()
        orders = conn.execute(
            "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (user_id,)
        ).fetchone()
        if (
            account["starting_cash"] is not None
            or rows["n"]
            or orders["n"]
            or _money(account["cash"]) != 0
            or _money(account["reserved_cash"]) != 0
            or _money(account["gross_exposure"]) != 0
            or _money(account["realized_loss_today"]) != 0
        ):
            raise PaperStateMismatch("Paper account already has state")
        conn.execute(
            """UPDATE paper_accounts SET starting_cash = ?, cash = ?, reserved_cash = '0',
                      gross_exposure = '0', realized_loss_today = '0', loss_session = ?,
                      portfolio_verified_at = ? WHERE user_id = ?""",
            (str(amount), str(amount), _session(funded_at), funded_at.isoformat(), user_id),
        )


def set_paper_controls(user_id: str, *, trading_enabled: bool, kill_switch: bool) -> None:
    """Set simulator controls from trusted backend code; fail closed by default."""
    if type(trading_enabled) is not bool or type(kill_switch) is not bool:
        raise ValueError("Paper controls must be booleans")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _account_row(conn, user_id)
        _replay(conn, user_id, account)
        conn.execute(
            "UPDATE paper_accounts SET trading_enabled = ?, kill_switch = ? WHERE user_id = ?",
            (int(trading_enabled), int(kill_switch), user_id),
        )


def execute_paper_order(
    user_id: str,
    proposal: TradeProposal,
    *,
    market_open: bool,
    marks: Mapping[str, tuple[Decimal, datetime]] | None = None,
    now: datetime | None = None,
) -> PaperOrderResult:
    """Reconcile, recheck risk, then record one simulated fill atomically."""
    evaluated_at = _clock(now)
    if not isinstance(proposal.proposal_id, str) or not proposal.proposal_id.strip():
        raise ValueError("proposal_id is required")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _account_row(conn, user_id)
        prior = conn.execute(
            "SELECT 1 FROM paper_risk_decisions WHERE user_id = ? AND proposal_id = ?",
            (user_id, proposal.proposal_id),
        ).fetchone()
        if prior:
            raise DuplicateProposal("Proposal already evaluated for this account")
        cash, positions, loss, session = _replay(conn, user_id, account)
        limits = _limits(account)
        supplied = dict(marks or {})
        if (
            isinstance(proposal.symbol, str)
            and normalize_ticker(proposal.symbol) == proposal.symbol
        ):
            supplied[proposal.symbol] = (proposal.reference_price, proposal.quote_at)
        mark_error = False
        checked: dict[str, tuple[Decimal, datetime]] = {}
        for symbol in positions:
            value = supplied.get(symbol)
            if not isinstance(value, tuple) or len(value) != 2:
                mark_error = True
                continue
            try:
                price = _money(value[0])
            except PaperStateMismatch:
                mark_error = True
                continue
            at = value[1]
            if (
                price <= 0
                or not isinstance(at, datetime)
                or at.tzinfo is None
                or at.utcoffset() is None
                or not 0 <= (evaluated_at - at).total_seconds() <= limits.max_data_age_seconds
            ):
                mark_error = True
            else:
                checked[symbol] = (price, at)
        exposure = sum(
            (
                entry["quantity"] * checked[symbol][0]
                for symbol, entry in positions.items()
                if symbol in checked
            ),
            Decimal("0"),
        )
        current_loss = loss if session == _session(evaluated_at) else Decimal("0")
        snapshot = PortfolioSnapshot(
            as_of=evaluated_at,
            market_open=market_open,
            cash=cash,
            reserved_cash=Decimal("0"),
            gross_exposure=exposure,
            positions={symbol: entry["quantity"] for symbol, entry in positions.items()},
            realized_loss_today=current_loss,
        )
        decision = evaluate_risk(proposal, snapshot, limits, now=evaluated_at)
        if mark_error:
            decision = RiskDecision(
                False,
                (*decision.reasons, "missing_or_stale_position_mark"),
                decision.notional,
                evaluated_at,
            )
        conn.execute(
            """INSERT INTO paper_risk_decisions
               (user_id, proposal_id, input_json, approved, reasons_json, notional, evaluated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                proposal.proposal_id,
                _audit_input(proposal, snapshot, limits),
                int(decision.approved),
                json.dumps(decision.reasons),
                str(decision.notional) if decision.notional is not None else None,
                evaluated_at.isoformat(),
            ),
        )
        if not decision.approved:
            return PaperOrderResult(decision, None)

        symbol = proposal.symbol
        quantity, price = _money(proposal.quantity), _money(proposal.reference_price)
        order_id = str(uuid4())
        old = positions.get(symbol, {"quantity": Decimal("0"), "average_cost": Decimal("0")})
        if proposal.side == "BUY":
            new_quantity = old["quantity"] + quantity
            avg_cost = (old["quantity"] * old["average_cost"] + quantity * price) / new_quantity
            new_cash = cash - quantity * price
            pnl = Decimal("0")
        else:
            new_quantity = old["quantity"] - quantity
            avg_cost = old["average_cost"]
            new_cash = cash + quantity * price
            pnl = quantity * (price - avg_cost)
            current_loss += max(-pnl, Decimal("0"))
        if new_quantity:
            positions[symbol] = {"quantity": new_quantity, "average_cost": avg_cost}
        else:
            positions.pop(symbol, None)
        filled_marks: dict[str, dict[str, str]] = {}
        for ticker, entry in positions.items():
            mark_price, mark_at = supplied[ticker] if ticker == symbol else checked[ticker]
            mark_price = _money(mark_price)
            entry["mark_price"], entry["mark_at"] = mark_price, mark_at
            filled_marks[ticker] = {"price": str(mark_price), "at": mark_at.isoformat()}
        gross = sum(
            (entry["quantity"] * entry["mark_price"] for entry in positions.values()), Decimal("0")
        )
        conn.execute(
            """INSERT INTO paper_orders (order_id, user_id, proposal_id, symbol, side,
               quantity, reference_price, quote_at, strategy_version, placed_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'filled')""",
            (
                order_id,
                user_id,
                proposal.proposal_id,
                symbol,
                proposal.side,
                str(quantity),
                str(price),
                proposal.quote_at.isoformat(),
                proposal.strategy_version,
                evaluated_at.isoformat(),
            ),
        )
        conn.execute(
            """INSERT INTO paper_fills (user_id, order_id, symbol, side, quantity,
               price, marks_json, realized_pnl, filled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                order_id,
                symbol,
                proposal.side,
                str(quantity),
                str(price),
                json.dumps(filled_marks, sort_keys=True),
                str(pnl),
                evaluated_at.isoformat(),
            ),
        )
        conn.execute("DELETE FROM paper_positions WHERE user_id = ?", (user_id,))
        for ticker, entry in positions.items():
            conn.execute(
                """INSERT INTO paper_positions
                   (user_id, symbol, quantity, average_cost, mark_price, mark_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    user_id,
                    ticker,
                    str(entry["quantity"]),
                    str(entry["average_cost"]),
                    str(entry["mark_price"]),
                    entry["mark_at"].isoformat(),
                ),
            )
        conn.execute(
            """UPDATE paper_accounts SET cash = ?, gross_exposure = ?,
                  realized_loss_today = ?, loss_session = ?, portfolio_verified_at = ?
               WHERE user_id = ?""",
            (
                str(new_cash),
                str(gross),
                str(current_loss),
                _session(evaluated_at),
                evaluated_at.isoformat(),
                user_id,
            ),
        )
    return PaperOrderResult(decision, order_id)


def paper_portfolio(user_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Return a reconciled account snapshot for trusted consumers."""
    observed_at = _clock(now)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = _account_row(conn, user_id)
        cash, positions, loss, session = _replay(conn, user_id, account)
        return {
            "cash": cash,
            "positions": positions,
            "gross_exposure": sum(
                (entry["quantity"] * entry["mark_price"] for entry in positions.values()),
                Decimal("0"),
            ),
            "realized_loss_today": loss if session == _session(observed_at) else Decimal("0"),
            "loss_session": session,
        }
