#!/usr/bin/env python3
"""Fail when a built wheel does not ship the dashboard SPA.

``pip install markethelm`` is the main install path, so the wheel must contain
``markethelm/dashboard/static/index.html`` plus every asset that page references.
With ``--smoke`` the wheel is also installed into a throwaway virtualenv, the
``markethelm-web`` server is started, and ``GET /`` must return the SPA HTML.

Usage:
    python scripts/check_wheel_dashboard.py dist/markethelm-*.whl
    python scripts/check_wheel_dashboard.py --smoke dist/markethelm-*.whl
"""

from __future__ import annotations

import argparse
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import venv
import zipfile
from pathlib import Path
from typing import List, Sequence

STATIC_PREFIX = "markethelm/dashboard/static/"
INDEX = STATIC_PREFIX + "index.html"
_ASSET_REF = re.compile(r"""(?:src|href)=["']/(assets/[^"']+)["']""")


def wheel_problems(wheel: Path) -> List[str]:
    """Return human-readable problems with the wheel's bundled SPA (empty = OK)."""
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        if INDEX not in names:
            return [f"{wheel.name}: missing {INDEX} (build the frontend before the wheel)"]
        html = archive.read(INDEX).decode("utf-8", errors="replace")
    problems: List[str] = []
    refs = _ASSET_REF.findall(html)
    if not refs:
        problems.append(f"{wheel.name}: {INDEX} references no /assets/ files")
    for ref in refs:
        if STATIC_PREFIX + ref not in names:
            problems.append(f"{wheel.name}: index.html references missing {STATIC_PREFIX}{ref}")
    for top in {name.split("/", 1)[0] for name in names}:
        if top != "markethelm" and not top.endswith(".dist-info"):
            problems.append(f"{wheel.name}: unexpected top-level entry {top!r}")
    return problems


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def smoke_test(wheel: Path, timeout: float = 60.0) -> List[str]:
    """Install ``wheel`` in a fresh venv, start ``markethelm-web`` and fetch ``/``."""
    with tempfile.TemporaryDirectory(prefix="markethelm-wheel-") as tmp:
        env_dir = Path(tmp) / "venv"
        venv.EnvBuilder(with_pip=True).create(env_dir)
        bin_dir = env_dir / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        subprocess.run(
            [str(python), "-m", "pip", "install", "--quiet", str(wheel)],
            check=True,
        )
        port = _free_port()
        run_env = {
            **os.environ,
            "HOST": "127.0.0.1",
            "PORT": str(port),
            "DATA_DIR": str(Path(tmp) / "data"),
            "HOME": tmp,
            "USERPROFILE": tmp,
        }
        run_env.pop("PYTHONPATH", None)
        server = subprocess.Popen(
            [str(bin_dir / "markethelm-web")],
            cwd=tmp,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            return _fetch_index(port, server, timeout)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


def _fetch_index(port: int, server: subprocess.Popen, timeout: float) -> List[str]:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/"
    last_error = "no response"
    while time.monotonic() < deadline:
        if server.poll() is not None:
            output = server.stdout.read().decode("utf-8", errors="replace") if server.stdout else ""
            return [f"markethelm-web exited with {server.returncode}:\n{output}"]
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                body = response.read().decode("utf-8", errors="replace")
                content_type = response.headers.get("content-type", "")
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            last_error = str(exc)
            time.sleep(0.5)
            continue
        if "text/html" not in content_type or '<div id="root"' not in body:
            return [f"GET / did not serve the SPA (content-type {content_type!r})"]
        for ref in _ASSET_REF.findall(body):
            try:
                with urllib.request.urlopen(url + ref, timeout=5) as asset:
                    asset.read()
            except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
                return [f"GET /{ref} failed: {exc}"]
        print(f"OK: GET {url} served the dashboard SPA and its assets from the installed wheel")
        return []
    return [f"markethelm-web did not answer on {url} within {timeout:.0f}s ({last_error})"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("wheels", nargs="+", type=Path, help="Built .whl file(s)")
    parser.add_argument(
        "--smoke", action="store_true", help="Install each wheel and fetch / from it"
    )
    args = parser.parse_args(argv)

    problems: List[str] = []
    for wheel in args.wheels:
        found = wheel_problems(wheel)
        problems.extend(found)
        if not found:
            print(f"OK: {wheel.name} ships {INDEX} and its assets")
            if args.smoke:
                problems.extend(smoke_test(wheel))
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
