"""RSI close history: explicit provider-candle fallback and source labels."""

import logging
from unittest.mock import MagicMock, patch

import pytest
import requests

from markethelm.alerts import price_history
from markethelm.alerts.alert_engine import AlertEngine
from markethelm.alerts.notifiers.email_delivery import format_alert_email
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier
from markethelm.alerts.price_history import (
    PROVIDER_CANDLES_ENV,
    SOURCE_MARKET_BARS,
    SOURCE_NONE,
    SOURCE_PROVIDER_CANDLES,
    closes_by_symbol,
    load_symbol_closes_with_source,
    provider_candles_enabled,
)
from tests.helpers.market_bars import seed_daily_bars

CANDLES = {"s": "ok", "t": list(range(20)), "c": [float(100 + i) for i in range(20)]}


def _http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.exceptions.HTTPError(f"{status} Client Error", response=response)


@pytest.fixture
def saved_bars(tmp_path, monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    monkeypatch.delenv(PROVIDER_CANDLES_ENV, raising=False)
    for day in range(1, 21):
        seed_daily_bars(tmp_path, f"2026-09-{day:02d}", [{"symbol": "AAPL", "close": 50.0 + day}])
    return tmp_path


def test_provider_candles_are_labeled(saved_bars):
    client = MagicMock()
    client.get_candle_data.return_value = CANDLES
    closes, source = load_symbol_closes_with_source("AAPL", data_dir=saved_bars, client=client)
    assert source == SOURCE_PROVIDER_CANDLES
    assert closes == CANDLES["c"]


@pytest.mark.parametrize(
    "error",
    [
        _http_error(403),
        _http_error(401),
        ValueError("Finnhub API error: You don't have access to this resource."),
    ],
)
def test_access_denied_falls_back_to_saved_bars_and_backs_off(saved_bars, caplog, error):
    client = MagicMock()
    client.get_candle_data.side_effect = error

    with caplog.at_level(logging.INFO, logger="markethelm.alerts.price_history"):
        first, first_source = load_symbol_closes_with_source(
            "AAPL", data_dir=saved_bars, client=client
        )
        second, second_source = load_symbol_closes_with_source(
            "AAPL", data_dir=saved_bars, client=client
        )

    assert first_source == second_source == SOURCE_MARKET_BARS
    assert first == second == [50.0 + day for day in range(1, 21)]
    # The denied endpoint is not retried on every tick.
    client.get_candle_data.assert_called_once()
    assert not provider_candles_enabled()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "denied stock/candle access" in warnings[0].getMessage()


def test_backoff_expires(saved_bars):
    client = MagicMock()
    client.get_candle_data.side_effect = _http_error(403)
    load_symbol_closes_with_source("AAPL", data_dir=saved_bars, client=client)
    assert not provider_candles_enabled()

    later = price_history.time.monotonic() + price_history.CANDLE_ACCESS_DENIED_BACKOFF_SECONDS + 1
    with patch.object(price_history.time, "monotonic", return_value=later):
        assert provider_candles_enabled()


def test_transient_errors_do_not_disable_provider(saved_bars):
    client = MagicMock()
    client.get_candle_data.side_effect = [requests.exceptions.ConnectionError("down"), CANDLES]
    _, first_source = load_symbol_closes_with_source("AAPL", data_dir=saved_bars, client=client)
    _, second_source = load_symbol_closes_with_source("AAPL", data_dir=saved_bars, client=client)
    assert first_source == SOURCE_MARKET_BARS
    assert second_source == SOURCE_PROVIDER_CANDLES
    assert provider_candles_enabled()


def test_env_off_never_calls_provider(saved_bars, monkeypatch):
    monkeypatch.setenv(PROVIDER_CANDLES_ENV, "off")
    with patch("markethelm.alerts.price_history.FinnhubClient") as client_cls:
        sources = {}
        history = closes_by_symbol(["AAPL"], [], data_dir=saved_bars, sources=sources)
    client_cls.assert_not_called()
    assert sources == {"AAPL": SOURCE_MARKET_BARS}
    assert len(history["AAPL"]) == 20


def test_no_history_is_labeled_none(tmp_path, monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    monkeypatch.setenv(PROVIDER_CANDLES_ENV, "off")
    closes, source = load_symbol_closes_with_source("ZZZZ", data_dir=tmp_path)
    assert (closes, source) == ([], SOURCE_NONE)


def test_rsi_alert_event_and_messages_name_history_source():
    alert = {
        "id": "rsi-low",
        "name": "AAPL oversold",
        "condition": {
            "type": "rsi_threshold",
            "symbol": "AAPL",
            "period": 14,
            "operator": "less_than",
            "value": 30,
        },
    }

    def fake_closes(symbols, stocks, *, sources=None, **kwargs):
        if sources is not None:
            sources["AAPL"] = SOURCE_MARKET_BARS
        return {"AAPL": [float(200 - 5 * i) for i in range(30)]}

    engine = AlertEngine([alert], storage=MagicMock())
    with patch("markethelm.alerts.alert_engine.closes_by_symbol", side_effect=fake_closes):
        events = engine.evaluate([{"symbol": "AAPL", "close": 55.0}])

    assert len(events) == 1
    event = events[0]
    assert event["history_sources"] == {"AAPL": "saved daily bars"}
    _subject, body = format_alert_email(event)
    assert "RSI history: AAPL: saved daily bars" in body
    assert "RSI history:" in WebhookNotifier._alert_text(event, markdown="slack")
    assert "RSI history:" in WebhookNotifier._alert_text(event, markdown="discord")


def test_price_alert_messages_have_no_history_line():
    event = {"alert_id": "a", "symbols": ["AAPL"], "condition_type": "price_threshold"}
    assert "RSI history" not in format_alert_email(event)[1]
    assert "RSI history" not in WebhookNotifier._alert_text(event)
