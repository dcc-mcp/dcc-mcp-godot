"""Exercise the authoring-gap tools against a real headless Godot editor.

The open-source contract tests only read GDScript source; they cannot tell a
wired handler from one that fails at runtime. This probe loads the production
addon into a real editor, calls every new tool through the actual MCP surface,
and asserts readback of the resulting editor state.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# A loopback bridge connection is not a ready backend: the adapter publishes
# these execution bits from its own monitor, so a tool call made immediately
# after connect can be refused with -32002. Mirror the strict gate used by the
# windowed preview lane instead of relying on an HTTP 200 alone.
READY_BITS = ("dcc", "host_execution_bridge", "main_thread_executor")
READY_TIMEOUT_SECS = 30.0


def readiness_ready(report: dict) -> bool:
    """Whether a /v1/readyz report has every host execution bit set."""
    return isinstance(report, dict) and all(bool(report.get(bit)) for bit in READY_BITS)


def readyz_url(mcp_url: str) -> str:
    """Build the readiness endpoint from the MCP endpoint."""
    return f"{mcp_url.rsplit('/mcp', 1)[0]}/v1/readyz"


def wait_for_ready(mcp_url: str, timeout: float = READY_TIMEOUT_SECS) -> dict:
    """Block until /v1/readyz reports every host execution bit ready."""
    url = readyz_url(mcp_url)
    deadline = time.monotonic() + timeout
    report = {}
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                report = json.loads(response.read().decode("utf-8"))
            if readiness_ready(report):
                return report
        except (urllib.error.URLError, OSError, ValueError):
            # A 503 while the editor is still attaching is expected; keep polling.
            report = {}
        time.sleep(0.1)
    raise AssertionError(f"backend not ready at {url}: {report}")


def run(godot: str, out: Path) -> dict:
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "runtime"
    if work.exists():
        raise RuntimeError("Refusing to reuse an existing runtime directory")
    work.mkdir()
    addon = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot"
    for name in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        folder = work / name.lower()
        folder.mkdir()
        os.environ[name] = str(folder)
    os.environ.update(
        GODOT_SILENCE_ROOT_WARNING="1",
        DCC_MCP_REGISTRY_DIR=str(work / "registry"),
        DCC_MCP_LOG_DIR=str(work / "logs"),
        DCC_MCP_JOB_DIR=str(work / "jobs"),
        DCC_MCP_LOG_LEVEL="WARN",
        DCC_MCP_DISABLE_TELEMETRY="1",
    )
    bridge_port = free_port()
    os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(bridge_port)
    os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{bridge_port}"
    sys.path.insert(0, str(ROOT / "src"))
    from dcc_mcp_godot import bridge
    from dcc_mcp_godot.server import GodotMcpServer

    (work / "addons").mkdir()
    (work / "addons/dcc_mcp_godot").symlink_to(addon, target_is_directory=True)
    (work / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="Authoring gaps contract"\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        '[editor_plugins]\nenabled=PackedStringArray("res://addons/dcc_mcp_godot/plugin.cfg")\n',
        encoding="utf-8",
    )
    (work / "scene.tscn").write_text(
        "[gd_scene load_steps=2 format=3]\n\n"
        '[ext_resource type="Script" path="res://follow.gd" id="1"]\n\n'
        '[node name="Root" type="Node3D"]\n\n'
        '[node name="Follow" type="Node2D" parent="."]\n'
        'script = ExtResource("1")\n',
        encoding="utf-8",
    )
    (work / "follow.gd").write_text("extends Node2D\n", encoding="utf-8")
    (work / "notes.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    # @tool helper used to verify that capability-driven GridMap edits are
    # recorded in the shared editor undo history and can be rolled back.
    (work / "verify_gridmap_undo.gd").write_text(
        """@tool
extends Node

func setup(arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var grid := root.get_node_or_null("ProbeGridMap") as GridMap
    if grid == null:
        grid = GridMap.new()
        grid.name = "ProbeGridMap"
        root.add_child(grid)
        grid.owner = root
    var library := grid.mesh_library as MeshLibrary
    if library == null:
        library = MeshLibrary.new()
        library.create_item(0)
        grid.mesh_library = library
    return {"path": str(grid.get_path())}

func cell(arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var grid := root.get_node_or_null("ProbeGridMap") as GridMap
    var at := Vector3i(arguments.get("x", 0), arguments.get("y", 0), arguments.get("z", 0))
    return {"item": grid.get_cell_item(at), "orientation": grid.get_cell_item_orientation(at)}

func baked_count(_arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var grid := root.get_node_or_null("ProbeGridMap") as GridMap
    return {"count": grid.baked_meshes.size()}

func used_count(_arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var grid := root.get_node_or_null("ProbeGridMap") as GridMap
    return {"count": grid.get_used_cells().size()}

func set_baked(_arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var grid := root.get_node_or_null("ProbeGridMap") as GridMap
    grid.baked_meshes = [PlaneMesh.new()]
    return {"count": grid.baked_meshes.size()}

func undo(_arguments: Dictionary) -> Dictionary:
    var manager: EditorUndoRedoManager = EditorInterface.get_editor_undo_redo()
    var grid := EditorInterface.get_edited_scene_root().get_node_or_null("ProbeGridMap")
    var history_id: int = manager.get_object_history_id(grid)
    var history: UndoRedo = manager.get_history_undo_redo(history_id)
    var before: int = history.get_version()
    history.undo()
    return {"before": before, "after": history.get_version()}

func redo(_arguments: Dictionary) -> Dictionary:
    var manager: EditorUndoRedoManager = EditorInterface.get_editor_undo_redo()
    var grid := EditorInterface.get_edited_scene_root().get_node_or_null("ProbeGridMap")
    var history_id: int = manager.get_object_history_id(grid)
    var history: UndoRedo = manager.get_history_undo_redo(history_id)
    var before: int = history.get_version()
    history.redo()
    return {"before": before, "after": history.get_version()}
""",
        encoding="utf-8",
    )
    # Generic undo/redo driver plus readback for animation and state-machine
    # transitions. Actions here are recorded on the edited scene root's history,
    # so one undo/redo step reproduces the whole authoring change.
    (work / "verify_authoring_undo.gd").write_text(
        """@tool
extends Node

func _history(target: Node) -> UndoRedo:
    var manager: EditorUndoRedoManager = EditorInterface.get_editor_undo_redo()
    var id: int = manager.get_object_history_id(target)
    return manager.get_history_undo_redo(id)

func step(arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var path := str(arguments.get("history_path", "."))
    var target: Node = root if path == "." or path.is_empty() else root.get_node_or_null(path)
    if target == null: return {"error": "history target not found"}
    var history := _history(target)
    var direction := str(arguments.get("direction", "undo"))
    var before: int = history.get_version()
    if direction == "redo":
        history.redo()
    else:
        history.undo()
    return {"before": before, "after": history.get_version()}

func animation_keys(arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var player := root.get_node_or_null(str(arguments.get("player", "Player"))) as AnimationPlayer
    var anim := player.get_animation(str(arguments.get("animation", "move")))
    var track := int(arguments.get("track", 0))
    var keys: Array = []
    for i in range(anim.track_get_key_count(track)):
        keys.append({
            "time": anim.track_get_key_time(track, i),
            "value": anim.track_get_key_value(track, i),
        })
    return {"interpolation": anim.track_get_interpolation_type(track), "keys": keys}

func transitions(arguments: Dictionary) -> Dictionary:
    var root := EditorInterface.get_edited_scene_root()
    var tree := root.get_node_or_null(str(arguments.get("tree", "Tree"))) as AnimationTree
    var machine := tree.tree_root as AnimationNodeStateMachine
    var out: Array = []
    for i in range(machine.get_transition_count()):
        var t := machine.get_transition(i)
        out.append({
            "from": str(machine.get_transition_from(i)),
            "to": str(machine.get_transition_to(i)),
            "advance": t.get_advance_mode(),
        })
    return {"transitions": out}
""",
        encoding="utf-8",
    )

    result = {
        "passed": False,
        "checks": 0,
        "scope": "real headless editor bridge, new authoring tools with readback",
        "source_sha256": hashlib.sha256((addon / "capabilities.gd").read_bytes()).hexdigest(),
        "calls": [],
    }
    process = None
    server = None
    logs = []

    def check(condition, label):
        if not condition:
            raise AssertionError(label)
        result["checks"] += 1

    def rpc(method, params=None):
        payload = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            payload["params"] = params
        request = urllib.request.Request(
            server.mcp_url,
            data=json.dumps(payload).encode(),
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    def payload(response):
        data = response.get("result", {})
        if "structuredContent" in data:
            return data["structuredContent"]
        if data.get("content"):
            text = data["content"][0]["text"]
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"message": text}
        return data

    names = {}

    def call(action, params, error=False):
        response = rpc("tools/call", {"name": names[action], "arguments": params})
        failed = bool(response.get("error") or response.get("result", {}).get("isError"))
        data = payload(response)
        check(failed == error, f"{action} expected error={error}: {response}")
        context = data.get("context", {})
        result["calls"].append(
            {
                "tool": action,
                "arguments": params,
                "isError": failed,
                "context": context,
                "success": data.get("success"),
                "message": data.get("message"),
            }
        )
        return context

    try:
        server = GodotMcpServer(
            port=0,
            gateway_port=free_port(),
            registry_dir=str(work / "registry"),
            enable_gateway_failover=False,
            strict_gateway=False,
            enable_file_logging=False,
            enable_job_persistence=False,
            enable_telemetry=False,
            enable_checkpoint_persistence=False,
            enable_checkpoint_tools=False,
        )
        server.register_builtin_actions()
        server.start(install_atexit_hook=False)
        log = (out / "editor.log").open("wb")
        logs.append(log)
        process = subprocess.Popen(
            [godot, "--headless", "--editor", "--path", str(work)],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 40
        while not bridge.get_bridge().is_connected() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("editor exited before bridge connection")
            time.sleep(0.1)
        check(bridge.get_bridge().is_connected(), "bridge connection")
        # The editor attaching to the bridge is not enough: a tool call made
        # before the adapter publishes all execution bits is refused with
        # -32002 ("Backend is not ready yet"), which on CI failed this probe
        # and cascaded into the skipped windowed-preview receipt.
        check(readiness_ready(wait_for_ready(server.mcp_url)), "backend readiness synchronized")

        skills = [
            "godot-csg",
            "godot-gridmap",
            "godot-camera-2d",
            "godot-filesystem",
            "godot-animation-presets",
            "godot-animation",
            "godot-animation-tree",
            "godot-visual-shader",
            "godot-editor",
            "godot-scene-management",
            "godot-node",
        ]
        for skill in skills:
            rpc("tools/call", {"name": "load_skill", "arguments": {"skill_names": [skill]}})
        catalog = []
        cursor = None
        for _ in range(20):
            listing = rpc("tools/list", {"cursor": cursor} if cursor else {})["result"]
            catalog.extend(listing["tools"])
            cursor = listing.get("nextCursor")
            if not cursor:
                break
        tool_names = {t["name"] for t in catalog}
        expected = {
            "csg_create",
            "csg_set_operation",
            "csg_bake",
            "csg_get_info",
            "gridmap_set_item",
            "gridmap_fill",
            "gridmap_clear",
            "gridmap_get_cell",
            "gridmap_get_used_cells",
            "gridmap_library_items",
            "camera_2d_configure",
            "read_project_file",
            "write_project_file",
            "search_project_files",
            "move_project_file",
            "rename_project_file",
            "reimport_project_file",
            "scan_project_files",
            "get_class_info",
            "apply_animation_preset",
            "transition_animation_state",
            "visual_shader_create",
            "visual_shader_add_node",
            "visual_shader_connect",
            "visual_shader_get_graph",
            "open_scene",
            "add_node",
            "create_animation",
            "add_animation_track",
            "create_animation_tree",
            "add_state_machine_state",
            "execute_editor_script",
            "save_scene",
            "get_scene_tree",
        }
        for action in expected:
            match = next(
                (n for n in tool_names if n == action or n.endswith("__" + action)),
                None,
            )
            check(match is not None, f"tool {action} is reachable through dispatcher")
            names[action] = match

        # Filesystem read/search/write with res:// confinement.
        read = call("read_project_file", {"path": "res://notes.txt"})
        check(
            read["content"].replace("\r\n", "\n") == "alpha\nbeta\ngamma\n",
            "text read content",
        )
        check(read["truncated"] is False, "small file not truncated")
        call("read_project_file", {"path": "res://../outside.txt"}, error=True)
        search = call("search_project_files", {"query": "gamma", "extensions": ["txt"]})
        check(
            any(m["path"] == "res://notes.txt" and m["line"] == 3 for m in search["matches"]),
            "literal text search line number",
        )
        call("write_project_file", {"path": "res://generated/notes.txt", "content": "one\ntwo\n"})
        check((work / "generated/notes.txt").read_text() == "one\ntwo\n", "write created file")
        call(
            "rename_project_file",
            {"from_path": "res://generated/notes.txt", "new_name": "renamed.txt"},
        )
        check((work / "generated/renamed.txt").exists(), "rename moved file")
        call(
            "move_project_file",
            {"from_path": "res://generated/renamed.txt", "to_path": "res://moved.txt"},
        )
        check((work / "moved.txt").exists(), "move relocated file")
        call(
            "move_project_file",
            {"from_path": "res://moved.txt", "to_path": "res://notes.txt"},
            error=True,
        )
        reimport = call("reimport_project_file", {"path": "res://notes.txt"})
        check(reimport["reimported"] is True, "reimport reports completion")
        call("scan_project_files", {})
        # A missing `content` must never truncate an existing file; an explicit
        # empty string is still accepted as a deliberate truncation.
        call("write_project_file", {"path": "res://notes.txt"}, error=True)
        check(
            (work / "notes.txt").read_text().replace("\r\n", "\n") == "alpha\nbeta\ngamma\n",
            "missing content leaves file untouched",
        )
        call("write_project_file", {"path": "res://empty.txt", "content": ""})
        check((work / "empty.txt").read_text() == "", "explicit empty content truncates")
        # A leading UTF-8 BOM must round-trip: Godot's get_as_text() strips the
        # BOM on readback, so byte-based verification is required here.
        bom_text = "﻿bom-line\n"
        call("write_project_file", {"path": "res://bom.txt", "content": bom_text})
        check(
            (work / "bom.txt").read_bytes() == bom_text.encode("utf-8"),
            "BOM-prefixed content persists byte-for-byte",
        )
        check(
            call("read_project_file", {"path": "res://bom.txt"})["content"].endswith("bom-line\n"),
            "BOM-prefixed content reads back",
        )
        # `res://` is a valid search directory, not a path to be trimmed and
        # then rejected by the confined validator.
        root_search = call(
            "search_project_files", {"query": "gamma", "directory": "res://", "extensions": ["txt"]}
        )
        check(root_search["count"] >= 1, "search accepts res:// root directory")

        # ClassDB introspection is read-only.
        info = call("get_class_info", {"class_name": "Camera2D"})
        check(
            info["exists"] is True
            and "get_anchor_mode" in info["methods"]
            and any(p["name"] == "limit_left" for p in info["properties"]),
            "class methods and properties",
        )
        missing = call("get_class_info", {"class_name": "DefinitelyNotAClass"})
        check(missing["exists"] is False, "unknown class reported explicitly")

        # A symlink inside the project must not let a text tool read or write
        # outside it. The link is created after the editor starts so the scan
        # does not import it as a project resource.
        outside = out / "outside-secret.txt"
        outside.write_text("DO NOT READ\n", encoding="utf-8")
        link = work / "escape.txt"
        try:
            link.symlink_to(outside)
        except (NotImplementedError, OSError):
            link = None  # Windows without developer mode cannot create symlinks.
        if link is not None:
            call("read_project_file", {"path": "res://escape.txt"}, error=True)
            call(
                "write_project_file",
                {"path": "res://escape.txt", "content": "overwritten"},
                error=True,
            )
            check(outside.read_text() == "DO NOT READ\n", "symlink target untouched")
            search = call("search_project_files", {"query": "DO NOT READ"})
            check(
                all(m["path"] != "res://escape.txt" for m in search["matches"]),
                "search does not follow symlink",
            )

        call("open_scene", {"path": "res://scene.tscn"})

        # Camera2D creation, limits, damping, and parent-based follow.
        camera = call(
            "camera_2d_configure",
            {
                "parent_path": ".",  # no node_path: create a new Camera2D
                "name": "GameCamera",
                "limit_left": 0,
                "limit_top": 0,
                "limit_right": 640,
                "limit_bottom": 360,
                "smoothing_enabled": True,
                "smoothing_speed": 5.0,
                "follow_node_path": "Follow",
            },
        )
        check(
            camera["configured"] is True and camera["smoothing_enabled"] is True,
            "camera configured",
        )
        # A rejected follow target must not leave a committed Camera2D behind.
        tree_before = call("get_scene_tree", {})
        call(
            "camera_2d_configure",
            {"name": "BadCamera", "follow_node_path": "NoSuchNode", "smoothing_enabled": True},
            error=True,
        )
        tree_after = call("get_scene_tree", {})
        before_snapshot = json.dumps(tree_before)
        after_snapshot = json.dumps(tree_after)
        check(
            "BadCamera" not in after_snapshot and before_snapshot == after_snapshot,
            "invalid follow leaves scene unchanged",
        )
        # A newly created camera that follows a node in a different parent must
        # be fully removed by one undo. The undo helper reparents it back to the
        # original parent before remove_child; otherwise remove_child fails on
        # the old parent and the camera remains in the scene.
        follow_camera = call(
            "camera_2d_configure",
            {
                "parent_path": ".",
                "name": "UndoFollowCam",
                "follow_node_path": "Follow",
                "smoothing_enabled": True,
            },
        )
        check(follow_camera["configured"] is True, "follow camera created")
        tree_with_camera = json.dumps(call("get_scene_tree", {}))
        check("UndoFollowCam" in tree_with_camera, "follow camera present before undo")
        call(
            "execute_editor_script",
            {
                "path": "res://verify_authoring_undo.gd",
                "method": "step",
                "arguments": {"history_path": ".", "direction": "undo"},
            },
        )
        tree_after_undo = json.dumps(call("get_scene_tree", {}))
        check("UndoFollowCam" not in tree_after_undo, "follow camera removed by single undo")

        # CSG create/operation/inspect/bake.
        csg = call("csg_create", {"parent_path": ".", "primitive": "box", "name": "Wall"})
        csg_path = csg["path"]
        check(csg["created"] is True, "csg created")
        call("csg_set_operation", {"node_path": csg_path, "operation": "subtraction"})
        info = call("csg_get_info", {"node_path": csg_path})
        check(info["operation"] == "subtraction", "csg operation readback")
        baked = call("csg_bake", {"node_path": csg_path, "name": "WallBaked"})
        check(baked["baked"] is True and baked["surface_count"] > 0, "csg baked mesh")

        # GridMap cell writes must be recorded in editor undo history.
        helper = "res://verify_gridmap_undo.gd"
        setup = call("execute_editor_script", {"path": helper, "method": "setup"})
        grid_path = setup["result"]["path"]
        cell_args = {"x": 2, "y": 3, "z": 4}
        before = call(
            "execute_editor_script", {"path": helper, "method": "cell", "arguments": cell_args}
        )
        check(before["result"]["item"] == -1, "grid cell initially empty")
        call(
            "gridmap_set_item",
            {"node_path": grid_path, "cell": [2, 3, 4], "item": 0, "orientation": 1},
        )
        after = call(
            "execute_editor_script", {"path": helper, "method": "cell", "arguments": cell_args}
        )
        check(after["result"]["item"] == 0, "grid cell written")
        call("execute_editor_script", {"path": helper, "method": "undo"})
        undone = call(
            "execute_editor_script", {"path": helper, "method": "cell", "arguments": cell_args}
        )
        check(undone["result"]["item"] == -1, "grid cell write undone")
        # Redo must reapply the exact cell state.
        call("execute_editor_script", {"path": helper, "method": "redo"})
        redone = call(
            "execute_editor_script", {"path": helper, "method": "cell", "arguments": cell_args}
        )
        check(
            redone["result"]["item"] == 0 and redone["result"]["orientation"] == 1,
            "grid cell write redone",
        )

        # A cell beyond Godot's per-axis limit must be rejected atomically: no
        # error from set_cell_item hidden behind a `filled/updated: true` reply.
        call(
            "gridmap_set_item",
            {"node_path": grid_path, "cell": [1 << 20, 0, 0], "item": 0},
            error=True,
        )
        call(
            "gridmap_fill",
            {
                "node_path": grid_path,
                "position": [(1 << 20) - 1, 0, 0],
                "size": [2, 1, 1],
                "item": 0,
            },
            error=True,
        )
        # A numerically wrapped size must not be narrowed into a valid fill.
        call(
            "gridmap_fill",
            {"node_path": grid_path, "size": [1 << 32, 1, 1], "item": 0},
            error=True,
        )

        # Baked meshes must survive undo of a cell edit. Godot clears them on
        # set_cell_item; the undo helper restores a pre-write snapshot.
        call("execute_editor_script", {"path": helper, "method": "set_baked"})
        baked_before = call("execute_editor_script", {"path": helper, "method": "baked_count"})
        check(baked_before["result"]["count"] == 1, "grid baked mesh seeded")
        call(
            "gridmap_set_item",
            {"node_path": grid_path, "cell": [6, 7, 8], "item": 0},
        )
        call("execute_editor_script", {"path": helper, "method": "undo"})
        baked_after = call("execute_editor_script", {"path": helper, "method": "baked_count"})
        check(baked_after["result"]["count"] == 1, "grid baked mesh survives undo")

        # Multi-cell fill/clear must undo in one step with a single baked-mesh
        # setter, not a per-cell setter that rebuilds the cell map each time.
        # Clear the leftover cell from the single-cell test so counts are exact,
        # then re-seed baked meshes (clear's DO phase clears them on every cell).
        call("gridmap_clear", {"node_path": grid_path})
        call("execute_editor_script", {"path": helper, "method": "set_baked"})
        check(
            call("execute_editor_script", {"path": helper, "method": "baked_count"})["result"][
                "count"
            ]
            == 1,
            "grid baked mesh re-seeded",
        )
        call(
            "gridmap_fill",
            {
                "node_path": grid_path,
                "position": [10, 0, 0],
                "size": [3, 2, 2],
                "item": 0,
            },
        )
        filled = call("execute_editor_script", {"path": helper, "method": "used_count"})
        check(filled["result"]["count"] == 12, "gridmap fill writes all cells")
        call("execute_editor_script", {"path": helper, "method": "undo"})
        unfilled = call("execute_editor_script", {"path": helper, "method": "used_count"})
        check(unfilled["result"]["count"] == 0, "multi-cell fill undone in one step")
        check(
            call("execute_editor_script", {"path": helper, "method": "baked_count"})["result"][
                "count"
            ]
            == 1,
            "baked mesh survives multi-cell fill undo",
        )
        # gridmap_clear over multiple cells must also undo cleanly.
        call("gridmap_clear", {"node_path": grid_path})
        call(
            "gridmap_fill",
            {
                "node_path": grid_path,
                "position": [20, 0, 0],
                "size": [2, 2, 2],
                "item": 0,
            },
        )
        call("gridmap_clear", {"node_path": grid_path})
        cleared = call("execute_editor_script", {"path": helper, "method": "used_count"})
        check(cleared["result"]["count"] == 0, "gridmap clear removes all cells")
        call("execute_editor_script", {"path": helper, "method": "undo"})
        restored = call("execute_editor_script", {"path": helper, "method": "used_count"})
        check(restored["result"]["count"] == 8, "multi-cell clear undone in one step")
        # Leave the grid clear for the later rejection checks.
        call("gridmap_clear", {"node_path": grid_path})

        # A read cell whose coordinate overflows a 32-bit component must be
        # rejected, not narrowed to a small in-range coordinate.
        call(
            "gridmap_get_cell",
            {"node_path": grid_path, "cell": [1 << 32, 0, 0]},
            error=True,
        )
        call(
            "gridmap_get_cell",
            {"node_path": grid_path, "cell": [1 << 20, 0, 0]},
            error=True,
        )

        # Animation preset.
        call("add_node", {"type": "AnimationPlayer", "name": "Player", "parent_path": "."})
        call("create_animation", {"node_path": "Player", "animation": "move", "length": 1.0})
        call(
            "add_animation_track",
            {
                "node_path": "Player",
                "animation": "move",
                "track_type": "value",
                "property_path": "Follow:position:x",
            },
        )
        preset = call(
            "apply_animation_preset",
            {
                "node_path": "Player",
                "animation": "move",
                "track": 0,
                "preset": "ease_in_out",
                "start_value": 0.0,
                "end_value": 10.0,
                "steps": 3,
            },
        )
        check(preset["count"] == 3 and preset["keys"][-1]["value"] == 10.0, "animation preset keys")

        # The preset's keys must undo cleanly and redo back to the same values.
        verify = "res://verify_authoring_undo.gd"
        applied_keys = call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "animation_keys",
                "arguments": {"player": "Player", "animation": "move"},
            },
        )["result"]
        check(
            len(applied_keys["keys"]) == 3 and applied_keys["keys"][-1]["value"] == 10.0,
            "preset keys readback",
        )
        call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "step",
                "arguments": {"history_path": "Player", "direction": "undo"},
            },
        )
        undone_keys = call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "animation_keys",
                "arguments": {"player": "Player", "animation": "move"},
            },
        )["result"]
        check(len(undone_keys["keys"]) == 0, "preset keys removed on undo")
        call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "step",
                "arguments": {"history_path": "Player", "direction": "redo"},
            },
        )
        redone_keys = call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "animation_keys",
                "arguments": {"player": "Player", "animation": "move"},
            },
        )["result"]
        check(
            len(redone_keys["keys"]) == 3 and redone_keys["keys"][-1]["value"] == 10.0,
            "preset keys restored on redo",
        )
        # A scalar preset must reject a non-VALUE track instead of coercing
        # floats into a vector track and reporting success. Added after the
        # undo/redo checks so it does not shift their history position.
        call(
            "add_animation_track",
            {"node_path": "Player", "animation": "move", "track_type": "position_3d"},
        )
        call(
            "apply_animation_preset",
            {"node_path": "Player", "animation": "move", "track": 1, "steps": 3},
            error=True,
        )

        # AnimationTree transition. create_animation_tree creates its own node
        # and returns the path; use that exact path for the state operations.
        tree = call(
            "create_animation_tree",
            {"name": "Tree", "tree_type": "state_machine", "parent_path": "."},
        )
        tree_path = tree["path"]
        call("add_state_machine_state", {"node_path": tree_path, "name": "Idle"})
        call("add_state_machine_state", {"node_path": tree_path, "name": "Run"})
        transition = call(
            "transition_animation_state", {"node_path": tree_path, "from": "Idle", "to": "Run"}
        )
        check(transition["added"] is True, "state machine transition added")

        # Removing a transition must restore the original settings on undo,
        # not a default transition.
        removed = call(
            "transition_animation_state",
            {"node_path": tree_path, "from": "Idle", "to": "Run", "remove": True},
        )
        check(removed["removed"] is True, "state machine transition removed")
        call(
            "execute_editor_script",
            {
                "path": verify,
                "method": "step",
                "arguments": {"history_path": "Tree", "direction": "undo"},
            },
        )
        restored = call(
            "execute_editor_script",
            {"path": verify, "method": "transitions", "arguments": {"tree": "Tree"}},
        )["result"]
        check(
            any(t["from"] == "Idle" and t["to"] == "Run" for t in restored["transitions"]),
            "removed transition restored on undo",
        )
        # Godot disallows self, End-outgoing and Start-incoming edges; these
        # must be refused instead of returning `added: true` for an ignored
        # add_transition call.
        call(
            "transition_animation_state",
            {"node_path": tree_path, "from": "Idle", "to": "Idle"},
            error=True,
        )
        call(
            "transition_animation_state",
            {"node_path": tree_path, "from": "End", "to": "Idle"},
            error=True,
        )
        call(
            "transition_animation_state",
            {"node_path": tree_path, "from": "Idle", "to": "Start"},
            error=True,
        )

        # VisualShader graph create/add/connect/read.
        shader = call(
            "visual_shader_create", {"path": "res://test.vshader.tres", "shader_type": "spatial"}
        )
        check(shader["created"] is True, "visual shader created")
        # Creating over an existing path must be refused without touching it.
        call(
            "visual_shader_create",
            {"path": "res://test.vshader.tres", "shader_type": "spatial"},
            error=True,
        )
        node = call(
            "visual_shader_add_node",
            {"path": "res://test.vshader.tres", "node_type": "VisualShaderNodeColorConstant"},
        )
        check(node["added"] is True and node["node_id"] >= 0, "visual shader node added")
        # A VisualShader already has its output node at id 0; connect to it.
        output_node_id = 0
        connected = call(
            "visual_shader_connect",
            {
                "path": "res://test.vshader.tres",
                "from_node": node["node_id"],
                "from_port": 0,
                "to_node": output_node_id,
                "to_port": 0,
            },
        )
        check(connected["connected"] is True, "visual shader connected")
        call(
            "visual_shader_connect",
            {"path": "res://test.vshader.tres", "from_node": 9999, "to_node": 9998},
            error=True,
        )
        graph = call("visual_shader_get_graph", {"path": "res://test.vshader.tres"})
        check(
            any(n["id"] == node["node_id"] for n in graph["nodes"]), "visual shader graph readback"
        )
        check(
            any(
                c["from_node"] == node["node_id"] and c["to_node"] == output_node_id
                for c in graph["connections"]
            ),
            "visual shader connection persisted",
        )
        # An explicit graph_stage must reach the named graph for non-particle
        # shaders, not be silently ignored in favour of the fragment graph.
        # Snapshot the fragment graph before the vertex edit: node ids are
        # per-graph, so comparing against the new node's id alone can collide
        # with an existing fragment node and give a false failure.
        fragment_before = call(
            "visual_shader_get_graph",
            {"path": "res://test.vshader.tres", "graph_stage": "fragment"},
        )
        fragment_ids_before = {n["id"] for n in fragment_before["nodes"]}
        vertex_node = call(
            "visual_shader_add_node",
            {
                "path": "res://test.vshader.tres",
                "node_type": "VisualShaderNodeColorConstant",
                "graph_stage": "vertex",
            },
        )
        check(vertex_node["added"] is True, "visual shader vertex stage node added")
        # Assert the reported graph type is the vertex graph (TYPE_VERTEX = 0),
        # not just that a node with this id appears somewhere. Both add_node and
        # get_graph use the same stage helper, so a node-presence check alone
        # would still pass if "vertex" were silently mapped to the fragment graph.
        check(
            vertex_node["graph_type"] == 0,
            "visual shader vertex stage reports TYPE_VERTEX",
        )
        vertex_graph = call(
            "visual_shader_get_graph",
            {"path": "res://test.vshader.tres", "graph_stage": "vertex"},
        )
        check(
            any(n["id"] == vertex_node["node_id"] for n in vertex_graph["nodes"]),
            "visual shader vertex stage selected",
        )
        # The fragment graph must not gain or lose nodes when writing to the
        # vertex graph. Compare the full id set against the pre-edit snapshot.
        fragment_after = call(
            "visual_shader_get_graph",
            {"path": "res://test.vshader.tres", "graph_stage": "fragment"},
        )
        check(
            {n["id"] for n in fragment_after["nodes"]} == fragment_ids_before,
            "visual shader vertex edit did not touch fragment graph",
        )

        # Rejected values must leave the scene unchanged: GridMap orientation
        # beyond Godot's 6-axis x 4-rotation encoding and zero camera zoom.
        call(
            "gridmap_set_item",
            {"node_path": grid_path, "cell": [5, 5, 5], "item": 0, "orientation": 24},
            error=True,
        )
        after_bad_orientation = call(
            "execute_editor_script",
            {"path": helper, "method": "cell", "arguments": {"x": 5, "y": 5, "z": 5}},
        )
        check(
            after_bad_orientation["result"]["item"] == -1,
            "invalid orientation leaves cell unchanged",
        )
        tree_before_zoom = call("get_scene_tree", {})
        call(
            "camera_2d_configure",
            {"name": "BadZoomCamera", "parent_path": ".", "zoom": [0, 1]},
            error=True,
        )
        tree_after_zoom = call("get_scene_tree", {})
        check(
            "BadZoomCamera" not in json.dumps(tree_after_zoom)
            and json.dumps(tree_before_zoom) == json.dumps(tree_after_zoom),
            "invalid zoom leaves scene unchanged",
        )

        # `drag_enabled` must set both native axes and report both; an
        # explicitly configured camera exposes the combined value.
        drag_camera = call(
            "camera_2d_configure",
            {"name": "DragCamera", "parent_path": ".", "drag_enabled": True, "current": False},
        )
        check(
            drag_camera["configured"] is True and drag_camera["drag_enabled"] is True,
            "drag alias sets both axes",
        )

        # Baking a CSG shape must leave an owned baked mesh in the scene that
        # survives save; the source geometry is hidden in the same step. Read
        # the saved .tscn from disk: `get_scene_tree(scene_path)` would return
        # the in-memory editor tree when the path is the open scene, which does
        # not prove the mesh was actually serialized.
        call("save_scene", {})
        saved_scene = call("read_project_file", {"path": "res://scene.tscn"})
        check("WallBaked" in saved_scene["content"], "baked CSG mesh serialized to scene file")
        check("MeshInstance3D" in saved_scene["content"], "baked CSG mesh instance persisted")
        result["passed"] = True
    except Exception as error:
        result["error"] = repr(error)
        raise
    finally:
        # Always release the editor and server even if writing the receipt
        # fails (for example a full disk). Keep a receipt failure visible rather
        # than letting cleanup swallow it.
        try:
            out.joinpath("probe.json").write_text(
                json.dumps(result, indent=2) + "\n", encoding="utf-8"
            )
        finally:
            for handle in logs:
                handle.close()
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if server is not None:
                try:
                    server.stop()
                except Exception:
                    pass
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.godot, args.out)
    if not result["passed"]:
        print(json.dumps(result, indent=2))
        return 1
    print(f"authoring-gaps live smoke passed ({result['checks']} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
