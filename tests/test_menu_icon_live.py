"""Check the menu on first import and when reopening an imported project."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
GODOT = os.environ.get("DCC_MCP_GODOT_BINARY") or shutil.which("godot") or shutil.which("godot4")


@pytest.mark.skipif(not GODOT, reason="Godot executable is not available")
def test_menu_icon_survives_first_import_and_reopen(tmp_path: Path) -> None:
    assert GODOT is not None
    fixture = ROOT / "tests" / "godot_project"
    shutil.copy2(fixture / "project.godot", tmp_path)
    source = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    addon = tmp_path / "addons" / "dcc_mcp_godot"
    shutil.copytree(source, addon)
    shutil.copy2(fixture / "menu_icon_fixture.gd", addon)
    cfg = addon / "plugin.cfg"
    config = cfg.read_text(encoding="utf-8")
    cfg.write_text(
        config.replace('script="plugin.gd"', 'script="menu_icon_fixture.gd"'), encoding="utf-8"
    )
    for launch in ("cold", "warm"):
        result = subprocess.run(
            [GODOT, "--headless", "--path", str(tmp_path), "--import"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        log = result.stdout + result.stderr
        assert result.returncode == 0 and "SCRIPT ERROR" not in log, log
        assert "ICON_PENDING_AFTER_TEARDOWN=false" in log, log
        assert "ICON_PENDING_AFTER_IMPORT=false" in log, log
        assert "ICON_AFTER_IMPORT=res://addons/dcc_mcp_godot/dcc-buddy-godot.svg" in log, log
        if launch == "warm":
            assert "ICON_AT_SETUP=true" in log, log
