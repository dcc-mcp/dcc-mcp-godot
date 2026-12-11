"""Functional tests for measured pixel bounds in the windowed target probe.

The probe used to assert target framing from transform values it computed from
its own inputs, which could never fail. These tests drive the pixel-measurement
helper with rendered images so a wrong-scale or clipped target is detected.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).parents[1]


def _probe_module():
    spec = importlib.util.spec_from_file_location(
        "dcc_mcp_godot_target_probe_extents",
        ROOT / "tests" / "probe_windowed_target_capture.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png(path: Path, rect: tuple[int, int, int, int], size=(64, 48)) -> None:
    image = Image.new("RGB", size, (0, 0, 0))
    pixels = image.load()
    for y in range(rect[1], rect[3]):
        for x in range(rect[0], rect[2]):
            pixels[x, y] = (255, 0, 0)
    image.save(path)


def test_measured_extents_match_the_rendered_target(tmp_path: Path) -> None:
    module = _probe_module()
    png = tmp_path / "target.png"
    _png(png, (12, 8, 30, 20))
    measured = module._measure_target_extents(png, (255, 0, 0))
    assert measured["found"] is True
    assert measured["bounds"] == [12, 8, 30, 20]
    assert measured["center"] == [21.0, 14.0]
    assert measured["frame"] == [64, 48]


def test_measured_extents_detect_wrong_scale_and_clipping(tmp_path: Path) -> None:
    module = _probe_module()
    # A target drawn at twice the intended size around the same center has the
    # same center pixel but different extents, so an input-only check misses it.
    png = tmp_path / "too_big.png"
    _png(png, (6, 4, 36, 24))
    measured = module._measure_target_extents(png, (255, 0, 0))
    assert measured["bounds"] == [6, 4, 36, 24]
    expected_bounds = [12, 8, 30, 20]
    tolerance = 4
    assert max(abs(a - b) for a, b in zip(measured["bounds"], expected_bounds)) > tolerance


def test_measured_extents_report_missing_target(tmp_path: Path) -> None:
    module = _probe_module()
    png = tmp_path / "empty.png"
    _png(png, (0, 0, 0, 0))  # no red pixels
    measured = module._measure_target_extents(png, (255, 0, 0))
    assert measured["found"] is False
    assert measured["count"] == 0


def test_unexpected_probe_exception_fails_the_lane(tmp_path: Path) -> None:
    """A harness fault must exit 1, never the skippable exit 2."""
    import sys

    module = _probe_module()

    def explode(**kwargs):
        raise FileNotFoundError("missing editor binary")

    module.probe = explode
    saved_argv = sys.argv
    sys.argv = ["probe", "--godot", "missing-binary", "--out", str(tmp_path)]
    try:
        code = module.main()
    finally:
        sys.argv = saved_argv
    assert code == module.EXIT_MEASURED_FAIL
    receipt = (tmp_path / "target-capture-probe.json").read_text(encoding="utf-8")
    assert "harness_error" in receipt
    assert "missing editor binary" in receipt


def test_explicit_not_measured_still_skips(tmp_path: Path) -> None:
    """Only an explicit pre-ready unavailability may exit 2."""
    import sys

    module = _probe_module()

    def unavailable(**kwargs):
        raise module.NotMeasured("editor_did_not_connect", "no windowed host")

    module.probe = unavailable
    saved_argv = sys.argv
    sys.argv = ["probe", "--godot", "missing-binary", "--out", str(tmp_path)]
    try:
        code = module.main()
    finally:
        sys.argv = saved_argv
    assert code == module.EXIT_NOT_MEASURED


def test_probe_source_fails_closed_on_install_and_editor_exit() -> None:
    """Install and editor-startup failures must not be skippable."""
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    body = probe.split("def probe(", 1)[1].split("def _summary(", 1)[0]
    assert 'raise RuntimeError(f"addon installer failed with exit {install_exit}")' in body
    assert 'raise NotMeasured("install_failed"' not in body
    assert "editor_exit_status" in body
    assert (
        'raise RuntimeError(f"editor exited before attaching with status {editor_status}")' in body
    )
    # Readiness helper's own NotMeasured is translated to a pre-ready skip.
    assert "except preview_probe.NotMeasured as error:" in body


def test_readiness_crash_is_a_harness_failure() -> None:
    """An editor that exits during the readiness wait must fail, not skip."""
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    body = probe.split("def probe(", 1)[1].split("def _summary(", 1)[0]
    handler = body.split("except preview_probe.NotMeasured as error:", 1)[1].split(
        "raise NotMeasured", 1
    )[0]
    assert "editor.poll()" in handler
    assert "status != 0" in handler
    assert "editor exited during readiness wait" in handler


def test_probe_honors_fixture_rendering_default_and_cleans_on_setup_failure() -> None:
    """No dead rendering-method knob; setup failures stay inside cleanup."""
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "--rendering-method" not in probe
    assert "rendering_method" not in probe
    body = probe.split("def probe(", 1)[1].split("def _summary(", 1)[0]
    # Version detection and install happen inside the try/finally cleanup scope.
    assert body.index("godot_version = _godot_version(godot)") < body.index("workspace = Path(")
    assert body.index("install_exit = install_main(") > body.index("try:")


def test_probe_requires_the_post_reframe_fault_error() -> None:
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    assert "Target screenshot failed after reframing (test hook)" in probe


def test_probe_checks_live_canvas_around_success_and_rejects_placeholders() -> None:
    probe = (ROOT / "tests/probe_windowed_target_capture.py").read_text(encoding="utf-8")
    body = probe.split("def probe(", 1)[1].split("def _summary(", 1)[0]
    assert "canvas_before_success = canvas()" in body
    assert "canvas_after_success = canvas()" in body
    assert "live canvas not restored after successful capture" in body
    smoke = (ROOT / "tests/live_godot_smoke.py").read_text(encoding="utf-8")
    assert "Windowed target capture returned a placeholder image" in smoke
