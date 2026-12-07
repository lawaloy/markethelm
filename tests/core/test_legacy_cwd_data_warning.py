"""Startup warns once about an old ./data folder that the shared default no longer reads."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

import markethelm.core.paths as paths
from markethelm.cli import commands
from markethelm.core.paths import legacy_cwd_data_warning, warn_about_legacy_cwd_data


@pytest.fixture
def checkout(monkeypatch, tmp_path):
    home = tmp_path / "home"
    cwd = tmp_path / "checkout"
    home.mkdir()
    cwd.mkdir()
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(home))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(paths, "_legacy_warning_emitted", False)
    return cwd, home


def _legacy_data(cwd: Path, name: str = "market_bars.sqlite") -> Path:
    legacy = cwd / "data"
    legacy.mkdir(exist_ok=True)
    (legacy / name).write_bytes(b"x")
    return legacy


def test_warns_when_cwd_data_has_markethelm_data_and_user_dir_missing(checkout):
    cwd, home = checkout
    legacy = _legacy_data(cwd)

    message = legacy_cwd_data_warning()

    assert message is not None
    target = (home / ".markethelm" / "data").resolve()
    assert str(legacy.resolve()) in message
    assert str(target) in message
    assert "cp -a" in message
    assert "Copy-Item" in message and "PowerShell" in message
    assert "DATA_DIR=data" in message
    # Nothing is moved or created.
    assert (legacy / "market_bars.sqlite").exists()
    assert not target.exists()


def test_alert_history_or_projection_report_counts_as_markethelm_data(checkout):
    cwd, _home = checkout
    _legacy_data(cwd, "alerts_history.json")
    assert legacy_cwd_data_warning() is not None

    (cwd / "data" / "alerts_history.json").unlink()
    (cwd / "data" / "projections_2026-12-04.md").write_text("x", encoding="utf-8")
    assert legacy_cwd_data_warning() is not None


def test_no_warning_for_empty_or_unrelated_cwd_data(checkout):
    cwd, _home = checkout
    assert legacy_cwd_data_warning() is None
    (cwd / "data" / "cache").mkdir(parents=True)
    (cwd / "data" / "notes.txt").write_text("x", encoding="utf-8")
    assert legacy_cwd_data_warning() is None


def test_no_warning_when_data_dir_is_set(checkout, monkeypatch, tmp_path):
    cwd, _home = checkout
    _legacy_data(cwd)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "elsewhere"))
    assert legacy_cwd_data_warning() is None


def test_no_warning_when_user_data_dir_already_has_data(checkout):
    cwd, home = checkout
    _legacy_data(cwd)
    user_data = home / ".markethelm" / "data"
    user_data.mkdir(parents=True)
    (user_data / "market_bars.sqlite").write_bytes(b"y")
    assert legacy_cwd_data_warning() is None


def test_no_warning_when_cwd_is_the_user_config_dir(checkout, monkeypatch):
    _cwd, home = checkout
    config = home / ".markethelm"
    config.mkdir()
    _legacy_data(config)
    monkeypatch.chdir(config)
    assert legacy_cwd_data_warning() is None


def test_warning_is_logged_once_per_process(checkout, caplog):
    cwd, _home = checkout
    _legacy_data(cwd)

    with caplog.at_level(logging.WARNING, logger="markethelm.core.paths"):
        warn_about_legacy_cwd_data()
        warn_about_legacy_cwd_data()

    messages = [r for r in caplog.records if "Found MarketHelm data" in r.getMessage()]
    assert len(messages) == 1


def test_cli_entry_checks_legacy_data_after_loading_env(monkeypatch):
    calls = []
    monkeypatch.setattr(commands, "load_environment", lambda: calls.append("env"))
    monkeypatch.setattr(commands, "warn_about_legacy_cwd_data", lambda: calls.append("warn"))
    monkeypatch.setattr(commands.backtest_commands, "main", lambda argv: 0)
    monkeypatch.setattr("sys.argv", ["markethelm", "backtest"])

    with pytest.raises(SystemExit):
        commands.main()

    assert calls == ["env", "warn"]
