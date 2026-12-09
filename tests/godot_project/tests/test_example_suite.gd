@tool
# Example GDScript test suite for `test_run`.
# Copy this pattern into your own project's res://tests/ directory.
# @tool is required: test_run instantiates suites inside the editor, and an
# unannotated script cannot be instantiated there, producing a load_error.
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

var _counter: int = 0

func before_all() -> void:
	_counter = 0

func before_each() -> void:
	_counter += 1

func after_each() -> void:
	pass

func after_all() -> void:
	pass

func test_arithmetic() -> void:
	assert_true(1 + 1 == 2, "addition")
	assert_false(1 == 2, "inequality")
	assert_equal(3 * 4, 12, "multiplication")
	assert_not_equal(3 * 4, 11, "not-equal")
	assert_between(float(_counter), 1.0, 10.0, "lifecycle ran")

func test_nullability() -> void:
	assert_null(null, "null is null")
	assert_not_null(self, "suite instance exists")

# Intentionally failing test used by CI to prove failure reporting.
# Rename or remove it for a clean suite; it is opt-in via suite name filter
# in the probe and is not part of the default project test run.
func test_intentional_failure() -> void:
	assert_equal(1, 2, "CI deliberately fails this assertion")
