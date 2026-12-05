"""The Finnhub key travels in a header and never appears in URLs, errors or logs."""

import logging
from unittest.mock import patch

import pytest
import requests
from requests.adapters import BaseAdapter

from markethelm.core.logger import configure_logging
from markethelm.services.api_client import FINNHUB_TOKEN_HEADER, FinnhubClient

KEY = "fh_secret_0a1b2c3d4e5f"


class RecordingAdapter(BaseAdapter):
    """Transport stub: records requests and answers with a fixed status or error."""

    def __init__(self, status=200, body=b'{"c": 1.0}', error=None):
        super().__init__()
        self.status = status
        self.body = body
        self.error = error
        self.requests = []

    def send(self, request, **kwargs):
        self.requests.append(request)
        if self.error is not None:
            raise self.error(f"connection failed for url: {request.url}")
        response = requests.Response()
        response.status_code = self.status
        response._content = self.body
        response.url = request.url
        response.request = request
        response.headers["Content-Type"] = "application/json"
        return response

    def close(self):
        pass


@pytest.fixture(autouse=True)
def isolated_logging():
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    yield
    for handler in list(root.handlers):
        if getattr(handler, "_markethelm_handler", False):
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = original_handlers
    root.setLevel(original_level)


def _client(adapter):
    client = FinnhubClient(api_key=KEY)
    client.rate_limiter.wait_if_needed = lambda: None
    client.session.mount("https://", adapter)
    return client


def test_key_is_sent_as_header_not_query_param():
    adapter = RecordingAdapter()
    _client(adapter).get_quote("AAPL")

    (sent,) = adapter.requests
    assert sent.headers[FINNHUB_TOKEN_HEADER] == KEY
    assert "token=" not in sent.url
    assert KEY not in sent.url
    assert "symbol=AAPL" in sent.url


def test_http_error_message_and_logs_do_not_contain_key(capsys, tmp_path):
    configure_logging(level="DEBUG", log_dir=tmp_path, force=True)
    adapter = RecordingAdapter(status=401, body=b'{"error": "Invalid API key"}')

    with pytest.raises(requests.exceptions.HTTPError) as caught:
        _client(adapter).get_quote("AAPL")
    logging.getLogger("test.caller").exception("quote failed: %s", caught.value)
    for handler in logging.getLogger().handlers:
        handler.flush()

    assert KEY not in str(caught.value)
    output = capsys.readouterr().err + "".join(
        path.read_text(encoding="utf-8") for path in tmp_path.glob("*.log")
    )
    assert "quote failed" in output
    assert KEY not in output


def test_connection_error_logs_do_not_contain_key(capsys, tmp_path):
    configure_logging(level="DEBUG", log_dir=tmp_path, force=True)
    adapter = RecordingAdapter(error=requests.exceptions.ConnectionError)

    with patch("markethelm.services.api_client.time.sleep"):
        with pytest.raises(requests.exceptions.ConnectionError):
            _client(adapter).get_quote("AAPL")
    for handler in logging.getLogger().handlers:
        handler.flush()

    output = capsys.readouterr().err + "".join(
        path.read_text(encoding="utf-8") for path in tmp_path.glob("*.log")
    )
    assert "API request failed after 3 attempts" in output
    assert KEY not in output
