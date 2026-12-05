"""Every human-readable alert message carries the investment disclaimer."""

import re
from pathlib import Path

import pytest

from markethelm.alerts.notifiers.email_delivery import ALERT_DISCLAIMER, format_alert_email
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier

EVENT = {
    "alert_id": "a1",
    "alert_name": "AAPL drop",
    "symbols": ["AAPL"],
    "condition_type": "price_threshold",
    "timestamp": "2026-12-04T15:00:00",
}
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_alert_email_body_has_disclaimer():
    _subject, body = format_alert_email(EVENT)
    assert ALERT_DISCLAIMER in body
    assert body.index(ALERT_DISCLAIMER) < body.index("— MarketHelm")


@pytest.mark.parametrize("markdown", ["slack", "discord"])
def test_chat_webhook_text_has_disclaimer(markdown):
    assert ALERT_DISCLAIMER in WebhookNotifier._alert_text(EVENT, markdown=markdown)


def test_disclaimer_says_not_investment_advice_everywhere():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    frontend = (REPO_ROOT / "dashboard/frontend/src/utils/disclaimer.ts").read_text(
        encoding="utf-8"
    )
    assert "not investment advice" in ALERT_DISCLAIMER.lower()
    assert re.search(r"not investment advice", readme, re.IGNORECASE)
    assert "not investment advice" in frontend.lower()
