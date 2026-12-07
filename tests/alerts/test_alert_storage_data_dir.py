"""Local alert history lives in the shared data directory (DATA_DIR or ~/.markethelm/data)."""

import sys

import pytest

from markethelm.alerts.alert_storage import AlertStorage


@pytest.fixture
def fake_home(monkeypatch, tmp_path):
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_default_alert_history_is_in_user_data_dir(fake_home, tmp_path, monkeypatch):
    cwd = tmp_path / "checkout"
    (cwd / "data").mkdir(parents=True)
    monkeypatch.chdir(cwd)

    storage = AlertStorage()

    expected = (fake_home / ".markethelm" / "data").resolve()
    assert storage.data_dir == expected
    assert storage.history_path == expected / "alerts_history.json"
    assert not (cwd / "data" / "alerts_history.json").exists()


def test_data_dir_env_moves_alert_history(fake_home, tmp_path, monkeypatch):
    target = tmp_path / "shared"
    monkeypatch.setenv("DATA_DIR", str(target))

    storage = AlertStorage()

    assert storage.history_path == target.resolve() / "alerts_history.json"


def test_explicit_data_dir_wins(fake_home, tmp_path):
    explicit = tmp_path / "explicit"

    assert AlertStorage(data_dir=explicit).data_dir == explicit
