"""CLI --top-n must reject non-positive values before ranking slices invert."""

from unittest.mock import MagicMock, patch

import pytest

from markethelm.cli.commands import main


@pytest.fixture(autouse=True)
def _working_finnhub_key(monkeypatch):
    """The key preflight has its own tests; these cover flag plumbing."""
    monkeypatch.setattr("markethelm.cli.commands.require_working_finnhub_key", lambda: 0)


@pytest.mark.parametrize("value", ["0", "-1", "-50"])
def test_main_rejects_non_positive_top_n(value, monkeypatch):
    monkeypatch.setattr("sys.argv", ["markethelm", "--top-n", value])

    with patch("markethelm.cli.commands.StockTrackerWorkflow") as ctor:
        with patch("markethelm.cli.commands.display_results"):
            with pytest.raises(SystemExit) as excinfo:
                main()

    assert excinfo.value.code == 2
    ctor.assert_not_called()


def test_main_accepts_positive_top_n(monkeypatch):
    monkeypatch.setattr("sys.argv", ["markethelm", "--top-n", "7"])
    workflow = MagicMock()
    workflow.run.return_value = {"success": True, "analysis": {}, "metadata": {}}

    with patch("markethelm.cli.commands.StockTrackerWorkflow", return_value=workflow):
        with patch("markethelm.cli.commands.display_results"):
            main()

    workflow.run.assert_called_once_with(use_screener=True, top_n_stocks=7)
