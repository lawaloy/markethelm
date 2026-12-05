"""Tests for markethelm alerts CLI."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from markethelm.cli import alerts_commands


def test_cmd_list_prints_rules(caplog, tmp_path: Path) -> None:
    config = tmp_path / "alerts.json"
    config.write_text(
        json.dumps(
            {
                "alerts": [
                    {
                        "id": "a1",
                        "name": "Test",
                        "enabled": True,
                        "notifications": ["log"],
                        "condition": {
                            "type": "price_threshold",
                            "symbol": "AAPL",
                            "operator": "less_than",
                            "value": 150,
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with caplog.at_level("INFO"):
        assert alerts_commands.cmd_list(config) == 0
    text = caplog.text
    assert "a1" in text
    assert "enabled" in text


def test_cmd_test_dry_run(caplog, tmp_path: Path) -> None:
    config = tmp_path / "alerts.json"
    config.write_text(
        json.dumps(
            {
                "alerts": [
                    {
                        "id": "a1",
                        "name": "Hook",
                        "enabled": True,
                        "notifications": ["webhook"],
                        "webhook_url": "https://hooks.slack.com/services/T000/B000/XXXXXXXX",
                        "webhook_format": "slack",
                        "condition": {"type": "price_threshold", "symbol": "AAPL"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with caplog.at_level("INFO"):
        assert alerts_commands.cmd_test("a1", dry_run=True, config_path=config) == 0
    text = caplog.text
    assert "WebhookNotifier" in text
    assert "MarketHelm alert" in text


@patch("markethelm.alerts.notifiers.webhook_notifier.requests.post")
def test_cmd_test_returns_error_when_live_delivery_fails(
    mock_post: MagicMock,
    tmp_path: Path,
) -> None:
    mock_post.return_value.status_code = 500
    mock_post.return_value.text = "err"
    config = tmp_path / "alerts.json"
    config.write_text(
        json.dumps(
            {
                "alerts": [
                    {
                        "id": "a1",
                        "name": "Hook",
                        "enabled": True,
                        "notifications": ["webhook"],
                        "webhook_url": "https://hooks.slack.com/services/T000/B000/XXXXXXXX",
                        "webhook_format": "slack",
                        "condition": {"type": "price_threshold", "symbol": "AAPL"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert alerts_commands.cmd_test("a1", config_path=config) == 1


def test_run_alert_test_records_delivery_then_raises_when_send_throws(tmp_path: Path) -> None:
    config = {
        "alerts": [
            {
                "id": "a1",
                "name": "Hook",
                "enabled": True,
                "notifications": ["webhook"],
                "webhook_url": "https://hooks.example/services/T000/B000/XXXXXXXX",
                "webhook_format": "json",
                "condition": {"type": "price_threshold", "symbol": "AAPL"},
            }
        ]
    }
    storage = MagicMock()

    with patch("markethelm.alerts.notifiers.webhook_notifier.requests.post") as mock_post:
        mock_post.side_effect = RuntimeError("network down")
        with pytest.raises(RuntimeError, match="No test notifications were delivered"):
            alerts_commands.run_alert_test("a1", config=config, storage=storage)

    storage.record_delivery.assert_called_once()
    kwargs = storage.record_delivery.call_args.kwargs
    assert kwargs["alert_id"] == "a1"
    assert kwargs["channel"] == "webhook"
    assert kwargs["success"] is False
    assert kwargs["test"] is True
    assert "network down" in (kwargs["error"] or "")


def test_cmd_test_missing_id(tmp_path: Path) -> None:
    config = tmp_path / "alerts.json"
    config.write_text(json.dumps({"alerts": []}), encoding="utf-8")
    assert alerts_commands.cmd_test("missing", config_path=config) == 1


@patch("markethelm.alerts.alert_worker.run_worker_once")
def test_cmd_run_once(mock_once) -> None:
    mock_once.return_value = {"triggered": 0, "last_data_date": "2026-05-20"}
    assert alerts_commands.cmd_run(loop=False) == 0
    mock_once.assert_called_once()


@patch("markethelm.alerts.alert_worker.run_worker_loop")
def test_cmd_run_loop(mock_loop) -> None:
    assert alerts_commands.cmd_run(loop=True, interval=120) == 0
    mock_loop.assert_called_once_with(120)


@patch("markethelm.cli.alerts_commands._load_env")
@patch("markethelm.alerts.alert_worker.run_worker_loop")
def test_main_run_loop_parses_interval(mock_loop, _mock_load_env) -> None:
    with pytest.raises(SystemExit) as exc_info:
        alerts_commands.main(["run", "--loop", "--interval", "120"])

    assert exc_info.value.code == 0
    mock_loop.assert_called_once_with(120)


def test_cmd_init_refuses_existing_config_without_force(
    monkeypatch, tmp_path: Path, caplog
) -> None:
    example = tmp_path / "alerts.example.json"
    example.write_text('{"defaults": {}, "alerts": []}', encoding="utf-8")
    user_dir = tmp_path / "home" / ".markethelm"
    user_dir.mkdir(parents=True)
    existing = user_dir / "alerts.json"
    existing.write_text('{"defaults": {}, "alerts": [{"id": "keep-me"}]}', encoding="utf-8")
    monkeypatch.setattr("markethelm.alerts.alert_paths.bundled_example_path", lambda: example)
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)

    with caplog.at_level("ERROR"):
        assert alerts_commands.cmd_init(force=False) == 1

    assert "already exists" in caplog.text
    assert "--force" in caplog.text
    assert json.loads(existing.read_text(encoding="utf-8"))["alerts"][0]["id"] == "keep-me"


def test_cmd_init_force_overwrites_existing_config(monkeypatch, tmp_path: Path) -> None:
    example = tmp_path / "alerts.example.json"
    example.write_text(
        json.dumps(
            {
                "defaults": {},
                "alerts": [{"id": "from-example", "enabled": False, "notifications": ["log"]}],
            }
        ),
        encoding="utf-8",
    )
    user_dir = tmp_path / "home" / ".markethelm"
    user_dir.mkdir(parents=True)
    existing = user_dir / "alerts.json"
    existing.write_text(
        json.dumps({"defaults": {}, "alerts": [{"id": "old-rule"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr("markethelm.alerts.alert_paths.bundled_example_path", lambda: example)
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)

    assert alerts_commands.cmd_init(force=True) == 0

    written = json.loads(existing.read_text(encoding="utf-8"))
    assert [alert["id"] for alert in written["alerts"]] == ["from-example"]


def test_cmd_init_missing_bundled_example_returns_error(
    monkeypatch, tmp_path: Path, caplog
) -> None:
    missing = tmp_path / "missing-alerts.example.json"
    user_dir = tmp_path / "home" / ".markethelm"
    monkeypatch.setattr("markethelm.alerts.alert_paths.bundled_example_path", lambda: missing)
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)

    with caplog.at_level("ERROR"):
        assert alerts_commands.cmd_init() == 1

    assert "Bundled example not found" in caplog.text
    assert not (user_dir / "alerts.json").exists()
