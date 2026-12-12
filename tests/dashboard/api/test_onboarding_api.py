"""First-run onboarding API in local single-user and hosted account mode."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import markethelm.dashboard.api.onboarding as onboarding_api
import markethelm.services.api_client as api_client
from markethelm.dashboard.api import refresh as refresh_api
from markethelm.dashboard.main import app
from markethelm.storage.database import get_connection, init_database


class _Loader:
    def __init__(self, latest=None):
        self.latest = latest

    def get_latest_date(self):
        return self.latest

    def needs_fetch_for_latest_trading_day(self):
        return self.latest is None


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def local_env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MARKETHELM_ALERTS_CONFIG", str(tmp_path / ".markethelm" / "alerts.json"))
    monkeypatch.setattr(onboarding_api, "_PROJECT_ROOT", tmp_path / "no-repo")
    loader = _Loader()
    monkeypatch.setattr(onboarding_api.data_loader, "get_data_loader", lambda: loader)
    monkeypatch.setattr(onboarding_api, "_verify_cache", {})
    monkeypatch.setattr(onboarding_api, "_rejected_keys", set())
    monkeypatch.setattr(
        refresh_api,
        "refresh_status",
        {
            "is_running": False,
            "last_refresh": None,
            "last_status": "idle",
            "progress": "Idle.",
            "error_code": None,
            "started_at": None,
        },
    )
    return loader


def test_fresh_local_install_starts_at_data_source(client, local_env):
    body = client.get("/api/onboarding").json()

    assert body["mode"] == "local"
    assert body["show"] is True
    assert body["current_step"] == "data_source"
    assert body["steps"]["data_source"] == {
        "done": False,
        "provider": "finnhub",
        "key_configured": False,
        "key_rejected": False,
        "can_configure": True,
    }
    assert body["steps"]["first_collection"]["done"] is False
    assert body["steps"]["first_watch"] == {"done": False, "active_watches": 0}


def test_placeholder_key_counts_as_not_configured(client, local_env, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "your-api-key-here")

    body = client.get("/api/onboarding").json()

    assert body["current_step"] == "data_source"
    assert body["steps"]["data_source"]["key_configured"] is False


def test_saving_key_writes_user_env_and_verifies(client, local_env, tmp_path, monkeypatch):
    calls = []

    def fake_check(api_key, **_kwargs):
        calls.append(api_key)
        return {"ok": True, "code": "ok", "message": "Finnhub is reachable and the key works."}

    monkeypatch.setattr(onboarding_api, "check_finnhub_access", fake_check)
    response = client.put("/api/onboarding/data-source", json={"api_key": "  abc123  "})

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert calls == ["abc123"]
    env_file = (tmp_path / ".markethelm" / ".env").read_text(encoding="utf-8")
    assert "FINNHUB_API_KEY=abc123" in env_file
    assert "abc123" not in response.text
    body = client.get("/api/onboarding").json()
    assert body["current_step"] == "first_collection"
    assert body["steps"]["data_source"]["key_configured"] is True


@pytest.mark.parametrize("bad", ["has space", "a=b", "line\nbreak"])
def test_saving_key_rejects_unsafe_values(client, local_env, bad):
    assert client.put("/api/onboarding/data-source", json={"api_key": bad}).status_code == 400


def test_verify_reports_missing_key_without_calling_provider(client, local_env, monkeypatch):
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *_a, **_k: pytest.fail("provider must not be called"),
    )
    body = client.post("/api/onboarding/verify-data-source").json()
    assert body == {
        "ok": False,
        "code": "missing_key",
        "message": "No Finnhub API key is configured.",
    }


def test_verify_caches_definitive_results_but_not_network_errors(client, local_env, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "key-1")
    results = [
        {"ok": False, "code": "unreachable", "message": "down"},
        {"ok": False, "code": "unauthorized", "message": "bad key"},
    ]
    calls = []

    def fake_check(api_key, **_kwargs):
        calls.append(api_key)
        return results[len(calls) - 1]

    monkeypatch.setattr(onboarding_api, "check_finnhub_access", fake_check)
    assert client.post("/api/onboarding/verify-data-source").json()["code"] == "unreachable"
    assert client.post("/api/onboarding/verify-data-source").json()["code"] == "unauthorized"
    assert client.post("/api/onboarding/verify-data-source").json()["code"] == "unauthorized"
    assert calls == ["key-1", "key-1"]


def test_collection_step_reports_refresh_progress_and_errors(client, local_env, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "key-1")
    refresh_api.refresh_status.update(
        {"last_status": "error", "error_code": "collection_failed", "progress": "Refresh failed."}
    )
    collection = client.get("/api/onboarding").json()["steps"]["first_collection"]
    assert collection["refresh"]["error_code"] == "collection_failed"
    assert collection["done"] is False

    local_env.latest = "2026-12-04"
    body = client.get("/api/onboarding").json()
    assert body["current_step"] == "first_watch"
    assert body["steps"]["first_collection"]["latest_date"] == "2026-12-04"


def test_first_watch_completes_and_persists_once(client, local_env, tmp_path, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "key-1")
    local_env.latest = "2026-12-04"

    response = client.post(
        "/api/onboarding/first-watch",
        json={"symbol": " aapl ", "operator": "less_than", "value": 150},
    )
    assert response.status_code == 200, response.text
    alert = response.json()["alert"]
    assert alert["condition"] == {
        "type": "price_threshold",
        "symbol": "AAPL",
        "operator": "less_than",
        "value": 150.0,
    }
    status = response.json()["status"]
    assert status["completed"] is True and status["show"] is False

    saved = json.loads((tmp_path / ".markethelm" / "alerts.json").read_text(encoding="utf-8"))
    assert [a["id"] for a in saved["alerts"]] == [alert["id"]]
    state = json.loads((tmp_path / ".markethelm" / "onboarding.json").read_text())
    assert state["completed_at"]

    duplicate = client.post(
        "/api/onboarding/first-watch",
        json={"symbol": "AAPL", "operator": "less_than", "value": 150},
    )
    assert duplicate.status_code == 409

    # Completion sticks even if the watch is later removed.
    (tmp_path / ".markethelm" / "alerts.json").write_text('{"alerts": []}', encoding="utf-8")
    assert client.get("/api/onboarding").json()["show"] is False


@pytest.mark.parametrize(
    "payload",
    [
        {"symbol": "AAPL", "operator": "less_than", "value": 0},
        {"symbol": "AAPL", "operator": "less_than", "value": -1},
        {"symbol": "AAPL", "operator": "equals", "value": 10},
        {"symbol": "   ", "operator": "less_than", "value": 10},
    ],
)
def test_first_watch_rejects_invalid_input(client, local_env, payload):
    assert client.post("/api/onboarding/first-watch", json=payload).status_code in {400, 422}


@pytest.mark.parametrize("raw_token", ["Infinity", "-Infinity", "NaN"])
def test_first_watch_rejects_nonfinite_price(client, local_env, raw_token):
    body = json.dumps({"symbol": "AAPL", "operator": "less_than", "value": 0}).replace(
        '"value": 0', f'"value": {raw_token}'
    )
    response = client.post(
        "/api/onboarding/first-watch",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code in {400, 422}


def test_saved_market_data_completes_data_source_without_a_key(client, local_env):
    """A previous collection is enough even if the Finnhub key later disappeared."""
    local_env.latest = "2026-12-04"
    body = client.get("/api/onboarding").json()

    assert body["steps"]["data_source"]["done"] is True
    assert body["steps"]["data_source"]["key_configured"] is False
    assert body["current_step"] == "first_watch"


def test_corrupt_local_onboarding_state_is_treated_as_empty(client, local_env, tmp_path):
    state_path = tmp_path / ".markethelm" / "onboarding.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{not-json", encoding="utf-8")

    body = client.get("/api/onboarding").json()

    assert body["show"] is True
    assert body["dismissed"] is False
    assert body["completed"] is False


def test_dismissal_persists_and_can_be_reopened(client, local_env, tmp_path):
    dismissed = client.put("/api/onboarding", json={"dismissed": True}).json()
    assert dismissed["dismissed"] is True and dismissed["show"] is False
    assert client.get("/api/onboarding").json()["show"] is False

    reopened = client.put("/api/onboarding", json={"dismissed": False}).json()
    assert reopened["show"] is True


@pytest.fixture
def account_env(tmp_path, monkeypatch, local_env):
    db_path = tmp_path / "markethelm.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    init_database()
    return local_env


def _register(client, email):
    response = client.post(
        "/api/auth/register",
        json={"email": email, "password": "password123", "accept_terms": True},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_account_mode_requires_auth_and_isolates_state(client, account_env, monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "operator-key")
    account_env.latest = "2026-12-04"
    assert client.get("/api/onboarding").status_code == 401

    alice = _register(client, "alice@example.com")
    bob = _register(client, "bob@example.com")

    body = client.get("/api/onboarding", headers=alice).json()
    assert body["mode"] == "account"
    assert body["steps"]["data_source"]["can_configure"] is False
    assert body["current_step"] == "first_watch"

    created = client.post(
        "/api/onboarding/first-watch",
        json={"symbol": "MSFT", "operator": "greater_than", "value": 500},
        headers=alice,
    )
    assert created.status_code == 200
    assert created.json()["status"]["completed"] is True

    client.put("/api/onboarding", json={"dismissed": True}, headers=bob)
    bob_status = client.get("/api/onboarding", headers=bob).json()
    assert bob_status["dismissed"] is True and bob_status["completed"] is False
    assert client.get("/api/onboarding", headers=alice).json()["dismissed"] is False

    with get_connection() as conn:
        rows = conn.execute("SELECT COUNT(*) AS n FROM user_onboarding").fetchone()
    assert rows["n"] == 2


def test_account_mode_cannot_set_operator_key(client, account_env):
    alice = _register(client, "carol@example.com")
    response = client.put("/api/onboarding/data-source", json={"api_key": "abc"}, headers=alice)
    assert response.status_code == 403


def test_onboarding_state_is_deleted_with_account(client, account_env):
    headers = _register(client, "dave@example.com")
    client.put("/api/onboarding", json={"dismissed": True}, headers=headers)
    deleted = client.request(
        "DELETE",
        "/api/auth/account",
        json={"current_password": "password123", "confirmation": "DELETE"},
        headers=headers,
    )
    assert deleted.status_code == 200
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM user_onboarding").fetchone()["n"] == 0


def test_refresh_without_key_reports_missing_api_key(client, local_env, monkeypatch):
    monkeypatch.setattr(refresh_api, "_has_refresh_credentials", lambda _root: False)
    started = client.post("/api/refresh").json()
    assert started["status"] == "error"
    status = client.get("/api/refresh/status").json()
    assert status["error_code"] == "missing_api_key"
    refresh = client.get("/api/onboarding").json()["steps"]["first_collection"]["refresh"]
    assert refresh["error_code"] == "missing_api_key"


def test_rejected_key_keeps_data_source_step_open_until_a_key_works(client, local_env, monkeypatch):
    results = iter(
        [
            {"ok": False, "code": "unauthorized", "message": "Finnhub rejected the API key."},
            {"ok": True, "code": "ok", "message": "Finnhub is reachable and the key works."},
        ]
    )
    monkeypatch.setattr(onboarding_api, "check_finnhub_access", lambda *_a, **_k: next(results))

    rejected = client.put("/api/onboarding/data-source", json={"api_key": "typo1"})
    assert rejected.json()["ok"] is False
    body = client.get("/api/onboarding").json()
    assert body["current_step"] == "data_source"
    assert body["steps"]["data_source"]["key_configured"] is True
    assert body["steps"]["data_source"]["key_rejected"] is True

    accepted = client.put("/api/onboarding/data-source", json={"api_key": "good1"})
    assert accepted.json()["ok"] is True
    body = client.get("/api/onboarding").json()
    assert body["current_step"] == "first_collection"
    assert body["steps"]["data_source"]["key_rejected"] is False
