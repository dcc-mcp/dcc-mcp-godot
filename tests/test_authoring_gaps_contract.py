"""Contract gates for the authoring-gap capability surface.

These guard the wiring between three layers that are easy to let drift apart:
the generator catalog that publishes tools, the host GDScript that implements
them, and the shared adapter dispatcher that forwards them to the editor. Every
new action must be present in all three, must keep its declared safety flags,
and the path-taking actions must stay confined to `res://`.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
CAPABILITIES = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/capabilities.gd"
SKILLS_ROOT = ROOT / "src/dcc_mcp_godot/skills"
GENERATOR_PATH = ROOT / "tools" / "generate_capability_skills.py"
GENERATOR_SPEC = importlib.util.spec_from_file_location(
    "dcc_mcp_godot_generator_authoring_contract", GENERATOR_PATH
)
assert GENERATOR_SPEC is not None and GENERATOR_SPEC.loader is not None
GENERATOR = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR)

# category -> action -> expected (read_only, destructive)
NEW_TOOLS = {
    "csg": {
        "csg_create": (False, False),
        "csg_set_operation": (False, False),
        "csg_bake": (False, True),
        "csg_get_info": (True, False),
    },
    "gridmap": {
        "gridmap_set_item": (False, False),
        "gridmap_fill": (False, True),
        "gridmap_clear": (False, True),
        "gridmap_get_cell": (True, False),
        "gridmap_get_used_cells": (True, False),
        "gridmap_library_items": (True, False),
    },
    "camera-2d": {"camera_2d_configure": (False, False)},
    "filesystem": {
        "read_project_file": (True, False),
        "write_project_file": (False, True),
        "search_project_files": (True, False),
        "move_project_file": (False, True),
        "rename_project_file": (False, True),
        "reimport_project_file": (False, True),
        "scan_project_files": (False, False),
        "get_class_info": (True, False),
    },
    "animation-presets": {
        "apply_animation_preset": (False, True),
        # `remove: true` deletes an existing transition, matching apply's flag.
        "transition_animation_state": (False, True),
    },
    "visual-shader": {
        # Creating a resource writes it to disk and refuses to overwrite an
        # existing file, so it is a real filesystem mutation.
        "visual_shader_create": (False, True),
        "visual_shader_add_node": (False, False),
        "visual_shader_connect": (False, False),
        "visual_shader_get_graph": (True, False),
    },
}

# A few actions are intentionally classified as read-only or non-destructive
# despite their name; pin those decisions so a future generator edit cannot
# silently widen the published safety metadata.
SAFETY_OVERRIDES = {
    "gridmap_fill": (False, True),
    "gridmap_clear": (False, True),
    "csg_bake": (False, True),
    "apply_animation_preset": (False, True),
    "visual_shader_create": (False, True),
    "get_class_info": (True, False),
}


def _host_source() -> str:
    return CAPABILITIES.read_text(encoding="utf-8")


def _skill_tools(category: str) -> list[dict]:
    path = SKILLS_ROOT / f"godot-{category}" / "tools.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["tools"]


def test_generator_catalog_publishes_every_new_tool() -> None:
    for category, actions in NEW_TOOLS.items():
        catalog = dict(GENERATOR.CATEGORIES[category])
        assert set(catalog) == set(actions), f"generator catalog drift in {category}"


def _assert_generated_skills_match(checkout_root: Path) -> None:
    """Compare generated artifacts against a checkout root as text.

    The generator writes LF bytes on every platform. On Windows a plain
    ``actions/checkout`` expands those LF blobs to CRLF in the working tree, so
    a raw ``read_bytes`` comparison fails there even though the artifacts are
    current. ``read_text`` uses universal-newline translation and compares the
    content the generator actually owns, independent of checkout EOL policy.
    """
    import tempfile
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as temporary:
        generated = Path(temporary)
        with patch.object(GENERATOR, "ROOT", generated):
            GENERATOR.generate()
        for category in NEW_TOOLS:
            for name in ("SKILL.md", "tools.yaml", "scripts/dispatch.py"):
                relative = Path(f"godot-{category}") / name
                assert (generated / relative).read_text(encoding="utf-8") == (
                    checkout_root / relative
                ).read_text(encoding="utf-8"), f"stale generated artifact: {relative}"


def test_generated_skills_match_the_catalog() -> None:
    _assert_generated_skills_match(SKILLS_ROOT)


def test_generated_skills_parity_accepts_windows_checkout_line_endings() -> None:
    """A CRLF checkout (Windows core.autocrlf) must not break generation parity."""
    import tempfile

    with tempfile.TemporaryDirectory() as temporary:
        checkout = Path(temporary)
        for category in NEW_TOOLS:
            for name in ("SKILL.md", "tools.yaml", "scripts/dispatch.py"):
                relative = Path(f"godot-{category}") / name
                source = (SKILLS_ROOT / relative).read_text(encoding="utf-8")
                target = checkout / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.replace("\n", "\r\n").encode("utf-8"))
        _assert_generated_skills_match(checkout)


def test_manifests_declare_expected_safety_and_wiring() -> None:
    for category, actions in NEW_TOOLS.items():
        tools = {tool["name"]: tool for tool in _skill_tools(category)}
        assert set(tools) == set(actions), f"manifest drift in {category}"
        for name, (read_only, destructive) in actions.items():
            tool = tools[name]
            assert tool["read_only"] is read_only, f"{name}: read_only drift"
            assert tool["destructive"] is destructive, f"{name}: destructive drift"
            assert tool["source_file"] == "scripts/dispatch.py"
            assert tool["execution"] == "sync"
            assert tool["affinity"] == "main"
            assert tool["enforce_thread_affinity"] is True


def test_host_dispatch_table_wires_every_new_tool() -> None:
    source = _host_source()
    for actions in NEW_TOOLS.values():
        for name in actions:
            assert f'"{name}": return ' in source, f"{name} missing from host dispatch"


def test_host_defines_a_handler_for_every_new_tool() -> None:
    source = _host_source()
    handlers = {
        "csg_create": "_csg_create",
        "csg_set_operation": "_csg_set_operation",
        "csg_bake": "_csg_bake",
        "csg_get_info": "_csg_get_info",
        "gridmap_set_item": "_gridmap_set_item",
        "gridmap_fill": "_gridmap_fill",
        "gridmap_clear": "_gridmap_clear",
        "gridmap_get_cell": "_gridmap_get_cell",
        "gridmap_get_used_cells": "_gridmap_get_used_cells",
        "gridmap_library_items": "_gridmap_library_items",
        "camera_2d_configure": "_camera_2d_configure",
        "read_project_file": "_read_project_file",
        "write_project_file": "_write_project_file",
        "search_project_files": "_search_project_files",
        "move_project_file": "_move_project_file",
        "rename_project_file": "_move_project_file",
        "reimport_project_file": "_reimport_project_file",
        "scan_project_files": "_scan_project_files",
        "get_class_info": "_get_class_info",
        "apply_animation_preset": "_apply_animation_preset",
        "transition_animation_state": "_transition_animation_state",
        "visual_shader_create": "_visual_shader_create",
        "visual_shader_add_node": "_visual_shader_add_node",
        "visual_shader_connect": "_visual_shader_connect",
        "visual_shader_get_graph": "_visual_shader_get_graph",
    }
    for name, handler in handlers.items():
        assert f"func {handler}(" in source, f"{name} handler {handler} missing"


def test_filesystem_paths_stay_confined() -> None:
    source = _host_source()
    # Every filesystem handler that takes a path must start from a validated
    # path; the validator rejects '..', trailing slashes and non-res:// inputs.
    for handler in (
        "_read_project_file",
        "_write_project_file",
        "_move_project_file",
        "_reimport_project_file",
    ):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "_validated_path(" in body or "_existing_path(" in body, (
            f"{handler} bypasses path validation"
        )
    validator = source[source.index("func _validated_path(") : source.index("func _existing_path(")]
    assert 'path.begins_with("res://")' in validator
    assert '".." in path' in validator
    # Text-only validation is not a boundary: every path component must be
    # checked for symlinks before FileAccess/DirAccess is allowed to follow it.
    assert "_path_contains_symlink(" in validator
    assert "directory.is_link(segment)" in source
    # Recursive search enumeration must not follow symlinks either.
    collector = source[source.index("func _collect_files_recursive(") :]
    assert "directory.is_link(name)" in collector


def test_destructive_scene_tools_report_their_effects() -> None:
    source = _host_source()
    assert '"baked": true' in source
    assert '"cleared": true' in source
    assert '"filled": true' in source
    assert '"written": true' in source
    assert '"moved": true' in source


def test_camera_2d_follow_uses_native_parent_transform() -> None:
    source = _host_source()
    start = source.index("func _camera_2d_configure(")
    body = source[start : source.index("\nfunc ", start + 1)]
    assert '"reparent", follow_node' in body
    assert '"reparent", previous_parent' in body
    assert "is_ancestor_of(follow_node)" in body
    # Validation must finish before the node is added, so a bad follow target
    # cannot commit a camera that a retry would duplicate.
    assert body.index("followed_ok") < body.index("_add_node(")
    # Godot 4 current is a method-driven state, not a writable property.
    # The input parameter is read, but it must never be applied as a property.
    assert "make_current" in body
    applied_keys = body[body.index("for key in [") : body.index("for key in (params.get")]
    assert '"current"' not in applied_keys


def test_gridmap_writes_are_undoable() -> None:
    source = _host_source()
    for handler in ("_gridmap_set_item", "_gridmap_fill", "_gridmap_clear"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "undo.create_action(" in body, f"{handler} has no undo action"
        assert "_add_gridmap_cell_undo(" in body, f"{handler} does not register cell undo"
    fill = source[source.index("func _gridmap_fill(") : source.index("func _gridmap_clear(")]
    # Each axis is bounded before the multiplication so an oversized value
    # cannot wrap around the cell limit.
    assert fill.index("size.x > limit") < fill.index("size.x * size.y * size.z")


def test_gridmap_multi_cell_undo_registers_one_baked_meshes_setter() -> None:
    """Multi-cell fill/clear must not rebuild the cell map once per cell on undo.

    Godot's `baked_meshes` setter recreates the entire cell map; a per-cell
    setter makes undo O(N^2) and stalls the editor main thread. Each handler
    snapshots the baked meshes once and registers a single undo setter after
    all per-cell undo methods, with `restore_baked=false` on the helper calls.
    """
    source = _host_source()
    for handler in ("_gridmap_fill", "_gridmap_clear"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "var baked_snapshot: Array = grid.baked_meshes.duplicate()" in body
        assert "_add_gridmap_cell_undo(" in body and ", false)" in body
        assert 'undo.add_undo_method(grid, "set", "baked_meshes", baked_snapshot)' in body
        # The single setter must come after the per-cell loop, so undo restores
        # the baked meshes only after every cell has been restored.
        assert body.index("_add_gridmap_cell_undo(") < body.index(
            'undo.add_undo_method(grid, "set", "baked_meshes", baked_snapshot)'
        )


def test_gridmap_get_cell_validates_coordinates() -> None:
    source = _host_source()
    body = source[
        source.index("func _gridmap_get_cell(") : source.index("func _gridmap_get_used_cells(")
    ]
    assert "_vector3i_overflows(" in body
    assert "_gridmap_invalid_cell(cell)" in body


def test_animation_and_transition_writes_are_undoable() -> None:
    source = _host_source()
    for handler in ("_apply_animation_preset", "_transition_animation_state"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "undo.create_action(" in body
        assert "undo.add_undo_method(" in body
        assert "undo.add_do_method(" in body, f"{handler} has no redo path"


def test_animation_preset_restores_overwritten_keys() -> None:
    source = _host_source()
    body = source[
        source.index("func _apply_animation_preset(") : source.index(
            "func _transition_animation_state("
        )
    ]
    # Snapshot old key value + transition before inserting, and restore both.
    assert "track_find_key(" in body
    assert "track_get_key_transition(" in body
    assert "overwritten" in body
    # Positional removals are unsafe once indices shift; remove by exact time.
    assert '_animation_remove_key_at_time"' in body
    # Godot's removal method is track_remove_key; the nonexistent
    # track_remove_key_at_index from the first revision is gone.
    assert 'undo.add_undo_method(animation, "track_remove_key_at_index"' not in body
    assert "animation.track_remove_key(track, index)" in source


def test_transition_undo_restores_original_settings() -> None:
    source = _host_source()
    body = source[
        source.index("func _transition_animation_state(") : source.index("func _find_transition(")
    ]
    assert "_find_transition(machine, from, to)" in body
    assert 'undo.add_undo_method(machine, "add_transition", from, to, existing)' in body
    # Godot indexes transitions positionally; no get_transition(from, to).
    assert "machine.get_transition(from, to)" not in body
    # schema publishes the `remove` flag the host reads.
    manifest = _skill_tools("animation-presets")
    remove = next(t for t in manifest if t["name"] == "transition_animation_state")
    schema = remove["input_schema"]
    props = schema["properties"] if isinstance(schema, dict) else json.loads(schema)["properties"]
    assert "remove" in props


def test_gridmap_orientation_is_bounded() -> None:
    source = _host_source()
    for handler in ("_gridmap_set_item", "_gridmap_fill"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "orientation > 23" in body
        assert body.index("orientation > 23") < body.index("undo.create_action(")
    manifest = _skill_tools("gridmap")
    set_item = next(t for t in manifest if t["name"] == "gridmap_set_item")
    schema = set_item["input_schema"]
    props = schema["properties"] if isinstance(schema, dict) else json.loads(schema)["properties"]
    assert props["orientation"]["maximum"] == 23


def test_filesystem_search_honors_directory_and_reports_truncation() -> None:
    source = _host_source()
    body = source[
        source.index("func _search_project_files(") : source.index("func _move_project_file(")
    ]
    assert 'params.has("directory")' in body
    assert "_validated_directory(" in body
    assert "_collect_files(root" in body
    assert "candidates_truncated" in body
    assert "candidates.size() >= MAX_RESULTS" in body


def test_visual_shader_create_refuses_overwrite() -> None:
    source = _host_source()
    create = source[
        source.index("func _visual_shader_create(") : source.index("func _visual_shader_add_node(")
    ]
    assert "FileAccess.file_exists(checked.path)" in create
    assert "already exists" in create


def test_visual_shader_particle_stages() -> None:
    source = _host_source()
    graph = source[
        source.index("func _visual_shader_graph_type(") : source.index(
            "func _visual_shader_create("
        )
    ]
    assert "Shader.MODE_PARTICLES" in graph
    assert "graph_stage" in graph
    assert "VisualShader.Type.TYPE_START" in graph
    assert "VisualShader.Type.TYPE_PROCESS" in graph
    manifest = _skill_tools("visual-shader")
    connect = next(t for t in manifest if t["name"] == "visual_shader_connect")
    schema = connect["input_schema"]
    props = schema["properties"] if isinstance(schema, dict) else json.loads(schema)["properties"]
    assert "graph_stage" in props


def test_camera_follow_is_atomic_and_scoped() -> None:
    source = _host_source()
    start = source.index("func _camera_2d_configure(")
    body = source[start : source.index("func _current_camera(", start)]
    # Creation and configuration share a single undo action.
    assert body.count("undo.create_action(") == 1
    assert 'undo.add_do_method(parent_node, "add_child", camera)' in body
    assert "undo.add_do_reference(camera)" in body
    # Browser-safe local transform: reparent without preserving global space.
    assert '"reparent", follow_node, false' in body
    # Drag alias sets both native axes and reports both.
    assert '"drag_axes"' in body
    assert "drag_horizontal_enabled" in body
    assert "drag_vertical_enabled" in body
    # Invalid zoom is refused before the camera is committed.
    assert "zoom components must be non-zero" in body
    assert body.index("zoom components must be non-zero") < body.index("undo.create_action(")
    # Active-camera lookup is viewport-scoped, not a whole-tree traversal.
    current = source[source.index("func _current_camera(") : source.index("# --- Filesystem")]
    assert "exclude.get_viewport()" in current
    assert "EditorInterface.get_edited_scene_root()" not in current


def test_csg_bake_hides_source_and_registers_undo() -> None:
    source = _host_source()
    start = source.index("func _csg_bake(")
    body = source[start : source.index("\nfunc ", start + 1)]
    # Both directions are registered so undo restores visibility and redo
    # re-hides the source alongside the baked mesh.
    assert 'undo.add_do_property(node, "visible", false)' in body
    assert 'undo.add_undo_property(node, "visible"' in body
    # A fresh mesh is a do-reference (freed on undo), like any new node.
    assert "undo.add_do_reference(instance)" in body
    assert "undo.add_undo_reference(instance)" not in body
    # A CSG shape that is the scene root cannot own the baked mesh; refuse it.
    assert "node == root" in body
    assert '"source_hidden"' in body


def test_csg_cone_maps_to_tapered_cylinder() -> None:
    source = _host_source()
    primitives = source[source.index("const CSG_PRIMITIVES") : source.index("const CSG_OPERATIONS")]
    assert '"cone": "CSGCylinder3D"' in primitives
    create = source[source.index("func _csg_create(") : source.index("func _csg_set_operation(")]
    assert 'primitive == "cone"' in create
    assert 'node.set("cone", true)' in create


def test_class_info_is_read_only_introspection() -> None:
    source = _host_source()
    start = source.index("func _get_class_info(")
    body = source[start : source.index("\nfunc ", start + 1)]
    assert "ClassDB.class_exists(" in body
    assert "ClassDB.class_get_method_list(" in body
    assert "ClassDB.class_get_signal_list(" in body
    assert "ClassDB.class_get_property_list(" in body
    assert "ResourceSaver" not in body
    assert "FileAccess" not in body


def test_visual_shader_maps_two_enums_separately() -> None:
    source = _host_source()
    start = source.index("func _visual_shader_graph_type(")
    body = source[start : source.index("func _vector2i", start)]
    assert "Shader.MODE_SPATIAL" in body
    assert "VisualShader.Type.TYPE_FRAGMENT" in body
    assert "connect_nodes(graph_type" in body
    # Error-returning Godot APIs must be compared with OK. A bool `if not`
    # inverts the result because OK is zero.
    connect = source[source.index("func _visual_shader_connect(") :]
    assert "connect_error != OK" in connect
    assert "if not shader.connect_nodes(" not in connect


def test_gridmap_cell_and_fill_bounds_are_validated_before_writes() -> None:
    source = _host_source()
    assert "const GRIDMAP_AXIS_LIMIT := 1 << 20" in source
    assert "func _gridmap_invalid_cell(" in source
    set_item = source[source.index("func _gridmap_set_item(") : source.index("func _gridmap_fill(")]
    assert "_vector3i_overflows(" in set_item
    assert "_gridmap_invalid_cell(cell)" in set_item
    fill = source[source.index("func _gridmap_fill(") : source.index("func _gridmap_clear(")]
    assert "_vector3i_overflows(" in fill
    assert "far_corner := rect_position + size - Vector3i.ONE" in fill
    # Bounds must be checked before the undo action is committed, otherwise a
    # rejected cell can still leave a half-applied fill behind.
    assert fill.index("_gridmap_invalid_cell(rect_position)") < fill.index("undo.create_action(")


def test_gridmap_undo_restores_baked_meshes() -> None:
    source = _host_source()
    helper = source[
        source.index("func _add_gridmap_cell_undo(") : source.index("func _gridmap_invalid_item(")
    ]
    # Operations stay on `grid` so the action lands in the grid's undo history.
    assert 'undo.add_do_method(grid, "set_cell_item"' in helper
    assert 'undo.add_undo_method(grid, "set_cell_item"' in helper
    # Single-cell writes still get an undo-only baked-mesh setter, registered
    # after the cell restore, with a duplicate snapshot (Godot clears the live
    # Array). Multi-cell callers pass restore_baked=false and register one
    # setter themselves to avoid O(N^2) cell-map rebuilds on undo.
    assert "restore_baked := true" in helper
    assert "if restore_baked:" in helper
    assert (
        'undo.add_undo_method(grid, "set", "baked_meshes", grid.baked_meshes.duplicate())' in helper
    )
    assert helper.index('"set_cell_item", cell, previous_item') < helper.index('"baked_meshes"')


def test_camera_create_undo_returns_to_original_parent_before_remove() -> None:
    source = _host_source()
    body = source[
        source.index("func _camera_2d_configure(") : source.index("func _camera_2d_undo_create(")
    ]
    # A created+followed camera must NOT register a bare remove_child on its
    # original parent; undo runs methods in order and the camera has already
    # been reparented by then, so the removal silently fails.
    assert 'undo.add_undo_method(parent_node, "remove_child", camera)' not in body
    assert 'undo.add_undo_method(self, "_camera_2d_undo_create"' in body
    helper = source[
        source.index("func _camera_2d_undo_create(") : source.index("func _current_camera(")
    ]
    assert "camera.reparent(parent_node, false)" in helper
    assert "parent_node.remove_child(camera)" in helper
    assert helper.index("camera.reparent(") < helper.index("remove_child(")


def test_camera_current_uses_viewport_get_camera_2d() -> None:
    source = _host_source()
    body = source[
        source.index("func _camera_2d_configure(") : source.index("func _current_camera(")
    ]
    # get_camera_2d is viewport scoped and works for a detached new camera;
    # a tree walk can pick a camera in the wrong SubViewport or return null.
    assert "target_viewport.get_camera_2d()" in body
    assert "current requires an enabled Camera2D" in body


def test_read_project_file_trims_split_utf8_at_byte_cap() -> None:
    source = _host_source()
    body = source[
        source.index("func _read_project_file(") : source.index("func _write_project_file(")
    ]
    assert "func _read_project_file(" in body
    assert "buffer.get_string_from_utf8()" in body
    # A truncated read must back up to the last complete code point instead of
    # returning a string with a U+FFFD replacement for a split sequence.
    assert "if truncated and read_length > 0:" in body
    assert "if available < expected:" in body


def test_write_project_file_requires_content() -> None:
    source = _host_source()
    body = source[
        source.index("func _write_project_file(") : source.index("func _search_project_files(")
    ]
    assert 'not params.has("content")' in body
    assert "content is required" in body
    manifest = _skill_tools("filesystem")
    write = next(t for t in manifest if t["name"] == "write_project_file")
    schema = write["input_schema"]
    props = schema["properties"] if isinstance(schema, dict) else json.loads(schema)["properties"]
    required = (
        schema.get("required") if isinstance(schema, dict) else json.loads(schema).get("required")
    )
    assert "content" in required
    assert "content" in props


def test_write_text_checks_store_result() -> None:
    source = _host_source()
    body = source[source.index("func _write_text(") : source.index("func _unsupported_params(")]
    assert "if not file.store_string(source):" in body
    assert "Unable to write file" in body


def test_search_directory_accepts_project_root() -> None:
    source = _host_source()
    body = source[
        source.index("func _search_project_files(") : source.index("func _move_project_file(")
    ]
    assert 'directory == "res://"' in body
    assert "skipped_files" in body
    assert '"truncated": candidates_truncated or skipped_files > 0' in body


def test_animation_preset_requires_value_track_and_reports_real_key_index() -> None:
    source = _host_source()
    body = source[
        source.index("func _apply_animation_preset(") : source.index(
            "func _animation_remove_key_at_time("
        )
    ]
    assert "animation.track_get_type(track) != Animation.TYPE_VALUE" in body
    assert "requires an Animation.TYPE_VALUE track" in body
    assert "track_find_key(track, times[index]" in body


def test_transition_rejects_invalid_edges_and_does_not_double_apply() -> None:
    source = _host_source()
    body = source[
        source.index("func _transition_animation_state(") : source.index("func _find_transition(")
    ]
    assert 'from == "End"' in body
    assert 'to == "Start"' in body
    assert "from == to" in body
    # The remove path must only register undo/do callables; a direct
    # machine.remove_transition plus a registered do call applies it twice.
    assert "machine.remove_transition(from, to)\n" not in body.replace(
        'undo.add_do_method(machine, "remove_transition", from, to)', ""
    )


def test_visual_shader_honours_explicit_graph_stage_for_all_shaders() -> None:
    source = _host_source()
    body = source[
        source.index("func _visual_shader_graph_type(") : source.index(
            "func _visual_shader_create("
        )
    ]
    assert '"vertex": VisualShader.Type.TYPE_VERTEX' in body
    assert '"fragment": VisualShader.Type.TYPE_FRAGMENT' in body
    assert '"light": VisualShader.Type.TYPE_LIGHT' in body


def test_reimport_reports_completion_not_queue() -> None:
    source = _host_source()
    body = source[
        source.index("func _reimport_project_file(") : source.index("func _scan_project_files(")
    ]
    assert '"reimported": true' in body
    assert 'return {"reimport_queued"' not in body


def test_gridmap_used_cells_checks_limit_before_build() -> None:
    source = _host_source()
    body = source[
        source.index("func _gridmap_get_used_cells(") : source.index("func _gridmap_library_items(")
    ]
    assert "var limit := -1" in body
    assert "cells.size() >= limit" in body
    assert body.index("var limit := -1") < body.index("for cell in grid.get_used_cells()")


def test_gridmap_set_item_and_fill_require_item() -> None:
    """Omitting `item` must be rejected instead of silently clearing cells."""
    source = _host_source()
    for handler in ("_gridmap_set_item", "_gridmap_fill"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert 'not params.has("item")' in body
        assert "item is required" in body
        assert body.index('not params.has("item")') < body.index("undo.create_action(")
    manifest = _skill_tools("gridmap")
    expected = {
        "gridmap_set_item": {"node_path", "cell", "item"},
        "gridmap_fill": {"node_path", "position", "size", "item"},
    }
    for name, required in expected.items():
        tool = next(t for t in manifest if t["name"] == name)
        schema = tool["input_schema"]
        if not isinstance(schema, dict):
            schema = json.loads(schema)
        assert set(schema["required"]) == required
        assert schema["additionalProperties"] is False


def test_gridmap_read_and_clear_schemas_publish_only_used_params() -> None:
    manifest = _skill_tools("gridmap")
    expected = {
        "gridmap_clear": {"node_path"},
        "gridmap_get_used_cells": {"node_path", "item", "limit"},
        "gridmap_library_items": {"node_path"},
    }
    for name, props in expected.items():
        tool = next(t for t in manifest if t["name"] == name)
        schema = tool["input_schema"]
        if not isinstance(schema, dict):
            schema = json.loads(schema)
        assert set(schema["properties"]) == props
        assert schema["additionalProperties"] is False
    # The host rejects the same unsupported keys so generated schema and
    # runtime behavior do not drift apart.
    source = _host_source()
    clear_start = source.index("func _gridmap_clear(")
    clear_body = source[clear_start : source.index("\nfunc ", clear_start + 1)]
    assert '_unsupported_params(params, ["node_path"])' in clear_body
    used_start = source.index("func _gridmap_get_used_cells(")
    used_body = source[used_start : source.index("\nfunc ", used_start + 1)]
    assert '"node_path", "item", "limit"' in used_body


def test_filesystem_search_reports_skipped_entries_as_incomplete() -> None:
    source = _host_source()
    search = source[
        source.index("func _search_project_files(") : source.index("func _move_project_file(")
    ]
    assert "skipped_entries" in search
    assert "skipped_entries[0] > 0" in search
    collect = source[source.index("func _collect_files(") : source.index("func _scene_node(")]
    assert "skipped[0] += 1" in collect
    assert "directory.is_link(name)" in collect


def test_write_project_file_verifies_persisted_bytes() -> None:
    source = _host_source()
    body = source[source.index("func _write_text(") : source.index("func _unsupported_params(")]
    assert "FileAccess.open(path, FileAccess.READ)" in body
    # Compare raw bytes, not get_as_text(): Godot's UTF-8 parser strips a leading
    # BOM, so a correct write starting with U+FEFF would otherwise be falsely
    # reported as a verification failure.
    assert "var expected_bytes := source.to_utf8_buffer()" in body
    assert "verify.get_buffer(verify.get_length()) != expected_bytes" in body
    assert "verify.get_as_text()" not in body
    assert body.index("get_buffer(verify.get_length()) != expected_bytes") < body.index(
        "EditorInterface.get_resource_filesystem().scan()"
    )
