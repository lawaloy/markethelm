"""CLI, dashboard and storage share one default market-data directory."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from markethelm.alerts.price_history import resolve_market_data_dir
from markethelm.cli import forecast_commands
from markethelm.cli.backtest_commands import build_parser as build_backtest_parser
from markethelm.core.paths import default_data_dir, user_config_dir
from markethelm.dashboard.services.data_loader import default_data_dir as loader_default
from markethelm.storage.data_storage import DataStorage


def _fake_home(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


@pytest.fixture
def isolated_home(monkeypatch, tmp_path):
    monkeypatch.delenv("DATA_DIR", raising=False)
    return _fake_home(monkeypatch, tmp_path)


def test_user_config_dir_is_dot_markethelm_in_home(isolated_home):
    assert user_config_dir() == isolated_home / ".markethelm"


def test_default_data_dir_is_under_user_config(isolated_home):
    expected = (isolated_home / ".markethelm" / "data").resolve()
    assert default_data_dir() == expected
    assert loader_default() == expected
    assert resolve_market_data_dir() == expected


def test_data_dir_env_wins(monkeypatch, isolated_home, tmp_path):
    target = tmp_path / "custom" / "market-data"
    target.mkdir(parents=True)
    monkeypatch.setenv("DATA_DIR", str(target))

    assert default_data_dir() == target.resolve()
    assert loader_default() == target.resolve()
    assert resolve_market_data_dir() == target.resolve()
    assert DataStorage().data_dir == target.resolve()


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_data_dir_env_uses_user_default(monkeypatch, isolated_home, blank):
    monkeypatch.setenv("DATA_DIR", blank)
    expected = (isolated_home / ".markethelm" / "data").resolve()
    assert default_data_dir() == expected
    assert DataStorage().data_dir == expected
    assert expected.is_dir()


def test_datastorage_and_dashboard_share_the_default(isolated_home):
    storage = DataStorage()
    expected = (isolated_home / ".markethelm" / "data").resolve()
    assert storage.data_dir == expected
    assert expected.is_dir()
    assert loader_default() == expected


def test_explicit_data_dir_wins_over_default_and_env(monkeypatch, isolated_home, tmp_path):
    env_dir = tmp_path / "from-env"
    explicit = tmp_path / "explicit"
    env_dir.mkdir()
    explicit.mkdir()
    monkeypatch.setenv("DATA_DIR", str(env_dir))

    assert DataStorage(data_dir=str(explicit)).data_dir == explicit
    assert resolve_market_data_dir(explicit) == explicit


def test_backtest_and_forecast_default_to_the_shared_path(monkeypatch, isolated_home, tmp_path):
    expected = (isolated_home / ".markethelm" / "data").resolve()
    backtest = build_backtest_parser().parse_args([])
    assert backtest.data_dir is None

    calls = {}

    def fake_report(*, data_dir, days, protocol_version):
        calls["data_dir"] = Path(data_dir)
        return {"ok": True}

    monkeypatch.setattr(forecast_commands, "forward_report", fake_report)
    monkeypatch.setattr(forecast_commands, "configure_logging", lambda: None)
    assert forecast_commands.main(["report"]) == 0
    assert calls["data_dir"] == expected

    target = tmp_path / "other"
    target.mkdir()
    monkeypatch.setenv("DATA_DIR", str(target))
    calls.clear()
    assert forecast_commands.main(["report"]) == 0
    assert calls["data_dir"] == target.resolve()
