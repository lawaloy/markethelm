"""SQLite database connection and schema for multi-user mode."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

import markethelm.storage.alert_watches as alert_watches
from markethelm.alerts.alert_paths import user_config_dir
from markethelm.core.logger import get_logger
from markethelm.storage.forecast_schema import schema_statements as forecast_schema_statements

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError as exc:
    psycopg = None
    dict_row = None
    _psycopg_import_error = exc
else:
    _psycopg_import_error = None

logger = get_logger(__name__)


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


class MigrationError(RuntimeError):
    """Raised when the configured database cannot be migrated safely."""


_MIGRATIONS = (
    Migration(
        version=1,
        name="initial_multi_user_schema",
        statements=(
            """CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
)""",
            """CREATE TABLE IF NOT EXISTS user_alert_configs (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
)""",
            """CREATE TABLE IF NOT EXISTS alert_watches (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alert_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    condition_type TEXT NOT NULL,
    symbol TEXT,
    operator TEXT,
    threshold REAL,
    alert_json TEXT NOT NULL,
    defaults_json TEXT NOT NULL DEFAULT '{}',
    cooldown_minutes INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, alert_id)
)""",
            """CREATE INDEX IF NOT EXISTS idx_alert_watches_symbol_enabled
    ON alert_watches(symbol, enabled)""",
            """CREATE TABLE IF NOT EXISTS alert_trigger_state (
    user_id TEXT NOT NULL,
    alert_id TEXT NOT NULL,
    last_triggered_at TEXT NOT NULL,
    PRIMARY KEY (user_id, alert_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
)""",
            """CREATE TABLE IF NOT EXISTS alert_delivery_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    alert_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    success INTEGER NOT NULL,
    test INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    timestamp TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
)""",
            """CREATE INDEX IF NOT EXISTS idx_alert_delivery_log_user_ts
    ON alert_delivery_log(user_id, timestamp DESC)""",
            """CREATE TABLE IF NOT EXISTS alert_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    run_after TEXT NOT NULL,
    locked_at TEXT,
    locked_by TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)""",
            """CREATE INDEX IF NOT EXISTS idx_alert_jobs_poll
    ON alert_jobs(status, run_after, id)""",
        ),
    ),
    Migration(
        version=2,
        name="api_rate_limits",
        statements=(
            """CREATE TABLE IF NOT EXISTS api_rate_limits (
    bucket_key TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    request_count INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (bucket_key, window_start)
)""",
            """CREATE INDEX IF NOT EXISTS idx_api_rate_limits_expiry
    ON api_rate_limits(expires_at)""",
        ),
    ),
    Migration(
        version=3,
        name="account_verification_and_password_reset",
        statements=(
            "ALTER TABLE users ADD COLUMN email_verified_at TEXT",
            """CREATE TABLE IF NOT EXISTS account_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL
)""",
            """CREATE INDEX IF NOT EXISTS idx_account_tokens_user_purpose
    ON account_tokens(user_id, purpose, expires_at)""",
        ),
    ),
    Migration(
        version=4,
        name="worker_heartbeats",
        statements=(
            """CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
)""",
            """CREATE INDEX IF NOT EXISTS idx_worker_heartbeats_seen
    ON worker_heartbeats(last_seen_at)""",
        ),
    ),
    Migration(
        version=5,
        name="session_revocation",
        statements=("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1",),
    ),
    Migration(
        version=6,
        name="market_bars",
        statements=(
            """CREATE TABLE IF NOT EXISTS market_bars (
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    name TEXT,
    open REAL,
    high REAL,
    low REAL,
    close REAL NOT NULL,
    volume REAL,
    previous_close REAL,
    change REAL,
    change_percent REAL,
    market_cap REAL,
    exchange TEXT,
    index_name TEXT,
    quote_timestamp TEXT,
    outcome_session TEXT,
    outcome_close REAL,
    outcome_final INTEGER,
    source TEXT NOT NULL DEFAULT 'fetch',
    written_at TEXT NOT NULL,
    PRIMARY KEY (trade_date, symbol)
)""",
            """CREATE INDEX IF NOT EXISTS idx_market_bars_symbol_date
    ON market_bars(symbol, trade_date DESC)""",
            """CREATE INDEX IF NOT EXISTS idx_market_bars_date
    ON market_bars(trade_date DESC)""",
        ),
    ),
    Migration(
        version=7,
        name="projections_and_summaries",
        statements=(
            """CREATE TABLE IF NOT EXISTS projections (
    run_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    name TEXT,
    current_price REAL,
    target_low REAL,
    target_mid REAL,
    target_high REAL,
    expected_change_percent REAL,
    recommendation TEXT,
    confidence REAL,
    trend TEXT,
    momentum_score REAL,
    volatility_score REAL,
    risk_level TEXT,
    reason TEXT,
    projection_date TEXT,
    projection_horizon_sessions INTEGER,
    projection_calendar TEXT,
    generated_at TEXT,
    source TEXT NOT NULL DEFAULT 'tracker',
    written_at TEXT NOT NULL,
    PRIMARY KEY (run_date, symbol)
)""",
            """CREATE INDEX IF NOT EXISTS idx_projections_symbol_date
    ON projections(symbol, run_date DESC)""",
            """CREATE INDEX IF NOT EXISTS idx_projections_date
    ON projections(run_date DESC)""",
            """CREATE TABLE IF NOT EXISTS daily_summaries (
    summary_date TEXT NOT NULL PRIMARY KEY,
    ai_summary TEXT,
    analysis_json TEXT NOT NULL DEFAULT '{}',
    exchange_comparison_json TEXT NOT NULL DEFAULT '{}',
    projection_summary_json TEXT NOT NULL DEFAULT '{}',
    payload_json TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'tracker',
    written_at TEXT NOT NULL
)""",
            """CREATE INDEX IF NOT EXISTS idx_daily_summaries_date
    ON daily_summaries(summary_date DESC)""",
        ),
    ),
    Migration(
        version=8,
        name="scheduled_market_collection",
        statements=(
            """CREATE TABLE market_refresh_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner TEXT,
    status TEXT NOT NULL,
    target_session TEXT,
    started_at TEXT,
    finished_at TEXT,
    lease_until TEXT,
    retry_after TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_success_session TEXT,
    last_success_at TEXT,
    success_started_at TEXT,
    quote_count INTEGER NOT NULL DEFAULT 0,
    error_code TEXT
)""",
            "CREATE INDEX idx_market_bars_written ON market_bars(written_at)",
        ),
    ),
    Migration(
        version=9,
        name="immutable_forward_forecasts",
        statements=forecast_schema_statements(),
    ),
    Migration(
        version=10,
        name="paper_trading_accounts_and_decisions",
        statements=(
            """CREATE TABLE paper_accounts (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    cash TEXT NOT NULL DEFAULT '0',
    reserved_cash TEXT NOT NULL DEFAULT '0',
    gross_exposure TEXT NOT NULL DEFAULT '0',
    realized_loss_today TEXT NOT NULL DEFAULT '0',
    portfolio_verified_at TEXT,
    trading_enabled INTEGER NOT NULL DEFAULT 0,
    kill_switch INTEGER NOT NULL DEFAULT 1,
    max_order_notional TEXT NOT NULL DEFAULT '100',
    max_position_notional TEXT NOT NULL DEFAULT '500',
    max_total_exposure TEXT NOT NULL DEFAULT '1000',
    max_daily_loss TEXT NOT NULL DEFAULT '100',
    max_data_age_seconds INTEGER NOT NULL DEFAULT 30
)""",
            """CREATE TABLE paper_positions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    quantity TEXT NOT NULL,
    PRIMARY KEY (user_id, symbol)
)""",
            """CREATE TABLE paper_risk_decisions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_id TEXT NOT NULL,
    input_json TEXT NOT NULL,
    approved INTEGER NOT NULL,
    reasons_json TEXT NOT NULL,
    notional TEXT,
    evaluated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, proposal_id)
)""",
            """CREATE INDEX idx_paper_risk_decisions_user_time
    ON paper_risk_decisions(user_id, evaluated_at DESC)""",
        ),
    ),
    Migration(
        version=11,
        name="terms_acceptance",
        # Existing accounts keep NULL: they never accepted these documents, and a
        # backfilled timestamp would claim consent that was not given.
        statements=(
            "ALTER TABLE users ADD COLUMN terms_accepted_at TEXT",
            "ALTER TABLE users ADD COLUMN terms_version TEXT",
        ),
    ),
    Migration(
        version=12,
        name="user_onboarding",
        statements=(
            """CREATE TABLE user_onboarding (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    dismissed_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL
)""",
        ),
    ),
    Migration(
        version=13,
        name="paper_orders_and_fills",
        statements=(
            "ALTER TABLE paper_accounts ADD COLUMN starting_cash TEXT",
            "ALTER TABLE paper_accounts ADD COLUMN loss_session TEXT",
            "ALTER TABLE paper_positions ADD COLUMN average_cost TEXT",
            "ALTER TABLE paper_positions ADD COLUMN mark_price TEXT",
            "ALTER TABLE paper_positions ADD COLUMN mark_at TEXT",
            """CREATE TABLE paper_orders (
    order_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity TEXT NOT NULL,
    reference_price TEXT NOT NULL,
    quote_at TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    placed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status = 'filled'),
    UNIQUE (user_id, proposal_id),
    UNIQUE (user_id, order_id),
    FOREIGN KEY (user_id, proposal_id)
        REFERENCES paper_risk_decisions(user_id, proposal_id)
)""",
            """CREATE TABLE paper_fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    order_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity TEXT NOT NULL,
    price TEXT NOT NULL,
    marks_json TEXT NOT NULL,
    realized_pnl TEXT NOT NULL,
    filled_at TEXT NOT NULL,
    UNIQUE (user_id, order_id),
    FOREIGN KEY (user_id, order_id) REFERENCES paper_orders(user_id, order_id) ON DELETE CASCADE
)""",
            """CREATE INDEX idx_paper_orders_user_time
    ON paper_orders(user_id, placed_at DESC)""",
            """CREATE INDEX idx_paper_fills_user_time
    ON paper_fills(user_id, filled_at DESC)""",
        ),
    ),
    Migration(
        version=14,
        name="paper_decision_cycles",
        statements=(
            """CREATE TABLE paper_decision_cycles (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cycle_id TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    input_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
    outcome_json TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY (user_id, cycle_id)
)""",
            """CREATE INDEX idx_paper_decision_cycles_user_time
    ON paper_decision_cycles(user_id, created_at DESC)""",
        ),
    ),
    Migration(
        version=15,
        name="paper_quote_batches",
        statements=(
            """CREATE TABLE paper_quote_batches (
    batch_id TEXT PRIMARY KEY,
    as_of TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    observations_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
)""",
            """CREATE INDEX idx_paper_quote_batches_time
    ON paper_quote_batches(as_of, batch_id)""",
        ),
    ),
)

LATEST_SCHEMA_VERSION = _MIGRATIONS[-1].version

# SQLite BEGIN IMMEDIATE takes a reserved lock for the whole database. Postgres
# autobegins a transaction, so RMW sections that issue BEGIN IMMEDIATE must take
# this transaction-scoped advisory lock instead of a no-op SELECT. Same key as
# apply_migrations so schema changes cannot interleave with those writers.
POSTGRES_WRITE_MUTEX_KEY = 1296387149

_MIGRATION_TABLE = """CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
)"""


def database_enabled() -> bool:
    return bool((os.environ.get("MARKETHELM_DATABASE_URL") or "").strip())


def database_backend() -> str:
    """Return the configured storage backend name."""
    raw = (os.environ.get("MARKETHELM_DATABASE_URL") or "").strip()
    if not raw:
        raise RuntimeError("MARKETHELM_DATABASE_URL is not set")
    scheme = urlparse(raw).scheme.lower()
    if scheme == "sqlite":
        return "sqlite"
    if scheme in {"postgres", "postgresql"}:
        return "postgresql"
    raise ValueError(
        f"Unsupported database URL scheme {scheme!r}. " "Use sqlite:///... or postgresql://..."
    )


def resolve_database_path() -> Path:
    """Resolve SQLite file path from MARKETHELM_DATABASE_URL (sqlite:///...)."""
    raw = (os.environ.get("MARKETHELM_DATABASE_URL") or "").strip()
    if not raw:
        raise RuntimeError("MARKETHELM_DATABASE_URL is not set")
    parsed = urlparse(raw)
    if parsed.scheme != "sqlite":
        raise ValueError(
            f"Expected a sqlite URL (got {parsed.scheme!r}). "
            "Use resolve_database_path() only for SQLite connections."
        )
    # sqlite://host/path silently ignored host before and wrote a local file —
    # fail closed so misconfigured hosted URLs cannot point at the wrong DB.
    if parsed.netloc:
        raise ValueError(
            f"SQLite URL must be a local file path without a host "
            f"(got netloc {parsed.netloc!r}). "
            "Use sqlite:////absolute/path/to/markethelm.db"
        )
    if parsed.path:
        # sqlite:///C:/path or sqlite:////var/lib/db
        path = parsed.path
        if os.name == "nt" and path.startswith("/") and len(path) > 2 and path[2] == ":":
            path = path[1:]
        return Path(path)
    raise ValueError(f"Invalid SQLite URL: {raw!r}")


class _PostgresConnection:
    """Small DB-API compatibility layer for the existing SQLite-style queries."""

    backend = "postgresql"

    def __init__(self, connection: Any):
        self._connection = connection

    @staticmethod
    def _query(sql: str) -> str:
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            # Do not reduce this to SELECT 1. Callers use BEGIN IMMEDIATE as a
            # writer mutex (config RMW, trigger claims, job claims, rate-limit
            # upserts). A no-op leaves concurrent Postgres transactions free to
            # double-notify and clobber webhook secrets.
            return f"SELECT pg_advisory_xact_lock({POSTGRES_WRITE_MUTEX_KEY})"
        # Storage SQL uses DB-API qmark placeholders and contains no literal
        # question marks. Psycopg uses the format placeholder style.
        return sql.replace("?", "%s")

    def execute(self, sql: str, params: Any = None) -> Any:
        return self._connection.execute(self._query(sql), params or ())

    def executemany(self, sql: str, params: Any) -> Any:
        cursor = self._connection.cursor()
        return cursor.executemany(self._query(sql), params)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()


def _connect_sqlite() -> sqlite3.Connection:
    path = resolve_database_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # Unwritable / blocked parents must surface as a clear RuntimeError so
        # multi-user auth/alerts paths fail closed with an actionable message
        # instead of an opaque PermissionError from pathlib.
        raise RuntimeError(f"Cannot create database directory {path.parent}: {exc}") from exc
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _connect_postgresql() -> _PostgresConnection:
    if psycopg is None:
        raise RuntimeError(
            "PostgreSQL support requires Psycopg with a usable libpq implementation. "
            "Install libpq or psycopg[binary] on a supported platform."
        ) from _psycopg_import_error
    raw = (os.environ.get("MARKETHELM_DATABASE_URL") or "").strip()
    return _PostgresConnection(psycopg.connect(raw, row_factory=dict_row))


@contextmanager
def get_connection() -> Iterator[Any]:
    backend = database_backend()
    conn = _connect_sqlite() if backend == "sqlite" else _connect_postgresql()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migration_statements(backend: str, migration: Migration) -> tuple[str, ...]:
    if migration.version == 9 and backend == "postgresql":
        return forecast_schema_statements("postgresql")
    if backend == "sqlite":
        return migration.statements
    return tuple(
        statement.replace(" UNIQUE COLLATE NOCASE", " UNIQUE").replace(
            "INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY"
        )
        for statement in migration.statements
    )


def apply_migrations(conn: Any) -> None:
    """Apply pending schema migrations atomically and in version order."""
    versions = [migration.version for migration in _MIGRATIONS]
    if versions != list(range(1, LATEST_SCHEMA_VERSION + 1)):
        raise MigrationError("Database migrations must be contiguous and start at version 1")

    try:
        # Serialize startup migrations so concurrent application processes do
        # not both attempt to apply the same version. BEGIN IMMEDIATE is a
        # reserved lock on SQLite and the Postgres write mutex via _query().
        backend = getattr(conn, "backend", "sqlite")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(_MIGRATION_TABLE)
        applied_rows = conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        applied = {int(row["version"]) for row in applied_rows}
        unknown = applied.difference(versions)
        if unknown:
            found = ", ".join(str(version) for version in sorted(unknown))
            raise MigrationError(
                "Database schema is newer than this application or contains "
                f"unknown migration versions: {found}"
            )

        for migration in _MIGRATIONS:
            if migration.version in applied:
                continue
            for statement in _migration_statements(backend, migration):
                conn.execute(statement)
            conn.execute(
                """INSERT INTO schema_migrations (version, name, applied_at)
                   VALUES (?, ?, ?)""",
                (
                    migration.version,
                    migration.name,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except MigrationError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise MigrationError(f"Failed to apply database migrations: {exc}") from exc


def init_database() -> None:
    if not database_enabled():
        return
    with get_connection() as conn:
        apply_migrations(conn)
    _backfill_watches_from_configs()


def _backfill_watches_from_configs() -> None:

    # Snapshot+rewrite must share the writer mutex. A committed SELECT followed
    # by a later sync can restore stale watches over a save that already wrote
    # a newer config (pause/delete/retarget during worker init or login).
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT user_id, config_json FROM user_alert_configs",
        ).fetchall()
        for row in rows:
            try:
                config = json.loads(row["config_json"])
                alert_watches.sync_watches_from_config(row["user_id"], config, connection=conn)
            except (json.JSONDecodeError, alert_watches.InvalidAlertWatchConfig) as exc:
                logger.warning(
                    "Skipping invalid alert config during watch backfill for user %s: %s",
                    row["user_id"],
                    exc,
                )
                continue


def default_database_path() -> Path:
    """Default SQLite path when enabling multi-user locally without a URL."""
    return user_config_dir() / "markethelm.db"
