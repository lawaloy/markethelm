"""Pytest configuration - add project root to path for imports."""

import sys
from pathlib import Path

import pytest

# Add project root so "from markethelm.xxx" works from a source checkout
project_root = Path(__file__).parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from markethelm.alerts.price_history import reset_provider_candle_access  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_provider_candle_access():
    """A recorded Finnhub candle-access denial is process state; never leak it."""
    reset_provider_candle_access()
    yield
    reset_provider_candle_access()
