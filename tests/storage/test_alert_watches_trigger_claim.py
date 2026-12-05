"""try_claim_trigger / restore_trigger_claim must fail closed and roll back."""

from datetime import datetime, timedelta, timezone

import pytest

from markethelm.storage.alert_watches import (
    get_last_triggered,
    restore_trigger_claim,
    try_claim_trigger,
)
from markethelm.storage.database import get_connection, init_database
from markethelm.storage.users import create_user


@pytest.fixture
def db_user(tmp_path, monkeypatch):
    db_path = tmp_path / "trigger-claim.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    init_database()
    return create_user("trigger-claim@example.com", "password123")["id"]


def test_first_claim_succeeds_and_records_event_timestamp(db_user) -> None:
    claimed, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    assert claimed is True
    assert previous is None
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T12:00:00+00:00"


def test_same_or_older_event_loses_claim(db_user) -> None:
    try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")

    same, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    older, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T11:00:00+00:00")

    assert same is False
    assert older is False
    assert previous == "2026-07-24T12:00:00+00:00"
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T12:00:00+00:00"


def test_missing_event_timestamp_fails_closed_when_prior_delivery_exists(
    db_user,
) -> None:
    try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")

    claimed, previous = try_claim_trigger(db_user, "aapl-low", timestamp=None)

    assert claimed is False
    assert previous == "2026-07-24T12:00:00+00:00"
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T12:00:00+00:00"


@pytest.mark.parametrize("bad_ts", ["", "   ", "not-a-timestamp", "zzzz"])
def test_unparseable_event_timestamp_fails_closed_when_prior_exists(db_user, bad_ts) -> None:
    try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")

    claimed, previous = try_claim_trigger(db_user, "aapl-low", bad_ts)

    assert claimed is False
    assert previous == "2026-07-24T12:00:00+00:00"
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T12:00:00+00:00"


def test_corrupt_previous_timestamp_fails_closed(db_user) -> None:
    """Poisoned trigger rows must not fail open and allow another send."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO alert_trigger_state (user_id, alert_id, last_triggered_at)
            VALUES (?, ?, ?)
            """,
            (db_user, "aapl-low", "zzzz"),
        )

    claimed, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T13:00:00+00:00")

    assert claimed is False
    assert previous == "zzzz"
    assert get_last_triggered(db_user, "aapl-low") == "zzzz"


def test_cooldown_blocks_newer_event_while_window_is_open(db_user) -> None:
    now = datetime.now(timezone.utc)
    last = (now - timedelta(minutes=5)).isoformat()
    newer = now.isoformat()
    try_claim_trigger(db_user, "aapl-low", last)

    blocked, previous = try_claim_trigger(db_user, "aapl-low", newer, cooldown_minutes=60)

    assert blocked is False
    assert previous == last
    assert get_last_triggered(db_user, "aapl-low") == last


def test_newer_event_claims_after_cooldown_window(db_user) -> None:
    now = datetime.now(timezone.utc)
    last = (now - timedelta(hours=2)).isoformat()
    newer = now.isoformat()
    try_claim_trigger(db_user, "aapl-low", last)

    allowed, previous = try_claim_trigger(db_user, "aapl-low", newer, cooldown_minutes=60)

    assert allowed is True
    assert previous == last
    assert get_last_triggered(db_user, "aapl-low") == newer


def test_restore_deletes_row_when_there_was_no_previous_trigger(db_user) -> None:
    claimed, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    assert claimed is True
    assert previous is None

    restore_trigger_claim(db_user, "aapl-low", previous, claimed_at="2026-07-24T12:00:00+00:00")

    assert get_last_triggered(db_user, "aapl-low") is None
    retried, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:01+00:00")
    assert retried is True


def test_first_claim_succeeds_even_when_cooldown_is_positive(db_user) -> None:
    """Cooldown only applies after a prior trigger row exists."""
    claimed, previous = try_claim_trigger(
        db_user,
        "aapl-low",
        "2026-07-24T12:00:00+00:00",
        cooldown_minutes=60,
    )
    assert claimed is True
    assert previous is None
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T12:00:00+00:00"


def test_z_suffix_and_offset_instants_compare_equal_to_stored_utc(db_user) -> None:
    """Same instant in Z or +01:00 must lose the claim, not double-notify."""
    try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")

    z_same, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00Z")
    offset_same, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T13:00:00+01:00")
    offset_newer, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T14:00:00+01:00")

    assert z_same is False
    assert offset_same is False
    assert offset_newer is True
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T14:00:00+01:00"


def test_naive_previous_timestamp_does_not_typeerror_against_aware_event(
    db_user,
) -> None:
    """Legacy naive ISO markers must compare as UTC, not crash the claim txn."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO alert_trigger_state (user_id, alert_id, last_triggered_at)
            VALUES (?, ?, ?)
            """,
            (db_user, "aapl-low", "2026-07-24T12:00:00"),
        )

    same, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    newer, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T13:00:00+00:00")

    assert same is False
    assert previous == "2026-07-24T12:00:00"
    assert newer is True
    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T13:00:00+00:00"


def test_restore_puts_previous_timestamp_back_for_retry(db_user) -> None:
    try_claim_trigger(db_user, "aapl-low", "2026-07-24T10:00:00+00:00")
    claimed, previous = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    assert claimed is True
    assert previous == "2026-07-24T10:00:00+00:00"

    restore_trigger_claim(db_user, "aapl-low", previous, claimed_at="2026-07-24T12:00:00+00:00")

    assert get_last_triggered(db_user, "aapl-low") == "2026-07-24T10:00:00+00:00"
    retried, _ = try_claim_trigger(db_user, "aapl-low", "2026-07-24T12:00:00+00:00")
    assert retried is True


def test_restore_does_not_clobber_newer_successful_claim(db_user) -> None:
    """A failed older send must not erase a newer overlapping claim.

    cooldown=0 allows a later deliver to claim after we wrote our marker.
    Restoring unconditionally would delete that success and reopen
    duplicate delivery after a crash-before-complete window.
    """
    older = "2026-07-24T12:00:00+00:00"
    newer = "2026-07-24T12:00:01+00:00"

    claimed_old, previous_old = try_claim_trigger(db_user, "aapl-low", older)
    assert claimed_old is True
    assert previous_old is None

    claimed_new, previous_new = try_claim_trigger(db_user, "aapl-low", newer)
    assert claimed_new is True
    assert previous_new == older
    assert get_last_triggered(db_user, "aapl-low") == newer

    restore_trigger_claim(db_user, "aapl-low", previous_old, claimed_at=older)

    assert get_last_triggered(db_user, "aapl-low") == newer


def test_restore_does_not_clobber_newer_claim_when_previous_existed(db_user) -> None:
    first = "2026-07-24T10:00:00+00:00"
    older = "2026-07-24T12:00:00+00:00"
    newer = "2026-07-24T12:00:01+00:00"

    assert try_claim_trigger(db_user, "aapl-low", first)[0] is True
    claimed_old, previous_old = try_claim_trigger(db_user, "aapl-low", older)
    assert claimed_old is True
    assert previous_old == first

    claimed_new, _ = try_claim_trigger(db_user, "aapl-low", newer)
    assert claimed_new is True
    assert get_last_triggered(db_user, "aapl-low") == newer

    restore_trigger_claim(db_user, "aapl-low", previous_old, claimed_at=older)

    assert get_last_triggered(db_user, "aapl-low") == newer


def test_restore_without_claimed_at_does_not_clobber(db_user) -> None:
    ts = "2026-07-24T12:00:00+00:00"
    assert try_claim_trigger(db_user, "aapl-low", ts)[0] is True

    restore_trigger_claim(db_user, "aapl-low", None)
    restore_trigger_claim(db_user, "aapl-low", None, claimed_at="zzzz")

    assert get_last_triggered(db_user, "aapl-low") == ts
