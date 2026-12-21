"""Closed-pilot sign-up gate: invite code and/or email allowlist."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from markethelm.dashboard.main import app
from markethelm.legal import LEGAL_DOCUMENTS_VERSION
from markethelm.storage.database import get_connection, init_database

INVITE_ENV = "MARKETHELM_PILOT_INVITE_CODE"
ALLOWLIST_ENV = "MARKETHELM_PILOT_ALLOWLIST_EMAILS"
CODE = "pilot-Secret-2027"
ALLOWED = "vip@example.com"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def multi_user_env(tmp_path, monkeypatch):
    db_path = tmp_path / "markethelm.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    monkeypatch.delenv(INVITE_ENV, raising=False)
    monkeypatch.delenv(ALLOWLIST_ENV, raising=False)
    init_database()


def _register(client, email, invite_code=None):
    body = {
        "email": email,
        "password": "password123",
        "accept_terms": True,
        "terms_version": LEGAL_DOCUMENTS_VERSION,
    }
    if invite_code is not None:
        body["invite_code"] = invite_code
    return client.post("/api/auth/register", json=body)


def _user_count() -> int:
    with get_connection() as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def _status(client) -> dict:
    response = client.get("/api/auth/sign-up")
    assert response.status_code == 200
    return response.json()


OPEN = {"closed_pilot": False, "invite_code_enabled": False, "invite_code_required": False}


def test_open_mode_when_unset(client, multi_user_env):
    assert _status(client) == OPEN
    assert _register(client, "anyone@example.com").status_code == 200


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_settings_keep_sign_up_open(client, multi_user_env, monkeypatch, blank):
    monkeypatch.setenv(INVITE_ENV, blank)
    monkeypatch.setenv(ALLOWLIST_ENV, f" {blank},{blank} ")
    assert _status(client) == OPEN
    assert _register(client, "anyone@example.com").status_code == 200


def test_open_mode_ignores_a_sent_invite_code(client, multi_user_env):
    assert _register(client, "anyone@example.com", "whatever").status_code == 200


def test_invite_code_mode_accepts_matching_code(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(INVITE_ENV, CODE)
    assert _status(client) == {
        "closed_pilot": True,
        "invite_code_enabled": True,
        "invite_code_required": True,
    }
    assert _register(client, "tester@example.com", f"  {CODE} ").status_code == 200


def test_invite_code_env_whitespace_is_stripped(client, multi_user_env, monkeypatch):
    """Padding in MARKETHELM_PILOT_INVITE_CODE must not lock out a matching code."""
    monkeypatch.setenv(INVITE_ENV, f"  {CODE}  ")
    assert _status(client) == {
        "closed_pilot": True,
        "invite_code_enabled": True,
        "invite_code_required": True,
    }
    assert _register(client, "tester@example.com", CODE).status_code == 200


@pytest.mark.parametrize("invite_code", [None, "", "   ", "wrong-code", CODE.upper(), CODE + "x"])
def test_invite_code_mode_blocks_missing_or_wrong_code(
    client, multi_user_env, monkeypatch, invite_code
):
    monkeypatch.setenv(INVITE_ENV, CODE)
    response = _register(client, "tester@example.com", invite_code)
    assert response.status_code == 403
    assert "closed pilot" in response.json()["detail"]
    assert _user_count() == 0


def test_allowlist_mode_matches_case_insensitively(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(ALLOWLIST_ENV, f" other@example.com ,  {ALLOWED.upper()} ,,")
    assert _status(client) == {
        "closed_pilot": True,
        "invite_code_enabled": False,
        "invite_code_required": False,
    }
    assert _register(client, "  VIP@Example.COM ").status_code == 200


def test_allowlist_mode_blocks_other_emails_even_with_a_code(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(ALLOWLIST_ENV, ALLOWED)
    response = _register(client, "stranger@example.com", CODE)
    assert response.status_code == 403
    assert _user_count() == 0


def test_combined_mode_accepts_code_or_allowlisted_email(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(INVITE_ENV, CODE)
    monkeypatch.setenv(ALLOWLIST_ENV, ALLOWED)
    assert _status(client) == {
        "closed_pilot": True,
        "invite_code_enabled": True,
        "invite_code_required": False,
    }
    assert _register(client, "adhoc@example.com", CODE).status_code == 200
    assert _register(client, "VIP@example.com").status_code == 200
    assert _register(client, "VIP@example.com ", "wrong").status_code == 400  # duplicate email


@pytest.mark.parametrize("invite_code", [None, "wrong-code"])
def test_combined_mode_blocks_uninvited_without_code(
    client, multi_user_env, monkeypatch, invite_code
):
    monkeypatch.setenv(INVITE_ENV, CODE)
    monkeypatch.setenv(ALLOWLIST_ENV, ALLOWED)
    response = _register(client, "stranger@example.com", invite_code)
    assert response.status_code == 403
    assert _user_count() == 0


def test_gate_runs_before_account_creation_and_does_not_reveal_existing_accounts(
    client, multi_user_env, monkeypatch
):
    assert _register(client, "taken@example.com").status_code == 200
    monkeypatch.setenv(INVITE_ENV, CODE)
    blocked = _register(client, "taken@example.com")
    assert blocked.status_code == 403
    assert "exists" not in blocked.json()["detail"]


def test_terms_checks_still_apply_in_pilot_mode(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(INVITE_ENV, CODE)
    response = client.post(
        "/api/auth/register",
        json={"email": "tester@example.com", "password": "password123", "invite_code": CODE},
    )
    assert response.status_code == 400


def test_sign_up_status_never_leaks_code_or_allowlist(client, multi_user_env, monkeypatch):
    monkeypatch.setenv(INVITE_ENV, CODE)
    monkeypatch.setenv(ALLOWLIST_ENV, ALLOWED)
    response = client.get("/api/auth/sign-up")
    assert set(response.json()) == {"closed_pilot", "invite_code_enabled", "invite_code_required"}
    assert CODE not in response.text
    assert ALLOWED not in response.text
    blocked = _register(client, "stranger@example.com", "wrong")
    assert CODE not in blocked.text
    assert ALLOWED not in blocked.text


def test_sign_up_status_is_501_in_local_mode(client, monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    assert client.get("/api/auth/sign-up").status_code == 501
