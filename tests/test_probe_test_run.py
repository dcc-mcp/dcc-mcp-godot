"""Offline guards for the real-editor test_run probe fixtures and checks."""

from __future__ import annotations

from pathlib import Path

import probe_test_run

ROOT = Path(__file__).parents[1]


def test_probe_suites_cover_the_five_reviewed_paths() -> None:
    # The @tool suite proves the documented annotation works in the editor.
    assert probe_test_run.TOOL_SUITE.startswith("@tool\n")
    assert "func test_pass()" in probe_test_run.TOOL_SUITE
    assert "func test_fail()" in probe_test_run.TOOL_SUITE
    # The cleanup suite records its only assertion in after_each(), the case
    # that used to be collected too early and reported as passing.
    cleanup = probe_test_run.CLEANUP_SUITE
    assert cleanup.startswith("@tool\n")
    assert "func after_each()" in cleanup
    assert 'assert_true(false, "cleanup assertion")' in cleanup
    assert cleanup.index("func after_each()") < cleanup.index("func test_only_pass_in_body()")
    # The no-tool suite is deliberately unannotated to load as load_error.
    assert not probe_test_run.NO_TOOL_SUITE.startswith("@tool")
    # Both new suites use the exact reproduction steps from the review evidence.
    runtime = probe_test_run.RUNTIME_ERROR_SUITE
    assert runtime.startswith("@tool\n")
    assert "var index := values.size()" in runtime
    assert "assert_equal(values[index], 1)" in runtime
    after_all = probe_test_run.AFTER_ALL_SUITE
    assert after_all.startswith("@tool\n")
    assert "func after_all()" in after_all
    assert 'assert_true(false, "review teardown failure")' in after_all


def test_probe_checks_the_documented_paths() -> None:
    source = (ROOT / "tests" / "probe_test_run.py").read_text(encoding="utf-8")
    for label in (
        "single suite matched by file name",
        "unannotated suite counted as load_error",
        "cleanup assertion makes the test fail",
        "runtime error is counted as a failed test",
        "runtime error failure detail retained",
        "after_all assertion is counted as a failure",
        "after_all assertion detail retained",
        "unknown_suite field reaches the client",
        "unknown suite keeps a valid success envelope",
    ):
        assert f'"{label}"' in source


def test_ci_invokes_the_probe() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "tests/probe_test_run.py" in workflow
