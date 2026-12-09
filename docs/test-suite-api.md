# GDScript test-suite API

`dcc-mcp-godot` ships an in-editor GDScript test framework, exposed through the
`test_run` tool of the `godot-testing-qa` skill. It discovers suites in the open
project, runs them in the editor process, and returns structured results to the
MCP client. No test framework plugin is required.

## Writing a suite

Install the adapter into your project first (see [install.md](install.md)). The
base class is installed at `res://addons/dcc_mcp_godot/mcp_test_suite.gd` and is
registered as `class_name McpTestSuite`. Create a `res://tests/` directory and
add files named `test_*.gd`:

Every suite script must carry `@tool`. `test_run` instantiates suites inside the
editor process, and Godot only instantiates `@tool` scripts there; omitting it
makes the suite load as `load_error`.

```gdscript
# res://tests/test_player.gd
@tool
extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"

func before_all() -> void:
    pass  # once per suite, before every test

func before_each() -> void:
    pass  # before each test_* method

func after_each() -> void:
    pass  # after each test_* method

func after_all() -> void:
    pass  # once per suite, after every test

func test_player_starts_alive() -> void:
    assert_true(true, "sanity")

func test_health_value() -> void:
    assert_equal(1 + 1, 2, "arithmetic")
    assert_between(1.5, 0.0, 2.0, "range")
```

The class name form also works once the editor has scanned the addon:

```gdscript
@tool
extends McpTestSuite
```

Every public method named `test_*` is discovered and run independently. Tests
run in alphabetical order and must not depend on that order. Each suite gets a
fresh instance.

## Assertions

Assertions record a structured failure and continue; they do not abort the
test. Available methods:

- `assert_true(condition, message := "")`
- `assert_false(condition, message := "")`
- `assert_equal(actual, expected, message := "")`
- `assert_not_equal(actual, unexpected, message := "")`
- `assert_null(value, message := "")`
- `assert_not_null(value, message := "")`
- `assert_between(value: float, minimum: float, maximum: float, message := "")`

Failures include the test name, assertion name, message, and detail. A test with
no recorded failures passes. The base class caps recorded failures at 1000 per
suite.

Failures in lifecycle hooks (`before_each`, `after_each`, `after_all`) are
collected as well: an assertion in a cleanup hook fails the test or suite rather
than being silently dropped. Runtime GDScript errors (for example an
out-of-bounds array access) are also reported as failures. A method aborted by
such an error produces an `assertion: "runtime_error"` failure with the engine
error message, so it is never counted as a passing test. Error capture uses the
engine's `Logger` API where available and is skipped on builds without it.

## Running the suite

Load the `godot-testing-qa` skill, then call `test_run`:

```json
{}
```

To run one suite, pass either its file name or its `res://tests/` path:

```json
{"suite": "test_player"}
```

```json
{"suite": "res://tests/test_player.gd"}
```

An unknown suite name is reported as `unknown_suite` with zero suites run; it is
never silently treated as "no tests".

## Result shape

`test_run` returns a structured result with:

- `suites_run`, `passed`, `failed`, `load_errors` — suite-level counts.
- `total_passed`, `total_failed` — test-level counts.
- `suites` — one entry per suite, each with `path`, `name`, `status`
  (`passed`, `failed`, or `load_error`), per-test results in `tests`, and
  assertion `failures`. A suite with a parse/instantiation error uses
  `status: load_error`, carries an `error` message, and is counted separately
  from assertion failures.

Load/discovery errors and assertion failures are deliberately distinct: a suite
that cannot load is never counted as a passing or failing test.

## Limits and scope

- Discovery is limited to `res://tests/test_*.gd`, at most 200 suites.
- Each suite runs at most 200 `test_*` methods; detail output is bounded.
- Tests execute on the editor thread. Keep them short and deterministic, and
  prefer pure logic over long async waits or live input simulation (use the
  runtime tools for those).
- `test_run` is a read-only tool for test *source*: it discovers and runs suites
  but does not edit test files. Lifecycle hooks and test code may of course
  mutate in-memory project state within the editor process.

A worked example ships in the repository at
`tests/godot_project/tests/test_example_suite.gd`, including an intentionally
failing assertion used by CI to verify failure reporting.
