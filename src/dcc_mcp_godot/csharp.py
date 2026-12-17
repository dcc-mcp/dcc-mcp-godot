"""Bounded, structured C# project compile-check for the Godot adapter.

This module owns the adapter side of ``validate_csharp_script``. The connected
editor project is the single source of truth for the project root: the adapter
never takes an absolute project path from the caller. It validates the request,
locates that project's own ``.csproj``, runs a short-lived ``dotnet build`` with
a fixed command (never caller-supplied arguments), and turns the compiler output
into a small structured result. No project source file is written, build
artifacts are redirected outside the project, and no arbitrary command runs.

Every failure — missing ``.csproj``, missing ``dotnet``, unavailable context,
timeout, or non-zero build exit — is reported as ``valid: false`` with an
explicit status. A build that cannot be run never silently passes.
The module is importable without ``dotnet`` installed; the executable is
resolved lazily inside :func:`run_csharp_build`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

MIN_TIMEOUT_SECONDS = 5
MAX_TIMEOUT_SECONDS = 300
DEFAULT_TIMEOUT_SECONDS = 120

# Bound the diagnostics and the diagnostic log the bridge returns.
MAX_DIAGNOSTICS = 100
MAX_MESSAGE_CHARS = 500
MAX_LOG_BYTES = 32 * 1024
TRUNCATION_MARKER = "[... truncated ...]\n"

_INVALID_PARTS = frozenset({".", ".."})

# C# compiler diagnostics: ``file(line,col): error CS0123: ...`` or the same
# with ``warning``. Paths may contain parentheses or colons (Windows drives),
# so the file part is greedy and the line/column numbers are anchored.
_DIAGNOSTIC_RE = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+),(?P<column>\d+)\):\s*"
    r"(?P<severity>error|warning)\s+(?P<code>[A-Z]+\d+):\s*(?P<message>.*)$"
)


class CSharpBuildError(ValueError):
    """A request that cannot produce a trustworthy C# build result."""


def _validate_project_path(value: Any) -> Path:
    """Validate the connected project's absolute root from host context."""
    if not isinstance(value, str) or not value:
        raise CSharpBuildError("Connected project path is unavailable")
    if len(value) > 1000:
        raise CSharpBuildError("Connected project path exceeds the bounded length")
    path = Path(value)
    if not path.is_absolute():
        raise CSharpBuildError("Connected project path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise CSharpBuildError("Connected project path does not exist") from exc
    if not resolved.is_dir():
        raise CSharpBuildError("Connected project path must be a directory")
    return resolved


def _validate_csproj(value: Any, project: Path) -> str:
    """Return a project-relative ``.csproj`` name, confined to *project*."""
    if value in (None, ""):
        raise CSharpBuildError("csproj is required; name the project's .csproj file")
    if not isinstance(value, str) or len(value) > 500:
        raise CSharpBuildError("csproj must be a bounded string")
    if "\\" in value or ":" in value or "\x00" in value:
        raise CSharpBuildError("csproj must be a plain relative file name")
    parts = value.split("/")
    if any(part in _INVALID_PARTS or part.startswith("-") for part in parts):
        raise CSharpBuildError("csproj may not contain traversal or option-like segments")
    if not value.lower().endswith(".csproj"):
        raise CSharpBuildError("csproj must end with .csproj")
    candidate = project.joinpath(*parts)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise CSharpBuildError("csproj file does not exist") from exc
    if not resolved.is_file():
        raise CSharpBuildError("csproj must name a regular file")
    try:
        resolved.relative_to(project)
    except ValueError as exc:
        raise CSharpBuildError("csproj must be inside the connected project") from exc
    if candidate.is_symlink():
        raise CSharpBuildError("csproj must not be a symbolic link")
    return value


def validate_request(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Validate a raw ``validate_csharp_script`` request and normalize it.

    The project root comes only from the host context, so a caller cannot name
    a project to build — it always builds the connected editor project.
    """
    allowed = {"csproj", "timeout_seconds"}
    unknown = set(params) - allowed
    if unknown:
        raise CSharpBuildError(
            "Unknown validate_csharp_script parameter: " + ", ".join(sorted(unknown))
        )

    project = _validate_project_path(context.get("project_path"))
    csproj = _validate_csproj(params.get("csproj"), project)
    timeout = params.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if type(timeout) is not int or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise CSharpBuildError(
            f"timeout_seconds must be an integer in [{MIN_TIMEOUT_SECONDS}, {MAX_TIMEOUT_SECONDS}]"
        )
    return {"project": project, "csproj": csproj, "timeout_seconds": timeout}


def _fitted_tail(text: str, budget: int) -> str:
    """Return the tail of *text* whose UTF-8 re-encoding fits in *budget* bytes."""
    if budget <= 0:
        return ""
    data = text.encode("utf-8", errors="replace")
    tail = data[-budget:].decode("utf-8", errors="replace")
    while tail and len(tail.encode("utf-8", errors="replace")) > budget:
        tail = tail[1:]
    return tail


def _bounded_log(text: str, limit: int = MAX_LOG_BYTES) -> tuple[str, bool]:
    """Keep at most *limit* encoded bytes of UTF-8, preferring the log tail."""
    data = text.encode("utf-8", errors="replace")
    if len(data) <= limit:
        return text, False
    budget = max(0, limit - len(TRUNCATION_MARKER.encode("utf-8")))
    return TRUNCATION_MARKER + _fitted_tail(text, budget), True


def _read_bounded_tail(path: Path, limit: int = MAX_LOG_BYTES) -> tuple[str, bool]:
    """Read the bounded tail of a child output file without loading it all.

    The child writes straight to disk, so an unbounded compiler log never sits
    in adapter memory. Only the bounded tail is decoded and returned.
    """
    if not path.is_file():
        return "", False
    size = path.stat().st_size
    if size <= limit:
        return path.read_text(encoding="utf-8", errors="replace"), False
    budget = max(0, limit - len(TRUNCATION_MARKER.encode("utf-8")))
    with path.open("rb") as stream:
        stream.seek(max(0, size - budget))
        raw = stream.read(budget)
    return TRUNCATION_MARKER + _fitted_tail(raw.decode("utf-8", errors="replace"), budget), True


def parse_diagnostics(log: str, project: Path) -> dict[str, list[dict[str, Any]]]:
    """Parse C# compiler diagnostics from a ``dotnet build`` console log.

    Diagnostics are collapsed by identity so repeated summary lines from a
    multi-target build do not flood the result. Absolute paths are converted to
    project-relative ``res://``-style paths where possible; diagnostics whose
    file cannot be confined to the project are reported with their raw path.
    """
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for line in log.splitlines():
        match = _DIAGNOSTIC_RE.match(line.strip())
        if not match:
            continue
        severity = match.group("severity")
        code = match.group("code")
        message = re.sub(r"\s+", " ", match.group("message")).strip()[:MAX_MESSAGE_CHARS]
        try:
            line_no = int(match.group("line"))
            column = int(match.group("column"))
        except ValueError:
            continue
        raw_file = match.group("file").strip()
        file_path = _display_path(raw_file, project)
        identity = (file_path, str(line_no), str(column), severity, code, message)
        if identity in seen:
            continue
        seen.add(identity)
        entry = {
            "file": file_path,
            "line": line_no,
            "column": column,
            "severity": severity,
            "code": code,
            "message": message,
        }
        target = errors if severity == "error" else warnings
        if len(target) < MAX_DIAGNOSTICS:
            target.append(entry)
    return {"errors": errors, "warnings": warnings}


def _display_path(raw_file: str, project: Path) -> str:
    """Convert an absolute diagnostic path into a project-relative path."""
    normalized = raw_file.replace("\\", "/")
    try:
        candidate = Path(raw_file)
        if candidate.is_absolute():
            relative = candidate.resolve(strict=False).relative_to(project).as_posix()
            return "res://" + relative
    except ValueError:
        pass
    return normalized


def _invalid_result(message: str, status: str, csproj: str = "") -> dict[str, Any]:
    """Return the contract's ``valid: false`` shape for a non-build failure."""
    return {
        "valid": False,
        "status": status,
        "message": message,
        "csproj": csproj,
        "errors": [],
        "warnings": [],
        "error_count": 0,
        "warning_count": 0,
        "log": "",
        "log_truncated": False,
    }


def run_csharp_build(
    params: dict[str, Any],
    context: dict[str, Any],
    *,
    run: Callable[..., subprocess.CompletedProcess] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Run a bounded ``dotnet build`` and return a structured result.

    ``run`` and ``which`` are injectable for unit tests. The real path resolves
    ``dotnet`` from PATH and invokes a fixed argument list; no caller text ever
    reaches the command line, only the validated ``.csproj`` file name. The
    build runs with the connected project as its working directory, and all
    build artifacts are redirected to a temporary directory via the standard
    ``--artifacts-path`` option so nothing is written into the project.
    """
    try:
        request = validate_request(params, context)
    except CSharpBuildError as exc:
        return _invalid_result(str(exc), "invalid_request", str(params.get("csproj", "")))
    project: Path = request["project"]
    csproj: str = request["csproj"]
    timeout: int = request["timeout_seconds"]

    dotnet = (which or shutil.which)("dotnet")
    if not dotnet:
        return _invalid_result("dotnet SDK is not available on PATH", "dotnet_unavailable", csproj)

    runner = run or subprocess.run
    with tempfile.TemporaryDirectory(prefix="dcc-mcp-godot-csharp-") as temp:
        base = Path(temp)
        artifacts = base / "artifacts"
        stdout_path = base / "stdout.log"
        stderr_path = base / "stderr.log"
        command = [
            dotnet,
            "build",
            str(project.joinpath(*csproj.split("/"))),
            "-nologo",
            "-v:quiet",
            "-clp:NoSummary",
            "--artifacts-path",
            str(artifacts),
        ]
        with stdout_path.open("wb") as out_stream, stderr_path.open("wb") as err_stream:
            try:
                completed = runner(
                    command,
                    cwd=str(project),
                    stdout=out_stream,
                    stderr=err_stream,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return _invalid_result(
                    f"dotnet build exceeded {timeout} seconds", "timeout", csproj
                )
            except OSError as exc:
                return _invalid_result(
                    f"Unable to start dotnet build: {exc}", "dotnet_error", csproj
                )

        # Read bounded tails from disk; the full compiler log is never held in
        # adapter memory. Diagnostics near the end of a build (where MSBuild
        # prints its summary) are within this tail.
        out_text, out_trunc = _read_bounded_tail(stdout_path)
        err_text, err_trunc = _read_bounded_tail(stderr_path)
        log = out_text + "\n" + err_text
        truncated = out_trunc or err_trunc

    diagnostics = parse_diagnostics(log, project)
    returncode = int(completed.returncode)
    valid = returncode == 0 and not diagnostics["errors"]
    status = "ok" if valid else ("build_failed" if returncode else "compile_errors")
    message = "C# build succeeded" if valid else f"dotnet build exited with code {returncode}"
    return {
        "valid": valid,
        "status": status,
        "message": message,
        "exit_code": returncode,
        "csproj": csproj,
        "errors": diagnostics["errors"],
        "warnings": diagnostics["warnings"],
        "error_count": len(diagnostics["errors"]),
        "warning_count": len(diagnostics["warnings"]),
        "log": log,
        "log_truncated": truncated,
    }
