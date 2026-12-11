"""Tests for the central write-confinement policy.

The policy is the single denylist shared by adapter-side publishers and the
GDScript host. These tests exercise the executable Python policy directly and
assert the GDScript host applies the same rule at its validation boundary.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from dcc_mcp_godot import write_confinement

ROOT = Path(__file__).parents[1]
CAPABILITIES = (
    ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "capabilities.gd"
)


@pytest.mark.parametrize(
    "path",
    [
        "res://project.godot",
        "res://override.cfg",
        "res://.godot/imported/thing.res",
        "res://scenes/project.godot",
        "res://nested/.godot/cache.tres",
        "res://addons/dcc_mcp_godot/OVERRIDE.CFG",
    ],
)
def test_protected_paths_are_rejected(path: str) -> None:
    assert not write_confinement.is_write_confined(path)
    assert write_confinement.write_confinement_error(path) is not None


@pytest.mark.parametrize(
    "path",
    [
        "res://player.gd",
        "res://scenes/main.tscn",
        "res://.dcc-mcp/preview.png",
        "res://addons/dcc_mcp_godot/plugin.cfg",
    ],
)
def test_ordinary_project_paths_are_allowed(path: str) -> None:
    assert write_confinement.is_write_confined(path)
    assert write_confinement.write_confinement_error(path) is None


@pytest.mark.parametrize(
    "path",
    [
        "res://../project.godot",
        "res://..\\override.cfg",
        "",
        "https://example.com/evil.gd",
    ],
)
def test_malformed_or_escaping_paths_are_rejected(path: str) -> None:
    assert not write_confinement.is_write_confined(path)


def test_absolute_globalized_paths_are_denied_on_protected_components() -> None:
    # Godot hands the adapter globalized paths when publishing a staged image.
    assert not write_confinement.is_write_confined("C:/proj/.godot/imported/x.tres")
    assert write_confinement.is_write_confined("C:/proj/.dcc-mcp/shot.png")


# --------------------------------------------------------------------------
# GDScript host: the authoritative editor-side check
# --------------------------------------------------------------------------


def test_validation_boundary_enforces_write_confinement() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    marker = "func _validated_path("
    body = source[source.index(marker) : source.index("func _existing_path(")]
    assert "for_write" in body
    assert "_write_is_confined(path)" in body
    assert 'return {"error": _write_confinement_error(path)}' in body


def test_write_confinement_resolves_target_before_denylisting() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _write_confinement_error(")
    body = source[start : source.index("func _path_is_within_project(", start)]
    assert "ProjectSettings.globalize_path(resolved)" in body
    assert "_path_is_within_project(resolved)" in body


def test_batch_scene_write_enforces_confinement() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _cross_scene_set_property(")
    body = source[start : source.index("func _detect_circular_dependencies(", start)]
    assert "_write_is_confined(path)" in body
    assert "_error(_write_confinement_error(path))" in body
    assert body.index("_write_is_confined(path)") < body.index("ResourceSaver.save(")


def test_host_denylist_matches_python_policy() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    constant = 'const PROTECTED_WRITE_COMPONENTS := ["project.godot", "override.cfg", ".godot"]'
    assert constant in source
    for name in ("project.godot", "override.cfg", ".godot"):
        assert f'"{name}"' in source


def test_write_text_checks_confinement_before_any_write() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _write_text(")
    body = source[start : source.index("func _unsupported_params(", start)]
    guard = body.index("_write_is_confined(")
    assert guard < body.index("FileAccess.open(")
    assert guard < body.index("make_dir_recursive_absolute(")


def test_vfx_directory_checks_confinement() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _new_vfx_directory(")
    body = source[start : source.index("func _create_spellcasting_demo(", start)]
    assert "_write_is_confined(directory)" in body


# --------------------------------------------------------------------------
# Symlink-aware containment: string prefixes are not sufficient
# --------------------------------------------------------------------------


def test_resolved_path_is_within_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "file.gd").write_text("x", encoding="utf-8")
    assert write_confinement.resolved_path_is_within(project / "file.gd", project)
    assert not write_confinement.resolved_path_is_within(project.parent / "outside.gd", project)


def test_resolved_path_is_within_project_follows_symlink(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = project / "linked"
    try:
        if os.name == "nt":  # pragma: no cover - Windows CI
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/D", str(link), str(outside)],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                pytest.skip("symlink creation is not permitted")
        else:
            os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is not permitted")
    # The path looks inside the project but resolves outside it.
    assert not write_confinement.resolved_path_is_within(link / "file.gd", project)


def test_path_has_symlink_detects_leaf_and_ancestor_links(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file.gd").write_text("x", encoding="utf-8")
    (project / "real.gd").write_text("x", encoding="utf-8")

    def _link(target: str, link: Path) -> bool:
        if os.name == "nt":  # pragma: no cover - Windows CI
            command = (
                ["cmd", "/c", "mklink", "/D", str(link), str(target)]
                if Path(target).is_dir()
                else ["cmd", "/c", "mklink", str(link), str(target)]
            )
            return subprocess.run(command, capture_output=True, check=False).returncode == 0
        try:
            os.symlink(target, link, target_is_directory=Path(target).is_dir())
            return True
        except OSError:
            return False

    assert not write_confinement.path_has_symlink(project / "real.gd", project)
    assert write_confinement.path_has_symlink(project / "absent.gd", project) is False
    # Skip rather than silently pass: if links cannot be created the positive
    # assertions never run, so an always-False detector would look correct.
    if not _link(str(outside), project / "linked"):
        pytest.skip("symlink creation is not permitted")
    assert write_confinement.path_has_symlink(project / "linked" / "file.gd", project)
    assert _link(str(outside / "file.gd"), project / "leaf_link.gd")
    assert write_confinement.path_has_symlink(project / "leaf_link.gd", project)


def test_host_rejects_symlink_traversal() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _write_confinement_error(")
    body = source[start : source.index("func _existing_path(", start)]
    assert "_path_has_symlink(resource_path)" in body
    assert "symbolic link" in body
    symlink_walk = source[source.index("func _path_has_symlink(") :]
    assert "directory.is_link(part)" in symlink_walk


def test_batch_scene_write_validates_all_candidates_before_first_save() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _cross_scene_set_property(")
    body = source[start : source.index("func _detect_circular_dependencies(", start)]
    first_loop = body.index("for path in candidates:")
    confinement = body.index("_write_is_confined(path)", first_loop)
    save_loop = body.index("for path in candidates:", first_loop + 1)
    save = body.index("ResourceSaver.save(", confinement)
    assert confinement < save_loop < save


def test_implicit_save_applies_confinement_without_tscn_extension_check() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("var implicit := root.scene_file_path")
    body = source[start : source.index("func _add_node(", start)]
    assert "_write_is_confined(implicit)" in body
    assert "_validated_path(implicit" not in body


def test_integrity_traversal_includes_hidden_entries() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _collect_all_addon_files(")
    body = source[start : source.index("func _get_export_info(", start)]
    assert "directory.set_include_hidden(true)" in body
    assert "directory.list_dir_begin()" in body


def test_move_and_rename_check_source_path_confinement() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    move = source[
        source.index("func _move_project_file(") : source.index("func _reimport_project_file(")
    ]
    source_check = move.index("_write_is_confined(source_checked.path)")
    rename = move.index("DirAccess.rename_absolute(")
    assert source_check < rename


def test_visual_shader_saves_use_write_confined_path() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    for func_name in ("_visual_shader_add_node", "_visual_shader_connect"):
        start = source.index("func %s(" % func_name)
        end = source.index("\nfunc ", start + 1)
        body = source[start:end]
        assert "_validated_path(" in body
        assert "ResourceSaver.save(shader, checked.path)" in body
