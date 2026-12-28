"""Read-only paper activity fails closed without creating or exposing bad state."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from markethelm.storage.database import get_connection, init_database
from markethelm.storage.paper_activity import list_paper_orders, read_paper_portfolio
from markethelm.storage.paper_execution import (
    PaperStateMismatch,
    execute_paper_order,
    fund_paper_account,
    set_paper_controls,
)
from markethelm.storage.paper_trading import PaperAccountNotFound, record_paper_risk_decision
from markethelm.storage.users import create_user
from markethelm.trading.risk import TradeProposal

NOW = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    db = tmp_path / "paper-activity.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db.as_posix()}")
    init_database()
    first = create_user("activity-one@example.com", "password123")["id"]
    second = create_user("activity-two@example.com", "password123")["id"]
    return first, second


def proposal(proposal_id="buy-1"):
    return TradeProposal(
        proposal_id,
        "AAPL",
        "BUY",
        Decimal("1"),
        Decimal("100"),
        NOW - timedelta(seconds=2),
        "activity-test-v1",
    )


def test_unfunded_account_with_state_fails_closed(accounts):
    first, _ = accounts
    record_paper_risk_decision(first, proposal(), market_open=True, now=NOW)
    with get_connection() as conn:
        conn.execute("UPDATE paper_accounts SET cash = '50' WHERE user_id = ?", (first,))
    with pytest.raises(PaperStateMismatch, match="Unfunded paper account has state"):
        read_paper_portfolio(first, now=NOW)
    with pytest.raises(PaperStateMismatch, match="Unfunded paper account has state"):
        list_paper_orders(first)


def test_missing_verification_time_fails_closed(accounts):
    first, _ = accounts
    fund_paper_account(first, Decimal("500"), now=NOW)
    with get_connection() as conn:
        conn.execute(
            "UPDATE paper_accounts SET portfolio_verified_at = NULL WHERE user_id = ?",
            (first,),
        )
    with pytest.raises(PaperStateMismatch, match="verification time is missing"):
        read_paper_portfolio(first, now=NOW)
    assert list_paper_orders(first) == []


def test_missing_user_and_invalid_limit_fail_closed(accounts):
    first, _ = accounts
    for user_id in ("", "   ", "missing"):
        with pytest.raises(PaperAccountNotFound):
            read_paper_portfolio(user_id, now=NOW)
        with pytest.raises(PaperAccountNotFound):
            list_paper_orders(user_id)
    for limit in (0, 101, True):
        with pytest.raises(ValueError, match="limit must be between 1 and 100"):
            list_paper_orders(first, limit=limit)
    with get_connection() as conn:
        assert (
            conn.execute("SELECT 1 FROM paper_accounts WHERE user_id = ?", (first,)).fetchone()
            is None
        )


def test_funded_portfolio_hides_prior_session_loss(accounts):
    first, second = accounts
    fund_paper_account(first, Decimal("500"), now=NOW)
    set_paper_controls(first, trading_enabled=True, kill_switch=False)
    assert execute_paper_order(first, proposal(), market_open=True, now=NOW).decision.approved
    sell = TradeProposal(
        "sell-1",
        "AAPL",
        "SELL",
        Decimal("1"),
        Decimal("80"),
        NOW - timedelta(seconds=2),
        "activity-test-v1",
    )
    assert execute_paper_order(first, sell, market_open=True, now=NOW).decision.approved
    today = read_paper_portfolio(first, now=NOW)
    assert today["state"] == "funded"
    assert today["realized_loss_today"] == "20"
    assert today["cash"] == "480"
    tomorrow = NOW + timedelta(days=1)
    later = read_paper_portfolio(first, now=tomorrow)
    assert later["realized_loss_today"] == "0"
    assert later["cash"] == "480"
    assert read_paper_portfolio(second, now=NOW)["state"] == "not_started"
    assert list_paper_orders(second) == []
