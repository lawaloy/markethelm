"""Legal pages are public, and sign-up records terms acceptance."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import markethelm.storage.database as database
from markethelm.dashboard.main import app
from markethelm.legal import LEGAL_DOCUMENTS_VERSION
from markethelm.storage.database import get_connection, init_database


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def multi_user_env(tmp_path, monkeypatch):
    db_path = tmp_path / "markethelm.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    init_database()


def test_legal_index_and_documents_are_public(client, multi_user_env):
    index = client.get("/api/legal")
    assert index.status_code == 200
    assert index.json() == {"version": LEGAL_DOCUMENTS_VERSION, "documents": ["terms", "privacy"]}

    for kind in ("terms", "privacy"):
        response = client.get(f"/api/legal/{kind}")
        assert response.status_code == 200
        body = response.json()
        assert body["kind"] == kind
        assert body["draft"] is True
        assert body["blocks"]

    assert client.get("/api/legal/unknown").status_code == 404


def test_register_requires_terms_acceptance(client, multi_user_env):
    response = client.post(
        "/api/auth/register",
        json={"email": "no-terms@example.com", "password": "password123"},
    )
    assert response.status_code == 400
    assert "Terms of Service" in response.json()["detail"]
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0


def test_register_rejects_stale_terms_version(client, multi_user_env):
    response = client.post(
        "/api/auth/register",
        json={
            "email": "stale@example.com",
            "password": "password123",
            "accept_terms": True,
            "terms_version": "1999-01-01",
        },
    )
    assert response.status_code == 409


def test_register_rejects_blank_terms_version(client, multi_user_env):
    """An empty version is not the current documents; do not treat it as omitted."""
    response = client.post(
        "/api/auth/register",
        json={
            "email": "blank-terms@example.com",
            "password": "password123",
            "accept_terms": True,
            "terms_version": "",
        },
    )
    assert response.status_code == 409
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0


def test_register_stores_acceptance_timestamp_and_version(client, multi_user_env):
    response = client.post(
        "/api/auth/register",
        json={
            "email": "accepted@example.com",
            "password": "password123",
            "accept_terms": True,
            "terms_version": LEGAL_DOCUMENTS_VERSION,
        },
    )
    assert response.status_code == 200
    user = response.json()["user"]
    assert user["terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert user["terms_accepted_at"]

    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {response.json()['access_token']}"},
    )
    assert me.json()["terms_version"] == LEGAL_DOCUMENTS_VERSION
    with get_connection() as conn:
        row = conn.execute(
            "SELECT terms_version, terms_accepted_at, created_at FROM users"
        ).fetchone()
    assert row["terms_version"] == LEGAL_DOCUMENTS_VERSION
    assert row["terms_accepted_at"] == row["created_at"]


def test_terms_migration_leaves_existing_accounts_unaccepted(tmp_path, monkeypatch):
    """Accounts created before migration 11 must not be backfilled as consenting."""
    db_path = tmp_path / "legacy.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    with monkeypatch.context() as legacy:
        legacy.setattr(database, "_MIGRATIONS", database._MIGRATIONS[:10])
        legacy.setattr(database, "LATEST_SCHEMA_VERSION", 10)
        database.init_database()
        with database.get_connection() as conn:
            conn.execute(
                "INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                ("legacy", "legacy@example.com", "x", "2026-01-01T00:00:00+00:00"),
            )

    database.init_database()
    with database.get_connection() as conn:
        row = conn.execute(
            "SELECT terms_version, terms_accepted_at FROM users WHERE id = 'legacy'"
        ).fetchone()
    assert row["terms_version"] is None
    assert row["terms_accepted_at"] is None
