"""Run the production bridge and roguelike skill against a real Godot editor."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, NoReturn

from dcc_mcp_core.bridge import BridgeRpcError

from dcc_mcp_godot import bridge
from dcc_mcp_godot.install import main as install_main
from dcc_mcp_godot.server import GodotMcpServer

ROOT = Path(__file__).parents[1]

RUNTIME_PEER_POLL_INTERVAL = 0.1
# The runtime peer registers from the gameplay process through the editor's
# debugger session, so attach latency tracks runner load (software rendering,
# audio driver fallbacks, registry lock contention) rather than any fixed
# budget. Wait on process liveness instead: keep waiting while the gameplay
# process is alive, and fail fast once it is gone, so a slow runner cannot turn
# into a fake regression while a dead process still surfaces immediately.
RUNTIME_PEER_START_GRACE = 15.0
RUNTIME_PEER_EXIT_GRACE = 3.0
RUNTIME_PEER_TIMEOUT = 90.0

# The lifecycle verify below reads `project.godot` to confirm the receipt-owned plugin marker.
# The editor is already running at that point and rewrites project settings while it boots, so a
# single snapshot can see a torn or not-yet-flushed file and report the install as absent or
# partial. That is a read race, not an install regression: retry only that failure stage, with
# backoff, and fail on any other stage immediately.
VERIFY_INSTALL_ATTEMPTS = 3
VERIFY_INSTALL_BACKOFF = 0.5
VERIFY_ABSENT_STAGE = "install"
VERIFY_ABSENT_REASON = "installation is absent or partial"


def _run_lifecycle_verify(project: Path, instance_id: str) -> dict[str, Any]:
    """Run the lifecycle verify, retrying a torn install-state snapshot with backoff."""
    attempts: list[dict[str, Any]] = []
    for attempt in range(VERIFY_INSTALL_ATTEMPTS):
        if attempt:
            time.sleep(VERIFY_INSTALL_BACKOFF * (2 ** (attempt - 1)))
        verify_output = io.StringIO()
        with contextlib.redirect_stdout(verify_output):
            verify_exit = install_main(
                [
                    "verify",
                    str(project),
                    "--instance-id",
                    instance_id,
                    "--json",
                ]
            )
        verify_result = json.loads(verify_output.getvalue())
        attempts.append({"exit": verify_exit, "result": verify_result})
        if verify_exit == 0 and verify_result.get("verify", {}).get("directly_usable"):
            return verify_result
        verify_state = verify_result.get("verify") or {}
        if not (
            verify_state.get("failure_stage") == VERIFY_ABSENT_STAGE
            and verify_state.get("failure_reason") == VERIFY_ABSENT_REASON
        ):
            break
    raise RuntimeError(f"Godot lifecycle verify failed: {attempts!r}")


def _mcp_post(mcp_url: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    request = urllib.request.Request(
        mcp_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"MCP {method} failed with HTTP {error.code}: {body}") from error


def _raise_mcp_error(action: str, response: dict[str, Any]) -> NoReturn:
    raise RuntimeError(f"MCP {action} failed: {json.dumps(response, indent=2, sort_keys=True)}")


def _get_context(mcp_url: str) -> dict[str, Any]:
    context_url = f"{mcp_url.rsplit('/mcp', 1)[0]}/v1/context"
    with urllib.request.urlopen(context_url, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _call_tool(
    mcp_url: str,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    wait_for_terminal: bool = True,
) -> dict[str, Any]:
    params: dict[str, Any] = {"name": name, "arguments": arguments or {}}
    response = _mcp_post(
        mcp_url,
        "tools/call",
        params,
    )
    result = response.get("result", {})
    if response.get("error") or result.get("isError") is True:
        _raise_mcp_error(name, response)
    if wait_for_terminal:
        envelope = result.get("structuredContent")
        if envelope is None and result.get("content"):
            envelope = json.loads(result["content"][0]["text"])
        job_id = envelope.get("job_id") if isinstance(envelope, dict) else None
        if job_id:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                poll = _mcp_post(
                    mcp_url,
                    "tools/call",
                    {
                        "name": "jobs_get_status",
                        "arguments": {"job_id": job_id, "include_result": True},
                    },
                )
                poll_result = poll.get("result", {})
                if poll.get("error") or poll_result.get("isError") is True:
                    _raise_mcp_error(f"jobs_get_status({job_id})", poll)
                status = poll_result.get("structuredContent")
                if status is None and poll_result.get("content"):
                    status = json.loads(poll_result["content"][0]["text"])
                if status.get("status") == "completed":
                    return poll
                if status.get("status") in {"failed", "cancelled", "interrupted"}:
                    _raise_mcp_error(f"job {job_id}", poll)
                time.sleep(0.05)
            raise TimeoutError(f"MCP job {job_id} did not complete within 90 seconds")
    return response


def _resolve_tool_name(mcp_url: str, suffix: str) -> str:
    names: list[str] = []
    cursor: str | None = None
    for _ in range(20):
        response = _mcp_post(mcp_url, "tools/list", {"cursor": cursor} if cursor else None)
        if response.get("error"):
            _raise_mcp_error("tools/list", response)
        result = response.get("result", {})
        names.extend(tool["name"] for tool in result.get("tools", []))
        cursor = result.get("nextCursor")
        if not cursor:
            break
    else:
        raise RuntimeError("MCP tools/list exceeded the 20-page smoke-test budget")
    matches = [name for name in names if name == suffix or name.endswith(f"__{suffix}")]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one MCP tool ending in {suffix!r}, found {matches!r}")
    return matches[0]


def _tool_context(response: dict[str, Any]) -> dict[str, Any]:
    result = response.get("result", {})
    envelope = result.get("structuredContent")
    if envelope is None and result.get("content"):
        envelope = json.loads(result["content"][0]["text"])
    if isinstance(envelope, dict):
        if envelope.get("status") == "completed" and isinstance(envelope.get("result"), dict):
            envelope = envelope["result"]
        if envelope.get("success") is False:
            raise RuntimeError(f"Tool reported failure: {envelope!r}")
        return envelope.get("context", envelope)
    return {}


def _flatten_tree(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten a ``get_scene_tree`` root snapshot into a list of nodes."""
    return [node] + [item for child in node.get("children", []) for item in _flatten_tree(child)]


def _child_names(node: dict[str, Any]) -> set[str]:
    return {child.get("name") for child in node.get("children", [])}


def verify_bridge_capacity(mcp_url: str, project: Path) -> dict[str, Any]:
    """Run the real typed-MCP capacity and recovery contract."""
    create = _resolve_tool_name(mcp_url, "create_script")
    read = _resolve_tool_name(mcp_url, "read_script")
    validate = _resolve_tool_name(mcp_url, "validate_script")
    source = "extends Node\n#" + '雪😀\\"' * 10000 + "\n"
    path = "res://bridge_capacity.gd"
    created = _tool_context(_call_tool(mcp_url, create, {"path": path, "source": source}))
    assert created["written"] and created["bytes"] == len(source.encode("utf-8"))
    result = _tool_context(_call_tool(mcp_url, read, {"path": path}))
    assert result["content"] == source
    assert (project / "bridge_capacity.gd").read_bytes() == source.encode("utf-8")
    assert _tool_context(_call_tool(mcp_url, validate, {"path": path}))["valid"]

    host = bridge.get_bridge()
    connection = host._ws
    assert host._peer_message_limits[connection] == bridge.MAX_BRIDGE_MESSAGE_BYTES
    try:
        host.call(
            "capability.create_script",
            path="res://must_not_exist.gd",
            source="extends Node\n#" + "\\" * 600000,
        )
    except BridgeRpcError as exc:
        assert exc.code == bridge.BRIDGE_MESSAGE_TOO_LARGE
        request_error = exc.data
        assert request_error["direction"] == "request"
        assert request_error["outcome"] == "not_dispatched"
        assert request_error["actual_bytes"] > request_error["max_bytes"]
    else:
        raise AssertionError("Oversized request was not rejected")
    assert not (project / "must_not_exist.gd").exists()
    assert host.call("capability.get_project_info")["name"]
    assert host._ws is connection

    fixture = (
        "@tool\nextends RefCounted\n"
        "func run(_arguments: Dictionary) -> Dictionary:\n"
        '\treturn {"content": "雪".repeat(400000)}\n'
    )
    _call_tool(mcp_url, create, {"path": "res://bridge_large_result.gd", "source": fixture})
    assert _tool_context(_call_tool(mcp_url, validate, {"path": "res://bridge_large_result.gd"}))[
        "valid"
    ]
    try:
        host.call("capability.execute_editor_script", path="res://bridge_large_result.gd")
    except BridgeRpcError as exc:
        assert exc.code == bridge.BRIDGE_MESSAGE_TOO_LARGE
        response_error = exc.data
        assert response_error["direction"] == "response"
        assert response_error["outcome"] == "unknown"
        assert response_error["actual_bytes"] > response_error["max_bytes"]
    else:
        raise AssertionError("Oversized response was not rejected")
    assert host.call("capability.get_project_info")["name"]
    assert host._ws is connection
    receipt = {
        "source_bytes": len(source.encode("utf-8")),
        "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        "request_error": request_error,
        "response_error": response_error,
        "same_connection_after_rejections": True,
    }
    print("BRIDGE_CAPACITY " + json.dumps(receipt, sort_keys=True))
    return receipt


def _wait_for_runtime_peer(
    sample_runtime_status: Callable[[], dict[str, Any]],
    *,
    is_editor_alive: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait for the Godot runtime peer to attach to the gameplay process.

    ``play_scene`` only asks the editor to spawn the gameplay process; the peer
    registers afterwards through the editor's debugger session. That attach is
    bounded by runner load, not by a fixed budget, so the wait is bounded by
    process liveness: keep waiting while the gameplay process is alive, fail as
    soon as it exits, and keep a hard ceiling so a genuinely stuck peer still
    fails this test instead of hanging the job.
    """
    started = monotonic()
    runtime_status: dict[str, Any] = {}
    saw_playing = False
    last_playing_at = started
    while monotonic() - started < RUNTIME_PEER_TIMEOUT:
        runtime_status = sample_runtime_status()
        if runtime_status.get("connected"):
            return runtime_status
        now = monotonic()
        if runtime_status.get("playing") or runtime_status.get("runtime_ready"):
            saw_playing = True
            last_playing_at = now
        elif saw_playing and now - last_playing_at >= RUNTIME_PEER_EXIT_GRACE:
            raise RuntimeError(
                "Godot gameplay process exited before the runtime peer attached: "
                f"{runtime_status!r}"
            )
        elif not saw_playing and now - started >= RUNTIME_PEER_START_GRACE:
            raise RuntimeError(
                f"Godot gameplay process did not start within {RUNTIME_PEER_START_GRACE:g}s: "
                f"{runtime_status!r}"
            )
        if is_editor_alive is not None and not is_editor_alive():
            raise RuntimeError(
                f"Godot editor exited before the runtime peer attached: {runtime_status!r}"
            )
        sleep(RUNTIME_PEER_POLL_INTERVAL)
    raise RuntimeError(
        f"Godot runtime peer did not connect within {RUNTIME_PEER_TIMEOUT:g}s: {runtime_status!r}"
    )


def _run_shader_smoke(mcp_url: str) -> None:
    _call_tool(mcp_url, "load_skill", {"skill_name": "godot-shader"})
    names = (
        "create_scene",
        "create_fire_vfx",
        "get_shader_params",
        "set_shader_param",
        "save_scene",
        "create_shader",
        "add_node",
        "assign_shader_material",
    )
    tools = {name: _resolve_tool_name(mcp_url, name) for name in names}

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return _tool_context(_call_tool(mcp_url, tools[name], arguments))

    call("create_scene", {"path": "res://vfx_fire.tscn", "root_type": "Node3D"})
    created = call("create_fire_vfx", {"parent_path": ".", "name": "FireVFX"})
    if not created.get("node_path", "").endswith("/FireVFX"):
        raise RuntimeError(f"Fire VFX did not return its node identity: {created!r}")
    fire_params = call("get_shader_params", {"node_path": "FireVFX"})["parameters"]
    for uniform, resource_type in (
        ("noise_texture", "NoiseTexture2D"),
        ("detail_texture", "NoiseTexture2D"),
        ("color_ramp", "GradientTexture1D"),
    ):
        if fire_params.get(uniform, {}).get("type") != resource_type:
            raise RuntimeError(f"Fire VFX did not configure {uniform}: {fire_params!r}")
    for parameter, value in (("noise_scale", [2.0, 3.0]), ("dissolve", 0.5)):
        call("set_shader_param", {"node_path": "FireVFX", "parameter": parameter, "value": value})
        actual = call("get_shader_params", {"node_path": "FireVFX"})["parameters"][parameter]
        if actual != value:
            raise RuntimeError(f"Fire uniform {parameter} did not round-trip: {actual!r}")
    call("set_shader_param", {"node_path": "FireVFX", "parameter": "dissolve", "value": 0.0})
    call("save_scene", {})

    source = (ROOT / "tests" / "godot_project" / "shader_uniforms.gdshader").read_text(
        encoding="utf-8"
    )
    call("create_shader", {"path": "res://shader_uniforms.gdshader", "source": source})
    call("add_node", {"type": "MeshInstance3D", "name": "UniformContract", "parent_path": "."})
    call(
        "assign_shader_material",
        {"node_path": "UniformContract", "shader_path": "res://shader_uniforms.gdshader"},
    )
    values = {
        "enabled": True,
        "steps": 3,
        "strength": 0.5,
        "uv_scale": [2.0, 3.0],
        "direction": [1.0, 2.0, 3.0],
        "weights": [1.0, 2.0, 3.0, 4.0],
        "tint": [1.0, 0.5, 0.25, 1.0],
    }
    for parameter, value in values.items():
        call(
            "set_shader_param",
            {"node_path": "UniformContract", "parameter": parameter, "value": value},
        )
    call(
        "set_shader_param",
        {"node_path": "UniformContract", "parameter": "rgb_tint", "value": [0.25, 0.5, 0.75]},
    )
    values["rgb_tint"] = [0.25, 0.5, 0.75, 1.0]
    texture = "res://shader_test_texture.svg"
    call(
        "set_shader_param",
        {"node_path": "UniformContract", "parameter": "image", "value": texture},
    )
    call(
        "set_shader_param",
        {"node_path": "UniformContract", "parameter": "image", "value": None},
    )
    if (
        call("get_shader_params", {"node_path": "UniformContract"})["parameters"]["image"]
        is not None
    ):
        raise RuntimeError("Explicit null did not clear the shader texture")
    call(
        "set_shader_param",
        {"node_path": "UniformContract", "parameter": "image", "value": texture},
    )
    expected = call("get_shader_params", {"node_path": "UniformContract"})["parameters"]
    if any(expected.get(name) != value for name, value in values.items()):
        raise RuntimeError(f"Typed shader uniforms did not round-trip: {expected!r}")
    if expected.get("image", {}).get("path") != texture:
        raise RuntimeError(f"Shader texture did not load from the project: {expected!r}")
    invalid_arguments = [
        {"node_path": "UniformContract", "parameter": parameter, "value": value}
        for parameter, value in (
            ("missing_uniform", 1.0),
            ("enabled", "true"),
            ("steps", 1.5),
            ("unsigned_value", 1),
            ("toggles", 1),
            ("uv_scale", [1.0]),
            ("tint", "invalid color"),
            ("tint", [1.0, 0.5, 0.25]),
            ("rgb_tint", [1.0, 0.5, 0.25, 0.5]),
            ("rgb_tint", [1.0, True, 0.25]),
            ("image", "res://../outside.png"),
            ("image", "res://shader_uniforms.gdshader"),
        )
    ]
    invalid_arguments.append({"node_path": "UniformContract", "parameter": "image"})
    for arguments in invalid_arguments:
        try:
            call("set_shader_param", arguments)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"Shader accepted invalid uniform input: {arguments!r}")
    actual = call("get_shader_params", {"node_path": "UniformContract"})["parameters"]
    if actual != expected:
        raise RuntimeError(f"Rejected shader input mutated material state: {actual!r}")
    print("SHADER_VFX_BRIDGE_OK")


def _run_spell_vfx_smoke(mcp_url: str, project: Path) -> None:
    _call_tool(mcp_url, "load_skill", {"skill_name": "godot-vfx"})
    names = (
        "create_scene",
        "get_scene_tree",
        "save_scene",
        "get_shader_params",
        "set_shader_param",
        "create_dynamic_fire_vfx",
        "create_spell_projectile",
        "create_spellcasting_demo",
    )
    tools = {name: _resolve_tool_name(mcp_url, name) for name in names}

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return _tool_context(_call_tool(mcp_url, tools[name], arguments))

    call("create_scene", {"path": "res://vfx_particles.tscn", "root_type": "Node3D"})
    for name, arguments in (
        ("create_dynamic_fire_vfx", {"name": "DynamicFire"}),
        ("create_spell_projectile", {"name": "SpellProjectile", "speed": 8.0, "lifetime": 4.0}),
        (
            "create_dynamic_fire_vfx",
            {"name": "TexturedFire", "texture_path": "res://shader_test_texture.svg"},
        ),
    ):
        result = call(name, arguments)
        if not result.get("created") or not result.get("node_path"):
            raise RuntimeError(f"VFX node was not created: {result!r}")
    before = call("get_scene_tree", {})
    call(
        "set_shader_param",
        {"node_path": "DynamicFire/Flames", "parameter": "dissolve", "value": 0.3},
    )
    uniforms = call("get_shader_params", {"node_path": "DynamicFire/Flames"})["parameters"]
    if abs(uniforms["dissolve"] - 0.3) > 1e-6:
        raise RuntimeError("Particle shader parameters did not round-trip")
    call(
        "set_shader_param",
        {"node_path": "DynamicFire/Flames", "parameter": "dissolve", "value": 0.0},
    )
    for name, arguments in (
        ("create_dynamic_fire_vfx", {"name": "invalid/name"}),
        ("create_dynamic_fire_vfx", {"parent_path": "missing"}),
        ("create_dynamic_fire_vfx", {"amount": 2}),
        ("create_dynamic_fire_vfx", {"tint": "orange"}),
        ("create_dynamic_fire_vfx", {"texture_path": "res://../outside.png"}),
        ("create_dynamic_fire_vfx", {"texture_path": "res://budget_script.gd"}),
        ("create_spell_projectile", {"speed": 0}),
        ("create_spell_projectile", {"lifetime": 40}),
        ("create_spellcasting_demo", {"directory": "res://../outside"}),
        ("create_spellcasting_demo", {"directory": "res://"}),
        (
            "create_spellcasting_demo",
            {"directory": "res://invalid_mage", "mage_path": "res://imported_scene.gltf"},
        ),
    ):
        try:
            call(name, arguments)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"VFX accepted invalid input: {name} {arguments!r}")
    if call("get_scene_tree", {}) != before or (project / "invalid_mage").exists():
        raise RuntimeError("Rejected VFX input mutated the scene or created a directory")
    call("save_scene", {})
    settings_before = (project / "project.godot").read_bytes()
    result = call("create_spellcasting_demo", {})
    if result.get("scene_path") != "res://spell_vfx/spellcasting_demo.tscn":
        raise RuntimeError(f"Demo scene was not installed: {result!r}")
    scene = project / "spell_vfx" / "spellcasting_demo.tscn"
    scene_before = scene.read_bytes()
    try:
        call("create_spellcasting_demo", {})
    except RuntimeError:
        pass
    else:
        raise RuntimeError("Demo installer accepted an existing destination")
    if scene.read_bytes() != scene_before:
        raise RuntimeError("Demo installer overwrote an existing scene")
    call("create_spellcasting_demo", {"directory": "res://spell_vfx_second", "tint": "#28aaff"})
    if (project / "project.godot").read_bytes() != settings_before:
        raise RuntimeError("Demo installer changed project settings")
    print("SPELL_VFX_BRIDGE_OK")


def _run_combat_vfx_smoke(mcp_url: str, project: Path) -> None:
    _call_tool(mcp_url, "load_skill", {"skill_name": "godot-vfx"})
    names = (
        "create_scene",
        "get_scene_tree",
        "save_scene",
        "create_combat_vfx",
        "install_combat_vfx_library",
    )
    tools = {name: _resolve_tool_name(mcp_url, name) for name in names}

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return _tool_context(_call_tool(mcp_url, tools[name], arguments))

    call("create_scene", {"path": "res://combat_effects.tscn", "root_type": "Node3D"})
    for effect, radius, duration in (("slash", 2.0, 0.4), ("aura", 1.5, 0.6), ("impact", 1.0, 0.3)):
        result = call(
            "create_combat_vfx",
            {
                "name": effect.title(),
                "effect": effect,
                "radius": radius,
                "duration": duration,
                "autoplay": False,
            },
        )
        if not result.get("created") or not result.get("node_path"):
            raise RuntimeError(f"Combat VFX node was not created: {result!r}")
    before = call("get_scene_tree", {})
    for arguments in (
        {"effect": "unknown"},
        {"radius": -1},
        {"duration": 0},
        {"autoplay": "true"},
        {"name": "invalid/name"},
        {"tint": "invalid"},
        {"parent_path": "missing"},
    ):
        try:
            call("create_combat_vfx", arguments)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"Combat VFX accepted invalid input: {arguments!r}")
    if call("get_scene_tree", {}) != before:
        raise RuntimeError("Rejected combat VFX input changed the scene")
    call("save_scene", {})
    settings_before = (project / "project.godot").read_bytes()
    result = call("install_combat_vfx_library", {})
    if set(result.get("presets", {})) != {
        "attack_slash",
        "spell_impact",
        "magic_aura",
        "fire_projectile",
        "mesh_fire",
        "particle_fire",
    }:
        raise RuntimeError(f"Combat library presets are missing: {result!r}")
    directory = project / "combat_vfx"
    original = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
    for arguments in ({}, {"directory": "res://../outside"}, {"directory": "res://"}):
        try:
            call("install_combat_vfx_library", arguments)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"Combat installer accepted unsafe destination: {arguments!r}")
    if any((directory / name).read_bytes() != content for name, content in original.items()):
        raise RuntimeError("Rejected combat installation overwrote files")
    if (project / "project.godot").read_bytes() != settings_before:
        raise RuntimeError("Combat library changed project settings")
    print("COMBAT_VFX_BRIDGE_OK")


def run_smoke(godot: Path, *, capacity_only: bool = False, windowed: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="dcc-mcp-godot-") as directory:
        project = Path(directory)
        shutil.copy2(ROOT / "tests" / "godot_project" / "project.godot", project)
        if capacity_only:
            with (project / "project.godot").open("a", encoding="utf-8") as settings:
                settings.write("\n[threading]\nworker_pool/max_threads=2\n")
        shutil.copy2(ROOT / "tests" / "godot_project" / "imported_scene.gltf", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "budget_script.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_target.gd", project)
        (project / "scripts").mkdir()
        shutil.copy2(
            ROOT / "tests" / "godot_project" / "typed_action_target.gd", project / "scripts"
        )
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_ignored_target.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_drift_target.gd", project)
        shutil.copy2(
            ROOT / "tests" / "godot_project" / "typed_action_getter_replacing_target.gd",
            project,
        )
        shutil.copy2(
            ROOT / "tests" / "godot_project" / "typed_action_reordering_target.gd",
            project,
        )
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_replacing_target.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_reviewer_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "typed_action_link_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "fire_vfx_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "spell_vfx_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "combat_vfx_smoke.gd", project)
        shutil.copy2(ROOT / "tests" / "godot_project" / "shader_test_texture.svg", project)
        manifest_dir = project / ".dcc-mcp"
        manifest_dir.mkdir()
        target_digest = hashlib.sha256(
            (project / "typed_action_target.gd").read_bytes()
        ).hexdigest()
        manifest_text = (ROOT / "tests" / "godot_project" / "playtest-actions.v1.json").read_text(
            encoding="utf-8"
        )
        (manifest_dir / "playtest-actions.v1.json").write_text(
            manifest_text.replace("__SCRIPT_SHA256__", target_digest), encoding="utf-8"
        )
        install_output = io.StringIO()
        with contextlib.redirect_stdout(install_output):
            install_exit = install_main(
                [
                    "install",
                    str(project),
                    "--dcc-path",
                    str(godot),
                    "--yes",
                    "--json",
                ]
            )
        install_result = json.loads(install_output.getvalue())
        if install_exit != 50 or install_result.get("status") != "requires_restart":
            raise RuntimeError(f"Godot lifecycle install failed: {install_result!r}")
        log_path = project / "editor.log"
        log_stream = log_path.open("w", encoding="utf-8")
        editor: subprocess.Popen[str] | None = None
        server: GodotMcpServer | None = None
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                bridge_port = probe.getsockname()[1]
            os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(bridge_port)
            os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{bridge_port}"
            server = GodotMcpServer(port=0)
            server.register_builtin_actions()
            server.start(install_atexit_hook=False)
            mcp_url = server.mcp_url
            if not mcp_url:
                raise RuntimeError("Godot MCP server did not publish an MCP URL")
            env = os.environ.copy()
            editor_command = [str(godot)]
            if not windowed:
                editor_command.append("--headless")
            editor_command.extend(["--editor", "--path", str(project), "--quit-after", "3600"])
            virtual_display = shutil.which("xvfb-run")
            if virtual_display and not capacity_only and not windowed:
                editor_command = [virtual_display, "-a", *editor_command]
            editor = subprocess.Popen(
                editor_command,
                env=env,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                text=True,
            )
            deadline = time.monotonic() + 45
            while not bridge.get_bridge().is_connected() and time.monotonic() < deadline:
                if editor.poll() is not None:
                    break
                time.sleep(0.1)
            if not bridge.get_bridge().is_connected():
                log_stream.flush()
                raise RuntimeError(
                    f"Godot plugin did not connect.\n{log_path.read_text(encoding='utf-8')}"
                )
            bootstrap_path = project / ".godot" / "dcc_mcp_godot_bootstrap.json"
            if not bootstrap_path.is_file():
                raise RuntimeError("Godot plugin did not publish bootstrap diagnostics")
            bootstrap = json.loads(bootstrap_path.read_text(encoding="utf-8"))
            if bootstrap.get("status") != "ready":
                raise RuntimeError(f"Godot plugin bootstrap was not ready: {bootstrap!r}")

            _run_lifecycle_verify(project, str(server.instance_id))

            context: dict[str, Any] = {}
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                context = _get_context(mcp_url)
                if (
                    context.get("version") not in {None, "", "unknown"}
                    and context.get("display_name") == "DCC-MCP Godot CI"
                ):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"Godot context metadata was not published: {context!r}")

            try:
                _call_tool(
                    mcp_url,
                    "load_skill",
                    {
                        "skill_names": [
                            "godot-project-management",
                            "godot-scene-management",
                            "godot-node",
                            "godot-input",
                            "godot-runtime",
                            "godot-editor",
                            "godot-script",
                            "godot-animation",
                            "godot-resource",
                        ]
                    },
                )
                project_info_tool = _resolve_tool_name(mcp_url, "get_project_info")
                resource_preview_tool = _resolve_tool_name(mcp_url, "get_resource_preview")
                for preview_path, rejected in [
                    ("res://budget_script.gd", False),
                    ("res://../budget_script.gd", True),
                    ("res://budget_script.gd", False),
                ]:
                    try:
                        preview = _tool_context(
                            _call_tool(mcp_url, resource_preview_tool, {"path": preview_path})
                        )
                    except RuntimeError:
                        if not rejected:
                            raise
                    else:
                        if rejected:
                            raise RuntimeError("Resource preview accepted a traversal path")
                        if windowed:
                            if preview.get("available") is not True:
                                raise RuntimeError(
                                    "Windowed resource preview did not produce evidence: "
                                    f"{preview!r}"
                                )
                        elif (
                            preview.get("available") is not False
                            or not preview.get("reason")
                            or "preview_path" in preview
                        ):
                            raise RuntimeError(
                                f"Headless preview claimed image evidence: {preview!r}"
                            )
                create_scene_tool = _resolve_tool_name(mcp_url, "create_scene")
                add_scene_instance_tool = _resolve_tool_name(mcp_url, "add_scene_instance")
                get_scene_tree_tool = _resolve_tool_name(mcp_url, "get_scene_tree")
                scene_file_tool = _resolve_tool_name(mcp_url, "get_scene_file_content")
                open_scene_tool = _resolve_tool_name(mcp_url, "open_scene")
                add_node_tool = _resolve_tool_name(mcp_url, "add_node")
                save_scene_tool = _resolve_tool_name(mcp_url, "save_scene")
                play_scene_tool = _resolve_tool_name(mcp_url, "play_scene")
                runtime_status_tool = _resolve_tool_name(mcp_url, "get_runtime_status")
                typed_action_tool = _resolve_tool_name(mcp_url, "execute_typed_action")
                runtime_tree_tool = _resolve_tool_name(mcp_url, "get_game_scene_tree")
                runtime_properties_tool = _resolve_tool_name(mcp_url, "get_game_node_properties")
                find_ui_tool = _resolve_tool_name(mcp_url, "find_ui_elements")
                editor_screenshot_tool = _resolve_tool_name(mcp_url, "get_editor_screenshot")
                game_screenshot_tool = _resolve_tool_name(mcp_url, "get_game_screenshot")
                capture_frames_tool = _resolve_tool_name(mcp_url, "capture_frames")
                execute_editor_script_tool = _resolve_tool_name(mcp_url, "execute_editor_script")
                validate_script_tool = _resolve_tool_name(mcp_url, "validate_script")
                start_recording_tool = _resolve_tool_name(mcp_url, "start_recording")
                stop_recording_tool = _resolve_tool_name(mcp_url, "stop_recording")
                replay_recording_tool = _resolve_tool_name(mcp_url, "replay_recording")
                simulate_key_tool = _resolve_tool_name(mcp_url, "simulate_key")
                stop_scene_tool = _resolve_tool_name(mcp_url, "stop_scene")
                reload_plugin_tool = _resolve_tool_name(mcp_url, "reload_plugin")
                project_info = _tool_context(_call_tool(mcp_url, project_info_tool))
                if project_info.get("name") != "DCC-MCP Godot CI":
                    raise RuntimeError(f"Unexpected project metadata: {project_info!r}")
                verify_bridge_capacity(mcp_url, project)
                if capacity_only:
                    log_stream.flush()
                    engine_log = log_path.read_text(encoding="utf-8")
                    if "SCRIPT ERROR:" in engine_log or "ERROR:" in engine_log:
                        raise RuntimeError(f"Godot capacity test engine error:\n{engine_log}")
                    return
                get_settings_tool = _resolve_tool_name(mcp_url, "get_project_settings")
                plugin_settings = _tool_context(
                    _call_tool(mcp_url, get_settings_tool, {"prefix": "editor_plugins/"})
                ).get("settings", {})
                # PackedStringArray is not an Array, so a _json_value without an
                # explicit branch rendered this as '["res://addons/..."]' -- a
                # string that fails any caller-side array type check.
                enabled = plugin_settings.get("editor_plugins/enabled")
                if not isinstance(enabled, list):
                    raise RuntimeError(
                        f"editor_plugins/enabled must serialise as a JSON array, got "
                        f"{enabled!r} (type {type(enabled).__name__})"
                    )
                if enabled != ["res://addons/dcc_mcp_godot/plugin.cfg"]:
                    raise RuntimeError(f"Unexpected editor_plugins/enabled contents: {enabled!r}")
                _call_tool(
                    mcp_url,
                    create_scene_tool,
                    {"path": "res://capability_smoke.tscn", "root_type": "Node2D"},
                )
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {"type": "Label", "name": "CapabilityLabel", "parent_path": "."},
                )
                _call_tool(
                    mcp_url,
                    add_scene_instance_tool,
                    {
                        "scene_path": "res://imported_scene.gltf",
                        "name": "ImportedGltfScene",
                        "parent_path": ".",
                    },
                )
                # The wire carries JSON arrays, never native Vector3/Quaternion.
                # Check both the mutation receipt and saved resource readback.
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {"type": "AnimationPlayer", "name": "KeyframePlayer", "parent_path": "."},
                )
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {"type": "Node3D", "name": "KeyframeTarget", "parent_path": "."},
                )
                create_animation_tool = _resolve_tool_name(mcp_url, "create_animation")
                add_track_tool = _resolve_tool_name(mcp_url, "add_animation_track")
                keyframe_tool = _resolve_tool_name(mcp_url, "set_animation_keyframe")
                animation_info_tool = _resolve_tool_name(mcp_url, "get_animation_info")
                animation_params = {"node_path": "KeyframePlayer", "animation": "wire_keys"}
                _call_tool(mcp_url, create_animation_tool, animation_params)
                expected_keys = [[1, 2, 3], [1, 1, 1], [0, 0, 0, 1]]
                for track_type, key_value in zip(
                    ["position_3d", "scale_3d", "rotation_3d"], expected_keys
                ):
                    track = _tool_context(
                        _call_tool(
                            mcp_url,
                            add_track_tool,
                            {
                                **animation_params,
                                "track_type": track_type,
                                "property_path": "KeyframeTarget",
                            },
                        )
                    )["track"]
                    key = _tool_context(
                        _call_tool(
                            mcp_url,
                            keyframe_tool,
                            {
                                **animation_params,
                                "track": track,
                                "time": 0.25,
                                "value": key_value,
                                "transition": 0.5,
                            },
                        )
                    )
                    if key.get("inserted") is not True or key.get("key") != 0:
                        raise RuntimeError(f"Typed animation key insertion failed: {key!r}")
                animation_before = _tool_context(
                    _call_tool(mcp_url, animation_info_tool, animation_params)
                )
                if len(animation_before["tracks"]) != 3:
                    raise RuntimeError("Typed animation readback omitted or added tracks")
                for track, expected, expected_type in zip(
                    animation_before["tracks"], expected_keys, [1, 3, 2]
                ):
                    if track["type"] != expected_type or track["path"] != "KeyframeTarget":
                        raise RuntimeError(f"Typed animation track identity mismatch: {track!r}")
                    if track["keys"] != [{"time": 0.25, "value": expected, "transition": 0.5}]:
                        raise RuntimeError(f"Typed animation key readback mismatch: {track!r}")
                try:
                    _call_tool(
                        mcp_url,
                        keyframe_tool,
                        {**animation_params, "track": 0, "value": [1, 2]},
                    )
                except RuntimeError as error:
                    if "exactly 3" not in str(error):
                        raise
                else:
                    raise RuntimeError("Malformed 3D key returned success")
                animation_after = _tool_context(
                    _call_tool(mcp_url, animation_info_tool, animation_params)
                )
                if animation_after != animation_before:
                    raise RuntimeError("Rejected keyframe request changed the animation")
                editor_tree = _tool_context(_call_tool(mcp_url, get_scene_tree_tool))
                child_names = {
                    child.get("name") for child in editor_tree.get("root", {}).get("children", [])
                }
                if "ImportedGltfScene" not in child_names:
                    raise RuntimeError(f"Imported GLTF scene was not instanced: {editor_tree!r}")

                # Editor selection get/set must write through to the live editor.
                # The readback is part of the contract: a no-op write that keeps
                # the previous (empty) selection would pass a receipt-only check.
                set_selection_tool = _resolve_tool_name(mcp_url, "set_editor_selection")
                get_selection_tool = _resolve_tool_name(mcp_url, "get_editor_selection")
                _call_tool(mcp_url, set_selection_tool, {"node_paths": ["CapabilityLabel"]})
                selection_after = _tool_context(_call_tool(mcp_url, get_selection_tool))
                selected_paths = {item.get("path") for item in selection_after.get("selected", [])}
                if "CapabilityLabel" not in selected_paths:
                    raise RuntimeError(f"Editor selection write did not apply: {selection_after!r}")

                _call_tool(mcp_url, save_scene_tool)

                # get_scene_tree(scene_path=...) reads a scene from disk without
                # opening it. Build two distinct scenes, restore the edited scene,
                # then read both by path: neither may disturb the editor state.
                _call_tool(
                    mcp_url,
                    create_scene_tool,
                    {
                        "path": "res://tree_read_a.tscn",
                        "root_type": "Node2D",
                        "root_name": "TreeReadA",
                    },
                )
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {"type": "Label", "name": "OnlyInA", "parent_path": "."},
                )
                _call_tool(mcp_url, save_scene_tool)
                _call_tool(
                    mcp_url,
                    create_scene_tool,
                    {
                        "path": "res://tree_read_b.tscn",
                        "root_type": "Node2D",
                        "root_name": "TreeReadB",
                    },
                )
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {"type": "Label", "name": "OnlyInB", "parent_path": "."},
                )
                _call_tool(mcp_url, save_scene_tool)
                _call_tool(mcp_url, open_scene_tool, {"path": "res://capability_smoke.tscn"})
                reopened_animation = _tool_context(
                    _call_tool(mcp_url, animation_info_tool, animation_params)
                )
                if reopened_animation != animation_before:
                    raise RuntimeError("Saved/reopened typed animation keys changed")
                # These belong only to the keyframe fixture. Restore the original
                # smoke scene before the existing exact runtime-tree assertions.
                delete_node_tool = _resolve_tool_name(mcp_url, "delete_node")
                for node_path in ("KeyframePlayer", "KeyframeTarget"):
                    _call_tool(mcp_url, delete_node_tool, {"node_path": node_path})
                _call_tool(mcp_url, save_scene_tool)

                edited_before = _tool_context(_call_tool(mcp_url, get_scene_tree_tool))
                tree_a = _tool_context(
                    _call_tool(
                        mcp_url, get_scene_tree_tool, {"scene_path": "res://tree_read_a.tscn"}
                    )
                )
                tree_b = _tool_context(
                    _call_tool(
                        mcp_url, get_scene_tree_tool, {"scene_path": "res://tree_read_b.tscn"}
                    )
                )
                edited_after = _tool_context(_call_tool(mcp_url, get_scene_tree_tool))

                # (a) two different scene_path values return two different trees.
                if _child_names(tree_a.get("root", {})) == _child_names(tree_b.get("root", {})):
                    raise RuntimeError(
                        f"Different scene_path values returned the same tree: {tree_a!r} {tree_b!r}"
                    )
                for tree, scene_path, root_name, only_child in (
                    (tree_a, "res://tree_read_a.tscn", "TreeReadA", "OnlyInA"),
                    (tree_b, "res://tree_read_b.tscn", "TreeReadB", "OnlyInB"),
                ):
                    root = tree.get("root", {})
                    if tree.get("scene_path") != scene_path or root.get("name") != root_name:
                        raise RuntimeError(
                            f"get_scene_tree({scene_path}) answered with another scene: {tree!r}"
                        )
                    if only_child not in _child_names(root):
                        raise RuntimeError(f"Scene tree is missing {only_child}: {tree!r}")
                    if tree.get("source") != "file":
                        raise RuntimeError(f"Scene was not read from disk: {tree!r}")
                    # (b) every node reports a usable address. A node outside the
                    # scene tree has no get_path(): it must fall back to the
                    # hierarchy instead of returning "".
                    for node in _flatten_tree(root):
                        if not node.get("path"):
                            raise RuntimeError(
                                f"Node {node.get('name')!r} reported an empty path: {tree!r}"
                            )
                    if root.get("path") != root_name or not _flatten_tree(root)[1].get(
                        "path"
                    ).endswith(f"{root_name}/{only_child}"):
                        raise RuntimeError(f"Node paths are not scene-relative: {tree!r}")

                # (c) reading by path leaves the edited scene untouched.
                if edited_before != edited_after:
                    raise RuntimeError(
                        "Reading a scene by path changed the edited scene: "
                        f"{edited_before!r} -> {edited_after!r}"
                    )

                # The returned tree has to describe the file on disk.
                file_a = _tool_context(
                    _call_tool(mcp_url, scene_file_tool, {"path": "res://tree_read_a.tscn"})
                )
                content_a = str(file_a.get("content", ""))
                for name in ("TreeReadA", "OnlyInA"):
                    if name not in content_a:
                        raise RuntimeError(f"Scene file does not contain {name}: {file_a!r}")

                # (d) an unsupported parameter is rejected, not silently ignored.
                try:
                    _call_tool(mcp_url, get_scene_tree_tool, {"root_type": "Node2D"})
                except RuntimeError as error:
                    if "does not support" not in str(error):
                        raise RuntimeError(
                            f"Unsupported parameter failed for another reason: {error}"
                        ) from error
                else:
                    raise RuntimeError("get_scene_tree accepted an unsupported parameter")

                # A path that does not exist must fail instead of falling back.
                try:
                    _call_tool(mcp_url, get_scene_tree_tool, {"scene_path": "res://missing.tscn"})
                except RuntimeError as error:
                    if "not found" not in str(error):
                        raise RuntimeError(
                            f"Missing scene failed for another reason: {error}"
                        ) from error
                else:
                    raise RuntimeError("get_scene_tree accepted a missing scene path")

                # validate_script had no runtime coverage at all, so the green
                # lane only proved the addon loads. Cover one success path and
                # one explicit error path; the error path is the regression:
                # GDScript reloads a blank source as OK, so a whitespace source
                # used to be reported back as {"valid": true}.
                validated_script = _tool_context(
                    _call_tool(mcp_url, validate_script_tool, {"path": "res://budget_script.gd"})
                )
                if validated_script.get("valid") is not True:
                    raise RuntimeError(
                        f"validate_script rejected a valid project script: {validated_script!r}"
                    )
                try:
                    _call_tool(mcp_url, validate_script_tool, {"source": "   "})
                except RuntimeError as error:
                    if "non-empty source" not in str(error):
                        raise RuntimeError(
                            f"Whitespace-only source failed for another reason: {error}"
                        ) from error
                else:
                    raise RuntimeError("validate_script accepted a whitespace-only source")
                # The same defect with a path alongside: a non-empty path used to
                # short-circuit the guard, so the blank source was compiled and
                # reported back as {"valid": true} for input nobody wrote.
                for blank_source in ("   ", "\n"):
                    try:
                        _call_tool(
                            mcp_url,
                            validate_script_tool,
                            {"path": "res://budget_script.gd", "source": blank_source},
                        )
                    except RuntimeError as error:
                        if "non-empty source" not in str(error):
                            raise RuntimeError(
                                f"Path with whitespace-only source {blank_source!r} failed for "
                                f"another reason: {error}"
                            ) from error
                    else:
                        raise RuntimeError(
                            f"validate_script accepted a whitespace-only source {blank_source!r} "
                            "alongside a path"
                        )

                nested_editor_path = project / "captures" / "editor" / "frame.png"
                try:
                    nested_editor_screenshot = _tool_context(
                        _call_tool(
                            mcp_url,
                            editor_screenshot_tool,
                            {
                                "path": "res://captures/editor/frame.png",
                                "mode": "2d",
                                "budget_ms": 50,
                            },
                        )
                    )
                except RuntimeError as error:
                    if "Editor viewport image is unavailable" not in str(error):
                        raise
                    if not nested_editor_path.parent.is_dir():
                        raise RuntimeError(
                            "Nested editor screenshot did not create its output directory"
                        ) from error
                    nested_editor_screenshot = {"headless_viewport_unavailable": True}
                if not nested_editor_screenshot.get("headless_viewport_unavailable") and (
                    nested_editor_screenshot.get("path") != "res://captures/editor/frame.png"
                    or not nested_editor_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                    or list(nested_editor_path.parent.glob("frame.png.dcc-mcp-*.raw"))
                ):
                    raise RuntimeError(
                        f"Nested editor screenshot was not finalized: {nested_editor_screenshot!r}"
                    )

                # Targeted 2D capture: build the offscreen Control in a dedicated
                # scene so the fixture never leaks into the shared smoke scene used
                # by the exact runtime-tree assertions below. Under --headless the
                # editor viewport image is unavailable, so pixel evidence is only
                # asserted on a windowed host; the contract and geometry are
                # covered by test_target_screenshot_contract.py.
                target_capture_tool = _resolve_tool_name(mcp_url, "capture_target_screenshot")
                set_property_tool = _resolve_tool_name(mcp_url, "update_property")
                create_script_tool = _resolve_tool_name(mcp_url, "create_script")
                _call_tool(
                    mcp_url,
                    create_scene_tool,
                    {"path": "res://target_capture_smoke.tscn", "root_type": "Node2D"},
                )
                _call_tool(
                    mcp_url,
                    add_node_tool,
                    {
                        "type": "ColorRect",
                        "name": "OffscreenHUD",
                        "parent_path": ".",
                        "properties": {"color": "#ff0000ff"},
                    },
                )
                for prop_name, prop_value in (
                    ("position", [5000, 5000]),
                    ("size", [240, 120]),
                ):
                    _call_tool(
                        mcp_url,
                        set_property_tool,
                        {
                            "node_path": "OffscreenHUD",
                            "property": prop_name,
                            "value": prop_value,
                        },
                    )
                _call_tool(mcp_url, save_scene_tool)

                # Read the live canvas matrix through a tool script so both the
                # success and failure paths can prove pan/zoom are unchanged.
                _call_tool(
                    mcp_url,
                    create_script_tool,
                    {
                        "path": "res://canvas_transform.gd",
                        "source": (
                            ROOT / "tests/godot_project/canvas_transform_script.gd"
                        ).read_text(encoding="utf-8"),
                    },
                )

                def _live_canvas_transform() -> list[float] | None:
                    script_result = _tool_context(
                        _call_tool(
                            mcp_url,
                            execute_editor_script_tool,
                            {"path": "res://canvas_transform.gd", "method": "run"},
                        )
                    )
                    result = script_result.get("result", {})
                    if not result.get("available"):
                        return None
                    return [float(value) for value in result["transform"]]

                target_capture_path = project / "captures" / "target" / "hud.png"
                canvas_before = _live_canvas_transform()
                try:
                    target_capture = _tool_context(
                        _call_tool(
                            mcp_url,
                            target_capture_tool,
                            {
                                "node_path": "OffscreenHUD",
                                "path": "res://captures/target/hud.png",
                                "mode": "2d",
                            },
                        )
                    )
                except RuntimeError as error:
                    message = str(error).lower()
                    # The viewport allowance is for --headless only. A windowed
                    # host is expected to produce a real capture, so swallowing
                    # a viewport error there would let the smoke pass without
                    # any targeted capture evidence.
                    if windowed:
                        raise
                    if "viewport" not in message and "windowed godot host" not in message:
                        raise
                    # Under --headless the host refuses this capability by design:
                    # the 2x2 editor viewport cannot yield verifiable pixels. Real
                    # pixel and restoration evidence lives in the windowed lane
                    # (probe_windowed_target_capture.py).
                    target_capture = {"headless_viewport_unavailable": True}
                canvas_after_success = _live_canvas_transform()
                if canvas_before is not None and canvas_after_success is not None:
                    if canvas_after_success != canvas_before:
                        raise RuntimeError(
                            f"Canvas transform not restored after successful capture: "
                            f"{canvas_before!r} -> {canvas_after_success!r}"
                        )
                if not target_capture.get("headless_viewport_unavailable"):
                    if (
                        target_capture.get("target_path") != "OffscreenHUD"
                        or target_capture.get("viewport_restored") is not True
                        or not target_capture_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                        or list(target_capture_path.parent.glob("hud.png.dcc-mcp-*.raw"))
                    ):
                        raise RuntimeError(
                            f"Targeted offscreen capture was not finalized: {target_capture!r}"
                        )
                    reported = target_capture.get("center_viewport")
                    if canvas_before is not None and reported:
                        if [float(value) for value in reported] != canvas_before:
                            raise RuntimeError(
                                f"Reported center_viewport {reported!r} differs from live "
                                f"canvas transform {canvas_before!r}"
                            )
                    if windowed:
                        # Geometry proof (always available): the published target
                        # center/bounds must project inside the captured image at
                        # the requested fill ratio. This proves reframing brought
                        # an offscreen target into the frame independent of whether
                        # this host draws an editor viewport image at all.
                        reported_size = target_capture.get("target_size") or []
                        reported_center = target_capture.get("target_center") or []
                        capture = target_capture.get("capture") or {}
                        image_width = int(capture.get("width", 0))
                        image_height = int(capture.get("height", 0))
                        if (
                            len(reported_center) != 2
                            or len(reported_size) != 2
                            or image_width <= 0
                            or image_height <= 0
                        ):
                            raise RuntimeError(
                                f"Target capture did not publish frame geometry: {target_capture!r}"
                            )
                        fill = float(target_capture.get("fill", 0.8))
                        # The target starts far outside any normal editor viewport,
                        # so a successful capture is only possible after reframing.
                        if (
                            abs(reported_center[0]) < image_width
                            or abs(reported_center[1]) < image_height
                        ):
                            raise RuntimeError(
                                f"Target was not offscreen; this case proves nothing: "
                                f"{reported_center!r}"
                            )
                        # Apply the published reframe transform to the target's
                        # four corners and require them inside the captured frame.
                        scale = min(
                            image_width * fill / max(reported_size[0], 0.0001),
                            image_height * fill / max(reported_size[1], 0.0001),
                        )
                        origin = (
                            image_width * 0.5 - reported_center[0] * scale,
                            image_height * 0.5 - reported_center[1] * scale,
                        )
                        half_w = reported_size[0] * scale * 0.5
                        half_h = reported_size[1] * scale * 0.5
                        projected_center = (
                            reported_center[0] * scale + origin[0],
                            reported_center[1] * scale + origin[1],
                        )
                        if (
                            abs(projected_center[0] - image_width * 0.5) > 1e-3
                            or abs(projected_center[1] - image_height * 0.5) > 1e-3
                            or projected_center[0] - half_w < -1e-3
                            or projected_center[0] + half_w > image_width + 1e-3
                            or projected_center[1] - half_h < -1e-3
                            or projected_center[1] + half_h > image_height + 1e-3
                        ):
                            raise RuntimeError(
                                f"Reframed target bounds fall outside the captured frame: "
                                f"{target_capture!r}"
                            )
                        # Pixel proof: a windowed host must render real target
                        # pixels, so an undersized placeholder must fail there.
                        # Headless/unattended hosts may return a 2x2 placeholder
                        # with no scene pixels, so keep the allowance in that mode.
                        if windowed and (image_width < 32 or image_height < 32):
                            raise RuntimeError(
                                f"Windowed target capture returned a placeholder image "
                                f"{image_width}x{image_height}"
                            )
                        if image_width >= 32 and image_height >= 32:
                            from PIL import Image

                            with Image.open(target_capture_path) as image:
                                rgb = image.convert("RGB")
                                center = rgb.getpixel((rgb.width // 2, rgb.height // 2))
                            if center[0] < 200 or center[1] > 60 or center[2] > 60:
                                raise RuntimeError(
                                    f"Target pixels were not in frame after reframing: {center!r}"
                                )

                # Failure path: an invalid node must fail clearly and leave the
                # canvas transform untouched.
                canvas_before_failure = _live_canvas_transform()
                try:
                    _call_tool(
                        mcp_url,
                        target_capture_tool,
                        {
                            "node_path": "MissingTarget",
                            "path": "res://captures/target/missing.png",
                            "mode": "2d",
                        },
                    )
                except RuntimeError as error:
                    # A transport/HTTP error also raises RuntimeError; require
                    # the host's own missing-node rejection so this path proves
                    # validation, not merely that the call failed for any reason.
                    if "Target node not found in the edited scene" not in str(error):
                        raise
                else:
                    raise RuntimeError("Invalid target was accepted by capture_target_screenshot")
                canvas_after_failure = _live_canvas_transform()
                if (
                    canvas_before_failure is not None
                    and canvas_after_failure is not None
                    and canvas_after_failure != canvas_before_failure
                ):
                    raise RuntimeError(
                        f"Canvas transform not restored after rejected target: "
                        f"{canvas_before_failure!r} -> {canvas_after_failure!r}"
                    )

                # Restore the shared smoke scene before the runtime-tree checks;
                # the dedicated capture scene must not leak into runtime state.
                _call_tool(mcp_url, open_scene_tool, {"path": "res://capability_smoke.tscn"})

                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    context = _get_context(mcp_url)
                    if context.get("scene") == "res://capability_smoke.tscn" and (
                        "res://capability_smoke.tscn" in context.get("documents", [])
                    ):
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError(f"Godot scene context did not refresh: {context!r}")

                _call_tool(mcp_url, play_scene_tool, {"mode": "current"})
                runtime_status = _wait_for_runtime_peer(
                    lambda: _tool_context(_call_tool(mcp_url, runtime_status_tool)),
                    is_editor_alive=lambda: editor.poll() is None,
                )
                typed_identity = runtime_status.get("typed_actions", {})
                if not typed_identity.get("available"):
                    raise RuntimeError(
                        f"Godot typed-action authority was not available: {typed_identity!r}"
                    )
                typed_request = {
                    "project_id": typed_identity["project_id"],
                    "session_id": typed_identity["session_id"],
                    "runtime_id": typed_identity["runtime_id"],
                    "authority_id": typed_identity["authority_id"],
                    "manifest_id": typed_identity["manifest_id"],
                    "manifest_digest": typed_identity["manifest_digest"],
                    "action": {
                        "id": "press_accept",
                        "kind": "input_action",
                        "target": {"action": "ui_accept"},
                        "arguments": {"pressed": True, "strength": 0.5},
                    },
                }
                typed_result = _tool_context(_call_tool(mcp_url, typed_action_tool, typed_request))
                if (
                    typed_result.get("status") != "applied"
                    or typed_result.get("readback", {}).get("pressed") is not True
                ):
                    raise RuntimeError(
                        f"Typed action was not applied and measured: {typed_result!r}"
                    )
                try:
                    _call_tool(
                        mcp_url,
                        typed_action_tool,
                        {**typed_request, "unexpected": True},
                    )
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("Typed-action MCP schema accepted an extra field")
                release_request = {
                    **typed_request,
                    "action": {
                        **typed_request["action"],
                        "arguments": {"pressed": False, "strength": 0.0},
                    },
                }
                released = _tool_context(_call_tool(mcp_url, typed_action_tool, release_request))
                if released.get("readback", {}).get("pressed") is not False:
                    raise RuntimeError(f"Typed action release was not measured: {released!r}")
                runtime_tree = _tool_context(_call_tool(mcp_url, runtime_tree_tool))
                if runtime_tree.get("root", {}).get("name") != "Root":
                    raise RuntimeError(f"Unexpected runtime scene tree: {runtime_tree!r}")
                runtime_child_names = {
                    child.get("name") for child in runtime_tree.get("root", {}).get("children", [])
                }
                if runtime_child_names != {"CapabilityLabel", "ImportedGltfScene"}:
                    raise RuntimeError(f"Legacy runtime scene-tree shape changed: {runtime_tree!r}")
                first_page = _tool_context(_call_tool(mcp_url, runtime_tree_tool, {"max_nodes": 1}))
                if len(first_page.get("nodes", [])) != 1 or not first_page.get("next_cursor"):
                    raise RuntimeError(f"Runtime scene-tree cursor was not bounded: {first_page!r}")
                second_page = _tool_context(
                    _call_tool(
                        mcp_url,
                        runtime_tree_tool,
                        {"max_nodes": 1, "cursor": first_page["next_cursor"]},
                    )
                )
                if len(second_page.get("nodes", [])) != 1 or second_page["nodes"][0].get(
                    "path"
                ) == first_page["nodes"][0].get("path"):
                    raise RuntimeError(
                        f"Runtime scene-tree cursor did not advance: {second_page!r}"
                    )
                property_page = _tool_context(
                    _call_tool(
                        mcp_url,
                        runtime_properties_tool,
                        {"node_path": ".", "max_properties": 1},
                    )
                )
                if len(property_page.get("properties", {})) != 1 or not property_page.get(
                    "next_cursor"
                ):
                    raise RuntimeError(
                        f"Runtime property cursor was not bounded: {property_page!r}"
                    )
                ui_page = _tool_context(_call_tool(mcp_url, find_ui_tool, {"max_nodes": 1}))
                if ui_page.get("nodes_scanned") != 1 or not ui_page.get("next_cursor"):
                    raise RuntimeError(f"Runtime UI cursor was not bounded: {ui_page!r}")
                ui_page = _tool_context(
                    _call_tool(
                        mcp_url,
                        find_ui_tool,
                        {"max_nodes": 1, "cursor": ui_page["next_cursor"]},
                    )
                )
                if [item.get("path") for item in ui_page.get("elements", [])] != [
                    "/root/Root/CapabilityLabel"
                ]:
                    raise RuntimeError(f"Runtime UI cursor did not advance: {ui_page!r}")
                screenshot = _tool_context(_call_tool(mcp_url, game_screenshot_tool))
                screenshot_path = project / ".dcc-mcp" / "game.png"
                if (
                    screenshot.get("path") != "res://.dcc-mcp/game.png"
                    or screenshot.get("width", 0) <= 0
                    or screenshot.get("height", 0) <= 0
                    or not screenshot_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                ):
                    raise RuntimeError(f"Runtime screenshot was not finalized: {screenshot!r}")
                captured_frames = _tool_context(
                    _call_tool(
                        mcp_url,
                        capture_frames_tool,
                        {
                            "path": "res://captures/runtime/frame",
                            "count": 3,
                            "interval_ms": 0,
                            "timeout_ms": 10000,
                        },
                    )
                )
                frame_records = captured_frames.get("frames", [])
                frame_ids = [frame.get("frame_id") for frame in frame_records]
                if (
                    captured_frames.get("count") != 3
                    or len(frame_records) != 3
                    or len(set(frame_ids)) != 3
                    or any(frame_ids[index] >= frame_ids[index + 1] for index in range(2))
                ):
                    raise RuntimeError(
                        "Runtime capture did not prove distinct rendered frames: "
                        f"{captured_frames!r}"
                    )
                for frame_path in captured_frames.get("paths", []):
                    if (
                        not (project / frame_path.removeprefix("res://"))
                        .read_bytes()
                        .startswith(b"\x89PNG\r\n\x1a\n")
                    ):
                        raise RuntimeError(f"Runtime capture did not publish PNG: {frame_path!r}")
                script_result = _tool_context(
                    _call_tool(
                        mcp_url,
                        execute_editor_script_tool,
                        {
                            "path": "res://budget_script.gd",
                            "method": "run",
                            "arguments": {"cursor": 0},
                            "budget_ms": 50,
                            "chunked": True,
                        },
                    )
                )
                if (
                    script_result.get("budget_ms") != 50
                    or not isinstance(script_result.get("elapsed_ms"), int)
                    or script_result.get("chunk") != {"done": False, "next_cursor": 1}
                ):
                    raise RuntimeError(
                        f"Editor script budget/chunk contract was not reported: {script_result!r}"
                    )
                _call_tool(mcp_url, start_recording_tool)
                _call_tool(mcp_url, simulate_key_tool, {"keycode": 65, "pressed": True})
                _call_tool(mcp_url, simulate_key_tool, {"keycode": 65, "pressed": False})
                recording = _tool_context(_call_tool(mcp_url, stop_recording_tool))
                replay = _tool_context(
                    _call_tool(
                        mcp_url,
                        replay_recording_tool,
                        {"events": recording.get("events", [])},
                    )
                )
                if [item.get("type") for item in replay.get("results", [])] != [
                    "key",
                    "key",
                ]:
                    raise RuntimeError(f"Runtime input replay lost event types: {replay!r}")
                _call_tool(mcp_url, stop_scene_tool)
                _run_shader_smoke(mcp_url)
                _run_spell_vfx_smoke(mcp_url, project)
                _run_combat_vfx_smoke(mcp_url, project)

                reload_result = _tool_context(_call_tool(mcp_url, reload_plugin_tool))
                if not reload_result.get("reloading"):
                    raise RuntimeError(f"Plugin reload was not scheduled: {reload_result!r}")
                time.sleep(0.5)
                reload_error: Exception | None = None
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if editor.poll() is not None:
                        raise RuntimeError("Godot editor exited during plugin reload")
                    try:
                        reloaded_info = _tool_context(_call_tool(mcp_url, project_info_tool))
                        if reloaded_info.get("name") == "DCC-MCP Godot CI":
                            break
                    except RuntimeError as error:
                        reload_error = error
                    time.sleep(0.1)
                else:
                    raise RuntimeError(
                        f"Godot plugin did not reconnect after reload: {reload_error!r}"
                    )

                _call_tool(mcp_url, "load_skill", {"skill_name": "godot-roguelike"})
                create_tool = _resolve_tool_name(mcp_url, "create_2d_roguelike")
                validate_tool = _resolve_tool_name(mcp_url, "validate_2d_roguelike")
                _call_tool(
                    mcp_url,
                    create_tool,
                    {"title": "Agent Roguelike CI"},
                    wait_for_terminal=True,
                )
                _call_tool(mcp_url, validate_tool, wait_for_terminal=True)
            except Exception as error:
                log_stream.flush()
                editor_log = log_path.read_text(encoding="utf-8")
                raise RuntimeError(f"Godot skill bridge failed.\n{editor_log}") from error
        finally:
            if editor is not None and editor.poll() is None:
                editor.terminate()
                try:
                    editor.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    editor.kill()
            log_stream.close()
            if server is not None:
                server.stop()
            else:
                bridge.stop_bridge()

        fire_vfx = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://fire_vfx_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        fire_output = fire_vfx.stdout + fire_vfx.stderr
        if fire_vfx.returncode != 0 or "FIRE_VFX_STRUCTURE_OK" not in fire_output:
            raise RuntimeError(f"Godot fire VFX structure failed.\n{fire_output}")
        print(fire_output.strip())

        spell_vfx = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://spell_vfx_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        spell_output = spell_vfx.stdout + spell_vfx.stderr
        if spell_vfx.returncode != 0 or "SPELL_VFX_SMOKE_OK" not in spell_output:
            raise RuntimeError(f"Godot spell VFX behavior failed.\n{spell_output}")
        print(spell_output.strip())

        combat_vfx = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://combat_vfx_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        combat_output = combat_vfx.stdout + combat_vfx.stderr
        if combat_vfx.returncode != 0 or "COMBAT_VFX_SMOKE_OK" not in combat_output:
            raise RuntimeError(f"Combat VFX save/reload behavior failed.\n{combat_output}")
        print(combat_output.strip())

        # Run a second project with only the installed library, without the addon.
        with tempfile.TemporaryDirectory(prefix="dcc-mcp-combat-portable-") as portable_dir:
            portable = Path(portable_dir)
            shutil.copytree(project / "combat_vfx", portable / "combat_vfx")
            shutil.copy2(project / "combat_vfx_smoke.gd", portable)
            (portable / "project.godot").write_text("config_version=5\n", encoding="utf-8")
            combat_vfx = subprocess.run(
                [
                    str(godot),
                    "--headless",
                    "--path",
                    str(portable),
                    "--script",
                    "res://combat_vfx_smoke.gd",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            combat_output = combat_vfx.stdout + combat_vfx.stderr
            if combat_vfx.returncode != 0 or "COMBAT_VFX_SMOKE_OK" not in combat_output:
                raise RuntimeError(f"Portable combat VFX behavior failed.\n{combat_output}")
            print(combat_output.strip())
            print("COMBAT_VFX_PORTABLE_WITHOUT_ADDON_OK")

        typed_actions = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://typed_action_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        typed_output = typed_actions.stdout + typed_actions.stderr
        if typed_actions.returncode != 0 or "TYPED_ACTION_SMOKE_OK" not in typed_output:
            raise RuntimeError(
                f"Godot typed-action smoke failed ({typed_actions.returncode}).\n{typed_output}"
            )
        print(typed_output.strip())

        reviewer_actions = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://typed_action_reviewer_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        reviewer_output = reviewer_actions.stdout + reviewer_actions.stderr
        if (
            reviewer_actions.returncode != 0
            or "REVIEWER_TYPED_ACTION_REGRESSIONS_OK" not in reviewer_output
        ):
            raise RuntimeError(
                "Godot reviewer typed-action regressions failed "
                f"({reviewer_actions.returncode}).\n{reviewer_output}"
            )
        print(reviewer_output.strip())

        with tempfile.TemporaryDirectory(prefix="dcc-mcp-godot-manifest-") as external:
            external_manifest = Path(external) / "playtest-actions.v1.json"
            shutil.copy2(manifest_dir / "playtest-actions.v1.json", external_manifest)
            preserved_manifest_dir = project / ".dcc-mcp-real"
            manifest_dir.rename(preserved_manifest_dir)
            try:
                try:
                    os.symlink(external, manifest_dir, target_is_directory=True)
                except OSError:
                    print("TYPED_ACTION_LINK_TEST_NOT_APPLICABLE")
                else:
                    link_smoke = subprocess.run(
                        [
                            str(godot),
                            "--headless",
                            "--path",
                            str(project),
                            "--script",
                            "res://typed_action_link_smoke.gd",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=60,
                        check=False,
                    )
                    link_output = link_smoke.stdout + link_smoke.stderr
                    if (
                        link_smoke.returncode != 0
                        or "TYPED_ACTION_LINK_REJECTED" not in link_output
                    ):
                        raise RuntimeError(
                            "Godot typed-action link smoke failed "
                            f"({link_smoke.returncode}).\n{link_output}"
                        )
                    print(link_output.strip())
            finally:
                if manifest_dir.is_symlink():
                    manifest_dir.unlink()
                preserved_manifest_dir.rename(manifest_dir)

        completed = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(project),
                "--script",
                "res://roguelike/ci_smoke.gd",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        output = completed.stdout + completed.stderr
        if completed.returncode != 0 or "ROGUELIKE_SMOKE_OK" not in output:
            raise RuntimeError(f"Godot gameplay smoke failed ({completed.returncode}).\n{output}")
        print(output.strip())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--godot", type=Path, required=True)
    parser.add_argument("--bridge-capacity-only", action="store_true")
    parser.add_argument("--windowed", action="store_true")
    args = parser.parse_args()
    run_smoke(
        args.godot.resolve(),
        capacity_only=args.bridge_capacity_only,
        windowed=args.windowed,
    )


if __name__ == "__main__":
    main()
