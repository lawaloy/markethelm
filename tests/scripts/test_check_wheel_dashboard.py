"""scripts/check_wheel_dashboard.py must reject wheels that drop the SPA."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from scripts import check_wheel_dashboard as check

INDEX_HTML = (
    '<!doctype html><html><head><script type="module" src="/assets/index-abc.js"></script>'
    '<link rel="stylesheet" href="/assets/index-abc.css"></head>'
    '<body><div id="root"></div></body></html>'
)


def _wheel(tmp_path: Path, files: dict[str, str]) -> Path:
    wheel = tmp_path / "markethelm-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("markethelm/__init__.py", "")
        archive.writestr("markethelm-0.0.0.dist-info/METADATA", "Name: markethelm\n")
        for name, body in files.items():
            archive.writestr(name, body)
    return wheel


def test_complete_wheel_passes(tmp_path):
    wheel = _wheel(
        tmp_path,
        {
            check.INDEX: INDEX_HTML,
            check.STATIC_PREFIX + "assets/index-abc.js": "console.log(1)",
            check.STATIC_PREFIX + "assets/index-abc.css": "body{}",
        },
    )
    assert check.wheel_problems(wheel) == []
    assert check.main([str(wheel)]) == 0


def test_wheel_without_index_fails(tmp_path, capsys):
    wheel = _wheel(tmp_path, {})
    assert check.main([str(wheel)]) == 1
    assert "missing markethelm/dashboard/static/index.html" in capsys.readouterr().err


def test_wheel_missing_referenced_asset_fails(tmp_path):
    wheel = _wheel(
        tmp_path,
        {check.INDEX: INDEX_HTML, check.STATIC_PREFIX + "assets/index-abc.js": "x"},
    )
    problems = check.wheel_problems(wheel)
    assert problems == [
        f"{wheel.name}: index.html references missing "
        "markethelm/dashboard/static/assets/index-abc.css"
    ]


@pytest.mark.parametrize("top", ["src/__init__.py", "dashboard/__init__.py"])
def test_wheel_with_generic_top_level_package_fails(tmp_path, top):
    wheel = _wheel(
        tmp_path,
        {
            check.INDEX: INDEX_HTML,
            check.STATIC_PREFIX + "assets/index-abc.js": "x",
            check.STATIC_PREFIX + "assets/index-abc.css": "x",
            top: "",
        },
    )
    assert any("unexpected top-level entry" in p for p in check.wheel_problems(wheel))
