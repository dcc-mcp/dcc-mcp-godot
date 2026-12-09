"""Headless project unit-test execution with bounded, structured results.

This module owns the adapter-side of ``run_project_tests``: it validates the
requested project-relative paths, detects which installed unit-test framework
(GUT or gdUnit4) the project uses, launches a short-lived headless Godot child,
and turns the framework's JUnit XML report plus its console log into a small
structured result. No project source file is written by this module; the only
files created outside the project are a temporary JUnit report and a temporary
console log, both kept in a dedicated temporary directory.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

# The raw engine/framework log is diagnostic, not evidence. Keep a bounded tail
# so a pathological runner cannot flood the bridge or the agent's context. The
# truncation marker is counted toward this budget, so the returned log never
# exceeds MAX_LOG_BYTES once encoded as UTF-8.
MAX_LOG_BYTES = 32 * 1024
TRUNCATION_MARKER = "[... truncated ...]\n"
MAX_FAILURE_NAME_CHARS = 300
MAX_FAILURE_MESSAGE_CHARS = 1000
MAX_FAILURES = 50
MIN_TIMEOUT_SECONDS = 5
MAX_TIMEOUT_SECONDS = 300
DEFAULT_TIMEOUT_SECONDS = 120
MAX_TEST_PATHS = 20

# Marker files that prove a framework is installed in the project's addons.
# GUT ships ``gut_cmdln.gd``; gdUnit4 ships its command-line tool under bin/.
FRAMEWORK_MARKERS = {
    "gut": (
        "addons/gut/gut_cmdln.gd",
        "addons/gut/gut.gd",
    ),
    "gdunit4": (
        "addons/gdUnit4/bin/GdUnitCmdTool.gd",
        "addons/GdUnit4/bin/GdUnitCmdTool.gd",
        "addons/gdunit4/bin/GdUnitCmdTool.gd",
    ),
}
FRAMEWORK_LABELS = {"gut": "GUT", "gdunit4": "gdUnit4"}

# A project path is either ``res://`` (the connected project root), a ``res://``
# child, or a plain path relative to that root. Reject absolute paths, drive/UNC
# prefixes, option-looking values and traversal.
_INVALID_PARTS = frozenset({".", ".."})


class ProjectTestError(ValueError):
    """A request that cannot produce a trustworthy test result."""


def _validate_path(value: Any, label: str, *, allow_root: bool, allow_plain: bool = False) -> str:
    """Validate a path and return its project-relative form (without res://)."""
    if not isinstance(value, str) or not value:
        raise ProjectTestError(f"{label} must be a non-empty string")
    if len(value) > 500:
        raise ProjectTestError(f"{label} exceeds the bounded length")
    prefix = ""
    if value.startswith("res://"):
        prefix = "res://"
    elif not allow_plain:
        raise ProjectTestError(f"{label} must start with res://")
    relative = value[len(prefix) :]
    if "\x00" in relative or "\\" in relative or ":" in relative:
        raise ProjectTestError(f"{label} must be a project-relative path")
    if relative.startswith("/") or relative.startswith("-"):
        raise ProjectTestError(f"{label} must be a project-relative path")
    if not relative:
        if allow_root:
            return ""
        raise ProjectTestError(f"{label} must name a path below the project root")
    parts = relative.split("/")
    if any(part in _INVALID_PARTS or part.startswith("-") for part in parts):
        raise ProjectTestError(f"{label} may not contain traversal or option-like segments")
    return relative


def validate_request(params: dict[str, Any]) -> dict[str, Any]:
    """Validate a raw tool request and return a normalized request."""
    allowed = {"project_path", "framework", "test_paths", "timeout_seconds"}
    unknown = set(params) - allowed
    if unknown:
        raise ProjectTestError("Unknown run_project_tests parameter: " + ", ".join(sorted(unknown)))

    # The acceptance contract allows both ``res://`` and plain project-relative
    # paths for project_path. test_paths stay engine resource paths (res://).
    relative_project = _validate_path(
        params.get("project_path", "res://"), "project_path", allow_root=True, allow_plain=True
    )
    framework = params.get("framework", "auto")
    if framework is None or framework == "":
        framework = "auto"
    if framework not in ("auto", "gut", "gdunit4"):
        raise ProjectTestError("framework must be one of auto, gut, gdunit4")

    raw_paths = params.get("test_paths", [])
    if raw_paths is None:
        raw_paths = []
    if not isinstance(raw_paths, list) or len(raw_paths) > MAX_TEST_PATHS:
        raise ProjectTestError(f"test_paths must be a list of at most {MAX_TEST_PATHS} paths")
    test_paths = [
        _validate_path(item, f"test_paths[{index}]", allow_root=False)
        for index, item in enumerate(raw_paths)
    ]

    timeout = params.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if type(timeout) is not int or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise ProjectTestError(
            f"timeout_seconds must be an integer in [{MIN_TIMEOUT_SECONDS}, {MAX_TIMEOUT_SECONDS}]"
        )
    return {
        "project_relative": relative_project,
        "framework": framework,
        "test_paths": test_paths,
        "timeout_seconds": timeout,
    }


def _has_marker(project: Path, marker: str) -> bool:
    candidate = project.joinpath(*marker.split("/"))
    return candidate.is_file() and not candidate.is_symlink()


def detect_framework(project: Path) -> str | None:
    """Return the first installed framework marker, or ``None`` when absent."""
    for name in ("gut", "gdunit4"):
        for marker in FRAMEWORK_MARKERS[name]:
            if _has_marker(project, marker):
                return name
    return None


def framework_installed(project: Path, framework: str) -> bool:
    """Whether the *specific* requested framework is installed.

    Detection alone is order-dependent (GUT wins over gdUnit4), which wrongly
    rejects an explicit ``gdunit4`` choice in a project containing both addons.
    """
    return any(_has_marker(project, marker) for marker in FRAMEWORK_MARKERS[framework])


def build_command(
    *, executable: str, project: Path, framework: str, test_paths: list[str], junit_path: Path
) -> list[str]:
    """Build the bounded headless Godot command for the detected framework.

    ``test_paths`` may be project-relative or already carry a ``res://`` prefix.
    """
    test_paths = [
        path[len("res://") :] if path.startswith("res://") else path for path in test_paths
    ]
    if framework == "gut":
        command = [
            executable,
            "--headless",
            "--path",
            str(project),
            "-s",
            "res://addons/gut/gut_cmdln.gd",
            "-gjunit_xml_file=" + str(junit_path),
            "-gexit",
        ]
        if test_paths:
            command.append("-gtest=" + ",".join("res://" + path for path in test_paths))
        else:
            command.extend(["-gdir=res://", "-ginclude_subdirs"])
        return command

    # gdUnit4 v6.2.3 CLI (GdUnitCmdTool.gd / GdUnitTestCIRunner): --add selects a
    # suite or directory, --report-directory is the base output directory, and
    # headless runs must opt in with --ignoreHeadlessMode. The runner writes the
    # JUnit report into a <base>/report_<n>/ subdirectory; --report-count 1 keeps
    # that index deterministic. Forward slashes are portable on every host.
    command = [
        executable,
        "--headless",
        "--path",
        str(project),
        "-s",
        "res://addons/gdUnit4/bin/GdUnitCmdTool.gd",
        "--report-directory",
        junit_path.parent.as_posix(),
        "--report-count",
        "1",
        "--ignoreHeadlessMode",
    ]
    for path in test_paths:
        command.extend(("--add", "res://" + path))
    if not test_paths:
        command.extend(("--add", "res://"))
    return command


def _report_index(path: Path) -> int:
    """Extract the numeric suffix from a gdUnit4 ``report_<n>`` directory."""
    match = re.search(r"report_(\d+)$", path.parent.name)
    return int(match.group(1)) if match else 0


def _find_report(junit_path: Path, framework: str) -> Path | None:
    """Locate the produced report for the requested framework.

    GUT writes the configured file directly (some versions add a timestamp
    suffix). gdUnit4 writes ``<report-directory>/report_<n>/results.xml``.
    Search only the dedicated temporary directory and only our own file names.
    """
    if junit_path.is_file():
        return junit_path
    if framework == "gdunit4":
        candidates = sorted(
            junit_path.parent.glob("report_*/results.xml"), key=_report_index, reverse=True
        )
        return candidates[0] if candidates else None
    candidates = sorted(junit_path.parent.glob(junit_path.stem + "*.xml"))
    return candidates[0] if len(candidates) == 1 else None


def _fitted_tail(text: str, budget: int) -> str:
    """Return the tail of ``text`` whose UTF-8 re-encoding fits in ``budget`` bytes.

    Invalid bytes decode into ``U+FFFD``, which occupies three bytes when
    re-encoded, so the byte bound must be applied to the encoded form rather
    than to the raw byte count. Slicing encoded bytes can split a leading
    codepoint; stray replacement characters are dropped until the tail fits.
    """
    if budget <= 0:
        return ""
    data = text.encode("utf-8", errors="replace")
    tail = data[-budget:].decode("utf-8", errors="replace")
    # A cut through a multi-byte sequence leaves stray continuation bytes that
    # each decode to a three-byte U+FFFD. Drop leading replacement characters
    # until the re-encoded form genuinely fits the budget.
    while tail and len(tail.encode("utf-8", errors="replace")) > budget:
        tail = tail[1:]
    return tail


def _bounded_log(text: str, limit: int = MAX_LOG_BYTES) -> tuple[str, bool]:
    """Keep at most ``limit`` encoded bytes of UTF-8, preferring the log tail.

    The truncation marker is part of the budget: a truncated result is never
    larger than an untruncated one.
    """
    data = text.encode("utf-8", errors="replace")
    if len(data) <= limit:
        return text, False
    budget = limit - len(TRUNCATION_MARKER.encode("utf-8"))
    return TRUNCATION_MARKER + _fitted_tail(text, budget), True


def _read_log_tail(path: Path, limit: int) -> tuple[str, bool]:
    """Read the bounded tail of a file, applying the same marker as ``_bounded_log``.

    The caller keeps the child's full output on disk rather than in adapter
    memory; this reads back only what is returned. The bound is enforced on the
    decoded-then-re-encoded bytes: raw invalid bytes expand to a three-byte
    replacement character, so bounding the raw byte count is not sufficient.
    """
    size = path.stat().st_size
    budget = max(0, limit - len(TRUNCATION_MARKER.encode("utf-8")))
    with path.open("rb") as stream:
        if size > limit:
            # Raw bytes never need *fewer* encoded bytes than their own count
            # (invalid bytes expand, valid UTF-8 keeps its length), so reading
            # ``budget`` raw bytes is enough to fill the encoded budget.
            stream.seek(max(0, size - budget))
            text = stream.read(budget).decode("utf-8", errors="replace")
            return TRUNCATION_MARKER + _fitted_tail(text, budget), True
        data = stream.read(limit)
    return _bounded_log(data.decode("utf-8", errors="replace"), limit)


def _text_attr(value: str | None, limit: int) -> str:
    if not value:
        return ""
    text = re.sub(r"\s+", " ", value).strip()
    return text[:limit]


def parse_junit(xml_path: Path) -> dict[str, Any]:
    """Parse a JUnit XML report into bounded counts and failed assertions."""
    if not xml_path.is_file() or xml_path.stat().st_size == 0:
        raise ProjectTestError("Test framework produced no JUnit XML report")
    if xml_path.stat().st_size > 4 * 1024 * 1024:
        raise ProjectTestError("Test framework produced an oversized JUnit report")
    try:
        root = ET.parse(str(xml_path)).getroot()
    except ET.ParseError as error:
        raise ProjectTestError("Test framework produced unreadable JUnit XML") from error

    # Prefer the root suite's own attributes when it declares them (GUT writes
    # ``<testsuites tests= failures=>``). Otherwise sum the individual suites so
    # gdUnit4-style reports without a root summary are still counted correctly.
    def _counts(node: ET.Element) -> dict[str, int] | None:
        if node.get("tests") is None:
            return None
        values: dict[str, int] = {}
        for key in ("tests", "failures", "errors", "skipped"):
            try:
                values[key] = int(node.get(key, "0"))
            except (TypeError, ValueError):
                values[key] = 0
        return values

    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    summary_counts = _counts(root)
    if summary_counts is None:
        summary_counts = {key: 0 for key in ("tests", "failures", "errors", "skipped")}
        for suite in suites:
            counts = _counts(suite)
            if counts:
                for key in summary_counts:
                    summary_counts[key] += counts[key]
    tests = summary_counts["tests"]
    failures = summary_counts["failures"]
    errors = summary_counts["errors"]
    skipped = summary_counts["skipped"]

    failed: list[dict[str, str]] = []
    for case in root.iter("testcase"):
        failure_nodes = list(case.findall("failure")) + list(case.findall("error"))
        if not failure_nodes:
            continue
        name = _text_attr(case.get("name"), MAX_FAILURE_NAME_CHARS)
        classname = _text_attr(case.get("classname"), MAX_FAILURE_NAME_CHARS)
        for node in failure_nodes[:2]:
            # GUT writes a generic message="failed" and the real assertion text
            # in the element body; other frameworks put it in the attribute.
            detail = _text_attr(node.text, MAX_FAILURE_MESSAGE_CHARS)
            attribute = _text_attr(node.get("message"), MAX_FAILURE_MESSAGE_CHARS)
            message = detail or attribute
            if detail and attribute and attribute.lower() not in detail.lower():
                message = (attribute + ": " + detail)[:MAX_FAILURE_MESSAGE_CHARS]
            failed.append(
                {
                    "name": name,
                    "classname": classname,
                    "message": message,
                }
            )
            if len(failed) >= MAX_FAILURES:
                break
        if len(failed) >= MAX_FAILURES:
            break

    return {
        "total": tests,
        "passed": max(0, tests - failures - errors - skipped),
        "failed": failures,
        "errors": errors,
        "skipped": skipped,
        "failures": failed,
        "failed_truncated": len(failed) >= MAX_FAILURES,
    }


def run_project_tests(
    params: dict[str, Any],
    context: dict[str, Any],
    *,
    run: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """Execute one bounded headless test run and return its structured result."""
    request = validate_request(params)
    if context.get("error"):
        raise ProjectTestError("Test host context was rejected: " + str(context["error"]))

    project_value = context.get("project_path")
    if not isinstance(project_value, str) or not project_value:
        raise ProjectTestError("Connected host has no project path")
    project = Path(project_value)
    if not project.is_absolute():
        raise ProjectTestError("Host must return an absolute project path")
    try:
        host_project = project.resolve(strict=True)
    except OSError as error:
        raise ProjectTestError("Host project path does not exist") from error
    if not host_project.is_dir():
        raise ProjectTestError("Host project path is not a directory")
    if request["project_relative"]:
        project = host_project.joinpath(*request["project_relative"].split("/"))
        try:
            resolved = project.resolve(strict=True)
        except OSError as error:
            raise ProjectTestError("project_path does not exist") from error
        try:
            resolved.relative_to(host_project)
        except ValueError as error:
            raise ProjectTestError("project_path escaped the host project") from error
        if resolved.is_symlink():
            raise ProjectTestError("project_path may not be a symlink")
        project = resolved
    else:
        project = host_project

    executable = godot_executable(context)
    if not executable or not Path(executable).is_file():
        raise ProjectTestError("Godot executable is not available to this adapter")

    framework = request["framework"]
    if framework == "auto":
        detected = detect_framework(project)
        if detected is None:
            raise ProjectTestError(
                "No supported unit-test framework is installed; add GUT or gdUnit4 addons"
            )
        framework = detected
    elif not framework_installed(project, framework):
        raise ProjectTestError(
            f"Requested framework {FRAMEWORK_LABELS[framework]} is not installed in this project"
        )

    for relative in request["test_paths"]:
        target = project.joinpath(*relative.split("/"))
        if not target.is_file():
            raise ProjectTestError("Test path does not exist: res://" + relative)

    runner = run or subprocess.run
    with tempfile.TemporaryDirectory(prefix="dcc-mcp-godot-tests-") as temp_dir:
        junit_path = Path(temp_dir) / "results.xml"
        log_path = Path(temp_dir) / "console.log"
        command = build_command(
            executable=executable,
            project=project,
            framework=framework,
            test_paths=request["test_paths"],
            junit_path=junit_path,
        )
        # Redirect the child's combined output to a temporary file. The OS, not
        # adapter memory, holds a pathological runner's full output; we only
        # ever read a bounded trailing slice back.
        with log_path.open("wb") as log_sink:
            try:
                completed = runner(
                    command,
                    stdout=log_sink,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    timeout=request["timeout_seconds"],
                    check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise ProjectTestError(
                    f"Headless {FRAMEWORK_LABELS[framework]} run timed out after "
                    f"{request['timeout_seconds']} seconds"
                ) from error
            except OSError as error:
                raise ProjectTestError("Could not start the headless Godot process") from error

        log, truncated = _read_log_tail(log_path, MAX_LOG_BYTES)
        report = _find_report(junit_path, framework)
        if report is None:
            raise ProjectTestError("Test framework produced no JUnit XML report")
        summary = parse_junit(report)

    framework_label = FRAMEWORK_LABELS[framework]
    failed_count = summary["failed"] + summary["errors"]
    message = (
        f"{framework_label} headless run: {summary['total']} tests, "
        f"{summary['passed']} passed, {failed_count} failed."
    )
    return {
        "message": message,
        "framework": framework,
        "project_path": "res://" + request["project_relative"],
        "exit_code": completed.returncode,
        "total": summary["total"],
        "passed": summary["passed"],
        "failed": summary["failed"],
        "errors": summary["errors"],
        "skipped": summary["skipped"],
        "failures": summary["failures"],
        "failed_truncated": summary["failed_truncated"],
        "log": log,
        "log_truncated": truncated,
        "success": failed_count == 0 and summary["total"] > 0 and completed.returncode == 0,
    }


def godot_executable(context: dict[str, Any]) -> str | None:
    """Prefer the native host executable; fall back to PATH for local runs."""
    executable = context.get("executable")
    if isinstance(executable, str) and executable and Path(executable).is_file():
        return executable
    return shutil.which("godot") or shutil.which("godot4")
