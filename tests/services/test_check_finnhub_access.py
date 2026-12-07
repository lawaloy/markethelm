"""Finnhub reachability check used by onboarding; the key never leaks."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

import markethelm.services.api_client as api_client


def _response(status, payload=None, json_error=False):
    response = MagicMock(status_code=status)
    if json_error:
        response.json.side_effect = ValueError("not json")
    else:
        response.json.return_value = payload
    return response


@pytest.mark.parametrize(
    ("status", "payload", "code"),
    [
        (200, {"c": 190.1}, "ok"),
        (401, {"error": "Invalid API key"}, "unauthorized"),
        (403, {"error": "no access"}, "unauthorized"),
        (429, {}, "rate_limited"),
        (500, {}, "unexpected_response"),
        (200, {"error": "something"}, "unexpected_response"),
    ],
)
def test_status_mapping(monkeypatch, status, payload, code):
    get = MagicMock(return_value=_response(status, payload))
    monkeypatch.setattr(api_client.requests, "get", get)

    result = api_client.check_finnhub_access("secret-key")

    assert result["code"] == code
    assert result["ok"] is (code == "ok")
    assert "secret-key" not in str(result)
    _, kwargs = get.call_args
    assert kwargs["headers"] == {api_client.FINNHUB_TOKEN_HEADER: "secret-key"}
    assert "token" not in kwargs["params"]


def test_network_error_is_unreachable(monkeypatch, caplog):
    def boom(*_args, **_kwargs):
        raise requests.ConnectionError("https://finnhub.io/api/v1/quote failed")

    monkeypatch.setattr(api_client.requests, "get", boom)
    result = api_client.check_finnhub_access("secret-key")
    assert result["code"] == "unreachable"
    assert "secret-key" not in caplog.text


def test_missing_key_short_circuits(monkeypatch):
    monkeypatch.setattr(api_client.requests, "get", MagicMock(side_effect=AssertionError))
    assert api_client.check_finnhub_access("  ")["code"] == "missing_key"
