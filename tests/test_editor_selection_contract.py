"""Contract tests for editor selection get/set in the Godot plugin."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[1]
CAPABILITIES = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/capabilities.gd"
COMMANDS = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/commands.gd"


def _body(path: Path, name: str, following: str) -> str:
    source = path.read_text(encoding="utf-8")
    start = source.index(f"func {name}")
    end = source.index(f"func {following}", start)
    return source[start:end]


def test_capabilities_dispatch_selection_actions() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    assert '"get_editor_selection": return _get_editor_selection()' in source
    assert '"set_editor_selection": return _set_editor_selection(params)' in source


def test_get_selection_uses_editor_interface_api() -> None:
    body = _body(CAPABILITIES, "_get_editor_selection(", "_set_editor_selection(")
    assert "EditorInterface.get_selection().get_selected_nodes()" in body
    assert '"path"' in body and '"name"' in body and '"type"' in body
    assert '"count"' in body and '"selected"' in body


def test_set_selection_validates_and_maps_paths() -> None:
    body = _body(CAPABILITIES, "_set_editor_selection(", "_reload_plugin(")
    assert "editor root" not in body.lower()  # no hardcoded path
    assert "root.get_node_or_null(NodePath(node_path))" in body
    assert '".." in node_path' in body  # rejects traversal
    # EditorSelection has no set_selected_nodes(); clear()+add_node() is the
    # supported replacement API in Godot 4.x.
    assert "set_selected_nodes" not in body
    assert "selection.clear()" in body
    assert "selection.add_node(node)" in body
    # The write is confirmed by reading the selection back afterwards.
    assert '_get_editor_selection().get("selected", [])' in body
    assert "did not apply" in body


def test_context_snapshot_includes_selection() -> None:
    body = _body(COMMANDS, "_context_snapshot(", "_inspect_project(")
    assert "EditorInterface.get_selection().get_selected_nodes()" in body
    assert '"selection": selection' in body
