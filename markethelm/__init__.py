"""MarketHelm — stock market monitoring, analysis, and dashboard."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("markethelm")
except PackageNotFoundError:  # Source checkout without an installed distribution.
    __version__ = "0+unknown"
