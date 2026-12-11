"""Live Godot test proving the host boundary rejects protected write paths.

The Python policy tests cover the shared rule; this drives the real editor-side
handler through Godot 4.x so a GDScript regression cannot silently reopen a
write path that the Python contract assumes is closed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "godot_project" / "write_confinement_fixture.gd"


def _find_godot() -> str | None:
    import shutil as _shutil

    return _shutil.which("godot") or _shutil.which("godot4")


@pytest.mark.skipif(_find_godot() is None, reason="Godot executable is not available")
def test_host_rejects_protected_write_paths(tmp_path: Path) -> None:
    godot = _find_godot()
    assert godot is not None
    addon_source = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    shutil.copytree(addon_source, tmp_path / "addons" / "dcc_mcp_godot")
    shutil.copy2(FIXTURE, tmp_path / "confinement_check.gd")
    (tmp_path / "project.godot").write_text(
        '[application]\nconfig/name="confinement-check"\n', encoding="utf-8"
    )

    completed = subprocess.run(
        [godot, "--headless", "--path", str(tmp_path), "--script", "res://confinement_check.gd"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "WRITE_CONFINEMENT_CHECKS=" in completed.stdout
