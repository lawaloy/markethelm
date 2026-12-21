"""Terms re-acceptance: session payloads report it and POST /api/auth/accept-terms records it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import markethelm.dashboard.api.auth as auth_api
from markethelm.dashboard.main import app
from markethelm.legal import LEGAL_DOCUMENTS_VERSION
from markethelm.storage.database import get_connection, init_database

NEW_VERSION = "2027-01-15"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def multi_user_env(tmp_path, monkeypatch):
    db_path = tmp_path / "markethelm.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    init_database()


def _register(client, email="user@example.com") -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "password123",
            "accept_terms": True,
            "terms_version": LEGAL_DOCUMENTS_VERSION,
        },
    )
    assert response.status_code == 200
    return response.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _set_stored_version(version):
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET terms_version = ?, terms_accepted_at = CASE WHEN ? IS NULL "
            "THEN NULL ELSE terms_accepted_at END",
            (version, version),
        )


def _stored():
    with get_connection() as conn:
        return conn.execute("SELECT terms_version, terms_accepted_at FROM users").fetchone()


def test_new_account_is_on_the_current_version(client, multi_user_env):
    registered = _register(client)["user"]
    assert registered["current_terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert registered["requires_terms_reacceptance"] is False

    login = client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "password123"}
    )
    assert login.json()["user"]["requires_terms_reacceptance"] is False

    me = client.get("/api/auth/me", headers=_auth(login.json()["access_token"]))
    assert me.status_code == 200
    assert me.json()["terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert me.json()["current_terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert me.json()["requires_terms_reacceptance"] is False


@pytest.mark.parametrize("stored_version", ["2026-01-01-draft", None])
def test_older_or_missing_version_requires_reacceptance(
    client, multi_user_env, monkeypatch, stored_version
):
    token = _register(client)["access_token"]
    _set_stored_version(stored_version)
    monkeypatch.setattr(auth_api, "LEGAL_DOCUMENTS_VERSION", NEW_VERSION)

    me = client.get("/api/auth/me", headers=_auth(token)).json()
    assert me["terms_version"] == stored_version
    assert me["current_terms_version"] == NEW_VERSION
    assert me["requires_terms_reacceptance"] is True

    login = client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "password123"}
    )
    assert login.json()["user"]["requires_terms_reacceptance"] is True


def test_bumped_version_requires_reacceptance_for_sign_up_version(
    client, multi_user_env, monkeypatch
):
    token = _register(client)["access_token"]
    monkeypatch.setattr(auth_api, "LEGAL_DOCUMENTS_VERSION", NEW_VERSION)
    me = client.get("/api/auth/me", headers=_auth(token)).json()
    assert me["terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert me["requires_terms_reacceptance"] is True


def test_accept_terms_updates_database_and_clears_flag(client, multi_user_env, monkeypatch):
    token = _register(client)["access_token"]
    _set_stored_version(None)
    monkeypatch.setattr(auth_api, "LEGAL_DOCUMENTS_VERSION", NEW_VERSION)

    response = client.post(
        "/api/auth/accept-terms",
        headers=_auth(token),
        json={"accepted_terms": True, "terms_version": NEW_VERSION},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["terms_version"] == NEW_VERSION
    assert body["current_terms_version"] == NEW_VERSION
    assert body["requires_terms_reacceptance"] is False
    assert body["terms_accepted_at"]

    row = _stored()
    assert row["terms_version"] == NEW_VERSION
    assert row["terms_accepted_at"] == body["terms_accepted_at"]
    assert (
        client.get("/api/auth/me", headers=_auth(token)).json()["requires_terms_reacceptance"]
        is False
    )


def test_accept_terms_without_version_records_current_version(client, multi_user_env):
    token = _register(client)["access_token"]
    _set_stored_version(None)
    response = client.post(
        "/api/auth/accept-terms", headers=_auth(token), json={"accepted_terms": True}
    )
    assert response.status_code == 200
    assert _stored()["terms_version"] == LEGAL_DOCUMENTS_VERSION


def test_accept_terms_rejects_blank_terms_version(client, multi_user_env):
    """An empty version is not omitted; do not record acceptance against a blank display."""
    token = _register(client)["access_token"]
    _set_stored_version(None)
    response = client.post(
        "/api/auth/accept-terms",
        headers=_auth(token),
        json={"accepted_terms": True, "terms_version": ""},
    )
    assert response.status_code == 409
    assert _stored()["terms_version"] is None
    assert _stored()["terms_accepted_at"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"accepted_terms": False},
        {"accepted_terms": False, "terms_version": LEGAL_DOCUMENTS_VERSION},
    ],
)
def test_accept_terms_requires_explicit_confirmation(client, multi_user_env, body):
    token = _register(client)["access_token"]
    _set_stored_version(None)
    response = client.post("/api/auth/accept-terms", headers=_auth(token), json=body)
    assert response.status_code == 400
    assert "Accept the Terms" in response.json()["detail"]
    assert _stored()["terms_version"] is None
    assert _stored()["terms_accepted_at"] is None


def test_accept_terms_rejects_stale_displayed_version(client, multi_user_env, monkeypatch):
    token = _register(client)["access_token"]
    _set_stored_version(None)
    monkeypatch.setattr(auth_api, "LEGAL_DOCUMENTS_VERSION", NEW_VERSION)
    response = client.post(
        "/api/auth/accept-terms",
        headers=_auth(token),
        json={"accepted_terms": True, "terms_version": LEGAL_DOCUMENTS_VERSION},
    )
    assert response.status_code == 409
    assert _stored()["terms_version"] is None


def test_accept_terms_requires_authentication(client, multi_user_env):
    _register(client)
    assert client.post("/api/auth/accept-terms", json={"accepted_terms": True}).status_code == 401
    assert (
        client.post(
            "/api/auth/accept-terms", headers=_auth("not-a-token"), json={"accepted_terms": True}
        ).status_code
        == 401
    )


def test_accept_terms_is_501_in_local_mode(client, monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    assert client.post("/api/auth/accept-terms", json={"accepted_terms": True}).status_code == 501
    assert client.get("/api/auth/me").status_code == 501
