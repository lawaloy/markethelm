"""First-run onboarding state: dismissed / completed flags per account or install.

Steps themselves are derived from real state (data-source key, saved market data,
active watches); only the user's explicit dismissal and the first completion are
stored. Account mode keeps them in ``user_onboarding``; local single-user mode
keeps them in ``~/.markethelm/onboarding.json``.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from markethelm.alerts.alert_paths import user_config_dir
from markethelm.storage.database import database_enabled, get_connection

_LOCAL_LOCK = threading.Lock()
_EMPTY: Dict[str, Optional[str]] = {"dismissed_at": None, "completed_at": None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def local_state_path() -> Path:
    return user_config_dir() / "onboarding.json"


def _read_local() -> Dict[str, Optional[str]]:
    path = local_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(_EMPTY)
    if not isinstance(raw, dict):
        return dict(_EMPTY)
    return {key: raw.get(key) if isinstance(raw.get(key), str) else None for key in _EMPTY}


def _write_local(state: Dict[str, Optional[str]]) -> None:
    path = local_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".onboarding.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def get_state(user_id: Optional[str]) -> Dict[str, Optional[str]]:
    if not database_enabled():
        return _read_local()
    if not user_id:
        return dict(_EMPTY)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT dismissed_at, completed_at FROM user_onboarding WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if not row:
        return dict(_EMPTY)
    return {"dismissed_at": row["dismissed_at"], "completed_at": row["completed_at"]}


def _update(user_id: Optional[str], **changes: Optional[str]) -> Dict[str, Optional[str]]:
    if not database_enabled():
        with _LOCAL_LOCK:
            state = _read_local()
            state.update(changes)
            _write_local(state)
            return state
    if not user_id:
        raise ValueError("Account mode needs a user id for onboarding state.")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT dismissed_at, completed_at FROM user_onboarding WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        state = (
            {"dismissed_at": row["dismissed_at"], "completed_at": row["completed_at"]}
            if row
            else dict(_EMPTY)
        )
        state.update(changes)
        conn.execute(
            """INSERT INTO user_onboarding (user_id, dismissed_at, completed_at, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                   dismissed_at = excluded.dismissed_at,
                   completed_at = excluded.completed_at,
                   updated_at = excluded.updated_at""",
            (user_id, state["dismissed_at"], state["completed_at"], _now()),
        )
    return state


def set_dismissed(user_id: Optional[str], dismissed: bool) -> Dict[str, Optional[str]]:
    return _update(user_id, dismissed_at=_now() if dismissed else None)


def mark_completed(user_id: Optional[str]) -> Dict[str, Optional[str]]:
    """Record the first completion once; later state changes do not reopen the guide."""
    state = get_state(user_id)
    if state["completed_at"]:
        return state
    return _update(user_id, completed_at=_now())
