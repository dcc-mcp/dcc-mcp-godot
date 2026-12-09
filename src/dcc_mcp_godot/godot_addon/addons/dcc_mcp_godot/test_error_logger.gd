@tool
extends Logger

# Error sink used by `test_run` to notice GDScript runtime errors that abort a
# test method (for example an out-of-bounds array access). Such an error aborts
# only the called method; `Object.call()` still returns a default value, so the
# runner cannot detect it from the return value alone. Godot emits every script
# error through OS loggers, so a temporary logger gives the runner a reliable
# in-process signal.
#
# This script is loaded dynamically and only when the running engine exposes a
# matching `Logger._log_error` signature. Older Godot versions without the
# Logger API (or with a different signature) simply skip error capture instead
# of failing to parse this file at editor startup.

var _errors: Array[Dictionary] = []


func _log_error(
	function: String,
	file: String,
	line: int,
	code: String,
	rationale: String,
	editor_notify: bool,
	error_type: int,
	script_backtraces: Array
) -> void:
	_errors.append({
		"function": function,
		"file": file,
		"line": line,
		"message": code,
		"rationale": rationale,
	})


func _log_message(message: String, error: bool) -> void:
	if error:
		_errors.append({"message": message})


func clear_errors() -> void:
	_errors.clear()


func drain_errors() -> Array[Dictionary]:
	var result := _errors.duplicate(true)
	_errors.clear()
	return result
