"""Tests for webhook alert delivery."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from markethelm.alerts.notifiers.email_delivery import ALERT_DISCLAIMER
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier


def test_from_alert_returns_none_without_url() -> None:
    with patch.dict("os.environ", {}, clear=True):
        assert WebhookNotifier.from_alert({"id": "a1", "notifications": ["webhook"]}) is None


def test_from_alert_returns_none_for_whitespace_only_url() -> None:
    with patch.dict("os.environ", {}, clear=True):
        assert (
            WebhookNotifier.from_alert(
                {"id": "a1", "webhook_url": "   ", "notifications": ["webhook"]}
            )
            is None
        )


def test_from_alert_strips_url_and_lowercases_format() -> None:
    notifier = WebhookNotifier.from_alert(
        {
            "id": "a1",
            "webhook_url": "  https://example.com/hook  ",
            "webhook_format": " Discord ",
            "notifications": ["webhook"],
        }
    )
    assert notifier is not None
    assert notifier._url == "https://example.com/hook"
    assert notifier._payload_format == "discord"


def test_from_alert_uses_webhook_url_field() -> None:
    n = WebhookNotifier.from_alert(
        {"id": "a1", "webhook_url": "https://example.com/hook", "notifications": ["webhook"]}
    )
    assert n is not None
    assert n._url == "https://example.com/hook"


@patch.dict("os.environ", {"ALERT_WEBHOOK_URL": "https://env.example/hook"}, clear=False)
def test_from_alert_falls_back_to_env() -> None:
    n = WebhookNotifier.from_alert({"id": "a1", "notifications": ["webhook"]})
    assert n is not None
    assert n._url == "https://env.example/hook"


def test_from_alert_ignores_env_webhook_in_database_mode(monkeypatch) -> None:
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", "sqlite:////tmp/markethelm-test.db")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/global/token")

    assert WebhookNotifier.from_alert({"id": "a1", "notifications": ["webhook"]}) is None


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_posts_json(mock_post: MagicMock) -> None:
    mock_post.return_value.status_code = 200
    notifier = WebhookNotifier("https://example.com/hook")
    event = {"alert_id": "x", "symbols": ["AAPL"]}
    assert notifier.send(event) is True
    mock_post.assert_called_once()
    kwargs = mock_post.call_args[1]
    assert kwargs["json"] == event
    assert kwargs["timeout"] == 10.0
    assert kwargs["allow_redirects"] is False


def test_build_payload_slack_format() -> None:
    notifier = WebhookNotifier("https://example.com/hook", payload_format="slack")
    payload = notifier.build_payload(
        {
            "alert_id": "x",
            "alert_name": "Drop",
            "symbols": ["AAPL"],
            "condition_type": "price_threshold",
            "timestamp": "2026-05-21T12:00:00",
        }
    )
    assert "text" in payload
    assert "blocks" in payload
    assert "Drop" in payload["text"]
    assert "AAPL" in payload["text"]


@patch.dict("os.environ", {"ALERT_WEBHOOK_FORMAT": "slack"}, clear=False)
def test_from_alert_uses_env_payload_format() -> None:
    notifier = WebhookNotifier.from_alert(
        {"id": "a1", "webhook_url": "https://example.com/hook", "notifications": ["webhook"]}
    )
    assert notifier is not None
    assert notifier._payload_format == "slack"


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_posts_slack_payload(mock_post: MagicMock) -> None:
    mock_post.return_value.status_code = 200
    notifier = WebhookNotifier("https://example.com/hook", payload_format="slack")
    assert notifier.send({"alert_id": "x", "alert_name": "Test", "symbols": ["AAPL"]}) is True
    payload = mock_post.call_args[1]["json"]
    assert "text" in payload
    assert "blocks" in payload


def test_build_payload_discord_format() -> None:
    notifier = WebhookNotifier("https://example.com/hook", payload_format="discord")
    payload = notifier.build_payload(
        {
            "alert_id": "x",
            "alert_name": "Drop",
            "symbols": ["AAPL"],
            "condition_type": "price_threshold",
            "timestamp": "2026-05-21T12:00:00",
            "test": True,
        }
    )
    assert payload == {
        "content": (
            "**MarketHelm alert (test):** Drop\n"
            "**Symbols:** AAPL\n"
            "**Condition:** price_threshold\n"
            "**Time (UTC):** 2026-05-21T12:00:00\n"
            f"_{ALERT_DISCLAIMER}_"
        )
    }


def test_build_payload_odd_fields_use_safe_fallbacks() -> None:
    discord = WebhookNotifier("https://example.com/hook", payload_format="discord")
    discord_payload = discord.build_payload(
        {
            "alert_id": "rule-42",
            "symbols": None,
            "condition_type": "price_threshold",
            "timestamp": "2026-05-21T12:00:00",
        }
    )
    assert discord_payload["content"] == (
        "**MarketHelm alert:** rule-42\n"
        "**Symbols:** (none)\n"
        "**Condition:** price_threshold\n"
        "**Time (UTC):** 2026-05-21T12:00:00\n"
        f"_{ALERT_DISCLAIMER}_"
    )

    json_notifier = WebhookNotifier("https://example.com/hook", payload_format="json")
    event = {"alert_id": "rule-42", "symbols": [], "extra": {"ok": True}}
    assert json_notifier.build_payload(event) == event
    assert json_notifier.build_payload(event) is not event


@patch.dict(
    "os.environ", {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/x/y"}, clear=False
)
def test_from_alert_falls_back_to_discord_env_url() -> None:
    n = WebhookNotifier.from_alert({"id": "a1", "notifications": ["webhook"]})
    assert n is not None
    assert n._url == "https://discord.com/api/webhooks/x/y"


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_posts_discord_payload(mock_post: MagicMock) -> None:
    mock_post.return_value.status_code = 204
    notifier = WebhookNotifier("https://discord.com/api/webhooks/x/y", payload_format="discord")
    assert notifier.send({"alert_id": "x", "alert_name": "Test", "symbols": ["AAPL"]}) is True
    payload = mock_post.call_args[1]["json"]
    assert "content" in payload
    assert "Test" in payload["content"]
    assert "AAPL" in payload["content"]


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_logs_on_http_error(mock_post: MagicMock) -> None:
    mock_post.return_value.status_code = 500
    mock_post.return_value.text = "err"
    notifier = WebhookNotifier("https://example.com/hook")
    with patch("markethelm.alerts.notifiers.delivery_retry.time.sleep"):
        assert notifier.send({"alert_id": "x"}) is False
    assert mock_post.call_count == 3


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_retries_then_succeeds(mock_post: MagicMock) -> None:
    failing = MagicMock(status_code=503, text="busy")
    success = MagicMock(status_code=200, text="")
    mock_post.side_effect = [failing, success]
    notifier = WebhookNotifier("https://example.com/hook")
    with patch("markethelm.alerts.notifiers.delivery_retry.time.sleep"):
        assert notifier.send({"alert_id": "x"}) is True
    assert mock_post.call_count == 2


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_does_not_retry_client_error(mock_post: MagicMock) -> None:
    mock_post.return_value.status_code = 403
    mock_post.return_value.text = "forbidden"
    notifier = WebhookNotifier("https://example.com/hook")
    assert notifier.send({"alert_id": "x"}) is False
    mock_post.assert_called_once()


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_treats_redirect_as_failed_delivery(mock_post: MagicMock, status: int) -> None:
    mock_post.return_value.status_code = status
    mock_post.return_value.text = "moved"
    notifier = WebhookNotifier("https://example.com/hook")
    assert notifier.send({"alert_id": "x"}) is False
    mock_post.assert_called_once()


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_send_returns_false_on_request_error(mock_post: MagicMock) -> None:
    mock_post.side_effect = requests.RequestException("timeout")
    notifier = WebhookNotifier("https://example.com/hook")
    with patch("markethelm.alerts.notifiers.delivery_retry.time.sleep"):
        assert notifier.send({"alert_id": "x"}) is False
    assert mock_post.call_count == 3
