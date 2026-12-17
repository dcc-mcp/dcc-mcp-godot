"""The generator must emit tool manifests the runtime loader can parse."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
GENERATOR_PATH = ROOT / "tools" / "generate_capability_skills.py"
GENERATOR_SPEC = importlib.util.spec_from_file_location(
    "dcc_mcp_godot_capability_skill_generator_contract", GENERATOR_PATH
)
assert GENERATOR_SPEC is not None and GENERATOR_SPEC.loader is not None
GENERATOR = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR)

VALIDATION_SUFFIX = "Parameters are validated again by the Godot host."


def _generated_tool(description: str) -> dict:
    manifest = "tools:\n" + GENERATOR._tool_yaml("editor", "get_editor_errors", description)
    return yaml.safe_load(manifest)["tools"][0]


def test_a_description_containing_a_colon_still_generates_a_parseable_manifest() -> None:
    # A bare plain scalar containing ": " is not valid YAML, and one bad
    # description makes the whole tools.yaml unparseable, which drops every
    # tool in the skill at load time. The generator serializes the description
    # so the catalog text is free to contain colons.
    description = "Render a frame. Requires a windowed host: no headless fallback."
    tool = _generated_tool(description)
    assert tool["description"].startswith(description)
    assert tool["description"].endswith(VALIDATION_SUFFIX)


def test_a_description_with_quotes_backslashes_and_newlines_round_trips() -> None:
    description = 'Quote " and backslash \\ and colon: space\nthen a new line'
    tool = _generated_tool(description)
    assert tool["description"] == f"{description} {VALIDATION_SUFFIX}"


def test_every_generated_tool_description_loads_without_losing_text() -> None:
    # Only assert over what the generator owns. A skill whose directory is not
    # in the generator's CATEGORIES is hand-written and keeps its own wording,
    # so it is counted as skipped rather than checked; godot-build-optimization
    # ships no tools.yaml at all, which the glob below never sees. The skipped
    # set is pinned as an assertion, so a change to CATEGORIES or to a
    # hand-written manifest fails here instead of silently shrinking the
    # coverage this test claims.
    generated = {f"godot-{category}" for category in GENERATOR.CATEGORIES}
    checked = 0
    skipped: dict[str, int] = {}
    for manifest_path in sorted((ROOT / "src" / "dcc_mcp_godot" / "skills").glob("*/tools.yaml")):
        skill = manifest_path.parent.name
        tools = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))["tools"]
        if skill not in generated:
            skipped[skill] = len(tools)
            continue
        assert tools
        for tool in tools:
            suffix = VALIDATION_SUFFIX
            if tool["name"] in {"start_export_job", "get_export_job", "cancel_export_job"}:
                suffix = "Parameters are validated by the adapter export-job contract."
            if tool["name"] == "run_project_tests":
                suffix = "Parameters are validated by the adapter headless test-run contract."
            if tool["name"] == "validate_csharp_script":
                suffix = "Parameters are validated by the adapter C# build contract."
            assert tool["description"].endswith(suffix)
            assert "\n" not in tool["description"]
            checked += 1
    assert skipped == {
        "godot-assets": 3,
        "godot-phantom-camera": 3,
        "godot-project": 2,
        "godot-roguelike": 2,
        "godot-scene": 4,
    }
    assert checked > 100


def test_every_generated_skill_description_fits_the_catalog_limit() -> None:
    # validate_skill rejects skill descriptions longer than 1024 characters.
    # The editor description is assembled from every tool's summary, so adding
    # one tool can silently push it over the limit and fail CI's skill lint.
    # Pin the generated descriptions so that drift is caught by unit tests.
    generated = {f"godot-{category}" for category in GENERATOR.CATEGORIES}
    checked = 0
    for manifest_path in sorted((ROOT / "src" / "dcc_mcp_godot" / "skills").glob("*/SKILL.md")):
        skill = manifest_path.parent.name
        if skill not in generated:
            continue
        frontmatter = manifest_path.read_text(encoding="utf-8").split("---", 2)[1]
        description = yaml.safe_load(frontmatter)["description"]
        assert len(description) <= 1024, f"{skill}: description is {len(description)} chars"
        checked += 1
    assert checked > 20
