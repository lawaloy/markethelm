"""Console entry: `markethelm-web` — serves API + bundled SPA."""

import argparse
import os
from typing import Sequence

import uvicorn

_TRUTHY = {"1", "true", "yes"}


def parse_port(raw: str | None, default: int = 8000) -> int:
    """Parse PORT; invalid or out-of-range values fall back to default."""
    try:
        port = int(raw if raw is not None and raw != "" else default)
    except (TypeError, ValueError):
        return default
    if not 1 <= port <= 65535:
        return default
    return port


def _port_arg(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid port {value!r}") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port must be 1-65535, got {port}")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="markethelm-web",
        description="Serve the MarketHelm dashboard and API.",
        epilog="Open http://localhost:<port> in a browser once the server is running.",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("HOST", "0.0.0.0"),
        help="Address to bind (default: $HOST or 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=_port_arg,
        default=parse_port(os.getenv("PORT")),
        help="Port to listen on (default: $PORT or 8000)",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        default=os.getenv("UVICORN_RELOAD", "").lower() in _TRUTHY,
        help="Restart on code changes, for development (default: $UVICORN_RELOAD)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    uvicorn.run(
        "markethelm.dashboard.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
