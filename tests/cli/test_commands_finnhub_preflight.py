"""Bare `markethelm` must fail fast instead of hanging on an unusable Finnhub key."""

from unittest.mock import patch

import pytest

from markethelm.cli import commands
from markethelm.services.api_client import configured_finnhub_key, is_placeholder_api_key


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    monkeypatch.setattr("markethelm.cli.commands.load_environment", lambda: None)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.setattr("sys.argv", ["markethelm"])


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "your-api-key-here",
        "your_finnhub_api_key",
        '"your-api-key-here"',
        "<FINNHUB_API_KEY>",
        "changeme",
        "xxxxxxxx",
        "placeholder",
    ],
)
def test_placeholder_keys_are_not_configured(value):
    assert is_placeholder_api_key(value)


def test_real_looking_key_is_configured(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", " c1abc2def3ghi4 ")
    assert not is_placeholder_api_key("c1abc2def3ghi4")
    assert configured_finnhub_key() == "c1abc2def3ghi4"


@pytest.mark.parametrize("value", [None, "your-api-key-here"])
def test_missing_or_placeholder_key_exits_before_collection(value, monkeypatch, caplog):
    if value is not None:
        monkeypatch.setenv("FINNHUB_API_KEY", value)

    with patch("markethelm.cli.commands.check_finnhub_access") as check:
        with patch("markethelm.cli.commands.StockTrackerWorkflow") as ctor:
            assert commands.main() == 2

    check.assert_not_called()
    ctor.assert_not_called()
    assert "FINNHUB_API_KEY is missing or still a placeholder" in caplog.text
    assert "markethelm-web" in caplog.text


@pytest.mark.parametrize("code", ["unauthorized", "unreachable"])
def test_rejected_or_unreachable_key_exits_before_collection(code, monkeypatch, caplog):
    monkeypatch.setenv("FINNHUB_API_KEY", "c1abc2def3ghi4")
    result = {"ok": False, "code": code, "message": f"Finnhub said {code}."}

    with patch("markethelm.cli.commands.check_finnhub_access", return_value=result):
        with patch("markethelm.cli.commands.StockTrackerWorkflow") as ctor:
            assert commands.main() == 2

    ctor.assert_not_called()
    assert f"Finnhub said {code}." in caplog.text


@pytest.mark.parametrize("code", ["ok", "rate_limited"])
def test_working_or_throttled_key_runs_collection(code, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "c1abc2def3ghi4")
    result = {"ok": code == "ok", "code": code, "message": "Finnhub check."}

    with patch("markethelm.cli.commands.check_finnhub_access", return_value=result):
        with patch("markethelm.cli.commands.StockTrackerWorkflow") as ctor:
            with patch("markethelm.cli.commands.display_results"):
                ctor.return_value.run.return_value = {"success": True}
                assert commands.main() == 0

    ctor.return_value.run.assert_called_once()
