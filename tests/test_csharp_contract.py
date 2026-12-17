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
def project(tmp_path: Path) -> tuple[Path, dict[str, str], dict[str, str]]:
    csproj = tmp_path / "Game.csproj"
    csproj.write_text('<Project Sdk="Microsoft.NET.Sdk" />\n', encoding="utf-8")
    return tmp_path, {"csproj": "Game.csproj"}, _context(tmp_path)


def _context(project: Path) -> dict[str, str]:
    return {"project_path": str(project)}


def test_validate_request_normalizes(project) -> None:
    _, params, context = project
    result = csharp.validate_request(params, context)
    assert result["csproj"] == "Game.csproj"
    assert result["timeout_seconds"] == csharp.DEFAULT_TIMEOUT_SECONDS


def test_public_schema_has_no_project_path() -> None:
    # The connected editor project is the only project root. A caller cannot
    # publish absolute/res:// project_path and name an arbitrary project.
    tools = yaml.safe_load((SKILL / "tools.yaml").read_text(encoding="utf-8"))["tools"]
    validate = {tool["name"]: tool for tool in tools}["validate_csharp_script"]
    assert "project_path" not in validate["input_schema"]["properties"]
    assert "csproj" in validate["input_schema"]["properties"]


def test_validate_request_rejects_unknown_params(project) -> None:
    _, params, context = project
    # project_path was removed from the public contract; passing it is rejected.
    with pytest.raises(csharp.CSharpBuildError, match="Unknown"):
        csharp.validate_request({**params, "project_path": "res://"}, context)


@pytest.mark.parametrize("csproj", ["../Game.csproj", "/abs/Game.csproj", "Game.cs", "a:b.csproj"])
def test_validate_request_rejects_unsafe_csproj(project, csproj: str) -> None:
    _, params, context = project
    with pytest.raises(csharp.CSharpBuildError):
        csharp.validate_request({**params, "csproj": csproj}, context)


def test_validate_request_rejects_out_of_project_csproj(project, tmp_path) -> None:
    _, params, context = project
    outside = tmp_path.parent / "Outside.csproj"
    outside.write_text("<Project />\n", encoding="utf-8")
    try:
        with pytest.raises(csharp.CSharpBuildError):
            csharp.validate_request({**params, "csproj": "../Outside.csproj"}, context)
    finally:
        outside.unlink(missing_ok=True)


def test_validate_request_rejects_bad_timeout(project) -> None:
    _, params, context = project
    with pytest.raises(csharp.CSharpBuildError, match="timeout_seconds"):
        csharp.validate_request({**params, "timeout_seconds": 9999}, context)


# --------------------------------------------------------------------------
# Diagnostic parsing
# --------------------------------------------------------------------------


def test_parse_diagnostics_splits_errors_and_warnings(project) -> None:
    root, _, _ = project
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
    root, _, _ = project
    line = "Game.cs(1,1): error CS0246: Type not found"
    result = csharp.parse_diagnostics("\n".join([line, line]), root)
    assert len(result["errors"]) == 1


def test_parse_diagnostics_converts_absolute_paths(project) -> None:
    root, _, _ = project
    log = f"{root / 'Game.cs'}(3,7): error CS1002: ; expected"
    result = csharp.parse_diagnostics(log, root)
    assert result["errors"][0]["file"] == "res://Game.cs"
    assert result["errors"][0]["line"] == 3


# --------------------------------------------------------------------------
# Build result behavior
# --------------------------------------------------------------------------


def _fake_run(returncode: int, log: str = ""):
    """Build a runner that writes diagnostics to the stdout stream file."""

    def runner(command, **kwargs):
        stream = kwargs.get("stdout")
        if stream is not None and hasattr(stream, "write"):
            stream.write(log.encode("utf-8"))
            stream.flush()
        return subprocess.CompletedProcess(command, returncode, "", "")

    return runner


def test_failed_build_is_never_valid(project) -> None:
    _, params, context = project
    result = csharp.run_csharp_build(
        params,
        context,
        run=_fake_run(1, "Game.cs(1,1): error CS1002: expected\n"),
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] != "ok"
    assert result["exit_code"] == 1
    assert result["error_count"] >= 1


def test_successful_build_with_warnings_is_valid(project) -> None:
    _, params, context = project
    result = csharp.run_csharp_build(
        params,
        context,
        run=_fake_run(0, "Game.cs(2,1): warning CS0168: unused\n"),
        which=lambda name: "dotnet",
    )
    assert result["valid"] is True
    assert result["status"] == "ok"
    assert result["warning_count"] == 1
    assert result["error_count"] == 0


def test_zero_exit_with_error_diagnostic_is_invalid(project) -> None:
    _, params, context = project
    result = csharp.run_csharp_build(
        params,
        context,
        run=_fake_run(0, "Game.cs(1,1): error CS0103: missing\n"),
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] == "compile_errors"


def test_dotnet_unavailable_is_reported_invalid(project) -> None:
    _, params, context = project
    result = csharp.run_csharp_build(
        params,
        context,
        run=lambda *a, **k: pytest.fail("run should not be called"),
        which=lambda name: None,
    )
    assert result["valid"] is False
    assert result["status"] == "dotnet_unavailable"


def test_timeout_is_reported_invalid(project) -> None:
    _, params, context = project

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 1))

    result = csharp.run_csharp_build(
        params,
        context,
        run=raise_timeout,
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] == "timeout"


def test_invalid_request_returns_valid_false_not_error(project) -> None:
    # The contract promises valid:false for a bad request, never an error
    # response. A caller passing the removed project_path gets that shape.
    _, params, context = project
    result = csharp.run_csharp_build(
        {**params, "project_path": "res://"},
        context,
        run=lambda *a, **k: pytest.fail("run should not be called"),
        which=lambda name: "dotnet",
    )
    assert result["valid"] is False
    assert result["status"] == "invalid_request"


def test_command_uses_project_cwd_and_temp_artifacts(project) -> None:
    tmp_path, params, context = project
    captured: dict[str, object] = {}

    def capture(command, **kwargs):
        captured["command"] = command
        captured["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(command, 0, "", "")

    csharp.run_csharp_build(params, context, run=capture, which=lambda name: "dotnet")
    command = captured["command"]
    assert command[1] == "build"
    assert command[2].endswith("Game.csproj")
    assert "rm" not in command
    assert "--artifacts-path" in command
    assert captured["cwd"] == str(tmp_path)


# --------------------------------------------------------------------------
# Dispatcher wiring
# --------------------------------------------------------------------------


def test_dispatch_validate_csharp_script(monkeypatch, project) -> None:
    tmp_path, params, context = project
    calls: list[tuple[str, object]] = []

    def call_host(method, call_params, **_):
        calls.append((method, call_params))
        return context

    monkeypatch.setattr(capability_dispatch, "call_host", call_host)

    def fake_run(params_inner, ctx, **_):
        assert ctx == context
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
    params = {"csproj": "Game.csproj", "timeout_seconds": 180}
    context = _context(tmp_path)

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


def test_bounded_log_reads_only_tail_from_disk(tmp_path: Path) -> None:
    # A pathological compiler log must be bounded on read, not held fully in
    # adapter memory. The marker keeps the result within the byte budget.
    log_file = tmp_path / "huge.log"
    log_file.write_text("A" * 200000 + "error CS0103: final line\n", encoding="utf-8")
    tail, truncated = csharp._read_bounded_tail(log_file, limit=1024)
    assert truncated is True
    assert len(tail.encode("utf-8")) <= 1024
    assert tail.startswith(csharp.TRUNCATION_MARKER)


def test_host_confines_attach_node_and_sanitizes_template() -> None:
    source = CAPABILITIES.read_text(encoding="utf-8")
    start = source.index("func _attach_csharp_script(")
    body = source[start : source.index("\nfunc ", start + 1)]
    # Attach must reject nodes outside the edited scene and require a compiled
    # CSharpScript, not just any Script.
    assert "root.is_ancestor_of(node)" in body
    assert '"CSharpScript"' in body
    assert 'script.get_class()) != "CSharpScript"' in body
    # Template identifiers are sanitized in full, not only at the first char.
    create_start = source.index("func _create_csharp_script(")
    create_body = source[create_start : source.index("\nfunc ", create_start + 1)]
    assert 'class_regex.compile("[^A-Za-z0-9_]")' in create_body
    assert "identifier_regex" in create_body


@pytest.mark.skipif(shutil.which("dotnet") is None, reason="dotnet SDK not on PATH")
def test_real_build_redirects_artifacts_without_writing_project(tmp_path: Path) -> None:
    # A multi-project build must not write obj/bin into the project and must
    # not let referenced projects collide over a shared intermediate dir.
    lib = tmp_path / "Lib"
    app = tmp_path / "App"
    lib.mkdir()
    app.mkdir()
    (lib / "Lib.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (lib / "Helper.cs").write_text(
        "namespace Lib { public class Helper { public static int X() => 1; } }", encoding="utf-8"
    )
    (app / "App.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup>"
        '<ItemGroup><ProjectReference Include="../Lib/Lib.csproj" /></ItemGroup></Project>',
        encoding="utf-8",
    )
    (app / "Program.cs").write_text(
        "namespace App { public class Program { public static int M() => Lib.Helper.X(); } }",
        encoding="utf-8",
    )
    result = csharp.run_csharp_build(
        {"csproj": "App/App.csproj", "timeout_seconds": 180},
        _context(tmp_path),
    )
    assert result["valid"] is True, result
    assert not (tmp_path / "obj").exists() and not (tmp_path / "bin").exists()
    assert not (app / "obj").exists() and not (lib / "obj").exists()
