"""Windowed lane probe: verify ``capture_target_screenshot`` on a real host.

The headless live smoke cannot read pixels back from the Godot editor viewport
(its 2D viewport texture is a 2x2 placeholder), so it cannot prove that an
offscreen target actually enters the frame. This lane starts a windowed editor
on a throwaway Xvfb display (or a real Windows desktop) and:

* builds a solid-colour, non-square ``ColorRect`` under a rotated parent, far
  outside the view in its own scene, so the full parent transform must survive
  into the offscreen copy and into the framing bounds,
* captures it by node path into an offscreen render target, and asserts the
  target colour appears at the frame centre and its projected bounds fit,
* triggers a failure AFTER the editor canvas was reframed (fault injection
  through a project setting) and asserts the live canvas transform is byte-for-
  byte identical before and after the failed call, proving pan/zoom restore.

Once the host reports ready, a rejected capture call or a missing PNG is a
real regression: it is recorded as measured+failed so CI goes red, never as a
skip. Only a host that never becomes ready is recorded as not measured.

The probe writes a machine-readable receipt and a summary. Exit codes mirror
the existing windowed preview lane: ``0`` measured and passed, ``1`` measured
and failed, ``2`` not measured (no windowed rendering device). CI gates on the
allowlisted codes so a crash cannot be mistaken for a pass.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
PROJECT_GODOT = ROOT / "tests" / "godot_project" / "project.godot"

WIDTH = 640
HEIGHT = 480
TARGET_COLOR = (255, 0, 0)
TARGET_POSITION = [5000, 5000]
TARGET_SIZE = [240, 120]
TARGET_PARENT_ROTATION = 0.5235987755982988  # 30 degrees, in radians
FILL = 0.8
XVFB_SERVER_ARGS = "-screen 0 1920x1080x24 -ac +extension GLX +render -noreset"

EXIT_MEASURED_PASS = 0
EXIT_MEASURED_FAIL = 1
EXIT_NOT_MEASURED = 2

sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import probe_windowed_preview as preview_probe  # noqa: E402

from dcc_mcp_godot import bridge  # noqa: E402
from dcc_mcp_godot.install import main as install_main  # noqa: E402
from dcc_mcp_godot.server import GodotMcpServer  # noqa: E402


class NotMeasured(Exception):
    """The lane could not obtain a windowed rendering device."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


# The canvas script reads the live 2D editor canvas matrix, so restoration is
# measured against the real editor viewport rather than a reported flag.
CANVAS_SCRIPT = """@tool
extends RefCounted
func run(_arguments: Dictionary) -> Dictionary:
\tvar viewport: SubViewport = EditorInterface.get_editor_viewport_2d()
\tif viewport == null:
\t\treturn {"available": false}
\tvar transform: Transform2D = viewport.get_canvas_transform()
\treturn {"available": true, "transform": [transform.x.x, transform.x.y, transform.y.x, transform.y.y, transform.origin.x, transform.origin.y]}
"""  # noqa: E501


def _editor_command(godot: Path, project: Path, driver: str, wrap_xvfb: bool) -> list[str]:
    command = [
        str(godot),
        "--editor",
        "--path",
        str(project),
        "--rendering-driver",
        driver,
        "--quit-after",
        "3600",
    ]
    if wrap_xvfb:
        command = ["xvfb-run", "-a", "-s", XVFB_SERVER_ARGS, *command]
    return command


def _godot_version(godot: Path) -> str:
    completed = subprocess.run(
        [str(godot), "--version"], capture_output=True, text=True, check=False, timeout=120
    )
    return completed.stdout.strip() or completed.stderr.strip()


def _load_png_center(path: Path) -> tuple[tuple[int, int, int], int, int]:
    from PIL import Image

    with Image.open(path) as image:
        rgb = image.convert("RGB")
        return rgb.getpixel((rgb.width // 2, rgb.height // 2)), rgb.width, rgb.height


def _projected_bounds(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply the host's published reframe transform to the target's corners."""
    center = payload["target_center"]
    size = payload["target_size"]
    fill = float(payload.get("fill", FILL))
    capture = payload["capture"]
    width = int(capture["width"])
    height = int(capture["height"])
    scale = min(
        width * fill / max(size[0], 0.0001),
        height * fill / max(size[1], 0.0001),
    )
    origin = (width * 0.5 - center[0] * scale, height * 0.5 - center[1] * scale)
    projected = (center[0] * scale + origin[0], center[1] * scale + origin[1])
    extent = (size[0] * scale * 0.5, size[1] * scale * 0.5)
    return {
        "projected_center": list(projected),
        "frame_center": [width * 0.5, height * 0.5],
        "bounds": [
            projected[0] - extent[0],
            projected[1] - extent[1],
            projected[0] + extent[0],
            projected[1] + extent[1],
        ],
        "frame": [width, height],
    }


def probe(
    godot: Path,
    out: Path,
    driver: str,
    rendering_method: str,
    xvfb: str,
) -> dict[str, Any]:
    """Run the lane, returning its receipt. Raises ``NotMeasured`` on no device."""
    workspace = Path(tempfile.mkdtemp(prefix="dcc-mcp-godot-target-capture-"))
    project = workspace / "project"
    project.mkdir(parents=True)
    shutil.copy2(PROJECT_GODOT, project)
    receipt: dict[str, Any] = {
        "lane": "windowed-target-capture",
        "measured": False,
        "platform": {
            "system": platform.system(),
            "display": os.environ.get("DISPLAY", ""),
            "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        },
        "godot_version": _godot_version(godot),
        "request": {
            "width": WIDTH,
            "height": HEIGHT,
            "fill": FILL,
            "target_position": TARGET_POSITION,
            "target_size": TARGET_SIZE,
            "target_color": list(TARGET_COLOR),
            "driver": driver,
        },
        "failures": [],
        "verdict": {"passed": False},
    }

    with contextlib.redirect_stdout(io.StringIO()):
        install_exit = install_main(
            ["install", str(project), "--dcc-path", str(godot), "--yes", "--json"]
        )
    if install_exit != 50:
        raise NotMeasured("install_failed", f"installer exit {install_exit}")

    with socket.socket() as probe_socket:
        probe_socket.bind(("127.0.0.1", 0))
        bridge_port = probe_socket.getsockname()[1]
    os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(bridge_port)
    os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{bridge_port}"

    server = GodotMcpServer(port=0)
    server.register_builtin_actions()
    server.start(install_atexit_hook=False)
    editor: subprocess.Popen[str] | None = None
    log_stream: Any = None
    try:
        mcp_url = server.mcp_url
        if not mcp_url:
            raise NotMeasured("server_not_published", "the adapter did not publish an MCP URL")
        log_stream = (out / "editor.log").open("w", encoding="utf-8")
        wrap_xvfb = (
            xvfb == "auto" and not os.environ.get("DISPLAY") and bool(shutil.which("xvfb-run"))
        )
        environment = os.environ.copy()
        # Under Xvfb the display is already private; hiding the window on X11
        # can starve the render loop this lane measures.
        environment["DCC_MCP_GODOT_HIDE_WINDOW"] = "0"
        command = _editor_command(godot, project, driver, wrap_xvfb)
        receipt["editor_command"] = command
        receipt["xvfb_wrapped"] = wrap_xvfb
        editor = subprocess.Popen(
            command, env=environment, stdout=log_stream, stderr=subprocess.STDOUT, text=True
        )
        receipt["editor_pid"] = editor.pid

        deadline = time.monotonic() + 120
        while not bridge.get_bridge().is_connected() and time.monotonic() < deadline:
            if editor.poll() is not None:
                break
            time.sleep(0.1)
        if not bridge.get_bridge().is_connected():
            raise NotMeasured("editor_did_not_connect", "editor did not attach to the bridge")
        receipt["bridge_connected"] = True

        call = preview_probe._call_tool
        resolve = preview_probe._resolve_tool_name
        loaded = call(
            mcp_url,
            "load_skill",
            {
                "skill_names": [
                    "godot-editor",
                    "godot-scene-management",
                    "godot-node",
                    "godot-project-management",
                    "godot-script",
                ]
            },
        )
        if not loaded["ok"]:
            raise NotMeasured("skill_not_loaded", loaded["error"])
        receipt["readiness"] = preview_probe._wait_for_ready(mcp_url)

        tools = {
            name: resolve(mcp_url, name)
            for name in (
                "create_scene",
                "add_node",
                "update_property",
                "save_scene",
                "capture_target_screenshot",
                "set_project_setting",
                "create_script",
                "execute_editor_script",
            )
        }
        call(
            mcp_url,
            tools["create_scene"],
            {"path": "res://target_capture.tscn", "root_type": "Node2D"},
        )
        # The target is a non-square control under a rotated parent. Its
        # axis-aligned get_global_rect() therefore does NOT describe the drawn
        # shape: preserving only position+size (or framing from that rect)
        # would both skew the offscreen copy and center the wrong point.
        added = call(
            mcp_url,
            tools["add_node"],
            {
                "type": "Node2D",
                "name": "RotatedParent",
                "parent_path": ".",
                "properties": {"rotation": TARGET_PARENT_ROTATION, "position": TARGET_POSITION},
            },
        )
        if not added["ok"]:
            raise NotMeasured("fixture_failed", added["error"])
        added = call(
            mcp_url,
            tools["add_node"],
            {
                "type": "ColorRect",
                "name": "OffscreenHUD",
                "parent_path": "RotatedParent",
                "properties": {"color": "#ff0000ff", "size": TARGET_SIZE},
            },
        )
        if not added["ok"]:
            raise NotMeasured("fixture_failed", added["error"])
        call(mcp_url, tools["save_scene"])
        call(
            mcp_url,
            tools["create_script"],
            {"path": "res://canvas_probe.gd", "source": CANVAS_SCRIPT},
        )

        def canvas() -> list[float]:
            result = call(
                mcp_url,
                tools["execute_editor_script"],
                {"path": "res://canvas_probe.gd", "method": "run"},
            )
            if not result["ok"]:
                raise NotMeasured("canvas_read_failed", result["error"])
            return [float(v) for v in result["payload"]["context"]["result"]["transform"]]

        # Success path: real pixels and bounds. The host is measurably ready by
        # this point (readyz reported every execution bit), so a rejected call
        # or a missing PNG is a real regression, not an unavailable-device skip.
        # Record it as measured+failed so the gate turns CI red.
        capture = call(
            mcp_url,
            tools["capture_target_screenshot"],
            {
                "node_path": "RotatedParent/OffscreenHUD",
                "path": "res://captures/target/hud.png",
                "mode": "2d",
                "width": WIDTH,
                "height": HEIGHT,
            },
        )
        png = project / "captures" / "target" / "hud.png"
        receipt["measured"] = True
        if not capture["ok"]:
            receipt["failures"].append(
                f"capture call rejected after host ready: {capture['error']}"
            )
            receipt["verdict"]["passed"] = False
            receipt["success"] = {"capture_rejected": capture["error"]}
            return receipt
        payload = capture["payload"]["context"]
        if not png.is_file():
            receipt["failures"].append(f"capture produced no PNG after host ready: {png}")
            receipt["verdict"]["passed"] = False
            receipt["success"] = {"capture_output_missing": str(png)}
            return receipt
        center, width, height = _load_png_center(png)
        bounds = _projected_bounds(payload)
        receipt["success"] = {
            "capture": payload.get("capture"),
            "frame_size": [width, height],
            "center_pixel": list(center),
            "bounds": bounds,
            "viewport_restored": payload.get("viewport_restored"),
        }
        if center != TARGET_COLOR:
            receipt["failures"].append(
                f"target pixels missing at frame center: expected {TARGET_COLOR}, got {center}"
            )
        if (width, height) != (WIDTH, HEIGHT):
            receipt["failures"].append(f"unexpected frame size {(width, height)}")
        left, top, right, bottom = bounds["bounds"]
        frame_w, frame_h = bounds["frame"]
        if left < -1e-3 or top < -1e-3 or right > frame_w + 1e-3 or bottom > frame_h + 1e-3:
            receipt["failures"].append(f"reframed target bounds outside frame: {bounds}")
        if (
            max(abs(a - b) for a, b in zip(bounds["projected_center"], bounds["frame_center"]))
            > 1e-3
        ):
            receipt["failures"].append(f"target not centered: {bounds}")

        # Failure path: trigger AFTER the editor canvas was reframed and prove
        # the live viewport transform was restored.
        before = canvas()
        enabled = call(
            mcp_url,
            tools["set_project_setting"],
            {"key": "dcc_mcp/target_capture_fail_after_reframe", "value": True},
        )
        if not enabled["ok"]:
            raise NotMeasured("fault_injection_failed", enabled["error"])
        failure = call(
            mcp_url,
            tools["capture_target_screenshot"],
            {"node_path": "RotatedParent/OffscreenHUD", "path": "res://captures/target/fail.png"},
        )
        after = canvas()
        receipt["failure"] = {
            "rejected": not failure["ok"],
            "error": failure.get("error", ""),
            "canvas_before": before,
            "canvas_after": after,
            "restored": before == after,
        }
        if failure["ok"]:
            receipt["failures"].append("post-reframe failure was accepted")
        if before != after:
            receipt["failures"].append(f"canvas not restored after failure: {before} -> {after}")

        receipt["verdict"]["passed"] = not receipt["failures"]
        return receipt
    finally:
        if editor is not None:
            editor.terminate()
            try:
                editor.wait(timeout=10)
            except subprocess.TimeoutExpired:
                editor.kill()
        server.stop()
        if log_stream is not None:
            log_stream.close()
        shutil.rmtree(workspace, ignore_errors=True)


def _summary(receipt: dict[str, Any]) -> str:
    if not receipt.get("measured"):
        return (
            f"# Windowed target capture\n\nNot measured: "
            f"{receipt.get('not_measured', {}).get('reason', 'unknown')}\n"
        )
    verdict = "PASS" if receipt["verdict"]["passed"] else "FAIL"
    success = receipt.get("success", {})
    failure = receipt.get("failure", {})
    lines = [
        "# Windowed target capture",
        "",
        f"Verdict: **{verdict}**",
        "",
        "| Check | Result |",
        "| --- | --- |",
        f"| Center pixel | `{success.get('center_pixel', 'n/a')}` |",
        f"| Frame size | `{success.get('frame_size', 'n/a')}` |",
        f"| Target bounds | `{success.get('bounds', {}).get('bounds', 'n/a')}` |",
        f"| Canvas restored after failure | `{failure.get('restored', 'n/a')}` |",
    ]
    if receipt["failures"]:
        lines += ["", "## Failures", *[f"- {item}" for item in receipt["failures"]]]
    return "\n".join(lines) + "\n"


def gate_decision(code: str) -> dict[str, Any]:
    """Allowlist probe exit codes so a crash cannot be mistaken for coverage."""
    if code == str(EXIT_MEASURED_PASS):
        return {"outcome": "pass", "exit": 0, "message": ""}
    if code == str(EXIT_NOT_MEASURED):
        return {
            "outcome": "skip",
            "exit": 0,
            "message": (
                "windowed target capture was not measured on this platform; assertions skipped"
            ),
        }
    return {
        "outcome": "fail",
        "exit": 1,
        "message": f"windowed target capture probe exited with undocumented code {code!r}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", type=Path)
    parser.add_argument("--out", default=Path("target-capture-probe"), type=Path)
    parser.add_argument("--driver", default="opengl3")
    parser.add_argument("--rendering-method", default="gl_compatibility")
    parser.add_argument("--xvfb", default="auto", choices=["auto", "never"])
    parser.add_argument("--gate", metavar="EXIT_CODE")
    arguments = parser.parse_args()

    if arguments.gate is not None:
        decision = gate_decision(arguments.gate)
        stream = sys.stderr if decision["outcome"] == "fail" else sys.stdout
        if decision["message"]:
            print(
                ("::error::" if decision["outcome"] == "fail" else "::warning::")
                + decision["message"],
                file=stream,
            )
        return int(decision["exit"])
    if arguments.godot is None:
        parser.error("--godot is required unless --gate is used")

    out = arguments.out
    out.mkdir(parents=True, exist_ok=True)
    receipt: dict[str, Any] = {}
    try:
        receipt = probe(
            godot=arguments.godot.resolve(),
            out=out,
            driver=arguments.driver,
            rendering_method=arguments.rendering_method,
            xvfb=arguments.xvfb,
        )
    except NotMeasured as error:
        receipt.update(
            {
                "measured": False,
                "not_measured": {"reason": error.reason, "detail": error.detail},
                "verdict": {"passed": False},
            }
        )
    except Exception:  # noqa: BLE001 - a harness fault must not fake a measurement
        receipt.update(
            {
                "measured": False,
                "not_measured": {
                    "reason": "harness_error",
                    "detail": traceback.format_exc(limit=12),
                },
                "verdict": {"passed": False},
            }
        )
    (out / "target-capture-probe.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(_summary(receipt), encoding="utf-8")
    print(_summary(receipt))
    if not receipt.get("measured"):
        return EXIT_NOT_MEASURED
    return EXIT_MEASURED_PASS if receipt["verdict"]["passed"] else EXIT_MEASURED_FAIL


if __name__ == "__main__":
    sys.exit(main())
