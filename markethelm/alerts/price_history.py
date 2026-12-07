"""Load per-symbol close history for technical alert rules (RSI).

Two sources, tried in order:

1. ``provider_candles``: Finnhub ``stock/candle`` daily bars. Whether a Finnhub
   plan includes this endpoint is plan-dependent (third-party reports say the
   free tier does not; check your plan). When Finnhub answers 401/403 or an
   "access" error, provider candles are switched off for
   ``CANDLE_ACCESS_DENIED_BACKOFF_SECONDS`` and one WARNING explains why, so
   every tick does not spend rate-limit budget on a request that cannot work.
   ``MARKETHELM_PROVIDER_CANDLES=off`` skips the provider entirely.
2. ``market_bars``: closes MarketHelm saved itself (hosted DB or
   ``DATA_DIR/market_bars.sqlite``), one per collected session.

The chosen source is reported per symbol (``closes_by_symbol(..., sources=)``)
so alerts can say which history an RSI value came from. Legacy
``daily_data_*.csv`` snapshots are no longer read; import them with
``scripts/backfill_market_data.py`` first.
"""

from __future__ import annotations

import math
import os
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import markethelm.storage.market_bars as market_bars
from markethelm.core.logger import get_logger
from markethelm.core.paths import default_data_dir
from markethelm.services.api_client import FinnhubClient
from markethelm.utils.tickers import normalize_ticker

logger = get_logger(__name__)

# RSI(14) needs 15 closes; Wilder smoothing benefits from extra warm-up bars.
# ~90 calendar days covers holidays/weekends while staying within free-tier cost.
DEFAULT_PROVIDER_LOOKBACK_DAYS = 90
DEFAULT_PROVIDER_MIN_BARS = 15

SOURCE_PROVIDER_CANDLES = "provider_candles"
SOURCE_MARKET_BARS = "market_bars"
SOURCE_NONE = "none"
SOURCE_LABELS = {
    SOURCE_PROVIDER_CANDLES: "provider daily candles",
    SOURCE_MARKET_BARS: "saved daily bars",
    SOURCE_NONE: "no history",
}

PROVIDER_CANDLES_ENV = "MARKETHELM_PROVIDER_CANDLES"
_PROVIDER_CANDLES_OFF = {"off", "0", "false", "no", "disabled"}
CANDLE_ACCESS_DENIED_BACKOFF_SECONDS = 6 * 60 * 60

_candle_state_lock = threading.Lock()
_candle_access_denied_until = 0.0


def provider_candles_enabled() -> bool:
    """False when disabled by env or while a recent access denial is backing off."""
    mode = (os.getenv(PROVIDER_CANDLES_ENV) or "auto").strip().lower()
    if mode in _PROVIDER_CANDLES_OFF:
        return False
    with _candle_state_lock:
        return time.monotonic() >= _candle_access_denied_until


def reset_provider_candle_access() -> None:
    """Forget a recorded access denial (tests, or after a plan upgrade)."""
    global _candle_access_denied_until
    with _candle_state_lock:
        _candle_access_denied_until = 0.0


def _is_access_denied(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) in (401, 403):
        return True
    text = str(exc).lower()
    return "access" in text and any(
        phrase in text for phrase in ("don't have", "do not have", "denied", "not allowed")
    )


def _record_candle_access_denied(ticker: str, exc: BaseException) -> None:
    global _candle_access_denied_until
    with _candle_state_lock:
        already_denied = time.monotonic() < _candle_access_denied_until
        _candle_access_denied_until = time.monotonic() + CANDLE_ACCESS_DENIED_BACKOFF_SECONDS
    if not already_denied:
        logger.warning(
            "Finnhub denied stock/candle access (%s: %s). Your plan may not include "
            "daily candles; RSI uses saved market_bars closes for the next %d hours. "
            "Set %s=off to stop trying.",
            ticker,
            exc,
            CANDLE_ACCESS_DENIED_BACKOFF_SECONDS // 3600,
            PROVIDER_CANDLES_ENV,
        )


def resolve_market_data_dir(data_dir: Optional[str | Path] = None) -> Path:
    """Same resolution order as DataStorage: explicit path, else default_data_dir()."""
    if data_dir is not None:
        return Path(data_dir)
    return default_data_dir()


def _finite_close(raw) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def closes_from_candle_payload(payload: object) -> List[float]:
    """Extract chronological closes from a Finnhub-style candle response."""
    if not isinstance(payload, dict):
        return []
    status = str(payload.get("s") or "ok").lower()
    if status != "ok":
        return []
    raw_closes = payload.get("c")
    raw_times = payload.get("t")
    if not isinstance(raw_closes, list) or not raw_closes:
        return []

    if isinstance(raw_times, list) and len(raw_times) == len(raw_closes):
        paired: List[tuple[float, float]] = []
        for ts, close in zip(raw_times, raw_closes):
            value = _finite_close(close)
            if value is None:
                continue
            try:
                stamp = float(ts)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(stamp):
                continue
            paired.append((stamp, value))
        paired.sort(key=lambda item: item[0])
        return [value for _ts, value in paired]

    closes: List[float] = []
    for close in raw_closes:
        value = _finite_close(close)
        if value is not None:
            closes.append(value)
    return closes


def load_symbol_closes_from_provider(
    symbol: str,
    *,
    days: int = DEFAULT_PROVIDER_LOOKBACK_DAYS,
    client=None,
) -> List[float]:
    """Fetch daily closes from Finnhub candles. Empty list on any soft failure."""
    ticker = normalize_ticker(symbol)
    if not ticker or not provider_candles_enabled():
        return []
    try:
        lookback = int(days)
    except (TypeError, ValueError):
        lookback = DEFAULT_PROVIDER_LOOKBACK_DAYS
    if lookback < DEFAULT_PROVIDER_MIN_BARS:
        lookback = DEFAULT_PROVIDER_LOOKBACK_DAYS

    try:
        if client is None:
            client = FinnhubClient()
        payload = client.get_candle_data(ticker, resolution="D", days=lookback)
    except (OSError, ValueError) as exc:
        if _is_access_denied(exc):
            _record_candle_access_denied(ticker, exc)
        else:
            logger.info("Provider candle history unavailable for %s: %s", ticker, exc)
        return []

    closes = closes_from_candle_payload(payload)
    if len(closes) < DEFAULT_PROVIDER_MIN_BARS:
        logger.info(
            "Provider candle history for %s has only %d usable closes",
            ticker,
            len(closes),
        )
    return closes


def load_symbol_closes_from_market_bars(
    symbol: str,
    *,
    data_dir: Optional[str | Path] = None,
    max_dates: int = 120,
) -> List[float]:
    """
    Chronological closes for ``symbol`` from durable ``market_bars``.

    Uses the hosted app database when ``MARKETHELM_DATABASE_URL`` is set,
    otherwise the sidecar at ``DATA_DIR/market_bars.sqlite``. Returns an empty
    list on any soft failure so RSI evaluation can degrade gracefully.
    """
    ticker = normalize_ticker(symbol)
    if not ticker:
        return []
    try:
        limit_n = int(max_dates)
    except (TypeError, ValueError):
        limit_n = 120
    if limit_n <= 0:
        return []

    root = resolve_market_data_dir(data_dir)
    try:
        with market_bars.market_bars_connection(data_dir=root) as conn:
            market_bars.ensure_market_bars_schema(conn)
            rows = conn.execute(
                """
                SELECT close
                FROM market_bars
                WHERE symbol = ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                (ticker, limit_n),
            ).fetchall()
    except Exception as exc:
        logger.info("market_bars close history unavailable for %s: %s", ticker, exc)
        return []

    closes: List[float] = []
    for row in reversed(rows):
        raw = row["close"] if not isinstance(row, (tuple, list)) else row[0]
        value = _finite_close(raw)
        if value is not None:
            closes.append(value)
    return closes


def load_symbol_closes_from_local(
    symbol: str,
    *,
    data_dir: Optional[str | Path] = None,
    max_files: int = 120,
) -> List[float]:
    """Closes from durable ``market_bars`` (empty list when none are saved)."""
    return load_symbol_closes_from_market_bars(symbol, data_dir=data_dir, max_dates=max_files)


def load_symbol_closes_with_source(
    symbol: str,
    *,
    data_dir: Optional[str | Path] = None,
    max_files: int = 120,
    prefer_provider: bool = True,
    client=None,
) -> Tuple[List[float], str]:
    """
    Chronological closes for technical rules plus the source they came from.

    Tries provider candles first (when ``prefer_provider`` and not disabled or
    backing off), then durable ``market_bars``. The source is one of
    ``SOURCE_PROVIDER_CANDLES``, ``SOURCE_MARKET_BARS`` or ``SOURCE_NONE``.
    """
    if prefer_provider and provider_candles_enabled():
        provider_closes = load_symbol_closes_from_provider(symbol, client=client)
        if len(provider_closes) >= DEFAULT_PROVIDER_MIN_BARS:
            return provider_closes, SOURCE_PROVIDER_CANDLES
        if provider_closes:
            # Partial provider series — still prefer it when longer than local.
            local_closes = load_symbol_closes_from_local(
                symbol, data_dir=data_dir, max_files=max_files
            )
            if len(provider_closes) >= len(local_closes):
                return provider_closes, SOURCE_PROVIDER_CANDLES
            return local_closes, SOURCE_MARKET_BARS

    local_closes = load_symbol_closes_from_local(symbol, data_dir=data_dir, max_files=max_files)
    if not local_closes:
        logger.warning(
            "No close history for %s: provider candles and market_bars are both empty; "
            "RSI rules for this symbol cannot trigger until quotes are fetched.",
            symbol,
        )
        return [], SOURCE_NONE
    logger.debug("RSI history for %s from market_bars (%d closes)", symbol, len(local_closes))
    return local_closes, SOURCE_MARKET_BARS


def load_symbol_closes(
    symbol: str,
    *,
    data_dir: Optional[str | Path] = None,
    max_files: int = 120,
    prefer_provider: bool = True,
    client=None,
) -> List[float]:
    """Chronological closes for technical rules (see ``load_symbol_closes_with_source``)."""
    closes, _source = load_symbol_closes_with_source(
        symbol,
        data_dir=data_dir,
        max_files=max_files,
        prefer_provider=prefer_provider,
        client=client,
    )
    return closes


def merge_latest_close(
    closes: Sequence[float],
    latest: Optional[float],
) -> List[float]:
    """
    Append or replace the final close with a live/snapshot quote.

    Keeps RSI evaluation aligned with the price used for price_threshold rules
    on the same tick without inventing a new session file.
    """
    series = [float(value) for value in closes]
    if latest is None:
        return series
    try:
        value = float(latest)
    except (TypeError, ValueError):
        return series
    if not math.isfinite(value):
        return series
    if series and series[-1] == value:
        return series
    if series:
        # Same trading session: replace last bar with the fresher quote.
        return [*series[:-1], value]
    return [value]


def closes_by_symbol(
    symbols: Iterable[str],
    stocks: Sequence[dict],
    *,
    data_dir: Optional[str | Path] = None,
    prefer_provider: bool = True,
    client=None,
    sources: Optional[Dict[str, str]] = None,
) -> Dict[str, List[float]]:
    """Load history with one shared provider client and overlay snapshot closes.

    When ``sources`` is a dict it is filled with each symbol's history source.
    """
    latest_by_symbol: Dict[str, float] = {}
    for stock in stocks:
        if not isinstance(stock, dict):
            continue
        ticker = normalize_ticker(stock.get("symbol"))
        if not ticker:
            continue
        close = _finite_close(stock.get("close", stock.get("price")))
        if close is not None:
            latest_by_symbol[ticker] = close

    result: Dict[str, List[float]] = {}
    for raw_symbol in symbols:
        ticker = normalize_ticker(raw_symbol)
        if not ticker or ticker in result:
            continue
        if prefer_provider and not provider_candles_enabled():
            prefer_provider = False
        if prefer_provider and client is None:
            try:
                client = FinnhubClient()
            except (OSError, ValueError) as exc:
                logger.info("Provider candle history unavailable: %s", exc)
                prefer_provider = False
        history, source = load_symbol_closes_with_source(
            ticker,
            data_dir=data_dir,
            prefer_provider=prefer_provider,
            client=client,
        )
        result[ticker] = merge_latest_close(history, latest_by_symbol.get(ticker))
        if sources is not None:
            sources[ticker] = source
    return result


def history_source_labels(sources: Dict[str, str], symbols: Iterable[str]) -> Dict[str, str]:
    """Human-readable history source for each triggered symbol that has one."""
    labels: Dict[str, str] = {}
    for symbol in symbols:
        ticker = normalize_ticker(symbol)
        source = sources.get(ticker) if ticker else None
        if source:
            labels[ticker] = SOURCE_LABELS.get(source, source)
    return labels
