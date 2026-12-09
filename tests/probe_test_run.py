"""Real editor MCP acceptance for the in-editor GDScript test-suite API.

Drives ``test_run`` through the production HTTP MCP bridge against a real
headless Godot editor. Covers the reviewed paths:

1. a documented ``@tool`` suite runs (and an unannotated copy loads as
   ``load_error``);
2. an assertion recorded by ``after_each()`` fails its test instead of being
   dropped;
3. a GDScript runtime error that aborts a test is reported as a failure;
4. a failing assertion in ``after_all()`` fails its suite;
5. an unknown suite name is reported as ``unknown_suite`` without breaking the
   response envelope.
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
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_SKILLS = ("godot-testing-qa",)

# Suites authored by the probe. Each is @tool so the editor can instantiate it.
TOOL_SUITE = """@tool
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func test_pass() -> void:
    assert_true(true, "sanity")

func test_fail() -> void:
    assert_equal(1, 2, "deliberate failure")
"""

CLEANUP_SUITE = """@tool
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func after_each() -> void:
    assert_true(false, "cleanup assertion")

func test_only_pass_in_body() -> void:
    pass
"""

# Deliberately NOT @tool: proves the documented annotation requirement.
NO_TOOL_SUITE = """extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func test_body() -> void:
    assert_true(true)
"""

# A runtime error aborts the test method; Object.call() still returns null and
# the runner used to report the aborted test as a pass with no failures.
RUNTIME_ERROR_SUITE = """@tool
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func test_body() -> void:
    var values: Array = []
    var index := values.size()
    assert_equal(values[index], 1)
"""

# A failing assertion in after_all() used to be dropped, leaving the suite green.
AFTER_ALL_SUITE = """@tool
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func test_body() -> void:
    pass

func after_all() -> void:
    assert_true(false, "review teardown failure")
"""


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _mcp_post(mcp_url, method, params=None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method}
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


def _context(response):
    data = response.get("result", {})
    if data.get("isError"):
        raise AssertionError(f"tool returned isError: {response}")
    envelope = data.get("structuredContent")
    if envelope is None and data.get("content"):
        envelope = json.loads(data["content"][0]["text"])
    if isinstance(envelope, dict):
        if envelope.get("success") is False:
            raise AssertionError(f"tool reported failure: {envelope}")
        return envelope.get("context", envelope)
    return data


def run(godot, out):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / "runtime"
    if work.exists():
        raise RuntimeError("Refusing to reuse an existing runtime directory")
    work.mkdir()

    for name in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        folder = work / name.lower()
        folder.mkdir()
        os.environ[name] = str(folder)
    os.environ.update(
        GODOT_SILENCE_ROOT_WARNING="1",
        DCC_MCP_LOG_LEVEL="WARN",
        DCC_MCP_DISABLE_JOB_PERSISTENCE="1",
        DCC_MCP_DISABLE_TELEMETRY="1",
    )

    addon = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot"
    (work / "addons").mkdir()
    (work / "addons/dcc_mcp_godot").symlink_to(addon, target_is_directory=True)
    (work / "tests").mkdir()
    (work / "tests/test_probe_tool_suite.gd").write_text(TOOL_SUITE, encoding="utf-8")
    (work / "tests/test_probe_cleanup_suite.gd").write_text(CLEANUP_SUITE, encoding="utf-8")
    (work / "tests/test_probe_no_tool_suite.gd").write_text(NO_TOOL_SUITE, encoding="utf-8")
    (work / "tests/test_probe_runtime_error_suite.gd").write_text(
        RUNTIME_ERROR_SUITE, encoding="utf-8"
    )
    (work / "tests/test_probe_after_all_suite.gd").write_text(AFTER_ALL_SUITE, encoding="utf-8")
    (work / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="test-run-probe"\n'
        '[editor_plugins]\nenabled=PackedStringArray("res://addons/dcc_mcp_godot/plugin.cfg")\n',
        encoding="utf-8",
    )

    bridge_port = free_port()
    os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(bridge_port)
    os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{bridge_port}"
    sys.path.insert(0, str(ROOT / "src"))
    from dcc_mcp_godot import bridge
    from dcc_mcp_godot.server import GodotMcpServer

    result = {
        "passed": False,
        "scope": "real headless editor MCP test_run over production HTTP bridge",
        "versions": {
            "core": importlib.metadata.version("dcc-mcp-core"),
            "python": sys.version.split()[0],
        },
        "checks": [],
    }
    process = None
    server = None
    log = None

    def check(condition, label):
        if not condition:
            raise AssertionError(label)
        result["checks"].append(label)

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
        process = subprocess.Popen(
            [godot, "--headless", "--editor", "--path", str(work)],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 60
        while not bridge.get_bridge().is_connected() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("editor exited before bridge connection")
            time.sleep(0.1)
        check(bridge.get_bridge().is_connected(), "bridge connection")

        ready = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(
                    server.mcp_url.rsplit("/", 1)[0] + "/v1/readyz", timeout=2
                ) as response:
                    ready = response.status == 200
            except urllib.error.HTTPError as error:
                if error.code != 503:
                    raise
            if ready:
                break
            time.sleep(0.05)
        check(ready, "HTTP readiness synchronized")

        _mcp_post(
            server.mcp_url,
            "tools/call",
            {"name": "load_skill", "arguments": {"skill_names": list(REQUIRED_SKILLS)}},
        )
        catalog = []
        cursor = None
        for _ in range(10):
            listing = _mcp_post(server.mcp_url, "tools/list", {"cursor": cursor} if cursor else {})[
                "result"
            ]
            catalog.extend(listing["tools"])
            cursor = listing.get("nextCursor")
            if not cursor:
                break
        matches = [
            t["name"]
            for t in catalog
            if t["name"] == "test_run" or t["name"].endswith("__test_run")
        ]
        check(len(matches) == 1, "test_run tool published exactly once")
        tool_name = matches[0]

        def call_test_run(suite=None):
            arguments = {} if suite is None else {"suite": suite}
            response = _mcp_post(
                server.mcp_url,
                "tools/call",
                {"name": tool_name, "arguments": arguments},
            )
            data = _context(response)
            data["__success"] = response["result"]["structuredContent"]["success"]
            return data

        # Path 1: a documented @tool suite runs both pass and fail branches.
        data = call_test_run("test_probe_tool_suite")
        check(data.get("suites_run") == 1, "single suite matched by file name")
        suite = data["suites"][0]
        check(suite["status"] == "failed", "suite with a failing test reports failed")
        check(suite["passed"] == 1 and suite["failed"] == 1, "per-test pass/fail counts")
        by_name = {t["name"]: t for t in suite["tests"]}
        check(by_name["test_pass"]["status"] == "passed", "passing test recorded")
        check(by_name["test_fail"]["status"] == "failed", "failing test recorded")
        check(
            any(f["message"] == "deliberate failure" for f in suite["failures"]),
            "failure detail retained",
        )

        # Path 1b: an unannotated suite loads as load_error, not passing.
        data = call_test_run("test_probe_no_tool_suite")
        check(data.get("load_errors") == 1, "unannotated suite counted as load_error")
        check(data["suites"][0]["status"] == "load_error", "unannotated suite status is load_error")
        check(data.get("passed") == 0, "unannotated suite never counted as passing")

        # Path 2: an assertion in after_each() fails its test.
        data = call_test_run("test_probe_cleanup_suite")
        suite = data["suites"][0]
        check(
            suite["failed"] == 1 and suite["passed"] == 0, "cleanup assertion makes the test fail"
        )
        check(
            any(f.get("message") == "cleanup assertion" for f in suite["failures"]),
            "after_each assertion detail retained",
        )

        # Path 4: a GDScript runtime error that aborts a test is reported as a
        # failure with detail, not silently counted as a pass.
        data = call_test_run("test_probe_runtime_error_suite")
        check(data.get("total_failed") == 1, "runtime error is counted as a failed test")
        check(data.get("total_passed") == 0, "runtime error is not counted as a pass")
        suite = data["suites"][0]
        check(suite["status"] == "failed", "suite with a runtime error reports failed")
        check(
            any(f.get("assertion") == "runtime_error" for f in suite["failures"]),
            "runtime error failure detail retained",
        )

        # Path 5: a failing assertion in after_all() fails its suite. The test
        # body still passes; only the teardown failure is added.
        data = call_test_run("test_probe_after_all_suite")
        check(data.get("total_failed") == 1, "after_all assertion is counted as a failure")
        suite = data["suites"][0]
        check(
            any(t["name"] == "after_all" and t["status"] == "failed" for t in suite["tests"]),
            "after_all failure recorded as a test result",
        )
        check(suite["status"] == "failed", "suite with a failing after_all reports failed")
        check(
            any(f.get("message") == "review teardown failure" for f in suite["failures"]),
            "after_all assertion detail retained",
        )

        # Path 3: unknown suite name surfaces without breaking the envelope.
        data = call_test_run("does_not_exist")
        check(
            data.get("unknown_suite") == "does_not_exist", "unknown_suite field reaches the client"
        )
        check(data.get("suites") == [], "unknown suite runs no suites")
        check(data.get("__success") is True, "unknown suite keeps a valid success envelope")

        result["passed"] = True
    except Exception as exc:
        result["error"] = repr(exc)
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if server:
            server.stop()
        else:
            bridge.stop_bridge()
        if log:
            log.close()
        shutil.rmtree(work)
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    return run(args.godot, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
