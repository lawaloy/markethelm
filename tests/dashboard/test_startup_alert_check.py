"""Startup alert check and lifespan DB init must soft-fail, not abort boot."""

import asyncio
from unittest.mock import MagicMock, patch

from markethelm.dashboard import main as backend_main


def test_startup_alert_check_swallows_worker_exception(caplog):
    """run_check_once raising must log a warning and not propagate."""
    with patch(
        "markethelm.alerts.alert_worker.run_check_once",
        side_effect=RuntimeError("db unavailable"),
    ):
        with caplog.at_level("WARNING"):
            backend_main._startup_alert_check()

    assert any("Startup alert check failed" in r.message for r in caplog.records)


def test_startup_alert_check_logs_triggered_count(caplog):
    """Successful startup check with triggers should log an info line."""
    with patch(
        "markethelm.alerts.alert_worker.run_check_once",
        return_value={"triggered": 2},
    ):
        with caplog.at_level("INFO"):
            backend_main._startup_alert_check()

    assert any("triggered 2 watch" in r.message for r in caplog.records)


def test_startup_alert_check_soft_coerces_nonfinite_triggered(caplog):
    """Inf/NaN triggered is truthy; must not log a phantom startup trigger."""
    for dirty in (float("nan"), float("inf"), float("-inf"), "nope", object()):
        with patch(
            "markethelm.alerts.alert_worker.run_check_once",
            return_value={"triggered": dirty},
        ):
            with caplog.at_level("INFO"):
                backend_main._startup_alert_check()

        assert not any("Startup alert check triggered" in r.message for r in caplog.records)
        caplog.clear()


def test_coerce_startup_triggered_rejects_nonfinite():
    assert backend_main._coerce_startup_triggered(float("nan")) == 0
    assert backend_main._coerce_startup_triggered(float("inf")) == 0
    assert backend_main._coerce_startup_triggered(3) == 3
    assert backend_main._coerce_startup_triggered(True) == 1
    assert backend_main._coerce_startup_triggered(None) == 0


def test_lifespan_continues_when_db_init_fails(caplog):
    """DB init failure must not prevent lifespan from yielding (app still boots)."""
    fake_thread = MagicMock()

    with (
        patch(
            "markethelm.storage.database.init_database",
            side_effect=RuntimeError("cannot open db"),
        ),
        patch(
            "threading.Thread",
            return_value=fake_thread,
        ) as thread_ctor,
    ):
        with caplog.at_level("WARNING"):

            async def _run():
                async with backend_main.lifespan(MagicMock()):
                    pass

            asyncio.run(_run())

    assert any("Database init skipped" in r.message for r in caplog.records)
    thread_ctor.assert_called_once()
    kwargs = thread_ctor.call_args.kwargs
    assert kwargs.get("target") is backend_main._startup_alert_check
    assert kwargs.get("daemon") is True
    fake_thread.start.assert_called_once()


def test_lifespan_warns_about_legacy_cwd_data():
    with (
        patch("markethelm.storage.database.init_database"),
        patch("threading.Thread", return_value=MagicMock()),
        patch.object(backend_main, "warn_about_legacy_cwd_data") as warn,
    ):

        async def _run():
            async with backend_main.lifespan(MagicMock()):
                warn.assert_called_once()

        asyncio.run(_run())
