"""Tests for shared market snapshot loading."""

from unittest.mock import MagicMock, patch

import pandas as pd

from markethelm.alerts.market_snapshot import load_market_snapshot


def test_load_market_snapshot_reads_saved_prices():
    loader = MagicMock()
    loader.get_latest_date.return_value = "2026-06-09"
    loader.load_daily_data.return_value = pd.DataFrame(
        [
            {"symbol": "aapl", "close": "180.25"},
            {"symbol": "MSFT", "close": 420.0},
        ]
    )

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
    ):
        last_date, prices, stocks = load_market_snapshot(fetch_missing_quotes=False)

    assert last_date == "2026-06-09"
    assert prices == {"AAPL": 180.25, "MSFT": 420.0}
    assert stocks == [
        {"symbol": "AAPL", "close": 180.25},
        {"symbol": "MSFT", "close": 420.0},
    ]


def test_load_market_snapshot_backfills_watch_quotes_when_saved_data_missing():
    loader = MagicMock()
    loader.get_latest_date.return_value = "2026-06-09"
    loader.load_daily_data.side_effect = ValueError("No daily data files found")

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            return_value=[{"symbol": "NVDA", "price": "900.50"}],
        ) as fetch_missing,
    ):
        last_date, prices, stocks = load_market_snapshot(["nvda"])

    assert last_date == "2026-06-09"
    assert prices == {"NVDA": 900.5}
    assert stocks == [{"symbol": "NVDA", "price": "900.50"}]
    fetch_missing.assert_called_once_with([], ["NVDA"])


def test_load_market_snapshot_soft_fails_loader_oserror():
    """Unreadable storage must not crash alert checks; fall back to live quotes."""
    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch(
            "markethelm.dashboard.services.data_loader.get_data_loader",
            side_effect=OSError("permission denied"),
        ),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            return_value=[{"symbol": "AAPL", "close": 190.0}],
        ) as fetch_missing,
    ):
        last_date, prices, stocks = load_market_snapshot(["aapl"])

    assert last_date is None
    assert prices == {"AAPL": 190.0}
    assert stocks == [{"symbol": "AAPL", "close": 190.0}]
    fetch_missing.assert_called_once_with([], ["AAPL"])


def test_load_market_snapshot_soft_fails_latest_date_runtime_error():
    loader = MagicMock()
    loader.get_latest_date.side_effect = RuntimeError("catalog corrupt")

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            return_value=[],
        ) as fetch_missing,
    ):
        last_date, prices, stocks = load_market_snapshot(["MSFT"], fetch_missing_quotes=True)

    assert last_date is None
    assert prices == {}
    assert stocks == []
    fetch_missing.assert_called_once_with([], ["MSFT"])


def test_load_market_snapshot_skips_non_finite_prices_in_map():
    """Non-finite closes must not enter the snapshot price map for alert jobs."""
    loader = MagicMock()
    loader.get_latest_date.return_value = "2026-06-09"
    loader.load_daily_data.return_value = pd.DataFrame([{"symbol": "AAPL", "close": 180.0}])

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            return_value=[
                {"symbol": "AAPL", "close": 180.0},
                # Real tickers: NAN/INF are invalid ticker sentinels.
                {"symbol": "MSFT", "close": float("nan")},
                {"symbol": "TSLA", "price": float("inf")},
            ],
        ),
    ):
        last_date, prices, stocks = load_market_snapshot(["MSFT", "TSLA"])

    assert last_date == "2026-06-09"
    assert prices == {"AAPL": 180.0}
    assert len(stocks) == 3


def test_load_market_snapshot_normalizes_padded_watch_symbols():
    """Watch list whitespace must strip so padded symbols match saved AAPL rows."""
    loader = MagicMock()
    loader.get_latest_date.return_value = "2026-06-09"
    loader.load_daily_data.return_value = pd.DataFrame([{"symbol": "AAPL", "close": 180.0}])

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            side_effect=lambda stocks, symbols: stocks,
        ) as fetch_missing,
    ):
        last_date, prices, stocks = load_market_snapshot(
            [" AAPL ", "  ", float("nan"), "nvda", "NVDA"]
        )

    assert last_date == "2026-06-09"
    assert prices == {"AAPL": 180.0}
    # Normalized/deduped watches only; blank and NaN sentinels never reach the fetch helper.
    fetch_missing.assert_called_once_with(
        [{"symbol": "AAPL", "close": 180.0}],
        ["AAPL", "NVDA"],
    )


def test_load_market_snapshot_skips_blank_symbols_and_non_numeric_closes():
    loader = MagicMock()
    loader.get_latest_date.return_value = "2026-06-09"
    loader.load_daily_data.side_effect = ValueError("No daily data files found")

    mixed_rows = [
        {"symbol": "", "close": 10.0},
        {"symbol": "AAPL", "close": None},
        {"symbol": "MSFT", "price": "n/a"},
        {"symbol": "googl", "price": "175.5"},
    ]

    with (
        patch("markethelm.alerts.market_snapshot._load_env"),
        patch("markethelm.dashboard.services.data_loader.get_data_loader", return_value=loader),
        patch(
            "markethelm.alerts.market_snapshot._fetch_missing_watch_quotes",
            return_value=mixed_rows,
        ) as fetch_missing,
    ):
        last_date, prices, stocks = load_market_snapshot(["", "  ", "googl"])

    assert last_date == "2026-06-09"
    assert prices == {"GOOGL": 175.5}
    assert stocks == mixed_rows
    # Blank / whitespace watch symbols are dropped before quote backfill.
    fetch_missing.assert_called_once_with([], ["GOOGL"])
