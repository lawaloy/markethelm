"""Provider-independent paper cycles preserve evidence and never double-fill."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import markethelm.workflows.paper_decision as paper_decision
from markethelm.storage.database import get_connection, init_database
from markethelm.storage.paper_activity import list_paper_orders
from markethelm.storage.paper_execution import (
    fund_paper_account,
    paper_portfolio,
    set_paper_controls,
)
from markethelm.storage.paper_trading import PaperAccountNotFound, list_paper_risk_decisions
from markethelm.storage.users import create_user
from markethelm.workflows.paper_decision import (
    PaperCycleConflict,
    QuoteObservation,
    StrategyIntent,
    run_paper_cycle,
)

NOW = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)


@pytest.fixture
def users(tmp_path, monkeypatch):
    path = tmp_path / "paper-cycle.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{path.as_posix()}")
    init_database()
    first = create_user("cycle-one@example.com", "password123")["id"]
    second = create_user("cycle-two@example.com", "password123")["id"]
    return first, second


def quote(symbol="AAPL", price="100", at=NOW):
    return QuoteObservation(symbol, Decimal(price), at, "test-feed", f"event-{symbol}-1")


def intent(symbol="AAPL", side="BUY", quantity="1"):
    return StrategyIntent(
        symbol,
        side,
        Decimal(quantity),
        "Versioned test signal",
        "Unvalidated signal",
        {"basis": "deterministic fixture"},
    )


def ready(user_id):
    fund_paper_account(user_id, Decimal("500"), now=NOW)
    set_paper_controls(user_id, trading_enabled=True, kill_switch=False)


def test_default_observe_mode_records_evidence_without_order(users):
    first, _ = users
    result = run_paper_cycle(first, "cycle-1", "strategy-v1", [quote()], intent(), now=NOW)
    assert result.status == "observed"
    assert result.approved is None and result.order_id is None
    assert (
        run_paper_cycle(
            first, "cycle-1", "strategy-v1", [quote()], intent(), now=NOW + timedelta(hours=1)
        )
        == result
    )
    assert list_paper_risk_decisions(first) == []
    assert list_paper_orders(first) == []
    with get_connection() as conn:
        row = conn.execute(
            "SELECT input_json, status FROM paper_decision_cycles "
            "WHERE user_id = ? AND cycle_id = ?",
            (first, "cycle-1"),
        ).fetchone()
    assert row["status"] == "completed"
    assert '"uncertainty_note":"Unvalidated signal"' in row["input_json"]
    assert '"source_event_id":"event-AAPL-1"' in row["input_json"]


def test_paper_mode_uses_account_risk_and_multi_symbol_marks(users):
    first, second = users
    fund_paper_account(first, Decimal("500"), now=NOW)
    disabled = run_paper_cycle(
        first, "disabled", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
    )
    assert disabled.status == "rejected" and "trading_disabled" in disabled.reasons
    assert disabled.order_id is None
    set_paper_controls(first, trading_enabled=True, kill_switch=False)
    bought = run_paper_cycle(
        first, "buy-aapl", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
    )
    assert bought.status == "filled" and bought.order_id
    second_buy = run_paper_cycle(
        first,
        "buy-msft",
        "strategy-v1",
        [quote("MSFT", "80"), quote("AAPL", "110")],
        intent("MSFT"),
        mode="paper",
        now=NOW,
    )
    assert second_buy.status == "filled"
    assert paper_portfolio(first, now=NOW)["cash"] == Decimal("320")
    assert paper_portfolio(first, now=NOW)["gross_exposure"] == Decimal("190")
    assert [row["symbol"] for row in list_paper_orders(first)] == ["MSFT", "AAPL"]
    assert list_paper_orders(second) == []
    stale_mark = run_paper_cycle(
        first,
        "stale-mark",
        "strategy-v1",
        [quote("MSFT", "80"), quote("AAPL", "110", NOW - timedelta(minutes=2))],
        intent("MSFT"),
        mode="paper",
        now=NOW,
    )
    assert stale_mark.status == "rejected"
    assert "missing_or_stale_position_mark" in stale_mark.reasons
    assert len(list_paper_orders(first)) == 2


def test_same_cycle_retries_and_conflicting_inputs(users):
    first, second = users
    ready(first)
    ready(second)
    first_result = run_paper_cycle(
        first, "shared", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
    )
    assert (
        run_paper_cycle(first, "shared", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
        == first_result
    )
    assert (
        run_paper_cycle(
            first,
            "shared",
            "strategy-v1",
            [quote(price="100.00")],
            intent(quantity="1.0"),
            mode="paper",
            now=NOW,
        )
        == first_result
    )
    assert (
        run_paper_cycle(
            second, "shared", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
        ).status
        == "filled"
    )
    with pytest.raises(PaperCycleConflict):
        run_paper_cycle(
            first,
            "shared",
            "strategy-v1",
            [quote("AAPL", "101")],
            intent(),
            mode="paper",
            now=NOW,
        )
    assert len(list_paper_orders(first)) == len(list_paper_orders(second)) == 1
    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (first,))
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_decision_cycles WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 0
        )


@pytest.mark.parametrize("enabled", [False, True])
def test_crash_between_decision_and_completion_recovers_once(users, monkeypatch, enabled):
    first, _ = users
    if enabled:
        ready(first)
    else:
        fund_paper_account(first, Decimal("500"), now=NOW)
    original_finish = paper_decision._finish
    failed = False

    def interrupted(*args):
        nonlocal failed
        if not failed:
            failed = True
            raise RuntimeError("process stopped after fill")
        return original_finish(*args)

    monkeypatch.setattr(paper_decision, "_finish", interrupted)
    with pytest.raises(RuntimeError, match="process stopped"):
        run_paper_cycle(first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
    recovered = run_paper_cycle(
        first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
    )
    assert recovered.status == ("filled" if enabled else "rejected")
    assert bool(recovered.order_id) is enabled
    assert paper_portfolio(first)["cash"] == (Decimal("400") if enabled else Decimal("500"))
    assert len(list_paper_orders(first)) == int(enabled)


def test_recovered_approved_decision_without_order_fails_closed(users, monkeypatch):
    first, _ = users
    ready(first)
    original_finish = paper_decision._finish

    def interrupted(*args):
        raise RuntimeError("process stopped after fill")

    monkeypatch.setattr(paper_decision, "_finish", interrupted)
    with pytest.raises(RuntimeError, match="process stopped"):
        run_paper_cycle(first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
    with get_connection() as conn:
        conn.execute("DELETE FROM paper_orders WHERE user_id = ?", (first,))
        assert (
            conn.execute(
                "SELECT status FROM paper_decision_cycles WHERE user_id = ? AND cycle_id = ?",
                (first, "recover"),
            ).fetchone()["status"]
            == "pending"
        )
    monkeypatch.setattr(paper_decision, "_finish", original_finish)
    with pytest.raises(PaperCycleConflict, match="disagree"):
        run_paper_cycle(first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, outcome_json FROM paper_decision_cycles "
            "WHERE user_id = ? AND cycle_id = ?",
            (first, "recover"),
        ).fetchone()
        assert row["status"] == "pending"
        assert row["outcome_json"] is None
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 0
        )


def test_recovered_decision_for_a_different_proposal_fails_closed(users, monkeypatch):
    first, _ = users
    ready(first)
    original_finish = paper_decision._finish

    def interrupted(*args):
        raise RuntimeError("process stopped after fill")

    monkeypatch.setattr(paper_decision, "_finish", interrupted)
    with pytest.raises(RuntimeError, match="process stopped"):
        run_paper_cycle(first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT input_json FROM paper_risk_decisions WHERE user_id = ?", (first,)
        ).fetchone()
        payload = json.loads(row["input_json"])
        payload["proposal"]["quantity"] = "9"
        conn.execute(
            "UPDATE paper_risk_decisions SET input_json = ? WHERE user_id = ?",
            (json.dumps(payload), first),
        )
    monkeypatch.setattr(paper_decision, "_finish", original_finish)
    with pytest.raises(PaperCycleConflict, match="different decision"):
        run_paper_cycle(first, "recover", "strategy-v1", [quote()], intent(), mode="paper", now=NOW)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, outcome_json FROM paper_decision_cycles "
            "WHERE user_id = ? AND cycle_id = ?",
            (first, "recover"),
        ).fetchone()
        assert row["status"] == "pending"
        assert row["outcome_json"] is None
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM paper_orders WHERE user_id = ?", (first,)
            ).fetchone()["n"]
            == 1
        )


def test_missing_account_cannot_start_a_cycle(users):
    first, _ = users
    for user_id in ("", "   ", "missing"):
        with pytest.raises(PaperAccountNotFound):
            run_paper_cycle(user_id, "cycle-1", "strategy-v1", [quote()], intent(), now=NOW)
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM paper_decision_cycles").fetchone()["n"] == 0
        assert (
            conn.execute("SELECT 1 FROM paper_accounts WHERE user_id = ?", (first,)).fetchone()
            is None
        )


def test_concurrent_same_cycle_has_one_fill(users):
    first, _ = users
    ready(first)

    def submit(_):
        return run_paper_cycle(
            first, "concurrent", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit, range(4)))
    assert all(result == results[0] for result in results)
    assert len(list_paper_orders(first)) == 1


def test_calendar_failure_leaves_cycle_retryable(users, monkeypatch):
    first, _ = users
    ready(first)
    calendar = paper_decision.get_market_calendar

    def unavailable():
        raise ValueError("calendar unavailable")

    monkeypatch.setattr(paper_decision, "get_market_calendar", unavailable)
    with pytest.raises(ValueError, match="calendar unavailable"):
        run_paper_cycle(
            first, "calendar-retry", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
        )
    assert list_paper_risk_decisions(first) == []
    monkeypatch.setattr(paper_decision, "get_market_calendar", calendar)
    result = run_paper_cycle(
        first, "calendar-retry", "strategy-v1", [quote()], intent(), mode="paper", now=NOW
    )
    assert result.status == "filled"
    assert len(list_paper_orders(first)) == 1


def test_no_signal_closed_market_and_stale_quote_are_recorded(users):
    first, _ = users
    ready(first)
    assert (
        run_paper_cycle(
            first, "quiet", "strategy-v1", [quote()], None, mode="paper", now=NOW
        ).status
        == "no_signal"
    )
    closed = NOW + timedelta(hours=12)
    closed_result = run_paper_cycle(
        first,
        "closed",
        "strategy-v1",
        [quote(at=closed)],
        intent(),
        mode="paper",
        now=closed,
    )
    assert closed_result.status == "rejected" and "market_closed" in closed_result.reasons
    stale_result = run_paper_cycle(
        first,
        "stale",
        "strategy-v1",
        [quote(at=NOW - timedelta(minutes=2))],
        intent(),
        mode="paper",
        now=NOW,
    )
    assert stale_result.status == "rejected" and "stale_or_future_data" in stale_result.reasons
    assert len(list_paper_orders(first)) == 0


def test_invalid_cycle_inputs_fail_before_persistence(users):
    first, _ = users
    invalid_cases = [
        ([], intent()),
        ([quote(price="NaN")], intent()),
        ([quote(at=NOW.replace(tzinfo=None))], intent()),
        ([quote(), quote()], intent()),
        ([quote()], replace(intent(), symbol="MSFT")),
        ([quote()], replace(intent(), evidence={"secret": ""})),
    ]
    for observations, proposed in invalid_cases:
        with pytest.raises(ValueError):
            run_paper_cycle(first, "invalid", "strategy-v1", observations, proposed, now=NOW)
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM paper_decision_cycles").fetchone()["n"] == 0
