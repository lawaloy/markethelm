"""Paper decision history must use the authenticated account identity."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from markethelm.dashboard.main import app
from markethelm.storage.database import get_connection, init_database
from markethelm.storage.paper_execution import (
    execute_paper_order,
    fund_paper_account,
    set_paper_controls,
)
from markethelm.storage.paper_trading import record_paper_risk_decision
from markethelm.storage.session import create_access_token
from markethelm.storage.users import create_user, revoke_user_sessions
from markethelm.trading.risk import TradeProposal

NOW = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_users(tmp_path, monkeypatch):
    db = tmp_path / "paper-api.db"
    monkeypatch.setenv("MARKETHELM_DATABASE_URL", f"sqlite:///{db.as_posix()}")
    monkeypatch.setenv("MARKETHELM_AUTH_SECRET", "test-secret-min-16-chars")
    init_database()
    first = create_user("paper-api-one@example.com", "password123")
    second = create_user("paper-api-two@example.com", "password123")
    return first, second


def _proposal(proposal_id: str) -> TradeProposal:
    return TradeProposal(
        proposal_id=proposal_id,
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        reference_price=Decimal("100"),
        quote_at=NOW - timedelta(seconds=5),
        strategy_version="test-v1",
    )


def test_history_requires_auth_and_never_accepts_another_user_id(db_users):
    first, second = db_users
    record_paper_risk_decision(first["id"], _proposal("first-only"), market_open=True, now=NOW)
    record_paper_risk_decision(second["id"], _proposal("second-only"), market_open=True, now=NOW)
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        assert client.get("/api/paper/decisions").status_code == 401
        response = client.get(
            f"/api/paper/decisions?user_id={second['id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert [row["proposal_id"] for row in response.json()["decisions"]] == ["first-only"]


def test_history_is_unavailable_without_account_database(monkeypatch):
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    with TestClient(app) as client:
        response = client.get("/api/paper/decisions")
    assert response.status_code == 404


def test_history_rejects_revoked_session(db_users):
    first, _ = db_users
    token = create_access_token(first["id"])
    revoke_user_sessions(first["id"])
    with TestClient(app) as client:
        response = client.get("/api/paper/decisions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_new_account_activity_is_empty_and_reads_do_not_create_state(db_users):
    first, _ = db_users
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        portfolio = client.get("/api/paper/portfolio", headers={"Authorization": f"Bearer {token}"})
        orders = client.get("/api/paper/orders", headers={"Authorization": f"Bearer {token}"})
    assert portfolio.status_code == orders.status_code == 200
    assert portfolio.headers["cache-control"] == orders.headers["cache-control"] == "no-store"
    assert portfolio.json()["state"] == "not_started"
    assert portfolio.json()["cash"] is None
    assert portfolio.json()["positions"] == []
    assert orders.json() == {"orders": []}
    with get_connection() as conn:
        assert (
            conn.execute(
                "SELECT 1 FROM paper_accounts WHERE user_id = ?", (first["id"],)
            ).fetchone()
            is None
        )


def test_paper_portfolio_and_orders_are_scoped_to_authenticated_account(db_users):
    first, second = db_users
    for user in (first, second):
        fund_paper_account(user["id"], Decimal("500"), now=NOW)
        set_paper_controls(user["id"], trading_enabled=True, kill_switch=False)
    assert execute_paper_order(
        first["id"], _proposal("shared"), market_open=True, now=NOW
    ).decision.approved
    second_proposal = TradeProposal(
        proposal_id="shared",
        symbol="MSFT",
        side="BUY",
        quantity=Decimal("1"),
        reference_price=Decimal("80"),
        quote_at=NOW - timedelta(seconds=5),
        strategy_version="test-v1",
    )
    assert execute_paper_order(
        second["id"], second_proposal, market_open=True, now=NOW
    ).decision.approved
    assert execute_paper_order(
        first["id"], _proposal("first-newer"), market_open=True, now=NOW
    ).decision.approved
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        portfolio = client.get(f"/api/paper/portfolio?user_id={second['id']}", headers=headers)
        orders = client.get(f"/api/paper/orders?user_id={second['id']}&limit=1", headers=headers)
    assert portfolio.status_code == orders.status_code == 200
    assert portfolio.json()["cash"] == "300"
    assert portfolio.json()["positions"][0]["symbol"] == "AAPL"
    assert portfolio.json()["positions"][0]["quantity"] == "2"
    assert [row["symbol"] for row in orders.json()["orders"]] == ["AAPL"]
    assert [row["proposal_id"] for row in orders.json()["orders"]] == ["first-newer"]
    assert orders.json()["orders"][0]["fill"]["price"] == "100"
    assert "user_id" not in orders.json()["orders"][0]


def test_unverified_paper_state_fails_closed_without_exposing_balances(db_users):
    first, _ = db_users
    fund_paper_account(first["id"], Decimal("500"), now=NOW)
    with get_connection() as conn:
        conn.execute("UPDATE paper_accounts SET cash = '900' WHERE user_id = ?", (first["id"],))
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        portfolio = client.get("/api/paper/portfolio", headers={"Authorization": f"Bearer {token}"})
        orders = client.get("/api/paper/orders", headers={"Authorization": f"Bearer {token}"})
    for response in (portfolio, orders):
        assert response.status_code == 409
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"detail": "Paper account state could not be verified."}


def test_unfunded_account_with_state_does_not_look_empty(db_users):
    first, _ = db_users
    record_paper_risk_decision(first["id"], _proposal("unfunded"), market_open=True, now=NOW)
    with get_connection() as conn:
        conn.execute("UPDATE paper_accounts SET cash = '50' WHERE user_id = ?", (first["id"],))
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        portfolio = client.get("/api/paper/portfolio", headers=headers)
        orders = client.get("/api/paper/orders", headers=headers)
    for response in (portfolio, orders):
        assert response.status_code == 409
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"detail": "Paper account state could not be verified."}
        assert "cash" not in response.json()
        assert "orders" not in response.json()
        assert "state" not in response.json()


def test_activity_requires_auth_and_database_and_bounds_limit(db_users, monkeypatch):
    first, _ = db_users
    token = create_access_token(first["id"])
    with TestClient(app) as client:
        assert client.get("/api/paper/portfolio").status_code == 401
        assert client.get("/api/paper/orders").status_code == 401
        assert (
            client.get(
                "/api/paper/orders?limit=101", headers={"Authorization": f"Bearer {token}"}
            ).status_code
            == 422
        )
    monkeypatch.delenv("MARKETHELM_DATABASE_URL", raising=False)
    with TestClient(app) as client:
        assert client.get("/api/paper/portfolio").status_code == 404
        assert client.get("/api/paper/orders").status_code == 404
