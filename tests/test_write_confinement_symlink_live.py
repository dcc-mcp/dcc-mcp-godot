"""Live Godot test proving symlink traversal cannot escape write confinement.

A project-looking ``res://`` path whose parent (or leaf) is a symlink can be
opened by ``FileAccess`` and redirected outside the project. This drives the
real editor-side handler against such links so a GDScript regression cannot
silently reopen the escape route that the Python policy contract assumes closed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "godot_project" / "write_confinement_symlink_fixture.gd"


def _find_godot() -> str | None:
    import shutil as _shutil

    return _shutil.which("godot") or _shutil.which("godot4")


def _make_link(target: str, link: Path) -> bool:
    """Create a directory or file symlink, returning whether it succeeded."""
    try:
        if os.name == "nt":  # pragma: no cover - Windows CI
            # mklink refuses to create a link over an existing path, so do not
            # pre-create ``link``. Only its parent directory must exist.
            link.parent.mkdir(parents=True, exist_ok=True)
            if Path(target).is_dir():
                result = subprocess.run(
                    ["cmd", "/c", "mklink", "/D", str(link), str(target)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            else:
                result = subprocess.run(
                    ["cmd", "/c", "mklink", str(link), str(target)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            return result.returncode == 0
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, link, target_is_directory=Path(target).is_dir())
        return True
    except (OSError, subprocess.SubprocessError):
        return False


@pytest.mark.skipif(_find_godot() is None, reason="Godot executable is not available")
def test_host_rejects_symlinked_write_targets(tmp_path: Path) -> None:
    godot = _find_godot()
    assert godot is not None
    project = tmp_path / "project"
    addon_source = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    shutil.copytree(addon_source, project / "addons" / "dcc_mcp_godot")
    shutil.copy2(FIXTURE, project / "symlink_check.gd")
    (project / "project.godot").write_text(
        '[application]\nconfig/name="symlink-check"\n', encoding="utf-8"
    )
    # Outside content the links could reach if the guard were only a string check.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "escape.gd").write_text("extends Node\n", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in outside.iterdir() if p.is_file()}

    linked = _make_link(str(outside), project / "linked")
    linked_file = _make_link(str(outside / "escape.gd"), project / "linked_file.gd")
    if not linked or not linked_file:
        pytest.skip("symlink creation is not permitted in this environment")

    completed = subprocess.run(
        [godot, "--headless", "--path", str(project), "--script", "res://symlink_check.gd"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "WRITE_CONFINEMENT_SYMLINK_CHECKS=6" in completed.stdout
    # Nothing escaped into the outside tree: names and contents are unchanged.
    after = {p.name: p.read_bytes() for p in outside.iterdir() if p.is_file()}
    assert after == before
