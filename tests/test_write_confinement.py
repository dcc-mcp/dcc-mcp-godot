"""Tests for the central write-confinement policy.

The policy is the single denylist shared by adapter-side publishers and the
GDScript host. These tests exercise the executable Python policy directly and
assert the GDScript host applies the same rule at its validation boundary.
"""

from __future__ import annotations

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
