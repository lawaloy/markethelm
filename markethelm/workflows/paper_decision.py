"""Provider-independent, account-scoped paper decision cycles.

Trusted backend code supplies versioned strategy output and timestamped quotes.
The default mode records evidence without placing even a simulated order.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import pandas as pd

from markethelm.analysis.market_calendar import get_market_calendar
from markethelm.storage.database import get_connection
from markethelm.storage.paper_execution import execute_paper_order
from markethelm.storage.paper_trading import DuplicateProposal, PaperAccountNotFound
from markethelm.trading.risk import TradeProposal
from markethelm.utils.tickers import normalize_ticker


class PaperCycleConflict(ValueError):
    """The same account/cycle ID was reused for different inputs or outcomes."""


@dataclass(frozen=True)
class QuoteObservation:
    symbol: str
    price: Decimal
    observed_at: datetime
    source: str
    source_event_id: str


@dataclass(frozen=True)
class StrategyIntent:
    symbol: str
    side: str
    quantity: Decimal
    reason: str
    uncertainty_note: str
    evidence: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PaperCycleResult:
    cycle_id: str
    status: str
    order_id: str | None = None
    approved: bool | None = None
    reasons: tuple[str, ...] = ()


def _text(value: Any, name: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{name} must be nonempty and at most {maximum} characters")
    return value.strip()


def _positive(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive finite number")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive finite number") from exc
    if (
        not amount.is_finite()
        or amount <= 0
        or not -12 <= amount.adjusted() <= 20
        or len(amount.as_tuple().digits) > 28
    ):
        raise ValueError(f"{name} must be a positive finite number")
    return amount


def _decimal_text(value: Any, name: str) -> str:
    return format(_positive(value, name).normalize(), "f")


def _aware(value: Any, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _input_json(
    cycle_id: str,
    strategy_version: str,
    observations: Sequence[QuoteObservation],
    intent: StrategyIntent | None,
    mode: str,
) -> str:
    cycle_id = _text(cycle_id, "cycle_id", 128)
    strategy_version = _text(strategy_version, "strategy_version", 100)
    if mode not in {"observe", "paper"}:
        raise ValueError("mode must be observe or paper")
    quotes = canonical_quote_payload(observations)
    quote_symbols = {quote["symbol"] for quote in quotes}
    intent_data = None
    if intent is not None:
        if not isinstance(intent, StrategyIntent):
            raise ValueError("invalid strategy intent")
        symbol = normalize_ticker(intent.symbol)
        if symbol is None or symbol != intent.symbol or symbol not in quote_symbols:
            raise ValueError("intent symbol must have a quote in the cycle")
        if intent.side not in {"BUY", "SELL"}:
            raise ValueError("intent side must be BUY or SELL")
        if not isinstance(intent.evidence, Mapping) or len(intent.evidence) > 20:
            raise ValueError("evidence must contain at most 20 entries")
        evidence: dict[str, str] = {}
        for key, value in intent.evidence.items():
            evidence[_text(key, "evidence key", 100)] = _text(value, "evidence value", 1000)
        if len(evidence) != len(intent.evidence):
            raise ValueError("evidence keys must be unique")
        intent_data = {
            "symbol": symbol,
            "side": intent.side,
            "quantity": _decimal_text(intent.quantity, "quantity"),
            "reason": _text(intent.reason, "reason", 500),
            "uncertainty_note": _text(intent.uncertainty_note, "uncertainty_note", 200),
            "evidence": evidence,
        }
    return json.dumps(
        {
            "cycle_id": cycle_id,
            "strategy_version": strategy_version,
            "mode": mode,
            "observations": quotes,
            "intent": intent_data,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def canonical_quote_payload(observations: Sequence[QuoteObservation]) -> list[dict[str, str]]:
    """Validate and sort a quote snapshot for durable storage and decision cycles."""
    if not isinstance(observations, (list, tuple)) or not 1 <= len(observations) <= 100:
        raise ValueError("observations must contain 1 to 100 quotes")
    quotes: dict[str, dict[str, str]] = {}
    for observation in observations:
        if not isinstance(observation, QuoteObservation):
            raise ValueError("invalid quote observation")
        symbol = normalize_ticker(observation.symbol)
        if symbol is None or symbol != observation.symbol or symbol in quotes:
            raise ValueError("quote symbols must be unique normalized tickers")
        quotes[symbol] = {
            "symbol": symbol,
            "price": _decimal_text(observation.price, "quote price"),
            "observed_at": _aware(observation.observed_at, "observed_at").isoformat(),
            "source": _text(observation.source, "source", 100),
            "source_event_id": _text(observation.source_event_id, "source_event_id", 200),
        }
    return [quotes[symbol] for symbol in sorted(quotes)]


def _result(cycle_id: str, raw: str) -> PaperCycleResult:
    payload = json.loads(raw)
    return PaperCycleResult(
        cycle_id=cycle_id,
        status=payload["status"],
        order_id=payload.get("order_id"),
        approved=payload.get("approved"),
        reasons=tuple(payload.get("reasons", [])),
    )


def _outcome_json(result: PaperCycleResult) -> str:
    return json.dumps(
        {
            "status": result.status,
            "order_id": result.order_id,
            "approved": result.approved,
            "reasons": result.reasons,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _claim(
    user_id: str, cycle_id: str, input_json: str, input_hash: str, now: datetime
) -> PaperCycleResult | None:
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not isinstance(user_id, str) or not user_id.strip():
            raise PaperAccountNotFound("A valid account is required")
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
            raise PaperAccountNotFound("Account not found")
        row = conn.execute(
            "SELECT * FROM paper_decision_cycles WHERE user_id = ? AND cycle_id = ?",
            (user_id, cycle_id),
        ).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO paper_decision_cycles
                   (user_id, cycle_id, input_hash, input_json, status, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)""",
                (user_id, cycle_id, input_hash, input_json, now.isoformat()),
            )
            return None
        if row["input_hash"] != input_hash or row["input_json"] != input_json:
            raise PaperCycleConflict("Cycle ID was already used with different inputs")
        if row["status"] == "completed":
            return _result(cycle_id, row["outcome_json"])
    return None


def _finish(
    user_id: str, input_hash: str, result: PaperCycleResult, now: datetime
) -> PaperCycleResult:
    outcome = _outcome_json(result)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT input_hash, status, outcome_json FROM paper_decision_cycles "
            "WHERE user_id = ? AND cycle_id = ?",
            (user_id, result.cycle_id),
        ).fetchone()
        if row is None or row["input_hash"] != input_hash:
            raise PaperCycleConflict("Cycle inputs changed during execution")
        if row["status"] == "completed":
            if row["outcome_json"] != outcome:
                raise PaperCycleConflict("Cycle completed with a different outcome")
            return _result(result.cycle_id, row["outcome_json"])
        conn.execute(
            """UPDATE paper_decision_cycles
               SET status = 'completed', outcome_json = ?, completed_at = ?
               WHERE user_id = ? AND cycle_id = ? AND status = 'pending'""",
            (outcome, now.isoformat(), user_id, result.cycle_id),
        )
    return result


def _recover_decision(user_id: str, proposal: TradeProposal) -> PaperCycleResult:
    """Recover a committed fill/rejection after a crash before cycle completion."""
    with get_connection() as conn:
        row = conn.execute(
            """SELECT input_json, approved, reasons_json FROM paper_risk_decisions
               WHERE user_id = ? AND proposal_id = ?""",
            (user_id, proposal.proposal_id),
        ).fetchone()
        if row is None:
            raise PaperCycleConflict("Duplicate proposal has no decision")
        prior = json.loads(row["input_json"])["proposal"]
        expected = {
            "proposal_id": proposal.proposal_id,
            "symbol": proposal.symbol,
            "side": proposal.side,
            "quantity": str(proposal.quantity),
            "reference_price": str(proposal.reference_price),
            "quote_at": str(proposal.quote_at),
            "strategy_version": proposal.strategy_version,
        }
        if prior != expected:
            raise PaperCycleConflict("Proposal ID belongs to a different decision")
        order = conn.execute(
            "SELECT order_id FROM paper_orders WHERE user_id = ? AND proposal_id = ?",
            (user_id, proposal.proposal_id),
        ).fetchone()
        approved = bool(row["approved"])
        if approved != (order is not None):
            raise PaperCycleConflict("Recovered decision and order disagree")
        return PaperCycleResult(
            cycle_id=proposal.proposal_id.removeprefix("paper-cycle:"),
            status="filled" if approved else "rejected",
            order_id=order["order_id"] if order else None,
            approved=approved,
            reasons=tuple(json.loads(row["reasons_json"])),
        )


def _market_open(now: datetime) -> bool:
    # A calendar lookup failure leaves the cycle pending for retry. Treating it
    # as a completed market-closed decision would discard a valid paper signal.
    return bool(get_market_calendar().is_open_on_minute(pd.Timestamp(now)))


def run_paper_cycle(
    user_id: str,
    cycle_id: str,
    strategy_version: str,
    observations: Sequence[QuoteObservation],
    intent: StrategyIntent | None,
    *,
    mode: str = "observe",
    now: datetime | None = None,
) -> PaperCycleResult:
    """Record one versioned decision cycle; paper mode may submit one simulated fill.

    The caller must derive a stable cycle ID from its source event. A retry with
    that ID and the same inputs returns the committed outcome. No built-in
    strategy or live provider is implied by this orchestration boundary.
    """
    evaluated_at = _aware(now or datetime.now(timezone.utc), "now")
    input_json = _input_json(cycle_id, strategy_version, observations, intent, mode)
    payload = json.loads(input_json)
    cycle_id = payload["cycle_id"]
    input_hash = hashlib.sha256(input_json.encode("utf-8")).hexdigest()
    prior = _claim(user_id, cycle_id, input_json, input_hash, evaluated_at)
    if prior is not None:
        return prior
    if intent is None:
        return _finish(user_id, input_hash, PaperCycleResult(cycle_id, "no_signal"), evaluated_at)
    if mode == "observe":
        return _finish(user_id, input_hash, PaperCycleResult(cycle_id, "observed"), evaluated_at)

    quotes = {row["symbol"]: row for row in payload["observations"]}
    selected = payload["intent"]
    quote = quotes[selected["symbol"]]
    proposal = TradeProposal(
        proposal_id=f"paper-cycle:{cycle_id}",
        symbol=selected["symbol"],
        side=selected["side"],
        quantity=Decimal(selected["quantity"]),
        reference_price=Decimal(quote["price"]),
        quote_at=datetime.fromisoformat(quote["observed_at"]),
        strategy_version=payload["strategy_version"],
    )
    marks = {
        symbol: (Decimal(row["price"]), datetime.fromisoformat(row["observed_at"]))
        for symbol, row in quotes.items()
        if symbol != selected["symbol"]
    }
    try:
        execution = execute_paper_order(
            user_id,
            proposal,
            market_open=_market_open(evaluated_at),
            marks=marks,
            now=evaluated_at,
        )
        result = PaperCycleResult(
            cycle_id=cycle_id,
            status="filled" if execution.decision.approved else "rejected",
            order_id=execution.order_id,
            approved=execution.decision.approved,
            reasons=execution.decision.reasons,
        )
    except DuplicateProposal:
        result = _recover_decision(user_id, proposal)
    return _finish(user_id, input_hash, result, evaluated_at)
