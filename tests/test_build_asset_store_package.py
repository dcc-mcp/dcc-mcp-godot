"""The standalone addon archive is reproducible and store-ready."""

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from tools import build_asset_store_package as builder

ROOT = Path(__file__).resolve().parents[1]


def _make_addon(root: Path) -> Path:
    addon = root / "addons" / "dcc_mcp_godot"
    addon.mkdir(parents=True)
    (addon / "plugin.cfg").write_text(
        'version="1.2.3" ; x-release-please-version\n', encoding="utf-8"
    )
    (addon / "plugin.gd").write_text("extends EditorPlugin\n", encoding="utf-8")
    (addon / "templates").mkdir()
    (addon / "templates" / "demo.tscn").write_text("[node]\n", encoding="utf-8")
    return addon


def test_read_addon_version_uses_release_managed_line(tmp_path: Path):
    addon = _make_addon(tmp_path)
    assert builder.read_addon_version(addon / "plugin.cfg") == "1.2.3"


def test_read_addon_version_rejects_missing_version(tmp_path: Path):
    cfg = tmp_path / "plugin.cfg"
    cfg.write_text("[plugin]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No plugin version"):
        builder.read_addon_version(cfg)


def test_build_package_produces_store_layout_and_sha256_sidecar(tmp_path: Path):
    addon = _make_addon(tmp_path)
    output = tmp_path / "dist" / "dcc-mcp-godot-1.2.3.zip"

    name, count, digest = builder.build_package(addon, output)

    assert name == "dcc-mcp-godot-1.2.3.zip"
    assert count == 4  # three source files plus the generated integrity manifest
    assert digest == hashlib.sha256(output.read_bytes()).hexdigest()
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
        assert names == [
            "addons/dcc_mcp_godot/plugin.cfg",
            "addons/dcc_mcp_godot/plugin.gd",
            "addons/dcc_mcp_godot/templates/demo.tscn",
            "addons/dcc_mcp_godot/.dcc-mcp-manifest.json",
        ]
        assert archive.read("addons/dcc_mcp_godot/plugin.gd").decode().strip() == (
            "extends EditorPlugin"
        )
        manifest = json.loads(archive.read("addons/dcc_mcp_godot/.dcc-mcp-manifest.json"))
        assert manifest["files"]["plugin.gd"].startswith("sha256:")
    sidecar = output.with_name(output.name + ".sha256")
    assert sidecar.read_text(encoding="ascii") == f"{digest}  {output.name}\n"


def test_build_package_is_byte_reproducible(tmp_path: Path):
    addon = _make_addon(tmp_path)
    first = tmp_path / "a" / "pkg.zip"
    second = tmp_path / "b" / "pkg.zip"
    builder.build_package(addon, first)
    builder.build_package(addon, second)
    assert first.read_bytes() == second.read_bytes()


def test_build_package_rejects_addon_without_plugin_cfg(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="does not contain plugin.cfg"):
        builder.build_package(empty, tmp_path / "pkg.zip")


def test_release_workflow_attaches_archive_and_sidecar():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "tools/build_asset_store_package.py" in workflow
    assert "gh release upload" in workflow
    assert ".zip.sha256" in workflow
