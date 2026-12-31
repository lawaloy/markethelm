"""Tests for alert config path resolution."""

import sys
from pathlib import Path

import pytest

from markethelm.alerts.alert_paths import (
    apply_alert_defaults,
    dedupe_alerts_config,
    init_user_alerts_config,
    load_alerts_config,
    polish_alerts_config,
    resolve_alerts_config_path,
    save_alerts_config,
    strip_hosted_operator_overrides,
    strip_webhook_secrets_from_config,
    update_user_env_vars,
    user_config_dir,
)


def _fake_home(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_resolve_prefers_explicit_path(tmp_path: Path) -> None:
    custom = tmp_path / "custom.json"
    custom.write_text('{"alerts": []}', encoding="utf-8")
    assert resolve_alerts_config_path(custom) == custom


def test_user_config_dir_is_dot_markethelm_in_home(monkeypatch, tmp_path: Path) -> None:
    home = _fake_home(monkeypatch, tmp_path)

    assert user_config_dir() == home / ".markethelm"


def test_resolve_alerts_config_path_precedence(monkeypatch, tmp_path: Path) -> None:
    home = _fake_home(monkeypatch, tmp_path)
    user_dir = home / ".markethelm"
    user_dir.mkdir()
    user_path = user_dir / "alerts.json"
    user_path.write_text('{"alerts": [{"id": "user"}]}', encoding="utf-8")

    repo_root = tmp_path / "repo"
    repo_config = repo_root / "config"
    repo_config.mkdir(parents=True)
    repo_path = repo_config / "alerts.json"
    repo_path.write_text('{"alerts": [{"id": "repo"}]}', encoding="utf-8")
    monkeypatch.setattr("markethelm.alerts.alert_paths._REPO_ROOT", repo_root)

    env_path = tmp_path / "env-alerts.json"
    env_path.write_text('{"alerts": [{"id": "env"}]}', encoding="utf-8")
    monkeypatch.setenv("MARKETHELM_ALERTS_CONFIG", str(env_path))
    assert resolve_alerts_config_path() == env_path

    monkeypatch.delenv("MARKETHELM_ALERTS_CONFIG", raising=False)
    assert resolve_alerts_config_path() == user_path

    user_path.unlink()
    assert resolve_alerts_config_path() == repo_path

    repo_path.unlink()
    assert resolve_alerts_config_path() == user_path


def test_init_user_alerts_config_creates_file(monkeypatch, tmp_path: Path) -> None:
    example = tmp_path / "alerts.example.json"
    example.write_text('{"alerts": []}', encoding="utf-8")
    user_dir = tmp_path / "home" / ".markethelm"
    monkeypatch.setattr("markethelm.alerts.alert_paths.bundled_example_path", lambda: example)
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)

    dest = init_user_alerts_config()
    assert dest == user_dir / "alerts.json"
    assert dest.exists()


def test_save_and_load_alerts_config(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "alerts.json"
    monkeypatch.setenv("MARKETHELM_ALERTS_CONFIG", str(config_path))
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    payload = {"defaults": {"email_to": "a@example.com"}, "alerts": []}
    save_alerts_config(payload)
    path, loaded = load_alerts_config()
    assert path == config_path
    assert loaded == payload


def test_polish_alerts_config_strips_placeholders(monkeypatch) -> None:
    monkeypatch.setenv("ALERT_EMAIL_TO", "real@example.org")
    config = {
        "alerts": [
            {
                "id": "a1",
                "email_to": "you@example.com",
                "webhook_url": "https://hooks.example.com/x",
                "notifications": ["email", "webhook"],
            }
        ]
    }
    polished = polish_alerts_config(config)
    assert polished["defaults"]["email_to"] == "real@example.org"
    assert "email_to" not in polished["alerts"][0]
    assert "webhook_url" not in polished["alerts"][0]


def test_polish_alerts_config_preserves_existing_defaults_email(monkeypatch) -> None:
    monkeypatch.setenv("ALERT_EMAIL_TO", "env@example.org")
    polished = polish_alerts_config(
        {
            "defaults": {"email_to": "saved@example.com"},
            "alerts": [],
        }
    )
    assert polished["defaults"]["email_to"] == "saved@example.com"


def test_polish_alerts_config_strips_your_webhook_placeholder(monkeypatch) -> None:
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    polished = polish_alerts_config(
        {
            "defaults": {},
            "alerts": [
                {
                    "id": "a1",
                    "webhook_url": "https://hooks.slack.com/services/your/webhook",
                    "notifications": ["webhook"],
                }
            ],
        }
    )
    assert "webhook_url" not in polished["alerts"][0]


@pytest.mark.parametrize(
    "placeholder",
    [
        "https://hooks.example.com/services/T00/B00/xxx",
        "https://hooks.slack.com/services/your/webhook",
        "https://discord.com/api/webhooks/your/webhook",
    ],
)
def test_polish_alerts_config_strips_defaults_webhook_placeholders(
    monkeypatch, placeholder
) -> None:
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    polished = polish_alerts_config(
        {
            "defaults": {"webhook_url": placeholder, "webhook_format": "slack"},
            "alerts": [],
        },
        seed_env_email=False,
    )
    assert "webhook_url" not in polished["defaults"]
    assert polished["defaults"].get("webhook_format") == "slack"


def test_polish_alerts_config_preserves_real_defaults_webhook(monkeypatch) -> None:
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    real = "https://hooks.slack.com/services/T123/B456/real-secret"
    polished = polish_alerts_config(
        {"defaults": {"webhook_url": real}, "alerts": []},
        seed_env_email=False,
    )
    assert polished["defaults"]["webhook_url"] == real


def test_polish_alerts_config_can_skip_env_email_seed(monkeypatch) -> None:
    monkeypatch.setenv("ALERT_EMAIL_TO", "global@example.org")
    polished = polish_alerts_config(
        {"defaults": {}, "alerts": []},
        seed_env_email=False,
    )
    assert polished["defaults"].get("email_to") in (None, "")


def test_dedupe_alerts_config_uses_id_for_non_price_rules() -> None:
    config = {
        "alerts": [
            {
                "id": "screen_a",
                "condition": {"type": "screening_match", "filters": {"min_score": 70}},
            },
            {
                "id": "screen_a",
                "condition": {"type": "screening_match", "filters": {"min_score": 80}},
            },
            {
                "id": "incomplete_price",
                "condition": {"type": "price_threshold", "symbol": "AAPL"},
            },
            {
                "id": "incomplete_price",
                "condition": {"type": "price_threshold", "symbol": "MSFT"},
            },
            {
                "id": "other_screen",
                "condition": {"type": "screening_match", "filters": {"min_score": 90}},
            },
        ]
    }
    deduped = dedupe_alerts_config(config)
    assert [alert["id"] for alert in deduped["alerts"]] == [
        "screen_a",
        "incomplete_price",
        "other_screen",
    ]
    assert deduped["alerts"][0]["condition"]["filters"]["min_score"] == 70


def test_dedupe_alerts_config_keeps_first_price_rule() -> None:
    config = {
        "alerts": [
            {
                "id": "aapl_drop",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "AAPL",
                    "operator": "less_than",
                    "value": 150,
                },
            },
            {
                "id": "aapl_drop_copy",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "AAPL",
                    "operator": "less_than",
                    "value": 150,
                },
            },
            {
                "id": "msft_high",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "MSFT",
                    "operator": "greater_than",
                    "value": 400,
                },
            },
        ]
    }
    deduped = dedupe_alerts_config(config)
    assert len(deduped["alerts"]) == 2
    assert deduped["alerts"][0]["id"] == "aapl_drop"


def test_dedupe_alerts_config_normalizes_padded_symbols() -> None:
    """Padded/cased symbols must collapse to one price-threshold key."""
    config = {
        "alerts": [
            {
                "id": "aapl_first",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "  aapl  ",
                    "operator": "less_than",
                    "value": 150,
                },
            },
            {
                "id": "aapl_padded_copy",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "AAPL",
                    "operator": "less_than",
                    "value": 150,
                },
            },
        ]
    }
    deduped = dedupe_alerts_config(config)
    assert len(deduped["alerts"]) == 1
    assert deduped["alerts"][0]["id"] == "aapl_first"


def test_dedupe_alerts_config_falls_back_for_sentinel_symbols() -> None:
    """None/NaN sentinel symbols must not share a fake NAN/NONE dedupe key."""
    config = {
        "alerts": [
            {
                "id": "bad_none",
                "condition": {
                    "type": "price_threshold",
                    "symbol": None,
                    "operator": "less_than",
                    "value": 150,
                },
            },
            {
                "id": "bad_nan",
                "condition": {
                    "type": "price_threshold",
                    "symbol": "nan",
                    "operator": "less_than",
                    "value": 150,
                },
            },
        ]
    }
    deduped = dedupe_alerts_config(config)
    assert [a["id"] for a in deduped["alerts"]] == ["bad_none", "bad_nan"]


def test_hosted_polish_strips_operator_transport_opt_ins() -> None:
    """Tenant PUT JSON must not persist flags that opt into process SMTP/webhook."""
    config = {
        "defaults": {
            "email_to": "tenant@example.com",
            "_allow_alert_smtp": True,
            "smtp_host": "169.254.169.254",
            "smtp_password": "stolen",
            "email_from": "spoof@attacker.example",
        },
        "alerts": [
            {
                "id": "a1",
                "email_to": "tenant@example.com",
                "webhook_url": "https://tenant.example/hook",
                "_allow_env_webhook": True,
                "_allow_env_email": True,
                "_allow_alert_smtp": True,
                "smtp_host": "attacker.example",
                "smtp_port": 587,
                "smtp_user": "root",
                "smtp_password": "toor",
                "email_from": "alerts@markethelm.example",
            }
        ],
    }
    hosted = polish_alerts_config(config, seed_env_email=False)
    assert "_allow_env_webhook" not in hosted["alerts"][0]
    assert "_allow_env_email" not in hosted["alerts"][0]
    assert "_allow_alert_smtp" not in hosted["alerts"][0]
    assert "smtp_host" not in hosted["alerts"][0]
    assert "smtp_password" not in hosted["alerts"][0]
    assert "email_from" not in hosted["alerts"][0]
    assert hosted["alerts"][0]["email_to"] == "tenant@example.com"
    assert hosted["alerts"][0]["webhook_url"] == "https://tenant.example/hook"
    assert "_allow_alert_smtp" not in hosted["defaults"]
    assert "smtp_password" not in hosted["defaults"]
    assert hosted["defaults"]["email_to"] == "tenant@example.com"

    file_mode = polish_alerts_config(config, seed_env_email=True)
    assert file_mode["alerts"][0]["_allow_env_webhook"] is True
    assert file_mode["alerts"][0]["smtp_host"] == "attacker.example"


def test_strip_hosted_operator_overrides_leaves_tenant_channels() -> None:
    stripped = strip_hosted_operator_overrides(
        {
            "defaults": {"webhook_url": "https://tenant.example/hook", "smtp_user": "ops"},
            "alerts": [{"id": "a1", "email_to": "a@example.com", "_allow_env_email": True}],
        }
    )
    assert stripped["defaults"]["webhook_url"] == "https://tenant.example/hook"
    assert "smtp_user" not in stripped["defaults"]
    assert stripped["alerts"][0]["email_to"] == "a@example.com"
    assert "_allow_env_email" not in stripped["alerts"][0]


def test_strip_webhook_secrets_from_config() -> None:
    config = {
        "defaults": {"webhook_url": "https://discord.com/secret", "email_to": "a@example.com"},
        "alerts": [{"id": "x", "webhook_url": "https://discord.com/secret"}],
    }
    stripped = strip_webhook_secrets_from_config(config)
    assert "webhook_url" not in stripped["defaults"]
    assert "webhook_url" not in stripped["alerts"][0]
    assert stripped["defaults"]["email_to"] == "a@example.com"


def test_update_user_env_vars_replaces_webhook_values_without_dropping_other_settings(
    tmp_path: Path, monkeypatch
) -> None:
    user_dir = tmp_path / ".markethelm"
    env_file = user_dir / ".env"
    user_dir.mkdir()
    env_file.write_text(
        "\n".join(
            [
                "DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/old/token",
                "ALERT_EMAIL_TO=alerts@example.com",
                "ALERT_WEBHOOK_FORMAT=slack",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)

    update_user_env_vars(
        {
            "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/new/token",
            "ALERT_WEBHOOK_FORMAT": "discord",
        }
    )

    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/new/token",
        "ALERT_EMAIL_TO=alerts@example.com",
        "ALERT_WEBHOOK_FORMAT=discord",
    ]


def test_update_user_env_vars_empty_value_deletes_key(tmp_path: Path, monkeypatch) -> None:
    user_dir = tmp_path / ".markethelm"
    env_file = user_dir / ".env"
    user_dir.mkdir()
    env_file.write_text(
        "\n".join(
            [
                "DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/secret/token",
                "ALERT_EMAIL_TO=alerts@example.com",
                "ALERT_WEBHOOK_FORMAT=discord",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("markethelm.alerts.alert_paths.user_config_dir", lambda: user_dir)

    update_user_env_vars({"DISCORD_WEBHOOK_URL": ""})

    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "ALERT_EMAIL_TO=alerts@example.com",
        "ALERT_WEBHOOK_FORMAT=discord",
    ]
    assert "DISCORD_WEBHOOK_URL" not in env_file.read_text(encoding="utf-8")


def test_apply_alert_defaults_merges_email_and_webhook() -> None:
    alert = {"notifications": ["email", "webhook"]}
    defaults = {"email_to": "a@example.com", "webhook_url": "https://example.com/hook"}
    merged = apply_alert_defaults(alert, defaults)
    assert merged["email_to"] == "a@example.com"
    assert merged["webhook_url"] == "https://example.com/hook"
