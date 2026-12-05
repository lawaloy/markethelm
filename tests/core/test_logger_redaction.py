"""Secrets never reach MarketHelm log output."""

import logging

import pytest

from markethelm.core.logger import REDACTED, configure_logging, get_logger, redact_secrets

KEY = "fh_live_9f8e7d6c5b4a"


@pytest.fixture(autouse=True)
def isolated_logging():
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    for handler in list(root.handlers):
        if getattr(handler, "_markethelm_handler", False):
            root.removeHandler(handler)
    yield
    for handler in list(root.handlers):
        if getattr(handler, "_markethelm_handler", False):
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = original_handlers
    root.setLevel(original_level)


@pytest.mark.parametrize(
    "raw",
    [
        "401 Client Error: Unauthorized for url: "
        f"https://finnhub.io/api/v1/quote?symbol=AAPL&token={KEY}",
        f"GET /quote?token={KEY}",
        f"api_key={KEY} apikey={KEY}",
        f"{{'X-Finnhub-Token': '{KEY}'}}",
        f"X-Finnhub-Token: {KEY}",
        f"Authorization: Bearer {KEY}",
        f"postgresql://markethelm:{KEY}@db:5432/markethelm",
    ],
)
def test_redact_secrets_masks_common_shapes(raw):
    masked = redact_secrets(raw)
    assert KEY not in masked
    assert REDACTED in masked


def test_redact_secrets_masks_secret_env_values(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", KEY)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/abcdefgh")
    masked = redact_secrets(
        f"client key {KEY} posting to https://discord.com/api/webhooks/1/abcdefgh"
    )
    assert KEY not in masked
    assert "abcdefgh" not in masked


def test_redact_secrets_leaves_ordinary_text_alone(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", KEY)
    text = "Fetched 10 quotes for AAPL, csrf_token=ok, tokens_left=5"
    assert redact_secrets(text) == text


def test_configured_handlers_redact_messages_args_and_tracebacks(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("FINNHUB_API_KEY", KEY)
    configure_logging(level="DEBUG", log_dir=tmp_path, force=True)
    logger = get_logger("test.redaction")

    logger.info("plain %s", KEY)
    logger.warning("url https://finnhub.io/api/v1/quote?symbol=MSFT&token=%s", "other-secret-1")
    try:
        raise RuntimeError(f"boom for url ?token={KEY}")
    except RuntimeError:
        logger.exception("request failed")
    for handler in logging.getLogger().handlers:
        handler.flush()

    console = capsys.readouterr().err
    files = "".join(path.read_text(encoding="utf-8") for path in tmp_path.glob("*.log"))
    for output in (console, files):
        assert "request failed" in output
        assert KEY not in output
        assert "other-secret-1" not in output
        assert REDACTED in output
