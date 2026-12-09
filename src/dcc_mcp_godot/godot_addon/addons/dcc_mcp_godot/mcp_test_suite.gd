@tool
extends RefCounted
class_name McpTestSuite

# Base class for project-authored GDScript test suites run by `test_run`.
# Extend this class, define public `test_*` methods, and optionally override
# the lifecycle hooks. Assertions record structured failures rather than
# aborting the run, so one failing assertion does not hide later tests.

const MAX_FAILURES := 1000

var _failures: Array[Dictionary] = []
var _test_name := ""

# Set by the runner before each test so a failure carries its test name.
func _set_current_test(name: String) -> void:
	_test_name = name


func get_failures() -> Array[Dictionary]:
	return _failures.duplicate(true)


func clear_failures() -> void:
	_failures.clear()


# --- Lifecycle hooks (override in a subclass) -----------------------------

func before_all() -> void:
	pass


func before_each() -> void:
	pass


func after_each() -> void:
	pass


func after_all() -> void:
	pass


# --- Assertions -----------------------------------------------------------

func assert_true(condition: bool, message := "") -> void:
	_record(not bool(condition), "assert_true", message, "expected true")


func assert_false(condition: bool, message := "") -> void:
	_record(bool(condition), "assert_false", message, "expected false")


func assert_equal(actual, expected, message := "") -> void:
	_record(actual != expected, "assert_equal", message, "expected %s, got %s" % [str(expected), str(actual)])


func assert_not_equal(actual, unexpected, message := "") -> void:
	_record(actual == unexpected, "assert_not_equal", message, "did not expect %s" % str(unexpected))


func assert_null(value, message := "") -> void:
	_record(value != null, "assert_null", message, "expected null, got %s" % str(value))


func assert_not_null(value, message := "") -> void:
	_record(value == null, "assert_not_null", message, "expected a value, got null")


func assert_between(value: float, minimum: float, maximum: float, message := "") -> void:
	var outside: bool = value < minimum or value > maximum
	_record(outside, "assert_between", message, "expected %s in [%s, %s]" % [str(value), str(minimum), str(maximum)])


func _record(failed: bool, assertion: String, message: String, detail: String) -> void:
	if not failed or _failures.size() >= MAX_FAILURES:
		return
	var text := message if not message.is_empty() else assertion
	_failures.append({
		"test": _test_name,
		"assertion": assertion,
		"message": text,
		"detail": detail,
	})
