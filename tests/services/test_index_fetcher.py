"""Tests for index symbol caching, routing, and fallback behavior."""

import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from markethelm.services.index_fetcher import IndexFetcher


def test_get_index_symbols_routes_aliases_and_unknown(tmp_path, monkeypatch):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    monkeypatch.setattr(fetcher, "get_sp500_symbols", lambda: ["AAPL"])
    monkeypatch.setattr(fetcher, "get_nasdaq100_symbols", lambda: ["MSFT"])
    monkeypatch.setattr(fetcher, "get_dow30_symbols", lambda: ["IBM"])

    assert fetcher.get_index_symbols("SP500") == ["AAPL"]
    assert fetcher.get_index_symbols("nasdaq 100") == ["MSFT"]
    assert fetcher.get_index_symbols("DJIA") == ["IBM"]
    assert fetcher.get_index_symbols("Russell 2000") == []


def test_load_from_cache_returns_fresh_symbols_and_ignores_stale(tmp_path):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    cache_file = tmp_path / "SP_500_symbols.json"
    cache_file.write_text(
        json.dumps(
            {
                "date": datetime.now().isoformat(),
                "symbols": ["AAPL", "MSFT"],
            }
        )
    )

    assert fetcher._load_from_cache("S&P 500") == ["AAPL", "MSFT"]

    cache_file.write_text(
        json.dumps(
            {
                "date": (datetime.now() - timedelta(days=8)).isoformat(),
                "symbols": ["OLD"],
            }
        )
    )
    assert fetcher._load_from_cache("S&P 500") is None


def test_load_from_cache_normalizes_padded_dedupes_and_skips_sentinels(tmp_path):
    """Dirty cache rows must not leak padded/duplicate/fake NAN tickers into fetches."""
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    cache_file = tmp_path / "SP_500_symbols.json"
    cache_file.write_text(
        json.dumps(
            {
                "date": datetime.now().isoformat(),
                "symbols": [" aapl ", "AAPL", "msft", None, "NAN", "  ", "GOOG"],
            }
        )
    )

    assert fetcher._load_from_cache("S&P 500") == ["AAPL", "MSFT", "GOOG"]


def test_load_from_cache_keeps_class_share_tickers(tmp_path):
    """Cached BRK.B / BF-B must survive normalize — they are real S&P names."""
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    cache_file = tmp_path / "SP_500_symbols.json"
    cache_file.write_text(
        json.dumps(
            {
                "date": datetime.now().isoformat(),
                "symbols": ["BRK.B", " bf-b ", "AAPL"],
            }
        )
    )

    assert fetcher._load_from_cache("S&P 500") == ["BRK.B", "BF-B", "AAPL"]


def test_get_sp500_symbols_normalizes_package_symbols_before_cache(tmp_path):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()
    # Need >400 after normalize/dedupe for the sanity gate.
    package.get_stocks_by_index.return_value = [{"symbol": f"s{i}"} for i in range(401)] + [
        {"symbol": " S0 "},
        {"symbol": None},
        {"symbol": "NAN"},
    ]
    fetcher.package_available = True
    fetcher.ticker_symbols = package

    symbols = fetcher.get_sp500_symbols()

    assert len(symbols) == 401
    assert symbols[0] == "S0"
    assert "NAN" not in symbols
    cached = json.loads((tmp_path / "SP_500_symbols.json").read_text())
    assert cached["symbols"] == symbols
    assert cached["symbols"][0] == "S0"


def test_get_sp500_symbols_uses_cache_before_package(tmp_path, monkeypatch):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()
    fetcher.package_available = True
    fetcher.ticker_symbols = package
    monkeypatch.setattr(fetcher, "_load_from_cache", lambda _name: ["CACHED"])

    assert fetcher.get_sp500_symbols() == ["CACHED"]
    package.get_stocks_by_index.assert_not_called()


def test_get_sp500_symbols_falls_back_when_package_unavailable(tmp_path):
    """Package/cache misses must return the static fallback, not crash."""
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    fetcher.package_available = False
    fetcher.ticker_symbols = None

    symbols = fetcher.get_sp500_symbols()

    assert symbols == fetcher._get_minimal_fallback("S&P 500")
    assert "AAPL" in symbols
    assert "BRK.B" in symbols


def test_get_sp500_symbols_falls_back_when_package_returns_too_few(tmp_path):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()
    package.get_stocks_by_index.return_value = [{"symbol": "AAPL"}]
    fetcher.package_available = True
    fetcher.ticker_symbols = package

    symbols = fetcher.get_sp500_symbols()

    assert symbols == fetcher._get_minimal_fallback("S&P 500")
    assert not (tmp_path / "SP_500_symbols.json").exists()


def test_get_nasdaq100_symbols_uses_cache_then_fallback(tmp_path, monkeypatch):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    monkeypatch.setattr(fetcher, "_load_from_cache", lambda _name: ["MSFT", "AAPL"])
    assert fetcher.get_nasdaq100_symbols() == ["MSFT", "AAPL"]

    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    fetcher.package_available = False
    fetcher.ticker_symbols = None
    symbols = fetcher.get_nasdaq100_symbols()
    assert symbols == fetcher._get_minimal_fallback("NASDAQ-100")
    assert "NVDA" in symbols


def test_get_nasdaq100_symbols_falls_back_when_package_returns_too_few(tmp_path):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()
    package.get_stocks_by_index.return_value = [{"symbol": "MSFT"}]
    fetcher.package_available = True
    fetcher.ticker_symbols = package

    symbols = fetcher.get_nasdaq100_symbols()

    assert symbols == fetcher._get_minimal_fallback("NASDAQ-100")
    assert not (tmp_path / "NASDAQ_100_symbols.json").exists()


def test_get_dow30_symbols_tries_index_name_variants(tmp_path):
    """First variants may raise or return too few; a later name can still succeed."""
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()

    def _by_index(name: str):
        if name == "DOW JONES":
            raise RuntimeError("unknown index")
        if name == "Dow Jones":
            return [{"symbol": "IBM"}]  # too few (<30)
        return [{"symbol": f"D{i}"} for i in range(30)]

    package.get_stocks_by_index.side_effect = _by_index
    fetcher.package_available = True
    fetcher.ticker_symbols = package

    symbols = fetcher.get_dow30_symbols()

    assert len(symbols) == 30
    assert symbols[0] == "D0"
    cached = json.loads((tmp_path / "Dow_Jones_symbols.json").read_text())
    assert cached["symbols"] == symbols


def test_get_dow30_symbols_falls_back_when_all_variants_fail(tmp_path):
    fetcher = IndexFetcher(cache_dir=str(tmp_path))
    package = MagicMock()
    package.get_stocks_by_index.side_effect = RuntimeError("no dow")
    fetcher.package_available = True
    fetcher.ticker_symbols = package

    symbols = fetcher.get_dow30_symbols()

    assert symbols == fetcher._get_minimal_fallback("Dow Jones")
    assert "GS" in symbols
