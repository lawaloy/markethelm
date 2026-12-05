"""Tests for alert engine notification dispatch."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from markethelm.alerts.alert_engine import AlertEngine, LogNotifier
from markethelm.alerts.notifiers.email_notifier import EmailNotifier
from markethelm.alerts.notifiers.webhook_notifier import WebhookNotifier


class InMemoryCooldownStorage:
    def __init__(self):
        self.events = []
        self.last_triggered = None

    def get_last_triggered(self, _alert_id):
        return self.last_triggered

    def record_event(self, event):
        self.events.append(event)
        self.last_triggered = datetime.fromisoformat(event["timestamp"])


def _price_alert(**overrides):
    alert = {
        "id": "aapl-drop",
        "name": "AAPL Drop",
        "enabled": True,
        "cooldown_minutes": 5,
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "less_than",
            "value": 150,
        },
        "notifications": ["log"],
    }
    alert.update(overrides)
    return alert


def test_evaluate_dispatches_webhook_notifier_for_triggered_alert():
    """Triggered webhook alerts are persisted and delivered with the engine event payload."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    webhook = MagicMock()
    alert = {
        "id": "price-drop",
        "name": "Price Drop",
        "enabled": True,
        "notifications": ["webhook"],
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "less_than",
            "value": 150,
        },
    }
    engine = AlertEngine([alert], storage=storage)

    with patch(
        "markethelm.alerts.alert_engine.WebhookNotifier.from_alert", return_value=webhook
    ) as from_alert:
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    event = events[0]
    assert event["alert_id"] == "price-drop"
    assert event["symbols"] == ["AAPL"]
    storage.record_event.assert_called_once_with(event)
    from_alert.assert_called_once_with(alert)
    webhook.send.assert_called_once_with(event)


def test_evaluate_does_not_record_failed_delivery_so_retry_can_fire():
    """Failed notification delivery must not start cooldown or suppress a retry."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    webhook = MagicMock()
    webhook.send.side_effect = [False, True]
    alert = {
        "id": "price-drop",
        "name": "Price Drop",
        "enabled": True,
        "notifications": ["webhook"],
        "cooldown_minutes": 60,
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "less_than",
            "value": 150,
        },
    }
    engine = AlertEngine([alert], storage=storage)

    with patch("markethelm.alerts.alert_engine.WebhookNotifier.from_alert", return_value=webhook):
        failed_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])
        retried_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert failed_events == []
    assert len(retried_events) == 1
    assert webhook.send.call_count == 2
    storage.record_event.assert_called_once_with(retried_events[0])


def test_evaluate_does_not_count_log_success_when_webhook_fails():
    """Settings prepends log; evaluate must still retry when the webhook send fails."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    webhook = _FailingWebhookNotifier()
    webhook.send = MagicMock(side_effect=[False, True])
    alert = _price_alert(notifications=["log", "webhook"], cooldown_minutes=60)
    engine = AlertEngine([alert], storage=storage)

    with patch("markethelm.alerts.alert_engine.WebhookNotifier.from_alert", return_value=webhook):
        failed_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])
        retried_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert failed_events == []
    assert len(retried_events) == 1
    assert webhook.send.call_count == 2
    storage.record_event.assert_called_once_with(retried_events[0])


def test_evaluate_does_not_count_log_success_when_email_fails():
    """Settings email-on prepends log; evaluate must still retry when the email send fails."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    email = _FailingEmailNotifier()
    email.send = MagicMock(side_effect=[False, True])
    alert = _price_alert(notifications=["log", "email"], cooldown_minutes=60)
    engine = AlertEngine([alert], storage=storage)

    with patch("markethelm.alerts.alert_engine.EmailNotifier.from_alert", return_value=email):
        failed_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])
        retried_events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert failed_events == []
    assert len(retried_events) == 1
    assert email.send.call_count == 2
    storage.record_event.assert_called_once_with(retried_events[0])


def test_evaluate_falls_back_to_log_notifier_when_webhook_is_not_configured():
    """Webhook-only alerts still emit via log fallback when URL resolution fails."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    alert = {
        "id": "volume-spike",
        "notifications": ["webhook"],
        "condition": {
            "type": "screening_match",
            "filters": {"volume_threshold": 1_000_000},
        },
    }
    engine = AlertEngine([alert], storage=storage)

    with patch("markethelm.alerts.alert_engine.WebhookNotifier.from_alert", return_value=None):
        with patch("markethelm.alerts.alert_engine.LogNotifier") as log_notifier_cls:
            log_notifier = log_notifier_cls.return_value
            events = engine.evaluate(
                [
                    {"symbol": "AAPL", "volume": 2_000_000, "change_percent": 0, "close": 100},
                    {"symbol": "MSFT", "volume": 500_000, "change_percent": 0, "close": 100},
                ]
            )

    assert len(events) == 1
    assert events[0]["symbols"] == ["AAPL"]
    log_notifier_cls.assert_called_once_with()
    log_notifier.send.assert_called_once_with(events[0])


def test_evaluate_falls_back_to_log_notifier_for_unknown_notifier_name():
    """Unknown notification channels must not silently drop a triggered alert."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    alert = {
        "id": "aapl-drop",
        "name": "AAPL Drop",
        "notifications": ["bogus-channel"],
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "less_than",
            "value": 150,
        },
    }
    engine = AlertEngine([alert], storage=storage)

    with patch("markethelm.alerts.alert_engine.LogNotifier") as log_notifier_cls:
        log_notifier = log_notifier_cls.return_value
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    assert events[0]["symbols"] == ["AAPL"]
    log_notifier_cls.assert_called_once_with()
    log_notifier.send.assert_called_once_with(events[0])
    storage.record_event.assert_called_once_with(events[0])


def test_evaluate_dispatches_email_notifier_for_triggered_alert():
    """Triggered email alerts are persisted and delivered with the engine event payload."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    email = MagicMock()
    alert = {
        "id": "price-drop",
        "name": "Price Drop",
        "enabled": True,
        "notifications": ["email"],
        "condition": {
            "type": "price_threshold",
            "symbol": "AAPL",
            "operator": "less_than",
            "value": 150,
        },
    }
    engine = AlertEngine([alert], storage=storage)

    with patch(
        "markethelm.alerts.alert_engine.EmailNotifier.from_alert", return_value=email
    ) as from_alert:
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    event = events[0]
    from_alert.assert_called_once_with(alert)
    email.send.assert_called_once_with(event)


def test_evaluate_suppresses_duplicate_notifications_during_cooldown():
    """Repeated worker checks must not resend the same alert inside its cooldown window."""
    storage = InMemoryCooldownStorage()
    notifier = MagicMock()
    alert = _price_alert()
    engine = AlertEngine([alert], storage=storage)
    stocks = [{"symbol": "AAPL", "close": 149.5}]
    first_check = datetime(2026, 5, 20, 12, 0, 0)
    second_check = datetime(2026, 5, 20, 12, 1, 0)
    third_check = datetime(2026, 5, 20, 12, 6, 0)

    with patch("markethelm.alerts.alert_engine.LogNotifier", return_value=notifier):
        with patch("markethelm.alerts.alert_engine.datetime") as mock_datetime:
            mock_datetime.utcnow.side_effect = [
                first_check,
                second_check,
                third_check,
                third_check,
            ]
            first_events = engine.evaluate(stocks)
            second_events = engine.evaluate(stocks)
            third_events = engine.evaluate(stocks)

    assert len(first_events) == 1
    assert second_events == []
    assert len(third_events) == 1
    assert len(storage.events) == 2
    assert notifier.send.call_count == 2


def test_evaluate_respects_cooldown_for_timezone_aware_last_triggered():
    """Hosted job-queue markers are timezone-aware; manual rechecks must not TypeError."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = datetime.now(timezone.utc) - timedelta(minutes=1)
    engine = AlertEngine([_price_alert()], storage=storage)

    with patch("markethelm.alerts.alert_engine.LogNotifier") as log_notifier_cls:
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert events == []
    log_notifier_cls.assert_not_called()
    storage.record_event.assert_not_called()


def test_evaluate_respects_cooldown_for_naive_last_triggered():
    """File-backed naive markers must keep working after the aware-clock fix."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = datetime.utcnow() - timedelta(minutes=1)
    engine = AlertEngine([_price_alert()], storage=storage)

    events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert events == []
    storage.record_event.assert_not_called()


def test_evaluate_fires_again_after_aware_cooldown_expires():
    storage = MagicMock()
    storage.get_last_triggered.return_value = datetime.now(timezone.utc) - timedelta(minutes=10)
    notifier = MagicMock()
    engine = AlertEngine([_price_alert()], storage=storage)

    with patch("markethelm.alerts.alert_engine.LogNotifier", return_value=notifier):
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    notifier.send.assert_called_once_with(events[0])
    storage.record_event.assert_called_once_with(events[0])


def test_from_config_returns_none_when_file_missing(tmp_path):
    """Missing alerts config must soft-fail so workers skip quietly."""
    assert AlertEngine.from_config(tmp_path / "missing-alerts.json") is None


def test_from_config_returns_none_for_corrupt_json(tmp_path):
    """Corrupt JSON must soft-fail to None instead of crashing the worker."""
    path = tmp_path / "alerts.json"
    path.write_text("{not-json", encoding="utf-8")

    with patch("markethelm.alerts.alert_engine.resolve_alerts_config_path", return_value=path):
        assert AlertEngine.from_config(path) is None


def test_from_config_dict_returns_none_when_all_alerts_disabled():
    """Only enabled rules load; an all-disabled config yields no engine."""
    engine = AlertEngine.from_config_dict(
        {
            "defaults": {"email_to": "a@b.com"},
            "alerts": [_price_alert(enabled=False)],
        }
    )
    assert engine is None


def test_from_config_dict_keeps_only_enabled_alerts():
    enabled = _price_alert(id="on", enabled=True)
    disabled = _price_alert(id="off", enabled=False)
    engine = AlertEngine.from_config_dict({"alerts": [enabled, disabled]})

    assert engine is not None
    assert [alert["id"] for alert in engine.alerts] == ["on"]


class _FailingEmailNotifier(EmailNotifier):
    def __init__(self):
        pass

    def send(self, event):
        return False


class _FailingWebhookNotifier(WebhookNotifier):
    def __init__(self):
        pass

    def send(self, event):
        return False


class _SucceedingWebhookNotifier(WebhookNotifier):
    def __init__(self):
        pass

    def send(self, event):
        return True


class _RaisingEmailNotifier(EmailNotifier):
    def __init__(self):
        pass

    def send(self, event):
        raise RuntimeError("smtp down")


def test_deliver_event_does_not_count_log_success_when_user_channels_fail():
    """Hosted Settings always prepends log; that must not complete a failed email/webhook send."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log", "email", "webhook"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)
    notifiers = [
        LogNotifier(),
        _FailingEmailNotifier(),
        _FailingWebhookNotifier(),
    ]

    with patch.object(engine, "_build_notifiers", return_value=notifiers):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is False
    storage.record_event.assert_not_called()


def test_deliver_event_still_succeeds_when_one_user_channel_sends():
    """A later webhook success still completes the job even if email failed."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log", "email", "webhook"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)
    notifiers = [
        LogNotifier(),
        _FailingEmailNotifier(),
        _SucceedingWebhookNotifier(),
    ]

    with patch.object(engine, "_build_notifiers", return_value=notifiers):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is True
    storage.record_event.assert_called_once_with(event)


def test_deliver_event_log_only_still_counts_as_delivered():
    """CLI / log-only watches keep completing when the log notifier succeeds."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)

    with patch.object(engine, "_build_notifiers", return_value=[LogNotifier()]):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is True
    storage.record_event.assert_called_once_with(event)


def test_deliver_event_does_not_count_log_success_when_email_raises():
    """Raising EmailNotifier is still a user-channel attempt; log must not complete the job."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log", "email"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)
    notifiers = [LogNotifier(), _RaisingEmailNotifier()]

    with patch.object(engine, "_build_notifiers", return_value=notifiers):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is False
    storage.record_event.assert_not_called()


def test_deliver_event_email_only_failure_does_not_count_log():
    """Settings email-on/webhook-off is [log, email]; a failed send must still retry."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log", "email"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)
    notifiers = [LogNotifier(), _FailingEmailNotifier()]

    with patch.object(engine, "_build_notifiers", return_value=notifiers):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is False
    storage.record_event.assert_not_called()


def test_deliver_event_webhook_only_failure_does_not_count_log():
    """Settings webhook-on/email-off is [log, webhook]; a failed send must still retry."""
    storage = MagicMock()
    alert = _price_alert(notifications=["log", "webhook"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)
    notifiers = [LogNotifier(), _FailingWebhookNotifier()]

    with patch.object(engine, "_build_notifiers", return_value=notifiers):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery"):
            delivered = engine.deliver_event(alert, event)

    assert delivered is False
    storage.record_event.assert_not_called()


def test_deliver_event_records_notifier_exception_without_marking_delivered():
    """Raising notifiers are failure-recorded and must not start cooldown."""
    storage = MagicMock()
    notifier = MagicMock()
    notifier.send.side_effect = RuntimeError("smtp down")
    alert = _price_alert(notifications=["log"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)

    with patch.object(engine, "_build_notifiers", return_value=[notifier]):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery") as record_delivery:
            delivered = engine.deliver_event(alert, event)

    assert delivered is False
    storage.record_event.assert_not_called()
    record_delivery.assert_called_once()
    kwargs = record_delivery.call_args.kwargs
    assert kwargs["success"] is False
    assert "smtp down" in kwargs["error"]


def test_deliver_event_continues_after_exception_and_records_success():
    """One failing notifier must not block a later successful channel."""
    storage = MagicMock()
    failing = MagicMock()
    failing.send.side_effect = RuntimeError("webhook down")
    succeeding = MagicMock()
    succeeding.send.return_value = True
    alert = _price_alert(notifications=["webhook", "log"])
    event = {"alert_id": alert["id"], "alert_name": alert["name"], "symbols": ["AAPL"]}
    engine = AlertEngine([alert], storage=storage)

    with patch.object(engine, "_build_notifiers", return_value=[failing, succeeding]):
        with patch("markethelm.alerts.alert_engine.record_notifier_delivery") as record_delivery:
            delivered = engine.deliver_event(alert, event)

    assert delivered is True
    storage.record_event.assert_called_once_with(event)
    assert record_delivery.call_count == 2
    assert record_delivery.call_args_list[0].kwargs["success"] is False
    assert record_delivery.call_args_list[1].kwargs["success"] is True


def test_evaluate_continues_when_cooldown_minutes_is_non_numeric():
    """Junk cooldown_minutes must not abort sibling watches in file-mode configs."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    bad = _price_alert(id="bad-cooldown", cooldown_minutes="later")
    good = _price_alert(
        id="good-watch",
        name="MSFT Drop",
        cooldown_minutes=5,
        condition={
            "type": "price_threshold",
            "symbol": "MSFT",
            "operator": "less_than",
            "value": 300,
        },
    )
    engine = AlertEngine([bad, good], storage=storage)
    notifier = MagicMock()

    with patch("markethelm.alerts.alert_engine.LogNotifier", return_value=notifier):
        events = engine.evaluate(
            [
                {"symbol": "AAPL", "close": 149.5},
                {"symbol": "MSFT", "close": 290.0},
            ]
        )

    assert {e["alert_id"] for e in events} == {"bad-cooldown", "good-watch"}
    assert notifier.send.call_count == 2
    assert storage.record_event.call_count == 2


def test_evaluate_matches_padded_watch_symbol_to_saved_quote():
    """Whitespace around a watch symbol must still match the saved ticker."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    alert = _price_alert(
        condition={
            "type": "price_threshold",
            "symbol": " aapl ",
            "operator": "less_than",
            "value": 150,
        }
    )
    engine = AlertEngine([alert], storage=storage)
    notifier = MagicMock()

    with patch("markethelm.alerts.alert_engine.LogNotifier", return_value=notifier):
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    assert events[0]["symbols"] == ["AAPL"]
    notifier.send.assert_called_once()


def test_evaluate_skips_sentinel_watch_symbols():
    """None/NaN stringified symbols must not match or trigger alerts."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    alert = _price_alert(
        condition={
            "type": "price_threshold",
            "symbol": "nan",
            "operator": "less_than",
            "value": 150,
        }
    )
    engine = AlertEngine([alert], storage=storage)

    events = engine.evaluate([{"symbol": "NAN", "close": 1.0}])

    assert events == []
    storage.record_event.assert_not_called()


def test_evaluate_skips_unsupported_condition_type_and_continues():
    """One bad condition type must not block later valid watches."""
    storage = MagicMock()
    storage.get_last_triggered.return_value = None
    bad = {
        "id": "weird",
        "name": "Weird",
        "enabled": True,
        "notifications": ["log"],
        "condition": {"type": "volume_zscore", "symbol": "AAPL"},
    }
    good = _price_alert()
    engine = AlertEngine([bad, good], storage=storage)

    with patch("markethelm.alerts.alert_engine.LogNotifier") as log_notifier_cls:
        events = engine.evaluate([{"symbol": "AAPL", "close": 149.5}])

    assert len(events) == 1
    assert events[0]["alert_id"] == "aapl-drop"
    log_notifier_cls.return_value.send.assert_called_once_with(events[0])
