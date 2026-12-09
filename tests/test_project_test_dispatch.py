"""Dispatch contracts for the headless project test tool."""

from unittest.mock import Mock

from dcc_mcp_godot import capability_dispatch as dispatch
from dcc_mcp_godot.project_tests import ProjectTestError


def test_dispatch_obtains_native_context_first(monkeypatch):
    host = Mock(return_value={"project_path": "/fixture", "executable": "/godot"})
    runner = Mock(return_value={"message": "ok", "failed": 0, "total": 1})
    monkeypatch.setattr(dispatch, "call_host", host)
    monkeypatch.setattr(dispatch, "run_project_tests", runner)
    result = dispatch.dispatch("godot_testing_qa__run_project_tests", {"framework": "gut"})
    host.assert_called_once_with("capability.get_project_test_context", {})
    runner.assert_called_once_with(
        {"framework": "gut"}, {"project_path": "/fixture", "executable": "/godot"}
    )
    assert result["success"] is True
    assert result["context"]["failed"] == 0


def test_dispatch_returns_structured_error(monkeypatch):
    host = Mock(return_value={})
    monkeypatch.setattr(dispatch, "call_host", host)
    monkeypatch.setattr(
        dispatch,
        "run_project_tests",
        Mock(side_effect=ProjectTestError("No supported unit-test framework is installed")),
    )
    result = dispatch.dispatch("run_project_tests", {"framework": "gut"})
    assert result["success"] is False
    assert result["error"] == "project_test_invalid_request"
    assert "No supported unit-test framework" in result["message"]
