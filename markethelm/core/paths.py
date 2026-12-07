"""Shared filesystem locations for local MarketHelm installs."""

from __future__ import annotations

import os
import shlex
import threading
from pathlib import Path
from typing import Optional

from markethelm.core.logger import get_logger

logger = get_logger(__name__)


def user_config_dir() -> Path:
    """Per-user config directory: ``~/.markethelm``."""
    return Path.home() / ".markethelm"


def default_data_dir() -> Path:
    """Market-data directory: ``DATA_DIR`` if set, otherwise ``~/.markethelm/data``.

    The CLI, dashboard, Fetch New child process, and related readers all use this
    so a collection started one way is visible to the others. An empty or blank
    ``DATA_DIR`` is treated as unset. The returned path is absolute; the directory
    is not created here.
    """
    env_dir = (os.getenv("DATA_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (user_config_dir() / "data").resolve()


# Files that mark a folder as holding MarketHelm data (market bars, alert history,
# evidence manifest, and the optional Markdown projection reports).
_MARKET_DATA_FILES = ("market_bars.sqlite", "alerts_history.json", "evidence-manifest.json")
_MARKET_DATA_GLOBS = ("projections_*.md",)

_legacy_warning_lock = threading.Lock()
_legacy_warning_emitted = False


def _has_market_data(directory: Path) -> bool:
    if not directory.is_dir():
        return False
    if any((directory / name).is_file() for name in _MARKET_DATA_FILES):
        return True
    return any(next(directory.glob(pattern), None) is not None for pattern in _MARKET_DATA_GLOBS)


def legacy_cwd_data_warning(cwd: Optional[Path] = None) -> Optional[str]:
    """Message about an old ``./data`` folder the new default no longer reads, or None.

    Applies only when ``DATA_DIR`` is unset, the working directory has a ``./data``
    folder with MarketHelm data, and ``~/.markethelm/data`` is missing or empty.
    Nothing is moved or read from ``./data``.
    """
    if (os.getenv("DATA_DIR") or "").strip():
        return None
    legacy = ((cwd or Path.cwd()) / "data").resolve()
    target = default_data_dir()
    if legacy == target or not _has_market_data(legacy):
        return None
    if _has_market_data(target):
        return None
    posix_target = shlex.quote(str(target))
    posix_legacy = shlex.quote(str(legacy))
    ps_target = str(target).replace("'", "''")
    ps_legacy = str(legacy).replace("'", "''")
    return (
        f"Found MarketHelm data in {legacy}, but the default data directory is now {target}. "
        "Nothing was moved or read from the old folder. Copy it over with "
        f"`mkdir -p {posix_target} && cp -a {posix_legacy}/. {posix_target}/` (POSIX) or "
        f"`New-Item -ItemType Directory -Force '{ps_target}' | Out-Null; "
        f"Copy-Item -Path '{ps_legacy}\\*' -Destination '{ps_target}' -Recurse -Force` "
        "(Windows PowerShell), or keep using the old folder with `DATA_DIR=data`."
    )


def warn_about_legacy_cwd_data() -> None:
    """Log ``legacy_cwd_data_warning`` at most once per process."""
    global _legacy_warning_emitted
    with _legacy_warning_lock:
        if _legacy_warning_emitted:
            return
        _legacy_warning_emitted = True
    try:
        message = legacy_cwd_data_warning()
    except OSError:
        return
    if message:
        logger.warning("%s", message)
