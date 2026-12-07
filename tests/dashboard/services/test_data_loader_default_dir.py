"""DataLoader uses the shared default data directory."""

from markethelm.core.paths import default_data_dir
from markethelm.dashboard.services import data_loader


def test_default_data_dir_is_the_shared_helper():
    assert data_loader.default_data_dir is default_data_dir


def test_default_data_dir_uses_data_dir_env(monkeypatch, tmp_path):
    target = tmp_path / "custom-data"
    target.mkdir()
    monkeypatch.setenv("DATA_DIR", str(target))

    assert data_loader.default_data_dir() == target.resolve()
