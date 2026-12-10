---
name: godot-testing-qa
description: >-
  Domain skill — Run a sequence of runtime actions and assertions. Assert runtime node existence and properties. Assert visible runtime text. Compare two PNGs using bounded pixel sampling. Sample runtime performance for a bounded frame count. Return the latest runtime test report. Headlessly run a project's installed GUT or gdUnit4 unit-test suite and return bounded structured results with failed assertions. Discover and run res://tests/test_*.gd GDScript suites in the open editor and return structured per-suite and per-test results. Gate collision acceptance on saved-scene physics and exploratory playtests.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.2.0"
    search-hint: "Godot testing-qa run_test_scenario assert_node_state assert_screen_text compare_screenshots run_stress_test get_test_report run_project_tests test_run collision intent solid trigger query-only none reachability regression gut gdunit4 headless unit test suite junit failure assertion"
    tags: "godot,testing-qa,game-development"
    tools: tools.yaml
---

# Godot Testing Qa

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

## GDScript test-suite API

`test_run` discovers `res://tests/test_*.gd` files, instantiates each suite whose script extends `McpTestSuite`, and runs its public `test_*` methods in the open editor. Every suite script must be annotated `@tool`: Godot only instantiates `@tool` scripts in the editor, so an unannotated suite loads as `load_error`. The base class ships at `res://addons/dcc_mcp_godot/mcp_test_suite.gd` with `class_name McpTestSuite`; extend it by name, or with `extends "res://addons/dcc_mcp_godot/mcp_test_suite.gd"`. Suites can override `before_all()`, `before_each()`, `after_each()` and `after_all()` for lifecycle hooks, and call `assert_true`, `assert_false`, `assert_equal`, `assert_not_equal`, `assert_null`, `assert_not_null` and `assert_between` inside tests. Each assertion records a structured failure instead of aborting the run. Pass `suite` to run one suite by its file name or `res://tests/...` path; an unknown name is reported, not silently skipped. Results report `passed`/`failed` suite counts, per-test details, and a separate `load_errors` count: a suite that fails to parse or instantiate is reported as `status: load_error` and never counted as a passing test. Create one suite per file; do not rely on test execution order.

## Headless unit-test suites

`run_project_tests` runs the project's installed GUT or gdUnit4 suite in a short-lived headless Godot child. Pass `project_path: "res://"` for the connected project (or a project-relative path to a nested project), optionally set `framework` to `gut`/`gdunit4` or leave it `auto` for addon detection, and optionally narrow with `test_paths` and `timeout_seconds`. The result reports total/passed/failed/skipped counts, failed assertion names and messages from the framework's JUnit XML report, and a bounded console log. A missing framework, invalid path, timeout, or non-zero bootstrap exit is an explicit error, never a silent zero-test success. The tool is read-only: it does not edit tests or project data; the only file it creates is a temporary report outside the project.

## Collision regression gate

Require a reasoned `solid` / `trigger` / `query-only` / `none` inventory,
actual body/shape and layer/mask readback, visual alignment, save/reopen,
off-script exploration, and pickup height/line-of-sight checks. A screenshot,
node count, successful tool call, or one prescribed route cannot pass this gate.
Report passed, failed, and not measured checks separately; distinguish native
physics queries or direct script calls from real-input and rendered playtests.

Load `godot-physics` (`dccmcp load-skill godot-physics --dcc-type godot`)
and read its `references/collision-intent.md` before accepting the scene.
Use `skill_refs__list` with `skill: godot-physics`, then `skill_refs__read`
with that skill and the returned path. The reference belongs to that skill;
do not resolve it relative to this skill or assume sibling filesystem access.
If it is unavailable, report the missing guidance and leave collision acceptance
unverified rather than silently skipping the gate.
