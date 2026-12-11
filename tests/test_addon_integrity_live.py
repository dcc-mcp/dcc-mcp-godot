"""Live Godot test for the in-editor addon integrity verifier."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dcc_mcp_godot import addon_manifest

ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "tests" / "godot_project" / "addon_integrity_fixture.gd"


def _find_godot() -> str | None:
    import shutil as _shutil

    return _shutil.which("godot") or _shutil.which("godot4")


@pytest.mark.skipif(_find_godot() is None, reason="Godot executable is not available")
def test_editor_verifier_accepts_clean_and_rejects_tampered_addon(tmp_path: Path) -> None:
    godot = _find_godot()
    assert godot is not None
    source = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    addon = tmp_path / "addons" / "dcc_mcp_godot"
    shutil.copytree(source, addon)
    addon_manifest.write_manifest(addon)
    shutil.copy2(FIXTURE, tmp_path / "integrity_check.gd")
    (tmp_path / "project.godot").write_text(
        '[application]\nconfig/name="integrity-check"\n', encoding="utf-8"
    )

    completed = subprocess.run(
        [godot, "--headless", "--path", str(tmp_path), "--script", "res://integrity_check.gd"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "ADDON_INTEGRITY_CHECKS=OK" in completed.stdout


@pytest.mark.skipif(_find_godot() is None, reason="Godot executable is not available")
def test_editor_verifier_requires_a_valid_hmac_when_signature_is_required(
    tmp_path: Path,
) -> None:
    """In-editor require_signature must verify the HMAC, not the signed flag."""
    godot = _find_godot()
    assert godot is not None
    fixture = ROOT / "tests" / "godot_project" / "addon_signature_fixture.gd"
    source = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    addon = tmp_path / "addons" / "dcc_mcp_godot"
    shutil.copytree(source, addon)
    addon_manifest.write_manifest(addon, signing_key=b"release-secret")
    shutil.copy2(fixture, tmp_path / "signature_check.gd")
    (tmp_path / "project.godot").write_text(
        '[application]\nconfig/name="signature-check"\n', encoding="utf-8"
    )

    completed = subprocess.run(
        [godot, "--headless", "--path", str(tmp_path), "--script", "res://signature_check.gd"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "ADDON_SIGNATURE_CHECKS=3" in completed.stdout
