"""Contract tests for the in-editor GDScript test-suite API (``test_run``).

These guard the advertised surface: the generator publishes the tool, the Godot
host discovers ``res://tests/test_*.gd`` suites, runs ``test_*`` methods on a
``McpTestSuite`` subclass, and reports discovery/load errors separately from
assertion failures. The adapter dispatch must forward ``suite`` untouched.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from dcc_mcp_godot import capability_dispatch

ROOT = Path(__file__).parents[1]
ADDON = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
CAPABILITIES = ADDON / "capabilities.gd"
SUITE_BASE = ADDON / "mcp_test_suite.gd"
ERROR_LOGGER = ADDON / "test_error_logger.gd"
TOOLS_YAML = ROOT / "src" / "dcc_mcp_godot" / "skills" / "godot-testing-qa" / "tools.yaml"
SKILL_MD = ROOT / "src" / "dcc_mcp_godot" / "skills" / "godot-testing-qa" / "SKILL.md"
EXAMPLE = ROOT / "tests" / "godot_project" / "tests" / "test_example_suite.gd"


def _body(name: str, following: str, source: str | None = None) -> str:
    text = source if source is not None else CAPABILITIES.read_text(encoding="utf-8")
    start = text.index(f"func {name}")
    end = text.index(f"func {following}", start)
    assert start < end, f"{following} does not follow {name}"
    return text[start:end]


def _tool(name: str) -> dict:
    manifest = yaml.safe_load(TOOLS_YAML.read_text(encoding="utf-8"))
    return next(t for t in manifest["tools"] if t["name"] == name)


# --- Tool contract ---------------------------------------------------------


def test_test_run_tool_is_published() -> None:
    tool = _tool("test_run")
    assert tool["input_schema"]["properties"] == {
        "suite": {"type": "string", "minLength": 1, "maxLength": 500}
    }
    assert tool["input_schema"]["additionalProperties"] is False
    assert tool["output_schema"]["required"] == [
        "success",
        "suites_run",
        "passed",
        "failed",
        "load_errors",
        "total_passed",
        "total_failed",
        "suites",
    ]
    suite_schema = tool["output_schema"]["properties"]["suites"]["items"]
    assert set(suite_schema["required"]) >= {
        "path",
        "name",
        "status",
        "passed",
        "failed",
        "tests",
        "failures",
    }
    assert set(suite_schema["properties"]["status"]["enum"]) == {
        "passed",
        "failed",
        "load_error",
    }


def test_skill_documents_the_test_suite_api() -> None:
    skill = SKILL_MD.read_text(encoding="utf-8")
    for term in ("test_run", "McpTestSuite", "test_*.gd", "load_error", "before_each"):
        assert term in skill


# --- Host contract ---------------------------------------------------------


def test_capabilities_dispatches_test_run_with_params() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    assert '"test_run": return _test_run(params)' in source
    assert "func _test_run(params: Dictionary) -> Dictionary:" in source
    assert "func _discover_test_suites()" in source
    assert "func _run_test_suite(path: String)" in source


def test_test_run_rejects_unsupported_params() -> None:
    body = _body("_test_run(", "_discover_test_suites(")
    assert '_unsupported_params(params, ["suite"])' in body
    assert "only accepts suite" in body


def test_discovery_uses_the_documented_convention() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    assert 'const TEST_ROOT := "res://tests"' in source
    assert 'const TEST_FILE_PREFIX := "test_"' in source
    discover = _body("_discover_test_suites(", "_filter_test_suites(")
    assert '_collect_files(TEST_ROOT, ["gd"])' in discover
    assert "file_name.begins_with(TEST_FILE_PREFIX)" in discover
    assert "suites.sort()" in discover


def test_suite_filter_matches_file_name_or_res_path() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    assert "const TEST_SUITES_MAX := 200" in source
    assert "const TESTS_PER_SUITE_MAX := 200" in source
    filter_body = _body("_filter_test_suites(", "_run_test_suite(")
    assert 'needle := requested.replace("\\\\", "/")' in filter_body
    assert 'needle.begins_with("res://")' in filter_body
    assert 'needle.ends_with(".gd")' in filter_body
    assert "needle.begins_with(TEST_FILE_PREFIX)" in filter_body


def test_unknown_suite_is_reported_not_silently_skipped() -> None:
    body = _body("_test_run(", "_discover_test_suites(")
    assert "if candidates.is_empty():" in body
    assert '"unknown_suite": requested' in body
    assert '"suites": []' in body
    assert "No test suite matched" in body


def test_load_errors_are_separate_from_assertion_failures() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    assert "const TEST_MAX_FAILURES := 1000" in source
    run = _body("_run_test_suite(", "_script_extends_test_suite(")
    assert 'report.status = "load_error"' in run
    assert "Script could not be loaded or instantiated" in run
    assert "Suite does not extend McpTestSuite" in run
    assert 'if report.failed > 0: report.status = "failed"' in run
    assert "if not script is Script or not script.can_instantiate()" in run
    assert "_script_extends_test_suite(script)" in run


def test_suite_hooks_and_assertion_failures_are_recorded() -> None:
    run = _body("_run_test_suite(", "_script_extends_test_suite(")
    for hook in ("before_all", "before_each", "after_each", "after_all"):
        assert f'"{hook}"' in run
    assert 'instance.call("_set_current_test", test_name)' in run
    assert 'instance.call("get_failures")' in run
    assert 'instance.call("clear_failures")' in run
    assert '"status": "passed" if usable_failures.is_empty() else "failed"' in run


def test_after_each_assertions_are_collected_for_the_current_test() -> None:
    run = _body("_run_test_suite(", "_script_extends_test_suite(")
    after_hook = 'var after_error := _safe_hook(instance, "after_each")'
    drain = 'var raw: Array = instance.call("get_failures")'
    assert after_hook in run and drain in run
    # Cleanup must finish before the drain, otherwise assertions recorded by
    # after_each() are dropped and the test is wrongly reported as passing.
    assert run.index(after_hook) < run.index(drain)


def test_after_all_assertions_are_collected_into_a_failure() -> None:
    run = _body("_run_test_suite(", "_script_extends_test_suite(")
    assert 'var after_all_error := _safe_hook(instance, "after_all")' in run
    # The assertion buffer is drained after after_all(), and the teardown
    # failures are appended to the suite report and counted as a failed test.
    assert run.index("var teardown_failures: Array[Dictionary] = []") < run.index(
        'var after_all_error := _safe_hook(instance, "after_all")'
    )
    assert run.index('var after_all_error := _safe_hook(instance, "after_all")') < run.index(
        '"name": "after_all", "status": "failed", "failures": teardown_failures'
    )
    assert '"name": "after_all"' in run
    assert "report.failed += 1" in run


def test_runtime_errors_are_captured_and_reported_as_failures() -> None:
    run = _body("_run_test_suite(", "_script_extends_test_suite(")
    assert "OS.add_logger(error_logger)" in run
    assert "OS.remove_logger(error_logger)" in run
    assert '"assertion": "runtime_error"' in run
    assert "GDScript runtime error aborted the test" in run
    # The error buffer is cleared before every hook/test and drained after, so
    # one aborted method cannot contaminate the next test's result.
    assert run.index("_clear_test_errors(error_logger)") < run.index(
        "_drain_test_errors(error_logger)"
    )


def test_error_logger_is_version_gated() -> None:
    body = _body("_new_test_error_logger(", "_clear_test_errors(")
    assert 'ClassDB.class_exists("Logger")' in body
    assert "res://addons/dcc_mcp_godot/test_error_logger.gd" in body
    assert "if types != expected: return null" in body


def test_counts_cover_suites_and_individual_tests() -> None:
    body = _body("_test_run(", "_discover_test_suites(")
    for key in (
        '"suites_run": suites.size()',
        '"passed": passed_suites',
        '"failed": failed_suites',
        '"load_errors": load_errors',
        '"total_passed": total_passed',
        '"total_failed": total_failed',
    ):
        assert key in body
    assert 'str(report.status) == "load_error"' in body
    assert "total_passed += int(report.passed)" in body
    assert "total_failed += int(report.failed)" in body


# --- Base class contract ---------------------------------------------------


def test_base_class_provides_assertions_and_lifecycle_hooks() -> None:
    source = SUITE_BASE.read_text(encoding="utf-8")
    assert "class_name McpTestSuite" in source
    assert "extends RefCounted" in source
    for name in (
        "before_all",
        "before_each",
        "after_each",
        "after_all",
        "assert_true",
        "assert_false",
        "assert_equal",
        "assert_not_equal",
        "assert_null",
        "assert_not_null",
        "assert_between",
        "get_failures",
        "clear_failures",
        "_set_current_test",
    ):
        assert f"func {name}(" in source
    # Assertions record failures instead of aborting the run.
    assert "_failures.append" in source
    assert "MAX_FAILURES" in source


def test_error_logger_captures_gdscript_errors() -> None:
    source = ERROR_LOGGER.read_text(encoding="utf-8")
    assert "extends Logger" in source
    assert "func _log_error(" in source
    assert "func _log_message(" in source
    assert "func drain_errors()" in source
    assert "func clear_errors()" in source


def test_example_suite_extends_the_base_class() -> None:
    source = EXAMPLE.read_text(encoding="utf-8")
    assert "@tool" in source
    assert 'extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"' in source
    assert "func test_arithmetic()" in source
    assert "func test_intentional_failure()" in source
    assert "assert_equal(1, 2" in source


def test_documentation_requires_tool_annotation() -> None:
    docs = (ROOT / "docs" / "test-suite-api.md").read_text(encoding="utf-8")
    assert "@tool" in docs
    assert "load_error" in docs


# --- Adapter dispatch ------------------------------------------------------


def test_dispatch_forwards_suite_filter_untouched(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def call_host(method: str, params: dict, **_: object) -> dict:
        calls.append((method, params))
        return {"suites_run": 0}

    monkeypatch.setattr(capability_dispatch, "call_host", call_host)
    capability_dispatch.dispatch("test_run", {"suite": "test_player"})
    assert calls == [("capability.test_run", {"suite": "test_player"})]


def test_unknown_suite_message_does_not_break_the_response(monkeypatch) -> None:
    # The Godot host returns both ``unknown_suite`` and ``message`` keys.
    # ``skill_success`` reserves ``message`` positionally, so forwarding the
    # result with ``**result`` used to raise TypeError and hid unknown_suite.
    def call_host(method: str, params: dict, **_: object) -> dict:
        return {
            "suites_run": 0,
            "passed": 0,
            "failed": 0,
            "load_errors": 0,
            "total_passed": 0,
            "total_failed": 0,
            "suites": [],
            "unknown_suite": "no_such",
            "message": "No test suite matched: no_such",
        }

    monkeypatch.setattr(capability_dispatch, "call_host", call_host)
    result = capability_dispatch.dispatch("test_run", {"suite": "no_such"})
    assert result["success"] is True
    context = result["context"]
    assert context["unknown_suite"] == "no_such"
    assert context["suites"] == []
    assert "No test suite matched: no_such" in result["message"]
