"""Contracts for the Godot C#/.NET script toolset.

These guard the three layers that must stay in sync for the C# capability:
the generator catalog that publishes the tools, the host GDScript handlers,
and the adapter-side bounded ``dotnet build`` compile check. The compile check
must never report a failed or unavailable build as valid.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml

from dcc_mcp_godot import capability_dispatch, csharp

ROOT = Path(__file__).parents[1]
CAPABILITIES = (
    ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "capabilities.gd"
)
SKILL = ROOT / "src" / "dcc_mcp_godot" / "skills" / "godot-csharp"
GENERATOR_PATH = ROOT / "tools" / "generate_capability_skills.py"
GENERATOR_SPEC = importlib.util.spec_from_file_location(
    "dcc_mcp_godot_generator_csharp_contract", GENERATOR_PATH
)
assert GENERATOR_SPEC is not None and GENERATOR_SPEC.loader is not None
GENERATOR = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR)

CSHARP_TOOLS = (
    "list_csharp_scripts",
    "read_csharp_script",
    "create_csharp_script",
    "edit_csharp_script",
    "attach_csharp_script",
    "validate_csharp_script",
)


# --------------------------------------------------------------------------
# Generator / manifest / host wiring
# --------------------------------------------------------------------------


def test_generator_catalog_publishes_csharp_tools() -> None:
    catalog = dict(GENERATOR.CATEGORIES["csharp"])
    assert set(catalog) == set(CSHARP_TOOLS)


def test_manifest_declares_safety_and_wiring() -> None:
    tools = yaml.safe_load((SKILL / "tools.yaml").read_text(encoding="utf-8"))["tools"]
    by_name = {tool["name"]: tool for tool in tools}
    assert set(by_name) == set(CSHARP_TOOLS)
    for name in CSHARP_TOOLS:
        tool = by_name[name]
        assert tool["source_file"] == "scripts/dispatch.py"
        assert tool["execution"] == "sync"
        assert tool["affinity"] == "main"
        assert tool["read_only"] is (name in {"list_csharp_scripts", "read_csharp_script"})
        assert tool["destructive"] is (name == "edit_csharp_script")
    assert (SKILL / "scripts" / "dispatch.py").is_file()


def test_host_wires_dispatch_and_defines_handlers() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    for name in CSHARP_TOOLS:
        if name == "validate_csharp_script":
            continue  # compile-check is owned by the adapter, not the host
        assert f'"{name}": return ' in source, f"{name} missing from host dispatch"
    assert '"get_csharp_build_context": return _get_csharp_build_context()' in source
    for handler in (
        "_list_csharp_scripts",
        "_create_csharp_script",
        "_attach_csharp_script",
        "_get_csharp_build_context",
    ):
        assert f"func {handler}(" in source


def test_csharp_paths_stay_confined() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    for handler in ("_create_csharp_script", "_attach_csharp_script"):
        start = source.index(f"func {handler}(")
        body = source[start : source.index("\nfunc ", start + 1)]
        assert "_validated_path(" in body or "_existing_path(" in body
    assert '"read_csharp_script": return _read_text(params, ["cs"])' in source
    assert '"edit_csharp_script": return _edit_text(params, ["cs"])' in source


# --------------------------------------------------------------------------
# Adapter request validation
# --------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    csproj = tmp_path / "Game.csproj"
    csproj.write_text('<Project Sdk="Microsoft.NET.Sdk" />\n', encoding="utf-8")
    return tmp_path, {"project_path": str(tmp_path), "csproj": "Game.csproj"}


def test_validate_request_normalizes(project) -> None:
    _, params = project
    result = csharp.validate_request(params)
    assert result["csproj"] == "Game.csproj"
    assert result["timeout_seconds"] == csharp.DEFAULT_TIMEOUT_SECONDS


def test_validate_request_rejects_unknown_params(project) -> None:
    _, params = project
    with pytest.raises(csharp.CSharpBuildError, match="Unknown"):
        csharp.validate_request({**params, "command": "rm -rf /"})


@pytest.mark.parametrize("csproj", ["../Game.csproj", "/abs/Game.csproj", "Game.cs", "a:b.csproj"])
def test_validate_request_rejects_unsafe_csproj(project, csproj: str) -> None:
    tmp_path, params = project
    with pytest.raises(csharp.CSharpBuildError):
        csharp.validate_request({**params, "csproj": csproj})


def test_validate_request_rejects_out_of_project_csproj(project, tmp_path) -> None:
    _, params = project
    outside = tmp_path.parent / "Outside.csproj"
    outside.write_text("<Project />\n", encoding="utf-8")
    try:
        with pytest.raises(csharp.CSharpBuildError):
            csharp.validate_request({**params, "csproj": "../Outside.csproj"})
    finally:
        outside.unlink(missing_ok=True)


def test_validate_request_rejects_bad_timeout(project) -> None:
    _, params = project
    with pytest.raises(csharp.CSharpBuildError, match="timeout_seconds"):
        csharp.validate_request({**params, "timeout_seconds": 9999})


# --------------------------------------------------------------------------
# Diagnostic parsing
# --------------------------------------------------------------------------


def test_parse_diagnostics_splits_errors_and_warnings(project) -> None:
    root, _ = project
    log = "\n".join(
        [
            "Game.cs(10,5): error CS0103: The name 'foo' does not exist",
            "Game.cs(20,2): warning CS0168: The variable 'x' is declared but never used",
            "Build FAILED.",
        ]
    )
    result = csharp.parse_diagnostics(log, root)
    assert len(result["errors"]) == 1
    assert result["errors"][0]["code"] == "CS0103"
    assert result["errors"][0]["line"] == 10
    assert result["errors"][0]["column"] == 5
    assert result["errors"][0]["severity"] == "error"
    assert len(result["warnings"]) == 1
    assert result["warnings"][0]["code"] == "CS0168"


def test_parse_diagnostics_deduplicates(project) -> None:
    root, _ = project
    line = "Game.cs(1,1): error CS0246: Type not found"
    result = csharp.parse_diagnostics("\n".join([line, line]), root)
    assert len(result["errors"]) == 1


def test_parse_diagnostics_converts_absolute_paths(project) -> None:
    root, _ = project
    log = f"{root / 'Game.cs'}(3,7): error CS1002: ; expected"
    result = csharp.parse_diagnostics(log, root)
    assert result["errors"][0]["file"] == "res://Game.cs"
    assert result["errors"][0]["line"] == 3


# --------------------------------------------------------------------------
# Build result behavior
# --------------------------------------------------------------------------


def _context(project: Path) -> dict[str, str]:
    return {"project_path": str(project)}


def test_failed_build_is_never_valid(project) -> None:
    tmp_path, params = project
    completed = subprocess.CompletedProcess([], 1, "Game.cs(1,1): error CS1002: expected\n", "")
    result = csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=lambda *a, **k: completed,
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] != "ok"
    assert result["exit_code"] == 1
    assert result["error_count"] >= 1


def test_successful_build_with_warnings_is_valid(project) -> None:
    tmp_path, params = project
    completed = subprocess.CompletedProcess([], 0, "Game.cs(2,1): warning CS0168: unused\n", "")
    result = csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=lambda *a, **k: completed,
        which=lambda name: "dotnet",
    )
    assert result["valid"] is True
    assert result["status"] == "ok"
    assert result["warning_count"] == 1
    assert result["error_count"] == 0


def test_zero_exit_with_error_diagnostic_is_invalid(project) -> None:
    tmp_path, params = project
    completed = subprocess.CompletedProcess([], 0, "Game.cs(1,1): error CS0103: missing\n", "")
    result = csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=lambda *a, **k: completed,
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] == "compile_errors"


def test_dotnet_unavailable_is_reported_invalid(project) -> None:
    tmp_path, params = project
    result = csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=lambda *a, **k: pytest.fail("run should not be called"),
        which=lambda name: None,
    )
    assert result["valid"] is False
    assert result["status"] == "dotnet_unavailable"


def test_timeout_is_reported_invalid(project) -> None:
    tmp_path, params = project

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 1))

    result = csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=raise_timeout,
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] == "timeout"


def test_context_must_match_connected_project(project) -> None:
    tmp_path, params = project
    with tempfile.TemporaryDirectory() as other:
        with pytest.raises(csharp.CSharpBuildError, match="does not match"):
            csharp.run_csharp_build(
                params,
                {"project_path": other},
                run=lambda *a, **k: pytest.fail("run should not be called"),
                which=lambda name: "dotnet",
            )


def test_command_contains_no_caller_arguments(project) -> None:
    tmp_path, params = project
    captured: dict[str, object] = {}

    def capture(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, "", "")

    csharp.run_csharp_build(
        params,
        _context(tmp_path),
        run=capture,
        which=lambda name: "dotnet",
    )
    command = captured["command"]
    assert command[1] == "build"
    assert command[2].endswith("Game.csproj")
    assert "rm" not in command


# --------------------------------------------------------------------------
# Dispatcher wiring
# --------------------------------------------------------------------------


def test_dispatch_validate_csharp_script(monkeypatch, project) -> None:
    tmp_path, params = project
    calls: list[tuple[str, object]] = []

    def call_host(method, call_params, **_):
        calls.append((method, call_params))
        return _context(tmp_path)

    monkeypatch.setattr(capability_dispatch, "call_host", call_host)

    def fake_run(params_inner, context, **_):
        assert context == _context(tmp_path)
        return {
            "valid": True,
            "status": "ok",
            "message": "C# build succeeded",
            "errors": [],
            "warnings": [],
        }

    monkeypatch.setattr(capability_dispatch, "run_csharp_build", fake_run)
    result = capability_dispatch.dispatch("validate_csharp_script", params)
    assert result["context"]["status"] == "ok"
    assert result["context"]["valid"] is True
    assert calls[0][0] == "capability.get_csharp_build_context"


def test_dispatch_reports_build_request_error(monkeypatch) -> None:
    # The dispatcher delegates request validation to run_csharp_build; a
    # CSharpBuildError from that layer must become a structured skill error.
    monkeypatch.setattr(capability_dispatch, "call_host", lambda *a, **k: {"project_path": "x"})

    def raise_error(*args, **kwargs):
        raise csharp.CSharpBuildError("csproj must be inside the connected project")

    monkeypatch.setattr(capability_dispatch, "run_csharp_build", raise_error)
    result = capability_dispatch.dispatch("validate_csharp_script", {"csproj": "../bad.csproj"})
    assert result["success"] is False
    assert result["error"] == "csharp_invalid_request"


# --------------------------------------------------------------------------
# Real toolchain smoke (skipped when the SDK is not installed)
# --------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("dotnet") is None, reason="dotnet SDK not on PATH")
def test_real_dotnet_build_distinguishes_valid_and_broken_sources(tmp_path: Path) -> None:
    """A real build reports structured diagnostics and never silently passes."""
    (tmp_path / "Game.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (tmp_path / "Good.cs").write_text(
        "namespace Demo { public class Good { public int Value(){ return 1; } } }",
        encoding="utf-8",
    )
    params = {"project_path": str(tmp_path), "csproj": "Game.csproj", "timeout_seconds": 180}
    context = {"project_path": str(tmp_path)}

    good = csharp.run_csharp_build(params, context)
    assert good["valid"] is True, good

    (tmp_path / "Bad.cs").write_text(
        "namespace Demo { public class Bad { public int Broken(){ return nope; } } }",
        encoding="utf-8",
    )
    bad = csharp.run_csharp_build(params, context)
    assert bad["valid"] is False
    assert bad["error_count"] >= 1
    assert any(item["code"].startswith("CS") for item in bad["errors"])
