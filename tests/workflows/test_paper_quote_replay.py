"""Saved quote sequences support repeatable, observation-only strategy runs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from markethelm.storage.database import get_connection, init_database
from markethelm.storage.paper_activity import list_paper_orders
from markethelm.storage.paper_execution import (
    fund_paper_account,
    paper_portfolio,
    set_paper_controls,
)
from markethelm.storage.users import create_user
from markethelm.workflows.paper_decision import PaperCycleConflict, QuoteObservation, StrategyIntent
from markethelm.workflows.paper_quote_replay import (
    QuoteBatchConflict,
    QuoteReplayLimitExceeded,
    list_quote_batches,
    record_quote_batch,
    replay_quote_batches,
)

NOW = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)


@pytest.fixture
def user_id(tmp_path, monkeypatch):
    path = tmp_path / "paper-replay.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{path.as_posix()}")
    init_database()
    return create_user("replay@example.com", "password123")["id"]


def quote(symbol="AAPL", price="100", at=NOW, event="one"):
    return QuoteObservation(symbol, Decimal(price), at, "recorded-feed", event)


def intent(batch):
    return StrategyIntent(
        batch.observations[0].symbol,
        "BUY",
        Decimal("1"),
        "Fixture signal",
        "Unvalidated strategy",
        {"event": batch.batch_id},
    )


def test_recording_is_idempotent_and_preserves_a_canonical_snapshot(user_id):
    later = NOW + timedelta(minutes=1)
    first = record_quote_batch("batch-1", [quote("MSFT", "200", later), quote("AAPL", "100", NOW)])
    repeated = record_quote_batch(
        "batch-1", [quote("AAPL", "100.0", NOW), quote("MSFT", "200", later)], now=later
    )
    assert repeated == first
    assert first.as_of == later
    assert [observation.symbol for observation in first.observations] == ["AAPL", "MSFT"]
    assert list_quote_batches() == (first,)
    with pytest.raises(QuoteBatchConflict):
        record_quote_batch("batch-1", [quote("AAPL", "101")])
    with get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM paper_quote_batches").fetchone()[0]
    assert count == 1


def test_concurrent_batch_retries_store_one_snapshot(user_id):
    with ThreadPoolExecutor(max_workers=4) as pool:
        batches = list(pool.map(lambda _: record_quote_batch("shared", [quote()]), range(4)))
    assert batches == [batches[0]] * 4
    assert list_quote_batches() == (batches[0],)


def test_replay_orders_by_event_time_and_never_places_paper_orders(user_id):
    later = NOW + timedelta(minutes=1)
    record_quote_batch("later", [quote(at=later, event="two")])
    record_quote_batch("earlier", [quote()])
    seen = []

    def strategy(batch):
        seen.append(batch.batch_id)
        return intent(batch)

    first = replay_quote_batches(user_id, "fixture-v1", strategy)
    second = replay_quote_batches(user_id, "fixture-v1", strategy)
    assert seen == ["earlier", "later", "earlier", "later"]
    assert first == second
    assert [result.status for result in first] == ["observed", "observed"]
    assert list_paper_orders(user_id) == []
    with get_connection() as conn:
        cycles = conn.execute(
            "SELECT COUNT(*) FROM paper_decision_cycles WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
    assert cycles == 2
    assert len(replay_quote_batches(user_id, "fixture-v2", strategy)) == 2


def test_replay_does_not_fill_a_funded_trading_account(user_id):
    fund_paper_account(user_id, Decimal("500"), now=NOW)
    set_paper_controls(user_id, trading_enabled=True, kill_switch=False)
    record_quote_batch("live", [quote()])
    results = replay_quote_batches(user_id, "fixture-v1", intent)
    assert [result.status for result in results] == ["observed"]
    assert all(result.order_id is None and result.approved is None for result in results)
    assert list_paper_orders(user_id) == []
    portfolio = paper_portfolio(user_id, now=NOW)
    assert portfolio["cash"] == Decimal("500")
    assert portfolio["positions"] == {}
    with get_connection() as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM paper_risk_decisions WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            == 0
        )


def test_replay_rejects_changed_strategy_output_for_the_same_version(user_id):
    record_quote_batch("first", [quote()])
    replay_quote_batches(user_id, "fixture-v1", intent)

    def changed(batch):
        original = intent(batch)
        return StrategyIntent(
            original.symbol,
            original.side,
            Decimal("2"),
            original.reason,
            original.uncertainty_note,
            original.evidence,
        )

    with pytest.raises(PaperCycleConflict):
        replay_quote_batches(user_id, "fixture-v1", changed)
    assert list_paper_orders(user_id) == []


def test_replay_can_resume_after_a_strategy_failure(user_id):
    record_quote_batch("first", [quote()])
    record_quote_batch("second", [quote(at=NOW + timedelta(minutes=1), event="two")])

    def fails_on_second(batch):
        if batch.batch_id == "second":
            raise RuntimeError("strategy interrupted")
        return intent(batch)

    with pytest.raises(RuntimeError, match="strategy interrupted"):
        replay_quote_batches(user_id, "fixture-v1", fails_on_second)
    assert len(replay_quote_batches(user_id, "fixture-v1", intent)) == 2
    with get_connection() as conn:
        cycles = conn.execute("SELECT COUNT(*) FROM paper_decision_cycles").fetchone()[0]
    assert cycles == 2


def test_replay_window_is_bounded_and_inputs_are_validated(user_id):
    record_quote_batch("first", [quote()])
    record_quote_batch("second", [quote(at=NOW + timedelta(minutes=1), event="two")])
    assert len(replay_quote_batches(user_id, "fixture-v1", intent, end=NOW)) == 1
    with pytest.raises(QuoteReplayLimitExceeded):
        replay_quote_batches(user_id, "fixture-v2", intent, limit=1)
    with get_connection() as conn:
        cycles = conn.execute("SELECT COUNT(*) FROM paper_decision_cycles").fetchone()[0]
    assert cycles == 1
    with pytest.raises(ValueError, match="timezone-aware"):
        list_quote_batches(start=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="observations"):
        record_quote_batch("empty", [])
    with pytest.raises(ValueError, match="unique"):
        record_quote_batch("duplicates", [quote(), quote(event="two")])


def test_replay_rejects_inverted_window_invalid_limit_and_noncallable_strategy(user_id):
    record_quote_batch("first", [quote()])
    earlier = NOW - timedelta(seconds=1)
    with pytest.raises(ValueError, match="end must be on or after start"):
        list_quote_batches(start=NOW, end=earlier)
    with pytest.raises(ValueError, match="end must be on or after start"):
        replay_quote_batches(user_id, "fixture-v1", intent, start=NOW, end=earlier)
    for limit in (0, 1001, True):
        with pytest.raises(ValueError, match="limit must be between 1 and 1000"):
            list_quote_batches(limit=limit)
        with pytest.raises(ValueError, match="limit must be between 1 and 1000"):
            replay_quote_batches(user_id, "fixture-v1", intent, limit=limit)
    with pytest.raises(ValueError, match="strategy must be callable"):
        replay_quote_batches(user_id, "fixture-v1", "not-callable")
    with get_connection() as conn:
        cycles = conn.execute("SELECT COUNT(*) FROM paper_decision_cycles").fetchone()[0]
    assert cycles == 0
    assert list_paper_orders(user_id) == []
