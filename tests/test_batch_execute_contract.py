"""Contract tests for the atomic ``batch_execute`` editor capability.

The editor owns atomicity; the adapter validates the command list and turns a
reported failure into a structured result that keeps the successful steps.
These tests guard both sides: the Python dispatch path and the GDScript host
that performs the rollback.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from dcc_mcp_godot import capability_dispatch

ROOT = Path(__file__).parents[1]
CAPABILITIES = (
    ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "capabilities.gd"
)
TOOLS = ROOT / "src" / "dcc_mcp_godot" / "skills" / "godot-batch-refactor" / "tools.yaml"


def _source() -> str:
    return CAPABILITIES.read_text(encoding="utf-8")


def _body(name: str, following: str) -> str:
    source = _source()
    start = source.index(f"func {name}")
    end = source.index(f"func {following}", start)
    assert start < end
    return source[start:end]


class Host:
    """Minimal fake host returning a scripted sequence of dict results."""

    def __init__(self, *results: dict[str, object]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, dict[str, object]]] = []

    def __call__(self, method: str, params: dict[str, object], **_: object) -> dict[str, object]:
        self.calls.append((method, params))
        return self.results.pop(0) if self.results else {"applied": True, "executed": 1}


def _install(monkeypatch: pytest.MonkeyPatch, *results: dict[str, object]) -> Host:
    host = Host(*results)
    monkeypatch.setattr(capability_dispatch, "call_host", host)
    return host


def _commands(*names: str) -> list[dict[str, object]]:
    return [{"command": name, "params": {"node_path": f"Node{i}"}} for i, name in enumerate(names)]


# --------------------------------------------------------------------------
# Adapter side
# --------------------------------------------------------------------------


def test_batch_execute_forwards_commands_to_the_capability(monkeypatch) -> None:
    host = _install(monkeypatch, {"applied": True, "executed": 2})
    commands = _commands("add_node", "update_property")
    result = capability_dispatch.dispatch("batch_execute", {"commands": commands})

    assert host.calls == [("capability.batch_execute", {"commands": commands})]
    assert result["success"] is True
    assert result["context"]["executed"] == 2


def test_batch_execute_success_keeps_per_step_results(monkeypatch) -> None:
    context = {
        "applied": True,
        "executed": 2,
        "results": [{"command": "add_node", "index": 0}, {"command": "rename_node", "index": 1}],
    }
    _install(monkeypatch, context)
    result = capability_dispatch.dispatch(
        "batch_execute", {"commands": _commands("add_node", "rename_node")}
    )

    assert result["context"]["results"] == context["results"]
    assert "applied 2 commands" in result["message"]


def test_batch_execute_failure_preserves_successful_steps(monkeypatch) -> None:
    context = {
        "applied": False,
        "rolled_back": True,
        "executed": 1,
        "results": [{"command": "add_node", "index": 0, "result": {"created": True}}],
        "failed_step": 1,
        "failure_reason": "Node not found",
    }
    _install(monkeypatch, context)
    result = capability_dispatch.dispatch(
        "batch_execute", {"commands": _commands("add_node", "update_property")}
    )

    assert result["success"] is False
    assert result["error"] == "batch_failed"
    assert result["context"]["results"] == context["results"]
    assert result["context"]["failed_step"] == 1
    assert "step 1" in result["message"]


@pytest.mark.parametrize("commands", [None, [], {}, "add_node", 42])
def test_batch_execute_rejects_a_missing_or_empty_command_list(monkeypatch, commands) -> None:
    host = _install(monkeypatch)
    result = capability_dispatch.dispatch("batch_execute", {"commands": commands})

    assert result["success"] is False
    assert result["error"] == "invalid_batch"
    assert host.calls == []


def test_batch_execute_rejects_an_oversized_batch(monkeypatch) -> None:
    host = _install(monkeypatch)
    commands = _commands(*(["add_node"] * 101))
    result = capability_dispatch.dispatch("batch_execute", {"commands": commands})

    assert result["error"] == "invalid_batch"
    assert "at most" in result["message"]
    assert host.calls == []


@pytest.mark.parametrize("entry", ["add_node", 42, None, {"command": "add_node"}])
def test_batch_execute_rejects_a_malformed_entry(monkeypatch, entry) -> None:
    host = _install(monkeypatch)
    result = capability_dispatch.dispatch("batch_execute", {"commands": [entry]})

    assert result["error"] == "invalid_batch"
    assert host.calls == []


def test_batch_execute_rejects_unknown_commands_with_suggestions(monkeypatch) -> None:
    host = _install(monkeypatch)
    result = capability_dispatch.dispatch(
        "batch_execute", {"commands": [{"command": "add_nod", "params": {}}]}
    )

    assert result["error"] == "unknown_batch_command"
    assert result["context"]["failed_step"] == 0
    assert "add_node" in " ".join(result["context"]["possible_solutions"])
    assert result["context"]["possible_solutions"]
    assert host.calls == []


def test_batch_execute_reports_the_failing_index_for_late_unknown_commands(monkeypatch) -> None:
    host = _install(monkeypatch)
    commands = [{"command": "add_node", "params": {}}, {"command": "teleport_node", "params": {}}]
    result = capability_dispatch.dispatch("batch_execute", {"commands": commands})

    assert result["context"]["failed_step"] == 1
    assert host.calls == []


# --------------------------------------------------------------------------
# Host side: capabilities.gd
# --------------------------------------------------------------------------


def test_host_registers_batch_execute() -> None:
    assert '"batch_execute": return _batch_execute(params)' in _source()


def test_host_declares_the_undo_backed_allowlist() -> None:
    source = _source()
    assert "const BATCH_COMMANDS := [" in source
    for command in capability_dispatch.BATCH_COMMANDS:
        assert f'"{command}"' in source


def test_host_uses_the_edited_scene_undo_history() -> None:
    body = _body("_batch_execute(", "_batch_failure(")
    # The editor's UndoRedoManager has no undo(); the per-scene UndoRedo history
    # is still read for reporting, but rollback no longer calls raw undo() on
    # it (that would leave the manager's mirror stacks stale).
    assert "get_object_history_id(root)" in body
    assert "get_history_undo_redo(history_id)" in body
    assert "var marker: int = history.get_version()" in body
    assert body.index("var marker: int") < body.index("execute(item.command, item.params)")


def test_host_rolls_back_all_applied_steps_on_failure() -> None:
    body = _body("_batch_execute(", "_batch_failure(")
    assert "_batch_undo = BatchUndo.new()" in body
    assert "recorder.rewind()" in body
    failed = body.index('if result.has("__error__")')
    assert body.index("recorder.rewind()", failed) < body.index(
        "_batch_failure(failed_index", failed
    )


def test_host_returns_per_step_results_and_failure_details() -> None:
    body = _body("_batch_execute(", "_batch_failure(")
    for key in ("applied", "rolled_back", "executed", "results", "failed_step", "failure_reason"):
        assert f'"{key}":' in body


def test_host_rewind_avoids_raw_undo_on_the_editor_history() -> None:
    source = _source()
    # A raw UndoRedo.undo() on the editor's history desynchronises the manager's
    # mirror undo/redo stacks. Rollback must use the recorder instead.
    assert "_undo_to_marker" not in source
    # Only comments may mention UndoRedo.undo(); there must be no call site.
    code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
    assert not any("undo.undo()" in line for line in code_lines)
    assert "recorder.rewind()" in _body("_batch_execute(", "_batch_failure(")


def test_host_replays_a_successful_batch_as_one_editor_action() -> None:
    body = _body("_batch_execute(", "_batch_failure(")
    # The scene root is passed as the action context so a batch that deletes
    # its first target does not fall back to GLOBAL_HISTORY.
    assert "recorder.replay(manager, root)" in body
    replay = _body("replay(manager", "_apply(op")
    # One create_action and one commit_action means one editor undo removes the
    # whole batch, leaving edits made before the batch intact. The context is
    # threaded into create_action to keep the action on the scene history.
    assert "manager.create_action(" in replay
    # Only four arguments: mark_unsaved is a Godot 4.5+ parameter and would
    # raise CALL_ERROR_TOO_MANY_ARGUMENTS on the declared-support 4.4 baseline.
    assert "context, false, true" not in replay
    assert "_steps.size(), 0, context, false" in replay
    assert "manager.commit_action(false)" in replay


def test_move_node_undo_restores_the_original_child_index() -> None:
    move = _body("_move_node(", "_update_property(")
    assert "var old_index := node.get_index()" in move
    # reparent appends as last child, so undo must restore the index too.
    assert '_undo_method(undo, false, old_parent, "move_child", [node, old_index])' in move


def test_host_suggests_close_commands_for_unknown_names() -> None:
    execute_body = _body("_batch_execute(", "_batch_failure(")
    assert "did you mean" in execute_body
    suggestions = _body("_batch_suggestions(", "_edit_distance(")
    assert "_edit_distance(command, candidate) <= 2" in suggestions


# --------------------------------------------------------------------------
# Review-round regressions (five confirmed CodeRabbit threads)
# --------------------------------------------------------------------------


def test_batch_undo_uses_no_variadic_gdscript_args() -> None:
    """Godot 4.4 cannot parse ...args; the recorder must stay 4.4-compatible."""
    source = _source()
    code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
    assert not any("...args" in line for line in code_lines)
    batch_undo = source[source.index("class BatchUndo") : source.index("var _plugin")]
    assert "func add_do_method(object: Object, method: StringName, args: Array" in batch_undo
    assert "func add_undo_method(object: Object, method: StringName, args: Array" in batch_undo
    # callv flattens the Array into the real manager's variadic signature.
    helper = _body("_undo_method(", "_batch_suggestions(")
    assert 'undo.callv("add_do_method" if is_do else "add_undo_method"' in helper


def test_replay_create_action_is_godot_44_compatible() -> None:
    """Godot 4.4 binds create_action with at most four arguments."""
    replay = _body("replay(manager", "_apply(op")
    # The mark_unsaved argument is 4.5+; passing a fifth arg on 4.4 makes
    # callv fail with CALL_ERROR_TOO_MANY_ARGUMENTS and skips create_action,
    # so a successful batch could not be undone with one editor action.
    assert ", false, true" not in replay
    assert "_steps.size(), 0, context, false\n" in replay


def test_undo_method_helper_routes_both_sinks() -> None:
    helper = _body("_undo_method(", "_batch_suggestions(")
    assert "if undo == _batch_undo and undo != null" in helper
    assert "undo.add_do_method(object, StringName(method), args)" in helper
    assert "undo.add_undo_method(object, StringName(method), args)" in helper


def test_delete_undo_restores_owner_for_every_subtree_node() -> None:
    delete = _body("_delete_node(", "_duplicate_node(")
    # remove_child clears owner on the whole subtree; undo must restore each.
    assert "node.find_children" in delete
    assert 'owners.append({"node": node, "owner": node.owner})' in delete
    assert 'undo.add_undo_property(entry.node, "owner", entry.owner)' in delete
    # The old single-node-only restore must be gone.
    assert 'undo.add_undo_property(node, "owner", root)' not in delete


def test_move_undo_restores_original_name() -> None:
    move = _body("_move_node(", "_update_property(")
    assert "var old_name := node.name" in move
    assert 'undo.add_undo_property(node, "name", old_name)' in move


def test_batch_rejects_wrong_type_params_before_mutation() -> None:
    execute_body = _body("_batch_execute(", "_batch_failure(")
    assert "_batch_validate_params(command, (entry as Dictionary).params)" in execute_body
    validator = _body("_batch_validate_params(", "_batch_suggestions(")
    # properties={} stays valid; only non-Dictionary properties are rejected.
    assert 'command == "add_node" and p.has("properties")' in validator
    assert "not p.properties is Dictionary" in validator


def test_batch_treats_empty_result_as_failure() -> None:
    execute_body = _body("_batch_execute(", "_batch_failure(")
    assert "if result.is_empty():" in execute_body
    assert "failed_index = index" in execute_body
    assert "Command %s returned no result" in execute_body


# --------------------------------------------------------------------------
# Tool contract
# --------------------------------------------------------------------------


def _tool() -> dict[str, object]:
    manifest = yaml.safe_load(TOOLS.read_text(encoding="utf-8"))
    tools = [tool for tool in manifest["tools"] if tool["name"] == "batch_execute"]
    assert len(tools) == 1
    return tools[0]


def test_batch_execute_tool_contract() -> None:
    tool = _tool()
    assert tool["read_only"] is False
    assert tool["destructive"] is False
    assert tool["affinity"] == "main"
    assert tool["source_file"] == "scripts/dispatch.py"
    schema = tool["input_schema"]
    assert schema["required"] == ["commands"]
    assert schema["properties"]["commands"]["minItems"] == 1
    assert schema["properties"]["commands"]["maxItems"] == 100
    allowed = schema["properties"]["commands"]["items"]["properties"]["command"]["enum"]
    assert set(allowed) == set(capability_dispatch.BATCH_COMMANDS)
