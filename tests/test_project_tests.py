"""Host-free contracts for the headless GUT/gdUnit4 test runner.

No live Godot process is required: the child runner is injected so parsing,
bounds and error semantics are exercised deterministically.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from dcc_mcp_godot.project_tests import (
    MAX_LOG_BYTES,
    TRUNCATION_MARKER,
    ProjectTestError,
    _bounded_log,
    _find_report,
    _read_log_tail,
    build_command,
    detect_framework,
    framework_installed,
    parse_junit,
    run_project_tests,
    validate_request,
)

GUT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="GutTests" failures="2" tests="3">
  <testsuite name="res://test/test_math.gd" tests="3" failures="2" skipped="0">
    <testcase name="test_add" assertions="1" status="pass" classname="res://test/test_math.gd"></testcase>
    <testcase name="test_subtract" assertions="2" status="fail" classname="res://test/test_math.gd">
      <failure message="failed">Expected 1 but was 2 at res://test/test_math.gd:12</failure>
    </testcase>
    <testcase name="test_divide" assertions="1" status="fail" classname="res://test/test_math.gd">
      <failure message="failed">Division by zero</failure>
    </testcase>
  </testsuite>
</testsuites>
"""

GUT_XML_PASS = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="GutTests" failures="0" tests="1">
  <testsuite name="res://test/test_ok.gd" tests="1" failures="0" skipped="0">
    <testcase name="test_ok" assertions="1" status="pass" classname="res://test/test_ok.gd"></testcase>
  </testsuite>
</testsuites>
"""

# gdUnit4 v6.2.3 root summary carries tests/failures/skipped but no errors attr.
GDUNIT_XML = """<?xml version="1.0" encoding="UTF-8" ?>
<testsuites id="x" name="report_1" tests="2" failures="1" skipped="0" flaky="0" time="0.5">
  <testsuite id="0" name="res://test/test_math.gd" tests="2" failures="1"
             errors="0" skipped="0" flaky="0">
    <testcase name="test_add" classname="res://test/test_math.gd" time="0.001"></testcase>
    <testcase name="test_subtract" classname="res://test/test_math.gd" time="0.002">
      <failure message="FAILED: res://test/test_math.gd:12" type="FAILURE"
      >expected 1 but was 2</failure>
    </testcase>
  </testsuite>
</testsuites>
"""


def _make_project(tmp_path: Path, framework="gut", *, both=False) -> dict[str, str]:
    project = tmp_path / "project"
    (project / "test").mkdir(parents=True)
    (project / "test" / "test_math.gd").write_text("extends GutTest\n", encoding="utf-8")
    if framework == "gdunit4" or both:
        marker = project / "addons" / "gdUnit4" / "bin" / "GdUnitCmdTool.gd"
    else:
        marker = project / "addons" / "gut" / "gut_cmdln.gd"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")
    if both:
        gut = project / "addons" / "gut" / "gut_cmdln.gd"
        gut.parent.mkdir(parents=True, exist_ok=True)
        gut.write_text("", encoding="utf-8")
    executable = tmp_path / "godot"
    executable.write_text("", encoding="utf-8")
    return {
        "project_path": str(project),
        "executable": str(executable),
        "engine_version": "4.7.2.stable",
    }


def _run_writing(xml: str, exit_code: int = 0, *, log: str = "ok\n", framework="gut"):
    def fake(command, **kwargs):
        # GUT writes the configured file; gdUnit4 writes into report_1/results.xml.
        target = None
        for index, arg in enumerate(command):
            if arg.startswith("-gjunit_xml_file="):
                target = Path(arg.split("=", 1)[1])
            elif arg == "--report-directory" and index + 1 < len(command):
                target = Path(command[index + 1]) / "report_1" / "results.xml"
        if target is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(xml, encoding="utf-8")
        # The adapter redirects the child's combined output to a file sink so a
        # pathological runner never accumulates in adapter memory; emulate that.
        sink = kwargs.get("stdout")
        if sink is not None and hasattr(sink, "write"):
            sink.write(log if isinstance(log, bytes) else log.encode("utf-8"))
        return subprocess.CompletedProcess(command, exit_code)

    return fake


# --- request validation ---------------------------------------------------


def test_validate_request_defaults():
    result = validate_request({"project_path": "res://"})
    assert result["project_relative"] == ""
    assert result["framework"] == "auto"
    assert result["test_paths"] == []
    assert result["timeout_seconds"] == 120


def test_validate_request_accepts_plain_relative_project_path():
    # The acceptance contract allows both res:// and plain project-relative
    # paths for project_path; both normalize to the same relative form.
    result = validate_request({"project_path": "nested/project"})
    assert result["project_relative"] == "nested/project"
    assert validate_request({"project_path": "res://nested/project"})["project_relative"] == (
        "nested/project"
    )


def test_validate_request_rejects_bad_paths_and_params():
    with pytest.raises(ProjectTestError, match="traversal"):
        validate_request({"project_path": "res://../secret"})
    with pytest.raises(ProjectTestError, match="project-relative"):
        validate_request({"project_path": "/abs/path"})
    with pytest.raises(ProjectTestError, match="test_paths"):
        validate_request({"test_paths": "res://test.gd"})
    with pytest.raises(ProjectTestError, match="res://"):
        validate_request({"test_paths": ["test.gd"]})
    with pytest.raises(ProjectTestError, match="Unknown"):
        validate_request({"bogus": 1})
    with pytest.raises(ProjectTestError, match="framework"):
        validate_request({"framework": "pytest"})
    with pytest.raises(ProjectTestError, match="timeout_seconds"):
        validate_request({"timeout_seconds": 1})


def test_detect_framework_prefers_gut(tmp_path):
    context = _make_project(tmp_path)
    assert detect_framework(Path(context["project_path"])) == "gut"


def test_detect_framework_none(tmp_path):
    project = tmp_path / "empty"
    project.mkdir()
    assert detect_framework(project) is None


def test_framework_installed_checks_each_framework_independently(tmp_path):
    # In a dual-framework project auto-detection still prefers GUT, but an
    # explicit gdunit4 choice must recognize its own installed addon.
    context = _make_project(tmp_path, both=True)
    project = Path(context["project_path"])
    assert detect_framework(project) == "gut"
    assert framework_installed(project, "gdunit4") is True
    assert framework_installed(project, "gut") is True
    gdunit = _make_project(tmp_path / "only-gdunit", framework="gdunit4")
    assert framework_installed(Path(gdunit["project_path"]), "gdunit4") is True
    assert framework_installed(Path(gdunit["project_path"]), "gut") is False


def test_build_command_contains_headless_and_bounded_flags(tmp_path):
    context = _make_project(tmp_path)
    junit = tmp_path / "results.xml"
    command = build_command(
        executable=context["executable"],
        project=Path(context["project_path"]),
        framework="gut",
        test_paths=["res://test/test_math.gd"],
        junit_path=junit,
    )
    assert "--headless" in command
    assert "-gexit" in command
    assert "-gtest=res://test/test_math.gd" in command
    assert "-gjunit_xml_file=" + str(junit) in command
    command_all = build_command(
        executable=context["executable"],
        project=Path(context["project_path"]),
        framework="gut",
        test_paths=[],
        junit_path=junit,
    )
    assert "-gdir=res://" in command_all
    assert "-ginclude_subdirs" in command_all


def test_build_gdunit4_command_uses_upstream_flags(tmp_path):
    context = _make_project(tmp_path, framework="gdunit4")
    junit = tmp_path / "results.xml"
    command = build_command(
        executable=context["executable"],
        project=Path(context["project_path"]),
        framework="gdunit4",
        test_paths=["res://test/test_math.gd", "res://test/test_extra.gd"],
        junit_path=junit,
    )
    # v6.2.3 uses --add / --report-directory / --ignoreHeadlessMode; the old
    # --report and --test= flags are not accepted by the upstream CLI.
    assert "--report" not in command
    assert not any(arg.startswith("--test=") for arg in command)
    assert command[command.index("--report-directory") + 1] == junit.parent.as_posix()
    assert command[command.index("--report-count") + 1] == "1"
    assert "--ignoreHeadlessMode" in command
    assert command.count("--add") == 2
    assert "res://test/test_math.gd" in command
    assert "res://test/test_extra.gd" in command
    command_all = build_command(
        executable=context["executable"],
        project=Path(context["project_path"]),
        framework="gdunit4",
        test_paths=[],
        junit_path=junit,
    )
    assert command_all[command_all.index("--add") + 1] == "res://"


# --- JUnit parsing and log bounds -----------------------------------------


def test_parse_junit_counts_and_failed_assertions(tmp_path):
    report = tmp_path / "results.xml"
    report.write_text(GUT_XML, encoding="utf-8")
    summary = parse_junit(report)
    assert summary["total"] == 3
    assert summary["passed"] == 1
    assert summary["failed"] == 2
    assert len(summary["failures"]) == 2
    assert summary["failures"][0]["name"] == "test_subtract"
    assert "Expected 1 but was 2" in summary["failures"][0]["message"]


def test_parse_gdunit4_junit_report(tmp_path):
    report = tmp_path / "report_1" / "results.xml"
    report.parent.mkdir()
    report.write_text(GDUNIT_XML, encoding="utf-8")
    summary = parse_junit(report)
    assert summary["total"] == 2
    assert summary["passed"] == 1
    assert summary["failed"] == 1
    assert summary["failures"][0]["name"] == "test_subtract"
    assert "expected 1 but was 2" in summary["failures"][0]["message"]


def test_parse_junit_missing_report(tmp_path):
    with pytest.raises(ProjectTestError, match="no JUnit"):
        parse_junit(tmp_path / "missing.xml")


def test_find_report_locates_gdunit4_subdirectory(tmp_path):
    report = tmp_path / "report_3" / "results.xml"
    report.parent.mkdir()
    report.write_text(GDUNIT_XML, encoding="utf-8")
    junit = tmp_path / "results.xml"
    assert _find_report(junit, "gdunit4") == report


def test_bounded_log_keeps_tail_within_budget():
    log, truncated = _bounded_log("A" * (MAX_LOG_BYTES + 100))
    assert truncated
    assert log.startswith(TRUNCATION_MARKER)
    assert len(log.encode("utf-8")) <= MAX_LOG_BYTES  # marker counted in budget
    short, flag = _bounded_log("hello")
    assert short == "hello" and not flag


def test_bounded_log_non_utf8_stays_within_budget():
    # Invalid bytes decode to U+FFFD, which re-encodes to three bytes; bounding
    # the raw byte count alone would blow past the limit.
    text = "\udcff" * (MAX_LOG_BYTES + 100)
    log, truncated = _bounded_log(text)
    assert truncated
    assert log.startswith(TRUNCATION_MARKER)
    assert len(log.encode("utf-8", errors="replace")) <= MAX_LOG_BYTES


def test_read_log_tail_non_utf8_stays_within_budget(tmp_path):
    # Reproduces the reviewer case: a non-UTF-8 log just over 32 KiB previously
    # returned ~96 KiB after replacement-character expansion.
    path = tmp_path / "console.log"
    path.write_bytes(b"\xff" * (MAX_LOG_BYTES + 1))
    log, truncated = _read_log_tail(path, MAX_LOG_BYTES)
    assert truncated
    assert log.startswith(TRUNCATION_MARKER)
    assert len(log.encode("utf-8", errors="replace")) <= MAX_LOG_BYTES


def test_read_log_tail_small_file_untouched(tmp_path):
    path = tmp_path / "console.log"
    path.write_bytes(b"hello\n")
    log, truncated = _read_log_tail(path, MAX_LOG_BYTES)
    assert log == "hello\n"
    assert truncated is False


# --- full run semantics ----------------------------------------------------


def test_run_reports_failed_assertions(tmp_path):
    context = _make_project(tmp_path)
    result = run_project_tests(
        {"project_path": "res://", "framework": "gut"},
        context,
        run=_run_writing(GUT_XML),
    )
    assert result["framework"] == "gut"
    assert result["total"] == 3
    assert result["failed"] == 2
    assert result["passed"] == 1
    assert [f["name"] for f in result["failures"]] == ["test_subtract", "test_divide"]
    assert result["success"] is False


def test_run_reports_pass(tmp_path):
    context = _make_project(tmp_path)
    result = run_project_tests(
        {"project_path": "res://", "test_paths": ["res://test/test_math.gd"]},
        context,
        run=_run_writing(GUT_XML_PASS),
    )
    assert result["success"] is True
    assert result["failed"] == 0
    assert result["total"] == 1


def test_run_explicit_gdunit4_in_dual_framework_project(tmp_path):
    context = _make_project(tmp_path, both=True)
    result = run_project_tests(
        {"project_path": "res://", "framework": "gdunit4"},
        context,
        run=_run_writing(GDUNIT_XML, framework="gdunit4"),
    )
    assert result["framework"] == "gdunit4"
    assert result["success"] is False
    assert result["failed"] == 1
    assert [f["name"] for f in result["failures"]] == ["test_subtract"]


def test_run_accepts_plain_relative_project_path(tmp_path):
    # The host context stays at the root; a plain project_path is resolved
    # relative to it, exactly like a res://-prefixed one.
    context = _make_project(tmp_path)
    nested = Path(context["project_path"]) / "nested"
    (nested / "addons" / "gut").mkdir(parents=True)
    (nested / "addons" / "gut" / "gut_cmdln.gd").write_text("", encoding="utf-8")
    result = run_project_tests(
        {"project_path": "nested"},
        context,
        run=_run_writing(GUT_XML_PASS),
    )
    assert result["project_path"] == "res://nested"
    assert result["success"] is True


def test_run_bounds_console_log(tmp_path):
    context = _make_project(tmp_path)
    huge = "x" * (MAX_LOG_BYTES + 500)
    result = run_project_tests(
        {"project_path": "res://"}, context, run=_run_writing(GUT_XML_PASS, log=huge)
    )
    assert result["log_truncated"] is True
    assert result["log"].startswith(TRUNCATION_MARKER)
    assert len(result["log"].encode("utf-8")) <= MAX_LOG_BYTES


def test_run_bounds_non_utf8_console_log(tmp_path):
    context = _make_project(tmp_path)
    huge = b"\xff" * (MAX_LOG_BYTES + 500)
    result = run_project_tests(
        {"project_path": "res://"}, context, run=_run_writing(GUT_XML_PASS, log=huge)
    )
    assert result["log_truncated"] is True
    assert result["log"].startswith(TRUNCATION_MARKER)
    assert len(result["log"].encode("utf-8", errors="replace")) <= MAX_LOG_BYTES


def test_run_rejects_missing_framework(tmp_path):
    context = _make_project(tmp_path)
    project = Path(context["project_path"])
    for child in project.joinpath("addons", "gut").iterdir():
        child.unlink()
    with pytest.raises(ProjectTestError, match="No supported unit-test framework"):
        run_project_tests({"project_path": "res://"}, context, run=Mock())


def test_run_rejects_wrong_explicit_framework(tmp_path):
    context = _make_project(tmp_path, framework="gdunit4")
    with pytest.raises(ProjectTestError, match="not installed"):
        run_project_tests({"framework": "gut"}, context, run=Mock())


def test_run_rejects_missing_test_file(tmp_path):
    context = _make_project(tmp_path)
    with pytest.raises(ProjectTestError, match="does not exist"):
        run_project_tests({"test_paths": ["res://test/missing.gd"]}, context, run=Mock())


def test_run_rejects_timeout(tmp_path):
    context = _make_project(tmp_path)

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    with pytest.raises(ProjectTestError, match="timed out"):
        run_project_tests({"project_path": "res://"}, context, run=slow)


def test_run_reports_nonzero_bootstrap_without_report(tmp_path):
    context = _make_project(tmp_path)
    with pytest.raises(ProjectTestError, match="no JUnit XML"):
        run_project_tests(
            {"project_path": "res://"},
            context,
            run=_run_writing("", exit_code=1, log="SCRIPT ERROR"),
        )


def test_run_host_error_is_explicit(tmp_path):
    with pytest.raises(ProjectTestError, match="rejected"):
        run_project_tests(
            {"project_path": "res://"}, {"error": "scan active", "executable": "x"}, run=Mock()
        )
