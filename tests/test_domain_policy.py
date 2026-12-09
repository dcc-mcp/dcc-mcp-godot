"""Domain-exclusion policy contract tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from dcc_mcp_godot.domain_policy import (
    CORE_DOMAINS,
    ENV_EXCLUDE_DOMAINS,
    bundled_domains,
    cleanup_filtered_skills,
    filter_skill_names,
    parse_domains,
    resolve_excluded_domains,
    skill_name_for_domain,
    staged_filtered_skills,
    surface_summary,
)

SRC_SKILLS = Path(__file__).parents[1] / "src" / "dcc_mcp_godot" / "skills"


def test_parse_domains_accepts_comma_and_space_separated_names() -> None:
    assert parse_domains("vfx, animation-tree,node") == ("vfx", "animation-tree", "node")
    assert parse_domains("vfx animation-tree") == ("vfx", "animation-tree")


def test_parse_domains_normalizes_godot_prefixed_names() -> None:
    assert parse_domains("godot-vfx, godot-animation") == ("vfx", "animation")


def test_parse_domains_treats_none_as_empty() -> None:
    assert parse_domains(None) == ()
    assert parse_domains("") == ()
    assert parse_domains("none") == ()
    assert parse_domains("NONE") == ()


def test_parse_domains_deduplicates_preserving_order() -> None:
    assert parse_domains("node, vfx, node") == ("node", "vfx")


def test_parse_domains_rejects_unknown_names() -> None:
    with pytest.raises(ValueError, match="unknown Godot domain"):
        parse_domains("not-a-domain")


def test_bundled_domains_covers_the_known_skill_surface() -> None:
    domains = bundled_domains()
    assert "editor" in domains
    assert "scene-management" in domains
    assert "vfx" in domains
    assert len(domains) >= 29


def test_skill_name_for_domain_round_trips() -> None:
    assert skill_name_for_domain("editor") == "godot-editor"
    assert skill_name_for_domain("godot-editor") == ""
    assert skill_name_for_domain("missing") == ""


def test_resolve_excluded_domains_reads_env() -> None:
    env = {ENV_EXCLUDE_DOMAINS: "vfx, audio"}
    assert resolve_excluded_domains(environ=env) == frozenset({"vfx", "audio"})


def test_resolve_excluded_domains_explicit_overrides_env() -> None:
    env = {ENV_EXCLUDE_DOMAINS: "vfx"}
    assert resolve_excluded_domains("audio", environ=env) == frozenset({"audio"})


def test_resolve_excluded_domains_protects_core_domains() -> None:
    # Core read domains can never be excluded; otherwise the reduced surface
    # would lose the very reads the resources mirror.
    result = resolve_excluded_domains("vfx, editor, node", environ={})
    assert "vfx" in result
    assert "editor" not in result
    assert "node" not in result
    assert all(domain not in CORE_DOMAINS for domain in result)


def test_resolve_excluded_domains_empty_by_default() -> None:
    assert resolve_excluded_domains(environ={}) == frozenset()


def test_filter_skill_names_drops_excluded_domains_preserving_order() -> None:
    names = ["godot-vfx", "godot-editor", "godot-animation", "godot-node"]
    assert filter_skill_names(names, frozenset({"vfx", "animation"})) == [
        "godot-editor",
        "godot-node",
    ]


def test_surface_summary_counts_domains() -> None:
    summary = surface_summary(28, frozenset({"vfx", "audio"}))
    assert summary["excluded_domains"] == ["audio", "vfx"]
    assert summary["excluded_domain_count"] == 2
    assert summary["available_domains"] == summary["total_domains"] - 2
    assert set(summary["always_loaded_domains"]) == set(CORE_DOMAINS)


def test_staged_filtered_skills_drops_excluded_domains() -> None:
    staged = staged_filtered_skills(SRC_SKILLS, frozenset({"vfx", "animation"}))
    try:
        assert staged is not None
        names = {path.name for path in staged.iterdir() if path.is_dir()}
        assert "godot-vfx" not in names
        assert "godot-animation" not in names
        assert "godot-editor" in names  # core domains remain discoverable
        # A staged skill is a real copy, not a symlink to the source tree.
        assert (staged / "godot-editor" / "SKILL.md").is_file()
    finally:
        cleanup_filtered_skills(staged, SRC_SKILLS)
    assert staged is not None and not staged.exists()


def test_staged_filtered_skills_noop_without_exclusions() -> None:
    assert staged_filtered_skills(SRC_SKILLS, frozenset()) is None
