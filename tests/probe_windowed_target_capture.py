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

Once the host reports ready, any error — a rejected capture, a missing PNG,
an unreadable canvas, or a missing response field — is a real regression:
it is recorded as measured+failed so CI goes red, never as a skip. Only a
host that never becomes ready is recorded as not measured. Target bounds are
measured from the decoded PNG pixels, not inferred from the request geometry.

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
# A themed, zero-offset full-rect Control under a Node2D. It draws its own size
# with a color inherited from an ancestor theme, so both the inherited-theme
# chain and the local-size fix must hold for green pixels to reach the PNG.
THEMED_TARGET_COLOR = (0, 255, 0)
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


# A custom-draw Control that paints its own `size` with a color inherited from
# an ancestor Theme. Without the rebuilt theme chain the color falls back to
# black; without the size fix a full-rect copy collapses to 0x0. Either bug
# leaves the target invisible, so the green-pixel check exercises both fixes.
THEMED_DRAW_SCRIPT = """@tool
extends Control
func _draw() -> void:
\tdraw_rect(Rect2(Vector2.ZERO, size), get_theme_color("target_color", "CaptureTarget"), true)
"""  # noqa: E501

# Builds a themed, zero-offset full-rect target under the edited scene root.
# The ancestor Theme is installed on a Control parent; the draw script is
# loaded from the path written by create_script.
THEMED_FIXTURE_SCRIPT = """@tool
extends RefCounted
func run(_arguments: Dictionary) -> Dictionary:
\tvar root := EditorInterface.get_edited_scene_root()
\tif root == null:
\t\treturn {"ok": false, "error": "no edited scene"}
\tvar draw_script = load("res://themed_draw.gd")
\tif not draw_script is Script:
\t\treturn {"ok": false, "error": "draw script did not load"}
\tvar themed := Control.new()
\tthemed.name = "ThemedAncestor"
\tthemed.set_anchors_preset(Control.PRESET_FULL_RECT)
\tthemed.set_offsets_preset(Control.PRESET_FULL_RECT)
\tthemed.size = Vector2(240.0, 120.0)
\tvar theme := Theme.new()
\ttheme.set_color("target_color", "CaptureTarget", Color(0.0, 1.0, 0.0, 1.0))
\tthemed.theme = theme
\tvar target = draw_script.new()
\ttarget.name = "ThemedTarget"
\ttarget.set_anchors_preset(Control.PRESET_FULL_RECT)
\ttarget.set_offsets_preset(Control.PRESET_FULL_RECT)
\ttarget.size = Vector2(240.0, 120.0)
\tthemed.add_child(target)
\t# Attach before assigning owners: Godot rejects an owner that is not yet an
\t# ancestor, and save_scene omits any subtree left outside the scene owner.
\troot.add_child(themed)
\tthemed.owner = root
\ttarget.owner = root
\tvar inherited = target.get_theme_color("target_color", "CaptureTarget")
\treturn {"ok": true, "path": str(target.get_path()), "size": [target.size.x, target.size.y], "color": [inherited.r, inherited.g, inherited.b]}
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


def _measure_target_extents(path: Path, color: tuple[int, int, int]) -> dict[str, Any]:
    """Measure the target's rendered pixel bounds in the decoded PNG.

    The reframe transform published by the host is computed from the probe's
    own inputs, so it cannot detect a host that renders the target at the wrong
    scale or clips it. Scanning the actual pixels for the solid target color
    makes the bounds assertion depend on output, not on inputs.
    """
    from PIL import Image

    with Image.open(path) as image:
        rgb = image.convert("RGB")
        width, height = rgb.size
        pixels = rgb.load()
        left = top = width * height
        right = bottom = -1
        count = 0
        for y in range(height):
            for x in range(width):
                if pixels[x, y] == color:
                    count += 1
                    left = min(left, x)
                    top = min(top, y)
                    right = max(right, x)
                    bottom = max(bottom, y)
        if count == 0:
            return {"found": False, "count": 0, "frame": [width, height]}
        return {
            "found": True,
            "count": count,
            "bounds": [left, top, right + 1, bottom + 1],
            "center": [(left + right + 1) / 2.0, (top + bottom + 1) / 2.0],
            "frame": [width, height],
        }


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
    xvfb: str,
) -> dict[str, Any]:
    """Run the lane, returning its receipt. Raises ``NotMeasured`` on no device."""
    # Detect the editor version before allocating the scratch project: a
    # missing or failing binary must not leave a temp project behind.
    godot_version = _godot_version(godot)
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
        "godot_version": godot_version,
        "request": {
            "width": WIDTH,
            "height": HEIGHT,
            "fill": FILL,
            "target_position": TARGET_POSITION,
            "target_size": TARGET_SIZE,
            "target_color": list(TARGET_COLOR),
            "themed_target_color": list(THEMED_TARGET_COLOR),
            "driver": driver,
        },
        "failures": [],
        "verdict": {"passed": False},
    }

    server: GodotMcpServer | None = None
    editor: subprocess.Popen[str] | None = None
    log_stream: Any = None
    ready = False
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            install_exit = install_main(
                ["install", str(project), "--dcc-path", str(godot), "--yes", "--json"]
            )
        if install_exit != 50:
            # A failed addon install is a harness regression, not an unavailable
            # windowed device. Failing closed keeps the lane from going green
            # without ever exercising the capture tool.
            raise RuntimeError(f"addon installer failed with exit {install_exit}")

        with socket.socket() as probe_socket:
            probe_socket.bind(("127.0.0.1", 0))
            bridge_port = probe_socket.getsockname()[1]
        os.environ["DCC_MCP_GODOT_BRIDGE_PORT"] = str(bridge_port)
        os.environ["DCC_MCP_GODOT_BRIDGE_URL"] = f"ws://127.0.0.1:{bridge_port}"

        server = GodotMcpServer(port=0)
        server.register_builtin_actions()
        server.start(install_atexit_hook=False)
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
        editor_status: int | None = None
        while not bridge.get_bridge().is_connected() and time.monotonic() < deadline:
            editor_status = editor.poll()
            if editor_status is not None:
                break
            time.sleep(0.1)
        if editor_status is not None and editor_status != 0:
            # A crashed editor is a regression, not a missing rendering device.
            # Fail the lane instead of handing the gate a skippable exit 2.
            receipt["editor_exit_status"] = editor_status
            raise RuntimeError(f"editor exited before attaching with status {editor_status}")
        if not bridge.get_bridge().is_connected():
            # The host stayed alive but never attached: no windowed device
            # evidence, so this remains a genuine not-measured skip.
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
            # A rejected skill load disables the tool under test: a measured
            # failure, not evidence that the windowed device was unavailable.
            raise RuntimeError(f"editor skill load rejected: {loaded['error']}")
        try:
            receipt["readiness"] = preview_probe._wait_for_ready(mcp_url)
        except preview_probe.NotMeasured as error:
            # The readiness helper raises NotMeasured both when the editor stays
            # up but never becomes ready (a genuine skip) and when it exits
            # during the wait. A nonzero editor exit is a regression: preserve
            # its status, record a harness failure, and fail the lane instead
            # of handing the gate a skippable exit 2.
            status = editor.poll()
            if status is not None and status != 0:
                receipt["editor_exit_status"] = status
                receipt["readiness_detail"] = error.detail
                raise RuntimeError(
                    f"editor exited during readiness wait with status {status}"
                ) from error
            raise NotMeasured(error.reason, error.detail) from error
        # The host is ready. Every step after this point is a real regression if
        # it fails, not an unavailable-device skip. Exceptions after this point
        # are recorded as measured+failed (exit 1); only pre-ready failures are
        # NotMeasured. A rejected skill load above raises a normal exception, so
        # it also fails the lane instead of masquerading as a device skip.
        ready = True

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
        # Build the themed target through a fixture script: a Theme resource and
        # a custom draw script cannot be expressed in the JSON tool payloads.
        call(
            mcp_url,
            tools["create_script"],
            {"path": "res://themed_draw.gd", "source": THEMED_DRAW_SCRIPT},
        )
        call(
            mcp_url,
            tools["create_script"],
            {"path": "res://themed_fixture.gd", "source": THEMED_FIXTURE_SCRIPT},
        )
        themed_result = call(
            mcp_url,
            tools["execute_editor_script"],
            {"path": "res://themed_fixture.gd", "method": "run"},
        )
        if not themed_result["ok"]:
            raise NotMeasured("themed_fixture_failed", themed_result["error"])
        themed_info = themed_result["payload"]["context"]["result"]
        if not themed_info.get("ok"):
            raise NotMeasured("themed_fixture_failed", str(themed_info.get("error")))
        themed_path = themed_info["path"]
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
        canvas_before_success = canvas()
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
        canvas_after_success = canvas()
        if canvas_before_success != canvas_after_success:
            receipt["failures"].append(
                f"live canvas not restored after successful capture: "
                f"{canvas_before_success} -> {canvas_after_success}"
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
        expected = _projected_bounds(payload)
        measured = _measure_target_extents(png, TARGET_COLOR)
        receipt["success"] = {
            "capture": payload.get("capture"),
            "frame_size": [width, height],
            "center_pixel": list(center),
            "expected_bounds": expected,
            "measured_extents": measured,
            "viewport_restored": payload.get("viewport_restored"),
        }
        if center != TARGET_COLOR:
            receipt["failures"].append(
                f"target pixels missing at frame center: expected {TARGET_COLOR}, got {center}"
            )
        if (width, height) != (WIDTH, HEIGHT):
            receipt["failures"].append(f"unexpected frame size {(width, height)}")
        # Assert against pixels actually rendered, not the host's own computed
        # transform. A target drawn at the wrong scale or clipped would still
        # pass the old input-only checks; measured extents catch it.
        if not measured["found"]:
            receipt["failures"].append(f"no target pixels found in PNG: {TARGET_COLOR}")
        else:
            tolerance = 4  # antialiasing on the rotated rectangle's edges
            got = measured["bounds"]
            exp = expected["bounds"]
            if max(abs(a - b) for a, b in zip(got, exp)) > tolerance:
                receipt["failures"].append(
                    f"rendered target bounds {got} differ from expected {exp} beyond {tolerance}px"
                )
            frame_center = [width / 2.0, height / 2.0]
            if max(abs(a - b) for a, b in zip(measured["center"], frame_center)) > tolerance:
                receipt["failures"].append(
                    f"target not centered: measured center {measured['center']} "
                    f"vs frame center {frame_center}"
                )
            left, top, right, bottom = got
            if (
                left < -tolerance
                or top < -tolerance
                or right > width + tolerance
                or bottom > height + tolerance
            ):
                receipt["failures"].append(
                    f"rendered target bounds outside frame (clipped): {got} in {[width, height]}"
                )

        # Theme + size fidelity: a full-rect zero-offset control whose draw
        # color comes from an ancestor Theme. If the copy loses the inherited
        # theme (renders black) or collapses to 0x0, no green pixel appears.
        themed_capture = call(
            mcp_url,
            tools["capture_target_screenshot"],
            {
                "node_path": themed_path,
                "path": "res://captures/target/themed.png",
                "mode": "2d",
                "width": WIDTH,
                "height": HEIGHT,
            },
        )
        themed_png = project / "captures" / "target" / "themed.png"
        themed_verdict: dict[str, Any] = {"capture_ok": themed_capture["ok"]}
        if not themed_capture["ok"]:
            receipt["failures"].append(
                f"themed capture rejected after host ready: {themed_capture['error']}"
            )
        elif not themed_png.is_file():
            receipt["failures"].append("themed capture produced no PNG after host ready")
        else:
            themed_center, _, _ = _load_png_center(themed_png)
            themed_extents = _measure_target_extents(themed_png, THEMED_TARGET_COLOR)
            themed_verdict.update({"center_pixel": list(themed_center), "extents": themed_extents})
            if themed_center != THEMED_TARGET_COLOR:
                receipt["failures"].append(
                    f"themed target lost inherited theme or size: center "
                    f"{themed_center}, expected {THEMED_TARGET_COLOR}"
                )
            if not themed_extents["found"]:
                receipt["failures"].append(
                    "no themed target pixels in PNG (theme/size not preserved)"
                )
            else:
                themed_expected = _projected_bounds(themed_capture["payload"]["context"])
                themed_verdict["expected_bounds"] = themed_expected
                if (
                    max(
                        abs(a - b)
                        for a, b in zip(themed_extents["bounds"], themed_expected["bounds"])
                    )
                    > 4
                ):
                    receipt["failures"].append(
                        f"themed target bounds {themed_extents['bounds']} differ from "
                        f"expected {themed_expected['bounds']}"
                    )
        receipt["themed"] = themed_verdict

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
        # Require the fault hook's specific error. Any rejection (e.g. a schema
        # regression that drops `mode`) would otherwise satisfy this check
        # without exercising the post-reframe restore path.
        if "Target screenshot failed after reframing (test hook)" not in failure.get("error", ""):
            receipt["failures"].append(
                f"fault capture was not rejected by the post-reframe hook: {failure.get('error')!r}"
            )
        if before != after:
            receipt["failures"].append(f"canvas not restored after failure: {before} -> {after}")

        receipt["verdict"]["passed"] = not receipt["failures"]
        return receipt
    except NotMeasured as error:
        # A rejected canvas read or an unavailable device AFTER readyz reported
        # the host ready is a regression, not a skip. Keep the receipt (with any
        # pixel failures already recorded), mark it measured, and fail CI. Only
        # pre-ready errors are genuine not-measured skips.
        if ready:
            receipt["measured"] = True
            receipt["failures"].append(f"host error after ready ({error.reason}): {error.detail}")
            receipt["verdict"]["passed"] = False
            return receipt
        raise
    except Exception:
        # Missing payload fields and other harness faults after readiness are
        # also real regressions. Preserve the receipt and fail closed instead
        # of letting main() classify them as a not-measured skip (exit 2).
        if ready:
            receipt["measured"] = True
            receipt["failures"].append(f"probe error after ready: {traceback.format_exc(limit=12)}")
            receipt["verdict"]["passed"] = False
            return receipt
        raise
    finally:
        if editor is not None:
            editor.terminate()
            try:
                editor.wait(timeout=10)
            except subprocess.TimeoutExpired:
                editor.kill()
        if server is not None:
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
    themed = receipt.get("themed", {})
    lines = [
        "# Windowed target capture",
        "",
        f"Verdict: **{verdict}**",
        "",
        "| Check | Result |",
        "| --- | --- |",
        f"| Center pixel | `{success.get('center_pixel', 'n/a')}` |",
        f"| Frame size | `{success.get('frame_size', 'n/a')}` |",
        f"| Expected bounds | `{success.get('expected_bounds', {}).get('bounds', 'n/a')}` |",
        f"| Measured pixel bounds | `{success.get('measured_extents', {}).get('bounds', 'n/a')}` |",
        f"| Themed target center pixel | `{themed.get('center_pixel', 'n/a')}` |",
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
    except Exception:  # noqa: BLE001 - a harness fault must fail the lane
        # An unexpected exception (missing --godot executable, a fault during
        # teardown, a malformed response) is a regression, not a skip. Keep the
        # diagnostic receipt but return a failing exit code so the gate cannot
        # turn it into a green CI skip. Only explicit NotMeasured (raised before
        # the editor bridge connects) is allowed to exit 2.
        receipt.update(
            {
                "measured": True,
                "harness_error": traceback.format_exc(limit=12),
                "failures": ["probe harness raised an unexpected exception"],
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
