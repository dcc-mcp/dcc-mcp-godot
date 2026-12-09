"""Real editor smoke for atomic ``batch_execute`` rollback.

Starts the production bridge and a headless Godot editor, loads the batch skill,
and drives success, mid-batch rollback, and unknown-command cases through real
MCP tool calls. Writes a JSON receipt under ``--out``.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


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
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _tool_names(mcp_url: str) -> list[str]:
    names: list[str] = []
    cursor: str | None = None
    for _ in range(20):
        response = _mcp_post(mcp_url, "tools/list", {"cursor": cursor} if cursor else None)
        result = response.get("result", {})
        names.extend(tool["name"] for tool in result.get("tools", []))
        cursor = result.get("nextCursor")
        if not cursor:
            break
    return names


def _resolve(mcp_url: str, suffix: str) -> str:
    matches = [
        name for name in _tool_names(mcp_url) if name == suffix or name.endswith(f"__{suffix}")
    ]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one tool ending in {suffix!r}, found {matches!r}")
    return matches[0]


def _call(mcp_url: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    response = _mcp_post(mcp_url, "tools/call", {"name": tool, "arguments": arguments})
    if response.get("error"):
        raise RuntimeError(f"MCP call {tool} failed: {response['error']!r}")
    result = response.get("result", {})
    envelope = result.get("structuredContent")
    if envelope is None and result.get("content"):
        text = result["content"][0]["text"]
        try:
            envelope = json.loads(text)
        except json.JSONDecodeError:
            envelope = {"success": False, "text": text, "isError": True}
    if not isinstance(envelope, dict):
        raise RuntimeError(f"Unexpected MCP envelope for {tool}: {envelope!r}")
    return envelope


def _context(envelope: dict[str, Any]) -> dict[str, Any]:
    value = envelope.get("context", envelope)
    return value if isinstance(value, dict) else {}


def run(godot: Path, out: Path) -> dict[str, Any]:
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "editor"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    os.environ.update(
        GODOT_SILENCE_ROOT_WARNING="1",
        DCC_MCP_REGISTRY_DIR=str(work / "registry"),
        DCC_MCP_LOG_DIR=str(work / "logs"),
        DCC_MCP_JOB_DIR=str(work / "jobs"),
        DCC_MCP_LOG_LEVEL="WARN",
        DCC_MCP_DISABLE_FILE_LOGGING="1",
        DCC_MCP_DISABLE_JOB_PERSISTENCE="1",
        DCC_MCP_DISABLE_TELEMETRY="1",
    )
    port = _free_port()
    os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(port)
    os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{port}"
    sys.path.insert(0, str(ROOT / "src"))
    from dcc_mcp_godot import bridge
    from dcc_mcp_godot.install import main as install_main
    from dcc_mcp_godot.server import GodotMcpServer

    project = work / "project"
    project.mkdir()
    (project / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="Batch Execute Smoke"\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        '[editor_plugins]\nenabled=PackedStringArray("res://addons/dcc_mcp_godot/plugin.cfg")\n',
        encoding="utf-8",
    )
    receipt: dict[str, Any] = {
        "passed": False,
        "checks": 0,
        "scope": "real headless editor, real MCP batch_execute calls",
        "versions": {
            "godot": subprocess.run(
                [str(godot), "--version"], capture_output=True, text=True
            ).stdout.strip(),
            "core": importlib.metadata.version("dcc-mcp-core"),
        },
        "checks_detail": [],
    }

    def check(condition: bool, label: str) -> None:
        if not condition:
            raise AssertionError(label)
        receipt["checks"] += 1
        receipt["checks_detail"].append(label)

    def install() -> None:
        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = install_main(
                [
                    "install",
                    str(project),
                    "--dcc-path",
                    str(godot),
                    "--python",
                    sys.executable,
                    "--yes",
                    "--json",
                ]
            )
        if code != 50:
            raise RuntimeError(f"Install did not require restart: {buffer.getvalue()}")

    install()
    server: GodotMcpServer | None = None
    editor: subprocess.Popen[str] | None = None
    log_stream = (work / "editor.log").open("w", encoding="utf-8")
    try:
        server = GodotMcpServer(port=0)
        server.register_builtin_actions()
        server.start()
        mcp_url = server.mcp_url
        if not mcp_url:
            raise RuntimeError("MCP URL not published")
        editor = subprocess.Popen(
            [str(godot), "--headless", "--editor", "--path", str(project), "--quit-after", "300"],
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
            raise RuntimeError(f"Editor did not connect:\n{(work / 'editor.log').read_text()}")

        load_skill = _resolve(mcp_url, "load_skill")
        _call(
            mcp_url,
            load_skill,
            {
                "skill_names": [
                    "godot-batch-refactor",
                    "godot-scene-management",
                    "godot-node",
                ]
            },
        )
        batch = _resolve(mcp_url, "batch_execute")
        create_scene = _resolve(mcp_url, "create_scene")
        get_tree = _resolve(mcp_url, "get_scene_tree")

        _call(
            mcp_url,
            create_scene,
            {
                "path": "res://batch_smoke.tscn",
                "root_type": "Node2D",
                "root_name": "Root",
                "open": True,
            },
        )
        time.sleep(0.5)

        def names() -> list[str]:
            ctx = _context(_call(mcp_url, get_tree, {}))
            root = ctx.get("root", ctx)
            children = root.get("children", [])
            return [child.get("name") for child in children]

        # 1) success: three heterogeneous commands execute in order
        success = _context(
            _call(
                mcp_url,
                batch,
                {
                    "commands": [
                        {
                            "command": "add_node",
                            "params": {"type": "Node2D", "name": "Alpha", "parent_path": "."},
                        },
                        {
                            "command": "add_node",
                            "params": {"type": "Node2D", "name": "Beta", "parent_path": "."},
                        },
                        {
                            "command": "rename_node",
                            "params": {"node_path": "Beta", "name": "Gamma"},
                        },
                    ]
                },
            )
        )
        check(success.get("applied") is True, "success batch reports applied")
        check(success.get("executed") == 3, "success batch executed all three commands")
        check(success.get("failed_step") == -1, "success batch has no failing step")
        check(len(success.get("results", [])) == 3, "success batch returns three step results")
        check(
            success.get("results", [{}])[0].get("command") == "add_node",
            "first result identifies add_node",
        )
        check(set(names()) == {"Alpha", "Gamma"}, "all successful steps are visible in the scene")

        # 2) rollback: add a node, then a failing duplicate property update
        failure = _context(
            _call(
                mcp_url,
                batch,
                {
                    "commands": [
                        {
                            "command": "add_node",
                            "params": {"type": "Node2D", "name": "Temp", "parent_path": "."},
                        },
                        {
                            "command": "update_property",
                            "params": {
                                "node_path": "Temp",
                                "property": "missing_property",
                                "value": 1,
                            },
                        },
                        {
                            "command": "add_node",
                            "params": {"type": "Node2D", "name": "Never", "parent_path": "."},
                        },
                    ]
                },
            )
        )
        check(failure.get("applied") is False, "failure batch reports not applied")
        check(failure.get("rolled_back") is True, "failure batch reports rollback")
        check(failure.get("failed_step") == 1, "failing step index is reported")
        check(
            "Property not found" in str(failure.get("failure_reason")),
            "failing reason is preserved",
        )
        check(len(failure.get("results", [])) == 1, "successful step result is preserved")
        check(failure.get("undone_steps") == 1, "exactly one applied step was undone")
        check(set(names()) == {"Alpha", "Gamma"}, "scene is unchanged after rollback")

        # 3) rollback of a deletion: undo must restore the removed node
        delete_failure = _context(
            _call(
                mcp_url,
                batch,
                {
                    "commands": [
                        {
                            "command": "delete_node",
                            "params": {"node_path": "Gamma"},
                        },
                        {
                            "command": "rename_node",
                            "params": {"node_path": "Alpha", "name": ""},
                        },
                    ]
                },
            )
        )
        check(delete_failure.get("applied") is False, "delete batch reports not applied")
        check(delete_failure.get("rolled_back") is True, "delete batch reports rollback")
        check(delete_failure.get("undone_steps") == 1, "one deletion was undone")
        check(
            set(names()) == {"Alpha", "Gamma"},
            "deleted node is restored by rollback",
        )

        # 4) unknown command: rejected without touching the scene
        unknown = _call(
            mcp_url,
            batch,
            {"commands": [{"command": "add_nod", "params": {}}]},
        )
        # Core's schema enum rejects unknown commands before the adapter; older
        # hosts reach the adapter, which returns a structured suggestion.
        suggestions = " ".join(_context(unknown).get("possible_solutions", []))
        text = str(_context(unknown).get("text", ""))
        check(
            unknown.get("success") is False or unknown.get("isError") is True or bool(text),
            "unknown command is rejected",
        )
        check(
            "add_node" in suggestions or "add_nod" in text or "enum" in text.lower(),
            "unknown command is rejected with an actionable message",
        )
        check(set(names()) == {"Alpha", "Gamma"}, "unknown command leaves the scene unchanged")

        # 5) readback via scene tree as an independent view
        tree = _context(_call(mcp_url, get_tree, {}))
        receipt["tree"] = tree
        receipt["passed"] = True
        return receipt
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--godot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    receipt = run(args.godot.resolve(), args.out)
    path = args.out.resolve() / "batch-execute-probe.json"
    path.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    print(
        "BATCH_EXECUTE_PROBE "
        + json.dumps({"passed": receipt["passed"], "checks": receipt["checks"]})
    )
    if not receipt["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
