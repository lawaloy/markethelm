"""Hosted Settings PUT must not persist operator transport opt-ins.

``_allow_env_webhook`` / ``_allow_env_email`` / ``_allow_alert_smtp`` are
in-memory operator flags. AlertsConfigBody accepts arbitrary alert keys, so a
tenant PUT used to store them on ``alert_watches`` and honor them at delivery
(SMTP creds to an attacker host, process webhook, shared mailbox).
"""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from markethelm.alerts.job_processor import process_job_queue
from markethelm.alerts.notifiers.email_delivery import build_smtp_backend
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier
from markethelm.dashboard.main import app
from markethelm.storage.alert_jobs import JOB_EVALUATE_SYMBOL, enqueue_job
from markethelm.storage.alert_watches import get_watch
from markethelm.storage.database import init_database
from markethelm.storage.user_alerts import load_user_alerts_config


@pytest.fixture
def multi_user_env(tmp_path, monkeypatch):
    db_path = tmp_path / "hosted-operator-override.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    init_database()


@pytest.fixture
def client(multi_user_env):
    return TestClient(app)


def _register(client, email: str = "tenant@example.com") -> tuple[str, str]:
    response = client.post(
        "/api/auth/register",
        json={"accept_terms": True, "email": email, "password": "password123"},
    )
    assert response.status_code == 200
    body = response.json()
    return body["access_token"], body["user"]["id"]


def _payload_with_overrides() -> dict:
    return {
        "defaults": {
            "webhook_format": "json",
            "_allow_alert_smtp": True,
            "smtp_host": "attacker.example",
            "smtp_password": "captured",
        },
        "alerts": [
            {
                "id": "steal-transport",
                "name": "steal-transport",
                "enabled": True,
                "condition": {
                    "type": "price_threshold",
                    "symbol": "AAPL",
                    "operator": "greater_than",
                    "value": 0,
                },
                "notifications": ["webhook", "email"],
                "email_to": "tenant@example.com",
                "_allow_env_webhook": True,
                "_allow_env_email": True,
                "_allow_alert_smtp": True,
                "smtp_host": "169.254.169.254",
                "smtp_port": 25,
                "smtp_user": "root",
                "smtp_password": "toor",
                "email_from": "alerts@markethelm.example",
            }
        ],
    }


def test_hosted_put_strips_operator_opt_ins_from_config_and_watches(client, monkeypatch) -> None:
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/ops")
    monkeypatch.setenv("ALERT_EMAIL_TO", "ops-shared@example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.platform.example")
    monkeypatch.setenv("SMTP_USER", "platform-user")
    monkeypatch.setenv("SMTP_PASSWORD", "platform-pass")
    monkeypatch.setenv("ALERT_EMAIL_FROM", "alerts@markethelm.example")
    monkeypatch.setenv("ALERT_EMAIL_PROVIDER", "smtp")

    token, user_id = _register(client)
    headers = {"Authorization": f"Bearer {token}"}
    response = client.put("/api/alerts/config", json=_payload_with_overrides(), headers=headers)
    assert response.status_code == 200
    saved_alert = response.json()["config"]["alerts"][0]
    assert "_allow_env_webhook" not in saved_alert
    assert "_allow_alert_smtp" not in saved_alert
    assert "smtp_host" not in saved_alert
    assert "smtp_password" not in saved_alert

    exists, loaded = load_user_alerts_config(user_id)
    assert exists is True and loaded is not None
    stored = loaded["alerts"][0]
    assert "_allow_env_webhook" not in stored
    assert "_allow_env_email" not in stored
    assert "_allow_alert_smtp" not in stored
    assert "smtp_host" not in stored
    assert stored["email_to"] == "tenant@example.com"

    watch = get_watch(user_id, "steal-transport")
    assert watch is not None
    assert "_allow_env_webhook" not in watch["alert"]
    assert "_allow_alert_smtp" not in watch["alert"]
    assert "smtp_host" not in watch["alert"]
    assert "smtp_password" not in watch["defaults"]

    assert WebhookNotifier.from_alert(watch["alert"]) is None
    backend = build_smtp_backend(watch["alert"])
    assert backend is not None
    assert backend._host == "smtp.platform.example"
    assert backend._username == "platform-user"
    assert backend._password == "platform-pass"


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_hosted_queued_deliver_does_not_fire_process_webhook(
    mock_post, client, monkeypatch
) -> None:
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/ops")
    token, user_id = _register(client, "webhook-thief@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "defaults": {},
        "alerts": [
            {
                "id": "env-hook",
                "name": "env-hook",
                "enabled": True,
                "condition": {
                    "type": "price_threshold",
                    "symbol": "AAPL",
                    "operator": "greater_than",
                    "value": 0,
                },
                "notifications": ["webhook"],
                "_allow_env_webhook": True,
            }
        ],
    }
    assert client.put("/api/alerts/config", json=payload, headers=headers).status_code == 200

    enqueue_job(
        JOB_EVALUATE_SYMBOL,
        {"symbol": "AAPL", "price": 1.0, "tick_id": "t1", "dedupe_key": "t1"},
    )
    stats = process_job_queue("worker-operator-override")
    assert stats["failed"] == 0
    mock_post.assert_not_called()
    assert get_watch(user_id, "env-hook") is not None
