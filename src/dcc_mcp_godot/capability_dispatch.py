"""Shared dispatcher used by the fine-grained Godot capability skills."""

from __future__ import annotations

import difflib
import secrets
import threading
from contextvars import ContextVar, copy_context
from typing import Any

from dcc_mcp_core.bridge import BridgeRpcError
from dcc_mcp_core.skill import skill_error, skill_success
from dcc_mcp_core.skills_helper import check_dcc_cancelled, current_job_id

from dcc_mcp_godot.bridge import BRIDGE_MESSAGE_TOO_LARGE, call_host
from dcc_mcp_godot.csharp import CSharpBuildError, run_csharp_build
from dcc_mcp_godot.export_jobs import export_job_manager
from dcc_mcp_godot.project_tests import ProjectTestError, run_project_tests
from dcc_mcp_godot.screenshot import finalize_screenshot, finalize_screenshot_batch
from dcc_mcp_godot.ui_texture import (
    TextureImportPending,
    TextureValidationError,
    prepare_texture,
    validate_request,
)

current_action_name: ContextVar[str] = ContextVar("godot_capability_action", default="")

# Actions whose published schema declares both ``path`` and the deprecated
# ``script_path`` alias. The host prefers ``path``, so a caller that only sends
# the alias used to be answered about an empty path; empty GDScript reloads as
# OK, which reported a successful check for no script at all. Resolving the
# alias here keeps the deprecated name working without a host round trip.
SCRIPT_PATH_ALIAS_ACTIONS = frozenset({"validate_script"})

# Keep in sync with BATCH_COMMANDS in capabilities.gd. Only commands that commit
# exactly one editor undo action may be composed into an atomic batch.
BATCH_COMMANDS = (
    "add_node",
    "delete_node",
    "duplicate_node",
    "move_node",
    "update_property",
    "rename_node",
)
MAX_BATCH_COMMANDS = 100


class _TypedActionCommitGuard:
    """Recheck cancellation at the adapter-to-host mutation boundary."""

    def __init__(self, params: dict[str, Any]) -> None:
        self._context = copy_context()
        self._lock = threading.Lock()
        self._claimed = False
        self.wire_claim = {
            "claim_id": secrets.token_hex(16),
            "job_id": current_job_id() or f"sync-{secrets.token_hex(16)}",
            "project_id": str(params.get("project_id", "")),
            "session_id": str(params.get("session_id", "")),
            "runtime_id": str(params.get("runtime_id", "")),
            "authority_id": str(params.get("authority_id", "")),
            "manifest_id": str(params.get("manifest_id", "")),
            "manifest_digest": str(params.get("manifest_digest", "")),
            "action_id": str(params.get("action", {}).get("id", "")),
        }

    def claim(self) -> None:
        with self._lock:
            if self._claimed:
                raise RuntimeError("Godot typed-action host commit was already claimed")
            self._context.run(check_dcc_cancelled)
            self._claimed = True

    @property
    def claimed(self) -> bool:
        with self._lock:
            return self._claimed


def dispatch(action_name: str, params: dict[str, Any]) -> Any:
    """Forward one declared skill action to the editor bridge."""
    try:
        return _dispatch(action_name, params)
    except BridgeRpcError as exc:
        if exc.code != BRIDGE_MESSAGE_TOO_LARGE:
            raise
        return skill_error(
            exc.message,
            "bridge_message_too_large",
            prompt=(
                "Use smaller typed requests or bounded/path-only reads. If the response was "
                "too large, inspect the operation's state before retrying any mutation."
            ),
            code=exc.code,
            **(exc.data if isinstance(exc.data, dict) else {}),
        )


def _dispatch(action_name: str, params: dict[str, Any]) -> Any:
    """Dispatch one action after bridge errors have been normalized."""
    action_name = action_name or current_action_name.get()
    if not action_name:
        raise ValueError("Godot capability action name is missing")
    action_name = action_name.rsplit("__", 1)[-1]
    if action_name in {"start_export_job", "get_export_job", "cancel_export_job"}:
        manager = export_job_manager()
        if action_name == "start_export_job":
            context = call_host("capability.get_export_job_context", {})
            if context.get("error"):
                raise ValueError("Export context was rejected: " + str(context["error"]))
            result = manager.start(params, context)
        else:
            if set(params) != {"job_id"}:
                raise ValueError("Only job_id is accepted")
            result = (manager.get if action_name == "get_export_job" else manager.cancel)(
                params["job_id"]
            )
        return skill_success("Export job state: " + result["status"], **result)
    if action_name == "run_project_tests":
        try:
            result = _dispatch_project_tests(params)
        except ProjectTestError as exc:
            return skill_error(
                str(exc),
                "project_test_invalid_request",
                prompt="Check the framework installation and project-relative paths, then retry.",
            )
        return skill_success(result.pop("message", "Project test run finished."), **result)
    if action_name == "validate_csharp_script":
        try:
            result = _dispatch_csharp_build(params)
        except CSharpBuildError as exc:
            return skill_error(
                str(exc),
                "csharp_invalid_request",
                prompt="Check the .csproj name and that the connected editor project is saved.",
            )
        summary = result.pop("message", "C# build check finished.")
        return skill_success(summary, **result)
    if action_name == "assign_ui_texture":
        result = _dispatch_ui_texture(params)
        return skill_success(
            f"Godot UI texture status: {result.get('status', 'unknown')}.", **result
        )
    elif action_name == "batch_execute":
        return _dispatch_batch_execute(params)
    elif action_name == "execute_typed_action":
        result = _dispatch_typed_action(params)
    else:
        if action_name in SCRIPT_PATH_ALIAS_ACTIONS:
            params = normalize_script_path_alias(params)
        result = call_host(f"capability.{action_name}", params)
    if action_name in {
        "get_editor_screenshot",
        "get_game_screenshot",
        "capture_target_screenshot",
    }:
        result = finalize_screenshot(
            result,
            include_base64=bool(params.get("include_base64", False)),
        )
    elif action_name == "render_scene_preview":
        result = finalize_screenshot(
            result,
            include_base64=bool(params.get("include_base64", False)),
            with_metrics=True,
        )
    elif action_name == "capture_frames":
        result = finalize_screenshot_batch(result)
    summary = f"Godot action {action_name} completed."
    # Host results may carry their own ``message`` (for example the
    # ``unknown_suite`` detail from test_run). ``skill_success`` reserves
    # ``message`` as its positional argument, so forwarding such a result with
    # ``**result`` used to raise TypeError and the client never saw the
    # structured fields. Fold the host text into the summary instead.
    if isinstance(result, dict) and "message" in result:
        result = dict(result)
        host_message = str(result.pop("message"))
        if host_message:
            summary = f"{summary} {host_message}"
    return skill_success(summary, **result)


def _dispatch_batch_execute(params: dict[str, Any]) -> Any:
    """Validate a command list, then run it as one rollback-backed transaction.

    The editor performs the atomicity; this layer rejects malformed input before
    a wire call and turns a reported mid-batch failure into a structured error
    that keeps the successful-step results.
    """
    commands = params.get("commands")
    if not isinstance(commands, list) or not commands:
        return skill_error(
            "batch_execute requires a non-empty commands array.",
            "invalid_batch",
            prompt="Pass commands as an ordered array of {command, params} objects.",
        )
    if len(commands) > MAX_BATCH_COMMANDS:
        return skill_error(
            f"batch_execute accepts at most {MAX_BATCH_COMMANDS} commands.",
            "invalid_batch",
            prompt="Split the work into smaller batches.",
        )
    for index, entry in enumerate(commands):
        if not isinstance(entry, dict):
            return skill_error(
                f"Command at index {index} must be an object.",
                "invalid_batch",
                prompt="Each entry needs a command name and a params object.",
                failed_step=index,
            )
        command = entry.get("command", "")
        if command not in BATCH_COMMANDS:
            suggestions = difflib.get_close_matches(str(command), BATCH_COMMANDS, n=3, cutoff=0.6)
            possible = [f"Use one of: {', '.join(BATCH_COMMANDS)}."]
            if suggestions:
                possible.insert(0, f"Did you mean {', '.join(suggestions)}?")
            return skill_error(
                f"Unknown batch command at index {index}: {command!r}.",
                "unknown_batch_command",
                prompt="Only undo-backed scene commands are allowed in a batch.",
                possible_solutions=possible,
                failed_step=index,
            )
        if not isinstance(entry.get("params"), dict):
            return skill_error(
                f"Command at index {index} must supply a params object.",
                "invalid_batch",
                prompt="Pass an object even when the command needs no arguments.",
                failed_step=index,
            )
    result = call_host("capability.batch_execute", {"commands": commands})
    if result.get("applied"):
        return skill_success(
            f"Godot batch applied {result.get('executed', len(commands))} commands.",
            **result,
        )
    return skill_error(
        f"Godot batch failed at step {result.get('failed_step')}: "
        f"{result.get('failure_reason', 'unknown reason')}.",
        "batch_failed",
        prompt="The editor rolled back all successfully applied steps; inspect the failing step.",
        **result,
    )


def normalize_script_path_alias(params: dict[str, Any]) -> dict[str, Any]:
    """Resolve the deprecated ``script_path`` alias onto ``path``.

    Raises ``ValueError`` for the inputs the host would have answered with a
    silently successful empty check: a conflicting alias pair, an explicitly
    empty alias, a blank ``source``, or no path at all. A source of only
    whitespace is rejected whether or not a path was supplied, because
    GDScript's ``reload()`` answers ``OK`` for it just as it does for the empty
    string and an explicit source takes precedence over ``path``.
    """
    path = str(params.get("path") or "")
    alias = str(params.get("script_path") or "")
    if path and alias and path != alias:
        raise ValueError(f"Conflicting script paths: path={path} but script_path={alias}")
    if ("path" in params and not path) or ("script_path" in params and not alias):
        raise ValueError("path (or script_path) must be a non-empty res:// path when supplied")
    resolved = path or alias
    # Trimmed: GDScript.reload() answers OK for "   " and "\n", so an untrimmed
    # guard still let a blank source reach the host and answer valid: true.
    # The check is not conditioned on the path: an explicit source takes
    # precedence over path, so a blank source is rejected outright instead of
    # being reinterpreted as "no source" and read back from disk.
    if "source" in params and not str(params.get("source") or "").strip():
        raise ValueError("validate_script requires a non-empty source, or path (or script_path)")
    if not resolved and "source" not in params:
        raise ValueError("validate_script requires a non-empty source, or path (or script_path)")
    if resolved and not path:
        return {**params, "path": resolved}
    return params


def _dispatch_typed_action(params: dict[str, Any]) -> dict[str, Any]:
    """Claim one host mutation, with cancellation checks on both sides of it."""
    check_dcc_cancelled()
    reservation = call_host("capability.reserve_typed_action", params)
    reservation_id = str(reservation.get("reservation_id", ""))
    boundary_params = {"reservation_id": reservation_id}
    try:
        check_dcc_cancelled()
    except BaseException:
        if reservation_id:
            _rollback_typed_action(boundary_params)
        raise
    if not reservation_id:
        raise RuntimeError("Godot typed-action host returned no reservation identity")
    commit_guard = _TypedActionCommitGuard(params)
    commit_params = {
        **boundary_params,
        "commit_claim": commit_guard.wire_claim,
    }
    try:
        call_host(
            "capability.commit_typed_action",
            commit_params,
            commit_guard=commit_guard,
        )
    except BaseException:
        if not commit_guard.claimed:
            _rollback_typed_action(boundary_params)
        raise
    try:
        check_dcc_cancelled()
    except BaseException:
        _rollback_typed_action(boundary_params)
        raise
    return call_host("capability.finalize_typed_action", boundary_params)


def _rollback_typed_action(params: dict[str, str]) -> None:
    """Best-effort immediate rollback; the runtime also expires orphaned claims."""
    try:
        call_host("capability.rollback_typed_action", params)
    except Exception:
        pass


def _dispatch_csharp_build(params: dict[str, Any]) -> dict[str, Any]:
    """Compile-check the connected project's C# sources with a bounded build."""
    check_dcc_cancelled()
    context = call_host("capability.get_csharp_build_context", {})
    check_dcc_cancelled()
    result = run_csharp_build(params, context)
    check_dcc_cancelled()
    return result


def _dispatch_project_tests(params: dict[str, Any]) -> dict[str, Any]:
    """Run headless project unit tests using the connected host's engine path."""
    check_dcc_cancelled()
    context = call_host("capability.get_project_test_context", {})
    check_dcc_cancelled()
    result = run_project_tests(params, context)
    check_dcc_cancelled()
    return result


def _dispatch_ui_texture(params: dict[str, Any]) -> dict[str, Any]:
    """Bind file validation to the currently connected editor project."""
    try:
        validate_request(params)
        check_dcc_cancelled()
        project = call_host("capability.get_project_info", {})
        prepared = prepare_texture(str(project.get("project_path", "")), params)
        check_dcc_cancelled()
        return call_host("capability.assign_ui_texture", prepared)
    except TextureImportPending as exc:
        return {"assigned": False, "status": "import_pending", "reason": str(exc)}
    except TextureValidationError as exc:
        return {"assigned": False, "status": "rejected", "reason": str(exc)}
    except OSError:
        return {
            "assigned": False,
            "status": "rejected",
            "reason": "Project file could not be read safely",
        }
