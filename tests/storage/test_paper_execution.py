"""Simulator accounting, restart recovery, and fail-closed execution checks."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from markethelm.storage.database import get_connection, init_database
from markethelm.storage.paper_execution import (
    PaperStateMismatch,
    execute_paper_order,
    fund_paper_account,
    paper_portfolio,
    set_paper_controls,
)
from markethelm.storage.paper_trading import DuplicateProposal, list_paper_risk_decisions
from markethelm.storage.users import create_user
from markethelm.trading.risk import TradeProposal

NOW = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    db = tmp_path / "paper-execution.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db.as_posix()}")
    init_database()
    first = create_user("execution-one@example.com", "password123")["id"]
    second = create_user("execution-two@example.com", "password123")["id"]
    return first, second


def proposal(proposal_id="buy-1", *, side="BUY", symbol="AAPL", price="100", quantity="1"):
    return TradeProposal(
        proposal_id,
        symbol,
        side,
        Decimal(quantity),
        Decimal(price),
        NOW - timedelta(seconds=2),
        "sim-test-v1",
    )


def ready(user_id, cash="500"):
    fund_paper_account(user_id, Decimal(cash), now=NOW)
    with get_connection() as conn:
        conn.execute(
            "UPDATE paper_accounts SET max_order_notional = '500' WHERE user_id = ?",
            (user_id,),
        )
    set_paper_controls(user_id, trading_enabled=True, kill_switch=False)


def test_default_controls_reject_and_do_not_fill(accounts):
    first, _ = accounts
    fund_paper_account(first, Decimal("500"), now=NOW)
    result = execute_paper_order(first, proposal(), market_open=True, now=NOW)
    assert result.order_id is None
    assert {"trading_disabled", "kill_switch_active"} <= set(result.decision.reasons)
    assert paper_portfolio(first)["cash"] == Decimal("500")
    assert paper_portfolio(first)["positions"] == {}


def test_fill_replay_buy_sell_and_account_isolation(accounts):
    first, second = accounts
    ready(first)
    ready(second, "300")
    first_buy = execute_paper_order(first, proposal(), market_open=True, now=NOW)
    assert first_buy.decision.approved and first_buy.order_id
    assert execute_paper_order(second, proposal(), market_open=True, now=NOW).decision.approved
    next_buy = execute_paper_order(first, proposal("buy-2", price="120"), market_open=True, now=NOW)
    assert next_buy.decision.approved
    portfolio = paper_portfolio(first, now=NOW)
    assert portfolio["cash"] == Decimal("280")
    assert portfolio["positions"]["AAPL"]["quantity"] == Decimal("2")
    assert portfolio["positions"]["AAPL"]["average_cost"] == Decimal("110")
    assert portfolio["gross_exposure"] == Decimal("240")

    sold = execute_paper_order(
        first, proposal("sell-1", side="SELL", price="90"), market_open=True, now=NOW
    )
    assert sold.decision.approved
    portfolio = paper_portfolio(first, now=NOW)
    assert portfolio["cash"] == Decimal("370")
    assert portfolio["realized_loss_today"] == Decimal("20")
    assert portfolio["positions"]["AAPL"]["quantity"] == Decimal("1")
    assert paper_portfolio(second)["cash"] == Decimal("200")
    assert len(list_paper_risk_decisions(second)) == 1
    with get_connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_fills WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 3
        )


def test_duplicate_signal_and_restart_mismatch_stop_execution(accounts):
    first, _ = accounts
    ready(first)

    def submit(_):
        try:
            return execute_paper_order(first, proposal(), market_open=True, now=NOW).order_id
        except DuplicateProposal:
            return "duplicate"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit, range(4)))
    assert results.count("duplicate") == 3
    assert sum(result != "duplicate" for result in results) == 1
    assert paper_portfolio(first)["cash"] == Decimal("400")
    with get_connection() as conn:
        conn.execute("UPDATE paper_accounts SET cash = '999' WHERE user_id = ?", (first,))
    with pytest.raises(PaperStateMismatch):
        execute_paper_order(first, proposal("next"), market_open=True, now=NOW)
    with get_connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 1
        )


def test_stale_quotes_marks_kill_switch_and_closed_market_fail_closed(accounts):
    first, _ = accounts
    ready(first)
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    stale = replace(proposal("stale"), quote_at=NOW - timedelta(minutes=2))
    assert (
        "stale_or_future_data"
        in execute_paper_order(first, stale, market_open=True, now=NOW).decision.reasons
    )
    missing_mark = execute_paper_order(
        first, proposal("msft", symbol="MSFT", price="30"), market_open=True, now=NOW
    )
    assert "missing_or_stale_position_mark" in missing_mark.decision.reasons
    assert missing_mark.order_id is None
    marks = {"AAPL": (Decimal("105"), NOW - timedelta(seconds=2))}
    set_paper_controls(first, trading_enabled=True, kill_switch=True)
    killed = execute_paper_order(
        first,
        proposal("killed", symbol="MSFT", price="30"),
        market_open=True,
        marks=marks,
        now=NOW,
    )
    assert "kill_switch_active" in killed.decision.reasons
    set_paper_controls(first, trading_enabled=True, kill_switch=False)
    closed = execute_paper_order(
        first,
        proposal("closed", symbol="MSFT", price="30"),
        market_open=False,
        marks=marks,
        now=NOW,
    )
    assert "market_closed" in closed.decision.reasons
    assert execute_paper_order(
        first,
        proposal("msft-okay", symbol="MSFT", price="30"),
        market_open=True,
        marks=marks,
        now=NOW,
    ).decision.approved
    assert paper_portfolio(first)["gross_exposure"] == Decimal("135")


def test_funding_is_one_time_and_cannot_override_existing_state(accounts):
    first, _ = accounts
    ready(first)
    with pytest.raises(PaperStateMismatch):
        fund_paper_account(first, Decimal("1000"), now=NOW)
    with pytest.raises(ValueError):
        fund_paper_account(first, Decimal("0"), now=NOW)


def test_unfunded_account_cannot_execute_or_enable_trading(accounts):
    first, _ = accounts
    with pytest.raises(PaperStateMismatch, match="has not been funded"):
        execute_paper_order(first, proposal(), market_open=True, now=NOW)
    with pytest.raises(PaperStateMismatch, match="has not been funded"):
        set_paper_controls(first, trading_enabled=True, kill_switch=False)
    with get_connection() as conn:
        assert (
            conn.execute("SELECT 1 FROM paper_accounts WHERE user_id = ?", (first,)).fetchone()
            is None
        )
        assert (
            conn.execute("SELECT 1 FROM paper_orders WHERE user_id = ?", (first,)).fetchone()
            is None
        )


def test_zero_starting_cash_and_order_without_fill_stop_execution(accounts):
    first, _ = accounts
    ready(first)
    with get_connection() as conn:
        conn.execute(
            "UPDATE paper_accounts SET starting_cash = '0', cash = '0' WHERE user_id = ?",
            (first,),
        )
    with pytest.raises(PaperStateMismatch, match="Invalid starting cash"):
        paper_portfolio(first, now=NOW)
    with get_connection() as conn:
        conn.execute(
            "UPDATE paper_accounts SET starting_cash = '500', cash = '500' WHERE user_id = ?",
            (first,),
        )
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    with get_connection() as conn:
        conn.execute("DELETE FROM paper_fills WHERE user_id = ?", (first,))
    with pytest.raises(PaperStateMismatch, match="order and fill counts disagree"):
        execute_paper_order(first, proposal("next"), market_open=True, now=NOW)
    with get_connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 1
        )


def _count_orders(user_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (user_id,)
        ).fetchone()["n"]


def _scale_fill_quantity(conn, user_id):
    conn.execute("UPDATE paper_fills SET quantity = '10' WHERE user_id = ?", (user_id,))
    conn.execute("UPDATE paper_orders SET quantity = '10' WHERE user_id = ?", (user_id,))


def _insert_ghost_position(conn, user_id):
    conn.execute(
        """INSERT INTO paper_positions
           (user_id, symbol, quantity, average_cost, mark_price, mark_at)
           VALUES (?, 'MSFT', '1', '1', '1', ?)""",
        (user_id, NOW.isoformat()),
    )


@pytest.mark.parametrize(
    "tamper, match",
    [
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_fills SET price = '1' WHERE user_id = ?", (uid,)
            ),
            "Paper order and fill disagree",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_fills SET realized_pnl = '5' WHERE user_id = ?", (uid,)
            ),
            "Fill realized P&L disagrees",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_fills SET marks_json = '{' WHERE user_id = ?", (uid,)
            ),
            "Invalid fill marks",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_fills SET marks_json = '{}' WHERE user_id = ?", (uid,)
            ),
            "Fill marks do not cover positions",
        ),
        (_scale_fill_quantity, "Fill overspent paper cash"),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_risk_decisions SET approved = 0 WHERE user_id = ?", (uid,)
            ),
            "Invalid paper fill",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_accounts SET reserved_cash = '1' WHERE user_id = ?", (uid,)
            ),
            "balances differ from fill ledger",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_accounts SET cash = 'NaN' WHERE user_id = ?", (uid,)
            ),
            "Non-finite paper account amount",
        ),
        (
            lambda conn, uid: conn.execute(
                "UPDATE paper_positions SET quantity = '9' WHERE user_id = ?", (uid,)
            ),
            "Paper position differs from fill ledger",
        ),
        (_insert_ghost_position, "Paper positions differ from fill ledger"),
    ],
    ids=[
        "fill_price",
        "realized_pnl",
        "marks_json",
        "marks_coverage",
        "overspent",
        "unapproved_fill",
        "reserved_cash",
        "nonfinite_cash",
        "position_quantity",
        "ghost_position",
    ],
)
def test_corrupted_fill_ledger_stops_execution(accounts, tamper, match):
    first, _ = accounts
    ready(first)
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    with get_connection() as conn:
        tamper(conn, first)
    with pytest.raises(PaperStateMismatch, match=match):
        execute_paper_order(first, proposal("next"), market_open=True, now=NOW)
    assert _count_orders(first) == 1


def test_oversold_fill_stops_execution(accounts):
    first, _ = accounts
    ready(first)
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    sold = execute_paper_order(
        first, proposal("sell-1", side="SELL", price="100"), market_open=True, now=NOW
    )
    assert sold.decision.approved
    with get_connection() as conn:
        conn.execute("UPDATE paper_fills SET quantity = '2' WHERE order_id = ?", (sold.order_id,))
        conn.execute("UPDATE paper_orders SET quantity = '2' WHERE order_id = ?", (sold.order_id,))
    with pytest.raises(PaperStateMismatch, match="Fill oversold paper position"):
        execute_paper_order(first, proposal("next"), market_open=True, now=NOW)
    assert _count_orders(first) == 2


def test_simulator_rejects_invalid_controls_clock_and_blank_proposal(accounts):
    first, _ = accounts
    with pytest.raises(ValueError, match="Paper controls must be booleans"):
        set_paper_controls(first, trading_enabled=1, kill_switch=0)
    with pytest.raises(ValueError, match="timezone-aware"):
        execute_paper_order(first, proposal(), market_open=True, now=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone-aware"):
        paper_portfolio(first, now=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="proposal_id is required"):
        execute_paper_order(first, proposal("  "), market_open=True, now=NOW)
    with get_connection() as conn:
        assert (
            conn.execute("SELECT 1 FROM paper_accounts WHERE user_id = ?", (first,)).fetchone()
            is None
        )
        assert (
            conn.execute("SELECT 1 FROM paper_orders WHERE user_id = ?", (first,)).fetchone()
            is None
        )


def test_loss_resets_for_next_market_day_and_fill_rows_cascade(accounts):
    first, _ = accounts
    ready(first)
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    assert execute_paper_order(
        first, proposal("sell-loss", side="SELL", price="80"), market_open=True, now=NOW
    ).decision.approved
    assert paper_portfolio(first, now=NOW)["realized_loss_today"] == Decimal("20")
    tomorrow = NOW + timedelta(days=1)
    next_day = replace(proposal("next-day"), quote_at=tomorrow - timedelta(seconds=2))
    assert execute_paper_order(first, next_day, market_open=True, now=tomorrow).decision.approved
    assert paper_portfolio(first, now=tomorrow)["realized_loss_today"] == Decimal("0")
    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (first,))
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_fills WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 0
        )
