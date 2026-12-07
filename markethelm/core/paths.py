"""Shared filesystem locations for local MarketHelm installs."""

from __future__ import annotations

import os
from pathlib import Path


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
