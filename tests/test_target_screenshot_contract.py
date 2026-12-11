"""Contract tests for the targeted offscreen 2D screenshot path.

``capture_target_screenshot`` reframes the Godot 2D editor canvas so a named
``Control`` or textured ``Sprite2D`` that is currently outside the viewport can
be captured on its own, then restores the original pan/zoom. These tests pin
the decisions that make that safe: the fit-to-80% geometry, the try/finally
restore on success and failure, invalid-target rejection, the fail-closed
snapshot handoff, and the published tool contract.

The host runs GDScript, so the geometry is checked as a pure-Python mirror of
the host formula and the host source is inspected for the structural guards.
Keeping both in one file makes a host-side regression visible next to the
formula it must satisfy.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CAPABILITIES = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/capabilities.gd"
PLUGIN = ROOT / "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/plugin.gd"
TOOLS = ROOT / "src/dcc_mcp_godot/skills/godot-editor/tools.yaml"


# --------------------------------------------------------------------------
# Pure geometry mirror of _target_reframe_transform (no Godot required).
# --------------------------------------------------------------------------
def reframe(
    center: tuple[float, float],
    size: tuple[float, float],
    viewport: tuple[float, float],
    fill: float,
) -> tuple[float, float, float, float]:
    """Return (scale_x, scale_y, origin_x, origin_y) for a centered fit.

    Mirrors the host: scale is the limiting axis of (viewport*fill)/size, so
    the target fits in both axes without distortion, and the canvas origin is
    placed so the target center lands at the viewport center.
    """
    safe_size = (max(size[0], 0.0001), max(size[1], 0.0001))
    safe_viewport = (max(viewport[0], 1.0), max(viewport[1], 1.0))
    scale = min(
        safe_viewport[0] * fill / safe_size[0],
        safe_viewport[1] * fill / safe_size[1],
    )
    origin = (
        safe_viewport[0] * 0.5 - center[0] * scale,
        safe_viewport[1] * 0.5 - center[1] * scale,
    )
    return (scale, scale, origin[0], origin[1])


def project(point: tuple[float, float], transform: tuple[float, float, float, float]):
    sx, sy, ox, oy = transform
    return (sx * point[0] + ox, sy * point[1] + oy)


def test_reframe_centers_the_target_and_preserves_aspect_ratio() -> None:
    # A wide 200x100 target far offscreen, in a 1000x800 viewport at 80% fill.
    center = (5000.0, 5100.0)
    size = (200.0, 100.0)
    viewport = (1000.0, 800.0)
    transform = reframe(center, size, viewport, 0.8)

    # Aspect ratio preserved: both axes share one scale factor.
    assert transform[0] == transform[1]
    # The limiting axis is width (1000*0.8/200 = 4.0 vs 800*0.8/100 = 6.4).
    assert transform[0] == pytest.approx(4.0)

    # The target center maps to the viewport center.
    assert project(center, transform) == pytest.approx((500.0, 400.0))

    # The whole target fits within 80% of each axis: width 200*4=800=80% of
    # 1000, height 100*4=400 (<80% of 800).
    left_top = project((center[0] - 100, center[1] - 50), transform)
    right_bottom = project((center[0] + 100, center[1] + 50), transform)
    assert right_bottom[0] - left_top[0] == pytest.approx(viewport[0] * 0.8)
    assert right_bottom[1] - left_top[1] <= viewport[1] * 0.8 + 1e-9
    assert 0 <= left_top[0] <= right_bottom[0] <= viewport[0]
    assert 0 <= left_top[1] <= right_bottom[1] <= viewport[1]


def test_reframe_handles_tall_target_and_degenerate_bounds() -> None:
    # A tall target is limited by height instead of width.
    transform = reframe((20.0, 30.0), (50.0, 200.0), (800.0, 1000.0), 0.8)
    assert transform[0] == pytest.approx(transform[1])
    assert transform[0] == pytest.approx(4.0)  # 1000*0.8/200
    assert project((20.0, 30.0), transform) == pytest.approx((400.0, 500.0))

    # A zero-size target cannot make the scale infinite.
    transform = reframe((0.0, 0.0), (0.0, 0.0), (100.0, 100.0), 0.8)
    assert 0 < transform[0] < float("inf")
    assert project((0.0, 0.0), transform) == pytest.approx((50.0, 50.0))


# --------------------------------------------------------------------------
# Host source structural guards.
# --------------------------------------------------------------------------
def _func(source: str, name: str, following: str) -> str:
    return source.split(f"func {name}", 1)[1].split(f"func {following}", 1)[0]


def _capabilities() -> str:
    return CAPABILITIES.read_text(encoding="utf-8")


def test_host_reframes_then_restores_on_every_terminal_path() -> None:
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    finish = _func(source, "_finish_target_capture(", "_finish_target_capture_with_error")
    restore = _func(source, "_restore_target_canvas(", "poll_pending_target_capture")

    # The target is drawn into a real offscreen SubViewport (the editor's own 2D
    # viewport texture is a 2x2 placeholder) and the editor canvas is reframed.
    assert "var viewport := SubViewport.new()" in setup
    assert "SubViewport.UPDATE_ALWAYS" in setup
    assert "var original := editor_viewport.get_canvas_transform()" in setup
    assert "_target_reframe_transform(bounds, Vector2(width, height), mode_fill)" in setup
    assert setup.index("var original := ") < setup.index(
        "editor_viewport.set_canvas_transform(reframe)"
    )
    assert '"__deferred_target_capture__": true' in setup

    # Both terminal paths (finish, error) call the same idempotent restore.
    assert "_restore_target_canvas(_pending_target_capture)" in finish
    error_path = _func(source, "_finish_target_capture_with_error(", "_finish_target_capture(")
    assert "_restore_target_canvas(pending)" in error_path
    cancel = _func(source, "cancel_pending_target_capture(", "_restore_target_canvas")
    assert "_finish_target_capture_with_error(" in cancel
    # Restore is idempotent so a cancel after a finish cannot overwrite a later
    # reframe, and releases the offscreen render viewport.
    assert 'bool(pending.get("restored", false))' in restore
    assert 'viewport.set_canvas_transform(pending.get("original"))' in restore
    assert 'pending["restored"] = true' in restore
    assert "_free_preview_viewport(offscreen)" in restore


def test_host_restores_even_when_readback_or_staging_fails() -> None:
    # The restore is the last statement of the finish function, after every
    # success and error branch, which is the try/finally boundary.
    finish = _func(_capabilities(), "_finish_target_capture(", "_finish_target_capture_with_error")
    restore_pos = finish.rindex("_restore_target_canvas(_pending_target_capture)")
    assert "_error(" in finish[:restore_pos]  # an error branch exists before restore
    assert 'result = _error("Target viewport image is unavailable' in finish
    assert 'result = _error("Unable to stage target screenshot pixels")' in finish
    # Only one restore in the finish path, and it is after both error branches.
    assert finish.count("_restore_target_canvas(") == 1


def test_host_has_a_post_reframe_fault_injection_hook() -> None:
    # The failure must fire only after the editor canvas was reframed, so the
    # windowed lane measures a genuine restore rather than input validation.
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    poll = _func(source, "poll_pending_target_capture(", "_finish_target_capture_with_error")
    assert '"fail_after_reframe":' in setup
    assert 'ProjectSettings.get_setting("dcc_mcp/target_capture_fail_after_reframe"' in setup
    assert setup.index("editor_viewport.set_canvas_transform(reframe)") < setup.index(
        '"fail_after_reframe":'
    )
    assert '"fail_after_reframe"' in poll
    assert "_finish_target_capture_with_error(" in poll


def test_host_parks_for_real_frames_and_has_a_timeout() -> None:
    source = _capabilities()
    poll = _func(source, "poll_pending_target_capture(", "_finish_target_capture")
    assert (
        'Engine.get_process_frames() <= int(_pending_target_capture.get("created_frame"))' in poll
    )
    assert "_pending_target_capture.frames_done = " in poll
    assert '"frames_target"' in source
    # The plugin parks the request with a deadline and cancels on timeout.
    plugin = PLUGIN.read_text(encoding="utf-8")
    assert '"__deferred_target_capture__"' in plugin
    assert "_advance_pending_target_capture()" in plugin
    assert "cancel_pending_target_capture()" in plugin
    assert "Target screenshot did not finish" in plugin


def test_host_resolves_only_control_or_textured_sprite2d() -> None:
    source = _capabilities()
    bounds = _func(source, "_target_bounds(", "_target_reframe_transform")
    assert "target is Control" in bounds
    assert "get_global_rect()" in bounds
    assert "target is Sprite2D" in bounds
    assert "sprite.texture" in bounds
    # Other node types return an empty dict, which the caller rejects.
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    assert "bounds.is_empty()" in setup
    assert "Unsupported target" in setup
    assert "node_path is required" in setup
    assert "get_node_or_null(NodePath(target_path))" in setup


def test_sprite_bounds_use_the_full_global_transform() -> None:
    # A textured Sprite2D with a draw offset must be framed by the actual drawn
    # rectangle, not by global_position. Mapping every corner through the full
    # global transform accounts for offset, centering, scale and rotation.
    bounds = _func(_capabilities(), "_target_bounds(", "_target_reframe_transform")
    sprite_branch = bounds.split("if target is Sprite2D:", 1)[1]
    assert "sprite.get_rect()" in sprite_branch
    assert "sprite.global_transform" in sprite_branch
    assert "corner_tl" in sprite_branch and "corner_br" in sprite_branch
    assert "global *" in sprite_branch
    # The center is derived from the mapped bounds, never raw global_position.
    assert '"center": (min_corner + max_corner) * 0.5' in sprite_branch
    assert "sprite.global_position" not in sprite_branch


def test_control_bounds_use_the_full_global_transform() -> None:
    # Regression: a Control under a rotated parent has an axis-aligned
    # get_global_rect() that ignores ancestor rotation/scale. Framing from that
    # rect centers the wrong point. All four local corners must be mapped
    # through the full global transform, like the Sprite2D branch, so a rotated
    # non-square control is centered and fit correctly.
    bounds = _func(_capabilities(), "_target_bounds(", "_target_reframe_transform")
    control_branch = bounds.split("if target is Control:", 1)[1].split("if target is Sprite2D:", 1)[
        0
    ]
    assert "control.get_global_transform()" in control_branch
    assert "control.size" in control_branch
    assert "corner_tl" in control_branch and "corner_br" in control_branch
    assert "global *" in control_branch
    assert '"center": (min_corner + max_corner) * 0.5' in control_branch


def test_offscreen_copy_preserves_the_full_transform() -> None:
    # Regression: copying only a Control's global rect position/size drops any
    # parent rotation/scale, so the offscreen copy is composed differently from
    # the framed source. Node2D sets its global matrix directly; Control (which
    # has no global setter) is parented under a holder carrying that full matrix,
    # at identity local transform.
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    assert "if target is Node2D:" in setup
    assert "(copy as Node2D).set_global_transform((target as Node2D).global_transform)" in setup
    assert "elif target is Control:" in setup
    assert "var holder := Node2D.new()" in setup
    assert "holder.set_global_transform((target as Control).get_global_transform())" in setup
    # The copied control must sit at identity local so the holder's matrix is
    # the only transform applied to it.
    assert "copy_control.position = Vector2.ZERO" in setup
    assert "copy_control.rotation = 0.0" in setup
    assert "copy_control.scale = Vector2.ONE" in setup
    assert "copy_control.pivot_offset = Vector2.ZERO" in setup


def test_offscreen_copy_preserves_inherited_theme_and_local_size() -> None:
    # Regression: reparenting a Control under the Node2D holder drops its
    # ancestor theme chain (theme items fall back to the default theme) and
    # recomputes a full-rect control's anchored size to 0x0. The copy must
    # rebuild the ancestor theme chain and restore the source's local size.
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    # Ancestor themes are replayed onto lightweight stand-ins, outermost first.
    # Only the contiguous Control chain is replayed: Godot's theme inheritance
    # stops at a non-Control (e.g. a rotated Node2D), so crossing that boundary
    # would invent inheritance the source never had.
    assert "var ancestors: Array[Node] = []" in setup
    assert "while ancestor is Control:" in setup
    assert "ancestors.push_front(ancestor)" in setup
    assert "theme_standin.theme = (ancestor_control as Control).theme" in setup
    assert "theme_parent.add_child(theme_standin)" in setup
    assert "theme_parent.add_child(copy)" in setup
    # The target's own Theme and overrides stay on the duplicate (default
    # duplicate behaviour) at higher precedence than the rebuilt chain.
    assert "var local_size := source_control.size" in setup
    # Anchors are normalized before restoring the original local size.
    assert "copy_control.anchor_left = 0.0" in setup
    assert "copy_control.anchor_right = 0.0" in setup
    assert "copy_control.size = local_size" in setup
    assert setup.index("copy_control.anchor_right = 0.0") < setup.index(
        "copy_control.size = local_size"
    )


def test_windowed_probe_uses_a_rotated_non_square_target() -> None:
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "TARGET_PARENT_ROTATION" in probe
    assert '"type": "Node2D"' in probe
    assert '"name": "RotatedParent"' in probe
    assert '"parent_path": "RotatedParent"' in probe
    # The target itself is non-square so a wrong transform is visible in the
    # composed frame, not hidden by a symmetric shape.
    assert "TARGET_SIZE = [240, 120]" in probe


def test_post_ready_capture_errors_fail_ci_instead_of_skipping() -> None:
    # Once readyz reports every execution bit, a rejected call or a missing PNG
    # is a real regression. The probe must mark the lane measured+failed (exit 1)
    # rather than not-measured (exit 2), so the CI gate goes red.
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    body = probe.split("# Success path: real pixels and bounds.", 1)[1]
    body = body.split("# Failure path: trigger AFTER the editor canvas was reframed", 1)[0]
    assert 'if not capture["ok"]:' in body
    assert 'receipt["measured"] = True' in body
    assert "capture call rejected after host ready" in body
    assert "capture produced no PNG after host ready" in body
    # Both regressions append a failure and return a not-passed verdict, which
    # main() maps to EXIT_MEASURED_FAIL (1) and the gate turns into a red job.
    assert body.count('receipt["failures"].append(') >= 2
    assert 'receipt["verdict"]["passed"] = False' in body


def test_post_ready_exceptions_fail_ci_instead_of_skipping() -> None:
    # A canvas read error or a missing payload field reaches the generic
    # exception handlers. After readiness these must be recorded as
    # measured+failed (exit 1), preserving any pixel failures already in the
    # receipt, rather than propagating to main() as a not-measured skip (exit 2).
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "ready = False" in probe
    assert "ready = True" in probe
    handlers = probe.split("except NotMeasured as error:", 1)[1]
    assert "if ready:" in handlers
    assert 'receipt["measured"] = True' in handlers
    assert 'receipt["failures"].append(' in handlers
    assert 'receipt["verdict"]["passed"] = False' in handlers
    # Both the NotMeasured and generic handlers guard on ready, then re-raise
    # only when the host was never ready.
    assert handlers.count("if ready:") >= 2
    assert "raise\n" in handlers


def test_result_publishes_original_canvas_transform() -> None:
    # Callers compare this matrix with the live viewport transform after the
    # call to prove pan/zoom were restored, on both success and failure paths.
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    assert "var center_viewport := _canvas_transform_array(original)" in setup
    assert setup.index("var original := ") < setup.index("var center_viewport :=")
    assert setup.index("var center_viewport :=") < setup.index(
        "editor_viewport.set_canvas_transform(reframe)"
    )
    assert '"center_viewport": center_viewport' in setup
    finish = _func(source, "_finish_target_capture(", "_finish_target_capture_with_error")
    assert '"center_viewport": _pending_target_capture.get("center_viewport", [])' in finish
    # The captured frame size lets the smoke test branch its pixel assertion on
    # whether this host actually renders a scene viewport image.
    assert '"capture": {' in finish
    helper = _func(source, "_canvas_transform_array(", "_target_reframe_transform")
    assert "return [x.x, x.y, y.x, y.y, origin.x, origin.y]" in helper


def test_target_capture_rejects_non_2d_mode_and_keeps_path_confinement() -> None:
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    assert 'mode != "2d"' in setup
    assert "runtime targets are a separate path" in setup
    assert '_validated_path(path, ["png"])' in setup


def test_target_capture_reuses_the_fail_closed_snapshot_handoff() -> None:
    finish = _func(_capabilities(), "_finish_target_capture(", "_execute_editor_script")
    assert "__raw_snapshot__" in finish
    assert '"format": "rgba8"' in finish
    assert '"byte_length": pixels.size()' in finish
    assert "save_png" not in finish
    # The adapter encodes this snapshot off the Godot thread exactly like the
    # existing editor/game screenshot tools.
    dispatch = (ROOT / "src/dcc_mcp_godot/capability_dispatch.py").read_text(encoding="utf-8")
    assert '"capture_target_screenshot"' in dispatch
    assert "finalize_screenshot(" in dispatch


def test_published_tool_requires_node_path_and_is_main_lane() -> None:
    text = TOOLS.read_text(encoding="utf-8")
    block = re.search(
        r"(?ms)^  - name: capture_target_screenshot\n(?P<body>.*?)(?=^  - name: |\Z)", text
    )
    assert block is not None
    body = block.group("body")
    assert '"required":["node_path"]' in body
    assert '"enum":["2d"]' in body
    assert '"default":0.8' in body  # fill default matches TARGET_CAPTURE_FILL
    assert "\n    execution: sync\n" in body
    assert "\n    affinity: main\n" in body
    assert "\n    enforce_thread_affinity: true\n" in body
    assert "\n    read_only: true\n" in body
    assert "source_file: scripts/dispatch.py" in body


def test_generator_emits_the_target_capture_tool() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "dcc_mcp_godot_target_generator", ROOT / "tools" / "generate_capability_skills.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert any(name == "capture_target_screenshot" for name, _ in module.CATEGORIES["editor"])
    generated = module._tool_yaml("editor", "capture_target_screenshot", "Capture one 2D target.")
    assert '"required":["node_path"]' in generated
    assert "\n    affinity: main\n" in generated


# --------------------------------------------------------------------------
# Live smoke structural guards: the target fixture is isolated from the shared
# scene, and windowed CI verifies real pixels and canvas restoration.
# --------------------------------------------------------------------------
def test_smoke_isolates_target_scene_and_restores_shared_scene() -> None:
    smoke = (ROOT / "tests/live_godot_smoke.py").read_text(encoding="utf-8")
    block = smoke.split("# Targeted 2D capture:", 1)[1].split("deadline = time.monotonic()", 1)[0]

    # The offscreen target lives in its own scene, never in capability_smoke.
    assert '"path": "res://target_capture_smoke.tscn"' in block
    assert "create_scene_tool" in block
    assert block.index("target_capture_smoke.tscn") < block.index('"OffscreenHUD"')
    # The shared smoke scene is reopened before the exact runtime-tree checks.
    assert 'open_scene_tool, {"path": "res://capability_smoke.tscn"}' in block
    assert block.index("open_scene_tool") > block.index("MissingTarget")


def test_windowed_probe_verifies_target_pixels_and_bounds() -> None:
    # Real pixels cannot come from the headless live smoke (the editor viewport
    # is a 2x2 placeholder), so the windowed lane owns that evidence.
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "capture_target_screenshot" in probe
    # A solid-colour target must appear at the frame centre.
    assert "TARGET_COLOR = (255, 0, 0)" in probe
    assert "_load_png_center(png)" in probe
    assert "center != TARGET_COLOR" in probe
    # Bounds are measured from actual target pixels in the decoded PNG, not
    # inferred from the host's own computed transform (which cannot fail).
    assert "def _measure_target_extents(" in probe
    assert "pixels[x, y] == color" in probe
    assert "measured = _measure_target_extents(png, TARGET_COLOR)" in probe
    assert "expected = _projected_bounds(payload)" in probe
    assert 'measured["bounds"]' in probe
    assert 'if not measured["found"]:' in probe
    assert "rendered target bounds" in probe
    # The lane renders into a real offscreen viewport at an explicit size.
    assert '"width": WIDTH' in probe and '"height": HEIGHT' in probe


def test_windowed_probe_checks_inherited_theme_and_size() -> None:
    # A full-rect zero-offset Control under a Node2D loses its ancestor theme
    # and collapses to 0x0 without the offscreen-copy fixes. The windowed lane
    # must render a themed custom-draw target and verify its pixels.
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "THEMED_TARGET_COLOR = (0, 255, 0)" in probe
    assert "THEMED_DRAW_SCRIPT" in probe
    assert 'get_theme_color("target_color", "CaptureTarget")' in probe
    assert "set_anchors_preset(Control.PRESET_FULL_RECT)" in probe
    assert "set_offsets_preset(Control.PRESET_FULL_RECT)" in probe
    assert "var theme := Theme.new()" in probe
    assert 'theme.set_color("target_color", "CaptureTarget"' in probe
    assert "themed_capture = call(" in probe
    assert "_measure_target_extents(themed_png, THEMED_TARGET_COLOR)" in probe
    assert "themed target lost inherited theme or size" in probe


def test_windowed_probe_measures_post_reframe_restore() -> None:
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    # Fault injection uses a project setting so the public tool schema is clean.
    assert "dcc_mcp/target_capture_fail_after_reframe" in probe
    # The live canvas transform is read before and after the failed call.
    assert "before = canvas()" in probe
    assert "after = canvas()" in probe
    assert '"restored": before == after' in probe
    assert "canvas not restored after failure" in probe
    # Failure must genuinely be rejected, not silently accepted.
    assert '"rejected": not failure["ok"]' in probe
    assert "post-reframe failure was accepted" in probe


def test_ci_wires_the_windowed_target_capture_probe() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "Probe windowed targeted 2D capture" in ci
    assert "python tests/probe_windowed_target_capture.py" in ci
    # The lane is gated so a crash cannot be mistaken for coverage.
    assert "Gate windowed target capture probe" in ci
    assert "probe_windowed_target_capture.py --gate" in ci
    assert "left no receipt; a crash is not a skip" in ci


def test_windowed_probe_gate_is_an_allowlist() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "dcc_mcp_godot_windowed_target_probe",
        ROOT / "tests/probe_windowed_target_capture.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Importing the probe as a module does not run main(); it only defines helpers.
    spec.loader.exec_module(module)
    assert module.gate_decision("0")["outcome"] == "pass"
    assert module.gate_decision("2")["outcome"] == "skip"
    assert module.gate_decision("1")["outcome"] == "fail"
    # An undocumented code (e.g. a missing interpreter) fails closed.
    assert module.gate_decision("127")["outcome"] == "fail"
    assert module.gate_decision("")["outcome"] == "fail"


def test_smoke_compares_canvas_transform_on_success_and_failure() -> None:
    smoke = (ROOT / "tests/live_godot_smoke.py").read_text(encoding="utf-8")
    block = smoke.split("# Targeted 2D capture:", 1)[1].split("deadline = time.monotonic()", 1)[0]
    # One live read before and after each path, asserted equal.
    assert "canvas_before = _live_canvas_transform()" in block
    assert "canvas_after_success = _live_canvas_transform()" in block
    assert "canvas_after_success != canvas_before" in block
    assert "canvas_before_failure = _live_canvas_transform()" in block
    assert "canvas_after_failure = _live_canvas_transform()" in block
    assert "canvas_after_failure != canvas_before_failure" in block
    # The reported matrix is cross-checked against the live pre-call value.
    assert 'reported = target_capture.get("center_viewport")' in block
    assert "canvas_before" in block and "reported" in block


def test_smoke_reraises_viewport_errors_in_windowed_mode() -> None:
    # The viewport-unavailable allowance is only for --headless. A windowed
    # host that reports a viewport error must fail the smoke instead of being
    # recorded as headless_viewport_unavailable and silently skipping evidence.
    smoke = (ROOT / "tests/live_godot_smoke.py").read_text(encoding="utf-8")
    block = smoke.split("# Targeted 2D capture:", 1)[1].split("deadline = time.monotonic()", 1)[0]
    handler = block.split("except RuntimeError as error:", 1)[1].split("canvas_after_success", 1)[0]
    assert "if windowed:" in handler
    # The re-raise precedes the headless allowance so windowed never swallows it.
    assert handler.index("if windowed:") < handler.index("headless_viewport_unavailable")
    assert 'target_capture = {"headless_viewport_unavailable": True}' in handler


def test_offscreen_copy_preserves_inherited_modulation() -> None:
    # A white Control under a modulated ancestor draws modulated in the editor.
    # The detached copy loses that ancestor chain, so the effective ancestor
    # modulate product must be replayed onto the copy (self_modulate is not
    # inherited and must be excluded).
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    assert "if target is CanvasItem:" in setup
    assert "var source_item := target as CanvasItem" in setup
    assert "var inherited_modulate := Color.WHITE" in setup
    assert "while modulation_parent is CanvasItem:" in setup
    assert "inherited_modulate *= (modulation_parent as CanvasItem).modulate" in setup
    assert "(copy as CanvasItem).modulate = source_item.modulate * inherited_modulate" in setup
    assert "self_modulate" not in setup


def test_offscreen_copy_disables_cameras_in_both_branches() -> None:
    # A Camera2D inside the duplicate becomes current in the detached viewport
    # and overrides the reframe, pushing the target out of frame. Cameras must
    # be disabled before the copy enters the tree (Node2D and Control branches).
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    assert "copy := target.duplicate()" in setup
    assert "_disable_capture_cameras(copy)" in setup
    assert setup.index("_disable_capture_cameras(copy)") < setup.index("viewport.add_child(copy)")
    source = _capabilities()
    helper = _func(source, "_disable_capture_cameras(", "_first_preview_camera(")
    assert "if node is Camera2D:" in helper
    assert "(node as Camera2D).enabled = false" in helper
    assert "_disable_capture_cameras(child)" in helper


def test_offscreen_control_copy_clears_top_level() -> None:
    # A top_level copy ignores the holder transform, so the identity-local
    # reset would place a target framed at its original world position at the
    # viewport origin. top_level must be cleared before that reset.
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    assert "copy_control.top_level = false" in setup
    assert setup.index("copy_control.top_level = false") < setup.index(
        "copy_control.position = Vector2.ZERO"
    )


def test_windowed_probe_fails_on_skill_load_and_generic_faults() -> None:
    # A rejected editor skill load disables the tool under test and an
    # unexpected harness fault is a regression: both must fail the lane, not
    # exit 2 for the gate to turn into a green skip. The ready marker is set
    # after readiness so a genuine readiness timeout can still be a skip, but
    # a rejected load (raised as a normal exception) fails closed.
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    body = probe.split("def probe(", 1)[1].split("def _summary(", 1)[0]
    assert "ready = True" in body
    assert body.index("_wait_for_ready(mcp_url)") < body.index("ready = True")
    assert 'raise NotMeasured("skill_not_loaded"' not in body
    assert "load_skill" in body
    main_block = probe.split("def main() -> int:", 1)[1]
    assert "except Exception:" in main_block
    handler = main_block.split("except Exception:", 1)[1].split("(out /", 1)[0]
    assert '"measured": True' in handler
    assert "harness_error" in handler


def test_target_capture_rejects_nodes_outside_the_edited_scene() -> None:
    # get_node_or_null() also resolves absolute paths and paths that walk above
    # the edited root; the capture must stay confined to the edited scene.
    setup = _func(_capabilities(), "_capture_target_screenshot(", "_target_bounds")
    assert "root.is_ancestor_of(target)" in setup
    assert "Target node is outside the edited scene" in setup


def test_target_capture_budget_excludes_deferred_frame_wait() -> None:
    # The parked frame wait is idle time, not a host-thread stall. Budget must
    # use thread-time bookkeeping while elapsed_ms stays total latency.
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    assert '"thread_usec": Time.get_ticks_usec() - started_usec' in setup
    finish = _func(source, "_finish_target_capture()", "_finish_pending_preview(")
    assert "finish_started_usec" in finish
    assert '"thread_ms": thread_ms' in finish
    assert '"budget_exceeded": thread_ms >= budget_ms' in finish


def test_target_capture_verifies_staged_bytes_after_close() -> None:
    finish = _func(_capabilities(), "_finish_target_capture()", "_finish_pending_preview(")
    assert "FileAccess.open(staging_path, FileAccess.READ)" in finish
    assert "verify_file.get_length() != pixels.size()" in finish


def test_capture_rejects_scripted_targets_with_lifecycle_hooks() -> None:
    # duplicate() retains scripts, so a scripted copy entering the live tree
    # reruns its @tool lifecycle and can mutate the edited scene during a
    # read-only capture. Only drawing-only scripts are capture-safe; anything
    # with a lifecycle hook must be rejected explicitly (not silently stripped).
    source = _capabilities()
    setup = _func(source, "_capture_target_screenshot(", "_target_bounds")
    # The guard must cover the whole duplicated subtree, not just the target:
    # duplicate() copies children whose scripts also rerun on tree entry.
    assert "_capture_script_error(target, true)" in setup
    recursive = _func(source, "_capture_script_error(", "_node_script_error(")
    assert "for child in node.get_children():" in recursive
    assert "_capture_script_error(child, true)" in recursive
    helper = _func(source, "_node_script_error(", "_disable_capture_cameras(")
    assert "get_script_method_list()" in helper
    for hook in ("_ready", "_enter_tree", "_exit_tree", "_process", "_physics_process", "_init"):
        assert f'"{hook}"' in helper
    assert "Unsupported target: scripted nodes" in helper


def test_staged_bytes_check_uses_godot_44_compatible_api() -> None:
    # FileAccess.get_size() is a 4.5+ static API; capabilities.gd is preloaded
    # by commands.gd on 4.4, so using it would break the whole plugin. Reopen
    # the staging file for READ and compare get_length() instead.
    source = _capabilities()
    finish = _func(source, "_finish_target_capture()", "_finish_pending_preview(")
    assert "var staged_size := FileAccess.get_size(" not in source
    assert "FileAccess.open(staging_path, FileAccess.READ)" in finish
    assert "verify_file.get_length() != pixels.size()" in finish


def test_sprite_frame_size_accounts_for_region() -> None:
    source = _capabilities()
    bounds = _func(source, "_target_bounds(", "_target_reframe_transform(")
    assert "sprite.region_enabled" in bounds
    assert "sprite.region_rect.size" in bounds
    assert "source_size.x / float(sprite.hframes)" in bounds
    assert "source_size.y / float(sprite.vframes)" in bounds


def test_live_smoke_requires_missing_target_error() -> None:
    smoke = (ROOT / "tests/live_godot_smoke.py").read_text(encoding="utf-8")
    block = smoke.split("# Failure path: an invalid node", 1)[1].split("canvas_after_failure", 1)[0]
    assert "Target node not found in the edited scene" in block
    assert "except RuntimeError as error:" in block
