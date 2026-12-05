"""Tests for the markethelm-web console entrypoint."""

from unittest.mock import patch

import pytest

from markethelm.dashboard.dashboard_cli import main, parse_port


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, 8000),
        ("", 8000),
        ("9000", 9000),
        ("not-a-port", 8000),
        ("0", 8000),
        ("65536", 8000),
        ("-1", 8000),
    ],
)
def test_parse_port_soft_fails_invalid_values(raw: str | None, expected: int) -> None:
    assert parse_port(raw) == expected


def test_dashboard_cli_passes_env_to_uvicorn(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("UVICORN_RELOAD", "yes")

    with patch("uvicorn.run") as run:
        main([])

    run.assert_called_once_with(
        "markethelm.dashboard.main:app",
        host="127.0.0.1",
        port=9000,
        reload=True,
    )


def test_dashboard_cli_defaults_and_reload_false(monkeypatch) -> None:
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.setenv("UVICORN_RELOAD", "no")

    with patch("uvicorn.run") as run:
        main([])

    run.assert_called_once_with(
        "markethelm.dashboard.main:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
    )


def test_dashboard_cli_falls_back_when_port_invalid(monkeypatch) -> None:
    monkeypatch.setenv("PORT", "abc")
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("UVICORN_RELOAD", raising=False)

    with patch("uvicorn.run") as run:
        main([])

    run.assert_called_once_with(
        "markethelm.dashboard.main:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
    )


def test_help_prints_usage_without_starting_server(capsys) -> None:
    with patch("uvicorn.run") as run:
        with pytest.raises(SystemExit) as excinfo:
            main(["--help"])

    assert excinfo.value.code == 0
    run.assert_not_called()
    out = capsys.readouterr().out
    assert "markethelm-web" in out
    assert "--host" in out and "--port" in out


def test_flags_override_environment(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.delenv("UVICORN_RELOAD", raising=False)

    with patch("uvicorn.run") as run:
        main(["--host", "127.0.0.1", "--port", "8123", "--reload"])

    run.assert_called_once_with(
        "markethelm.dashboard.main:app",
        host="127.0.0.1",
        port=8123,
        reload=True,
    )


@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_invalid_port_flag_exits_with_usage_error(value, capsys) -> None:
    with patch("uvicorn.run") as run:
        with pytest.raises(SystemExit) as excinfo:
            main(["--port", value])

    assert excinfo.value.code == 2
    run.assert_not_called()
    assert "port" in capsys.readouterr().err


def test_unknown_argument_is_rejected() -> None:
    with patch("uvicorn.run") as run:
        with pytest.raises(SystemExit) as excinfo:
            main(["--bogus"])

    assert excinfo.value.code == 2
    run.assert_not_called()
