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
    ProjectTestError,
    _bounded_log,
    build_command,
    detect_framework,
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


def _make_project(tmp_path: Path, framework="gut") -> dict[str, str]:
    project = tmp_path / "project"
    (project / "test").mkdir(parents=True)
    (project / "test" / "test_math.gd").write_text("extends GutTest\n", encoding="utf-8")
    if framework == "gdunit4":
        marker = project / "addons" / "gdUnit4" / "bin" / "GdUnitCmdTool.gd"
    else:
        marker = project / "addons" / "gut" / "gut_cmdln.gd"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")
    executable = tmp_path / "godot"
    executable.write_text("", encoding="utf-8")
    return {
        "project_path": str(project),
        "executable": str(executable),
        "engine_version": "4.7.2.stable",
    }


def _run_writing(xml: str, exit_code: int = 0, *, log: str = "ok\n"):
    def fake(command, **kwargs):
        # The JUnit path is the -gjunit_xml_file= argument (GUT) or the value
        # after --report (gdUnit4).
        target = None
        for index, arg in enumerate(command):
            if arg.startswith("-gjunit_xml_file="):
                target = Path(arg.split("=", 1)[1])
            elif arg == "--report" and index + 1 < len(command):
                target = Path(command[index + 1])
        if target is not None:
            target.write_text(xml, encoding="utf-8")
        return subprocess.CompletedProcess(command, exit_code, stdout=log)

    return fake


# --- request validation ---------------------------------------------------


def test_validate_request_defaults():
    result = validate_request({"project_path": "res://"})
    assert result["project_relative"] == ""
    assert result["framework"] == "auto"
    assert result["test_paths"] == []
    assert result["timeout_seconds"] == 120


def test_validate_request_rejects_bad_paths_and_params():
    with pytest.raises(ProjectTestError, match="traversal"):
        validate_request({"project_path": "res://../secret"})
    with pytest.raises(ProjectTestError, match="res://"):
        validate_request({"project_path": "/abs/path"})
    with pytest.raises(ProjectTestError, match="test_paths"):
        validate_request({"test_paths": "res://test.gd"})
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


def test_parse_junit_missing_report(tmp_path):
    with pytest.raises(ProjectTestError, match="no JUnit"):
        parse_junit(tmp_path / "missing.xml")


def test_bounded_log_keeps_tail():
    log, truncated = _bounded_log("A" * (MAX_LOG_BYTES + 100))
    assert truncated
    assert len(log.encode("utf-8")) > MAX_LOG_BYTES  # marker + tail
    assert "truncated" in log
    short, flag = _bounded_log("hello")
    assert short == "hello" and not flag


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


def test_run_bounds_console_log(tmp_path):
    context = _make_project(tmp_path)
    huge = "x" * (MAX_LOG_BYTES + 500)
    result = run_project_tests(
        {"project_path": "res://"}, context, run=_run_writing(GUT_XML_PASS, log=huge)
    )
    assert result["log_truncated"] is True
    assert len(result["log"].encode("utf-8")) < MAX_LOG_BYTES + 200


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
