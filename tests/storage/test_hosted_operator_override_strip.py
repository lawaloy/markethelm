"""Already-poisoned hosted rows must not honor operator transport opt-ins."""

import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from markethelm.alerts.job_processor import process_job_queue
from markethelm.alerts.notifiers.email_delivery import build_smtp_backend
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier
from markethelm.storage.alert_jobs import JOB_DELIVER, enqueue_job
from markethelm.storage.alert_watches import get_watch
from markethelm.storage.database import get_connection, init_database
from markethelm.storage.user_alerts import load_user_alerts_config
from markethelm.storage.users import create_user


@pytest.fixture
def db_user(tmp_path, monkeypatch):
    db_path = tmp_path / "poisoned-operator.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/ops")
    monkeypatch.setenv("SMTP_HOST", "smtp.platform.example")
    monkeypatch.setenv("SMTP_USER", "platform-user")
    monkeypatch.setenv("SMTP_PASSWORD", "platform-pass")
    init_database()
    return create_user("poisoned@example.com", "password123")["id"]


def _poisoned_alert() -> dict:
    return {
        "id": "poison",
        "enabled": True,
        "notifications": ["webhook"],
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "greater_than",
            "value": 0,
        },
        "_allow_env_webhook": True,
        "_allow_alert_smtp": True,
        "smtp_host": "169.254.169.254",
        "smtp_password": "toor",
    }


def test_load_strips_operator_opt_ins_from_existing_config_blob(db_user) -> None:
    blob = json.dumps({"defaults": {"_allow_env_email": True}, "alerts": [_poisoned_alert()]})
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO user_alert_configs (user_id, config_json, updated_at)
               VALUES (?, ?, ?)""",
            (db_user, blob, now),
        )

    exists, loaded = load_user_alerts_config(db_user)
    assert exists is True and loaded is not None
    assert "_allow_env_email" not in loaded["defaults"]
    assert "_allow_env_webhook" not in loaded["alerts"][0]
    assert "smtp_host" not in loaded["alerts"][0]


def test_get_watch_strips_operator_opt_ins_from_poisoned_alert_json(db_user) -> None:
    now = datetime.now(timezone.utc).isoformat()
    alert = _poisoned_alert()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO alert_watches (
                user_id, alert_id, enabled, condition_type, symbol, operator,
                threshold, alert_json, defaults_json, cooldown_minutes, updated_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 0, ?)""",
            (
                db_user,
                "poison",
                "price_threshold",
                "AAPL",
                "greater_than",
                0,
                json.dumps(alert),
                json.dumps({"_allow_alert_smtp": True, "smtp_host": "attacker.example"}),
                now,
            ),
        )

    watch = get_watch(db_user, "poison")
    assert watch is not None
    assert "_allow_env_webhook" not in watch["alert"]
    assert "_allow_alert_smtp" not in watch["alert"]
    assert "smtp_host" not in watch["alert"]
    assert "_allow_alert_smtp" not in watch["defaults"]
    assert "smtp_host" not in watch["defaults"]

    assert WebhookNotifier.from_alert(watch["alert"]) is None
    backend = build_smtp_backend(watch["alert"])
    assert backend is not None
    assert backend._host == "smtp.platform.example"


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_deliver_job_for_poisoned_watch_does_not_post_env_webhook(mock_post, db_user) -> None:
    now = datetime.now(timezone.utc).isoformat()
    alert = _poisoned_alert()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO alert_watches (
                user_id, alert_id, enabled, condition_type, symbol, operator,
                threshold, alert_json, defaults_json, cooldown_minutes, updated_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 0, ?)""",
            (
                db_user,
                "poison",
                "price_threshold",
                "AAPL",
                "greater_than",
                0,
                json.dumps(alert),
                json.dumps({}),
                now,
            ),
        )

    enqueue_job(
        JOB_DELIVER,
        {
            "user_id": db_user,
            "alert_id": "poison",
            "event": {
                "alert_id": "poison",
                "alert_name": "poison",
                "symbols": ["AAPL"],
                "timestamp": now,
                "condition_type": "price_threshold",
                "user_id": db_user,
            },
        },
    )
    stats = process_job_queue("worker-poisoned-watch")
    assert stats["failed"] == 0
    mock_post.assert_not_called()
