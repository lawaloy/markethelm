"""Persist provider-independent quote batches and replay observation-only decisions.

The caller supplies stable batch IDs and a versioned strategy callback. Replay
records decision evidence but never changes a paper portfolio.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from markethelm.storage.database import get_connection
from markethelm.workflows.paper_decision import (
    PaperCycleResult,
    QuoteObservation,
    StrategyIntent,
    canonical_quote_payload,
    run_paper_cycle,
)


class QuoteBatchConflict(ValueError):
    """A batch ID was reused with different quote observations."""


class QuoteReplayLimitExceeded(ValueError):
    """The selected window contains more batches than the requested limit."""


@dataclass(frozen=True)
class QuoteBatch:
    batch_id: str
    as_of: datetime
    observations: tuple[QuoteObservation, ...]
    input_hash: str


def _identifier(value: str, name: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{name} must be nonempty and at most {maximum} characters")
    return value.strip()


def _utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _from_row(row: Mapping[str, str]) -> QuoteBatch:
    observations = tuple(
        QuoteObservation(
            symbol=quote["symbol"],
            price=Decimal(quote["price"]),
            observed_at=datetime.fromisoformat(quote["observed_at"]),
            source=quote["source"],
            source_event_id=quote["source_event_id"],
        )
        for quote in json.loads(row["observations_json"])
    )
    return QuoteBatch(
        batch_id=row["batch_id"],
        as_of=datetime.fromisoformat(row["as_of"]),
        observations=observations,
        input_hash=row["input_hash"],
    )


def record_quote_batch(
    batch_id: str, observations: Sequence[QuoteObservation], *, now: datetime | None = None
) -> QuoteBatch:
    """Save one timestamped quote snapshot; exact retries return the original batch."""
    batch_id = _identifier(batch_id, "batch_id", 128)
    recorded_at = _utc(now or datetime.now(timezone.utc), "now")
    payload = canonical_quote_payload(observations)
    observations_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    input_hash = hashlib.sha256(observations_json.encode("utf-8")).hexdigest()
    as_of = max(quote["observed_at"] for quote in payload)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM paper_quote_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO paper_quote_batches
                   (batch_id, as_of, input_hash, observations_json, recorded_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (batch_id, as_of, input_hash, observations_json, recorded_at.isoformat()),
            )
        elif (
            row["input_hash"] != input_hash
            or row["observations_json"] != observations_json
            or row["as_of"] != as_of
        ):
            raise QuoteBatchConflict("Batch ID was already used with different observations")
    return _from_row(
        {
            "batch_id": batch_id,
            "as_of": as_of,
            "observations_json": observations_json,
            "input_hash": input_hash,
        }
    )


def list_quote_batches(
    *, start: datetime | None = None, end: datetime | None = None, limit: int = 1000
) -> tuple[QuoteBatch, ...]:
    """Read a bounded quote sequence in stable event-time and ID order."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    start_at = _utc(start, "start") if start is not None else None
    end_at = _utc(end, "end") if end is not None else None
    if start_at is not None and end_at is not None and end_at < start_at:
        raise ValueError("end must be on or after start")
    clauses = []
    params: list[str | int] = []
    if start_at is not None:
        clauses.append("as_of >= ?")
        params.append(start_at.isoformat())
    if end_at is not None:
        clauses.append("as_of <= ?")
        params.append(end_at.isoformat())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(limit + 1)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM paper_quote_batches" + where + " ORDER BY as_of, batch_id LIMIT ?",
            tuple(params),
        ).fetchall()
    if len(rows) > limit:
        raise QuoteReplayLimitExceeded("Quote window exceeds the requested batch limit")
    return tuple(_from_row(row) for row in rows)


def replay_quote_batches(
    user_id: str,
    strategy_version: str,
    strategy: Callable[[QuoteBatch], StrategyIntent | None],
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 1000,
) -> tuple[PaperCycleResult, ...]:
    """Run a versioned strategy over saved quotes without simulated fills."""
    strategy_version = _identifier(strategy_version, "strategy_version", 100)
    if not callable(strategy):
        raise ValueError("strategy must be callable")
    batches = list_quote_batches(start=start, end=end, limit=limit)
    results = []
    for batch in batches:
        key = f"{strategy_version}\0{batch.batch_id}"
        cycle_id = "replay:" + hashlib.sha256(key.encode("utf-8")).hexdigest()
        results.append(
            run_paper_cycle(
                user_id,
                cycle_id,
                strategy_version,
                batch.observations,
                strategy(batch),
                now=batch.as_of,
            )
        )
    return tuple(results)
