"""Domain-surface policy for tool-capped MCP clients.

The bundled Godot skills are discovered lazily: only their ``__skill__*``
stubs are advertised until a client loads a skill. Clients with a hard tool
cap still count those stubs, so this module resolves an opt-in exclusion list
that keeps named skill domains out of the advertised catalog and ``tools/list``.

Excluded domain skills are kept out of Core's discovery roots entirely, so
both the native ``search_skills`` / ``list_skills`` tools and ``load_skill``
honour the policy. No host capability is removed: ``godot://`` read-only
resources remain available for every domain.

Configuration sources, in precedence order:

1. ``exclude_domains`` given to :func:`resolve_excluded_domains`
2. ``DCC_MCP_GODOT_EXCLUDE_DOMAINS`` (comma/space separated, or ``"none"``)
3. empty set (no domains excluded)
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ENV_EXCLUDE_DOMAINS = "DCC_MCP_GODOT_EXCLUDE_DOMAINS"

# Canonical bundled skill domains. A domain name is the ``godot-`` prefix
# stripped from a skill name, so ``node`` maps to ``godot-node``.
_DOMAIN_TO_SKILL = {
    "analysis": "godot-analysis",
    "animation": "godot-animation",
    "animation-tree": "godot-animation-tree",
    "assets": "godot-assets",
    "audio": "godot-audio",
    "batch-refactor": "godot-batch-refactor",
    "build-optimization": "godot-build-optimization",
    "csharp": "godot-csharp",
    "editor": "godot-editor",
    "export": "godot-export",
    "input": "godot-input",
    "navigation": "godot-navigation",
    "node": "godot-node",
    "particle": "godot-particle",
    "phantom-camera": "godot-phantom-camera",
    "physics": "godot-physics",
    "profiling": "godot-profiling",
    "project": "godot-project",
    "project-management": "godot-project-management",
    "resource": "godot-resource",
    "roguelike": "godot-roguelike",
    "runtime": "godot-runtime",
    "scene": "godot-scene",
    "scene-3d": "godot-scene-3d",
    "scene-management": "godot-scene-management",
    "script": "godot-script",
    "shader": "godot-shader",
    "testing-qa": "godot-testing-qa",
    "theme-ui": "godot-theme-ui",
    "tilemap": "godot-tilemap",
    "vfx": "godot-vfx",
}

# The domains that stay advertised even under the reduced surface. They carry
# the cheap reads mirrored as resources and the entry points clients need to
# discover and load other skills.
CORE_DOMAINS = frozenset({"editor", "node", "project-management", "scene-management"})


def bundled_domains() -> frozenset[str]:
    """Return every canonical bundled domain name."""
    return frozenset(_DOMAIN_TO_SKILL)


def skill_name_for_domain(domain: str) -> str:
    """Return the bundled skill name for *domain*, or an empty string."""
    return _DOMAIN_TO_SKILL.get(str(domain).strip(), "")


def parse_domains(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse a comma/whitespace separated domain list, preserving order.

    ``"none"`` (case-insensitive) and empty input mean no domains. Each token
    also accepts the full ``godot-`` skill name; it is normalized to the
    canonical short domain.
    """
    if value is None:
        return ()
    pieces: list[str]
    if isinstance(value, str):
        pieces = [piece.strip() for piece in value.replace(",", " ").split()]
    else:
        pieces = []
        for item in value:
            pieces.extend(piece.strip() for piece in str(item).replace(",", " ").split())
    result: list[str] = []
    for piece in pieces:
        if not piece or piece.casefold() == "none":
            continue
        domain = piece.casefold()
        if domain.startswith("godot-"):
            domain = domain[len("godot-") :]
        if domain not in _DOMAIN_TO_SKILL:
            raise ValueError(f"unknown Godot domain: {piece!r}")
        if domain not in result:
            result.append(domain)
    return tuple(result)


def resolve_excluded_domains(
    explicit: str | Iterable[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """Resolve the set of bundled domains to exclude from the tool surface.

    Domain names are validated against the bundled catalog; unknown names raise
    ``ValueError`` so a typo fails loudly instead of shrinking the catalog by
    surprise. Core domains may be listed but are logged and ignored: removing
    them would break the always-loaded read surface the reduced mode promises.
    """
    env = os.environ if environ is None else environ
    if explicit is not None:
        domains = parse_domains(explicit)
    else:
        domains = parse_domains(env.get(ENV_EXCLUDE_DOMAINS, ""))
    protected = [name for name in domains if name in CORE_DOMAINS]
    if protected:
        logger.warning("Ignoring exclusion of core Godot domains: %s", ", ".join(protected))
    return frozenset(name for name in domains if name not in CORE_DOMAINS)


def filter_skill_names(
    names: Iterable[str],
    excluded: Iterable[str],
) -> list[str]:
    """Drop skills whose domain is excluded, preserving input order."""
    excluded_skills = {
        _DOMAIN_TO_SKILL[domain] for domain in excluded if domain in _DOMAIN_TO_SKILL
    }
    return [name for name in names if name not in excluded_skills]


def staged_filtered_skills(
    source: Path,
    excluded: Iterable[str],
    *,
    prefix: str = "dcc-mcp-godot-skills-",
) -> Path | None:
    """Stage a copy of *source* without excluded domain skills.

    Core's built-in ``search_skills`` / ``list_skills`` tools read the native
    skill catalog directly and ignore adapter-level allowlists, so the only
    reliable way to hide an excluded domain is to keep its ``SKILL.md`` out of
    the discovery roots. Copying the 30 bundled domain directories is cheap
    (a few hundred KB) and leaves the shipped catalog untouched.

    Returns ``None`` when nothing is excluded (the original directory stays the
    discovery root). Otherwise returns a temporary directory the caller owns
    and must remove via :func:`cleanup_filtered_skills`.
    """
    excluded_set = frozenset(domain for domain in excluded if domain in _DOMAIN_TO_SKILL)
    if not excluded_set or not source.is_dir():
        return None
    staged = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        for name in sorted(p.name for p in source.iterdir() if p.is_dir()):
            domain = name[len("godot-") :] if name.startswith("godot-") else name
            if domain in excluded_set:
                continue
            shutil.copytree(source / name, staged / name)
    except Exception:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    return staged


def cleanup_filtered_skills(staged: Path | None, source: Path) -> None:
    """Remove a staged filtered skills directory, tolerating an already-gone path."""
    if staged is not None and staged != source:
        shutil.rmtree(staged, ignore_errors=True)


def surface_summary(
    total_skills: int,
    excluded: Iterable[str],
) -> dict[str, Any]:
    """Return a small, serializable description of the resolved tool surface."""
    excluded_list = sorted(str(domain) for domain in excluded)
    return {
        "total_domains": len(_DOMAIN_TO_SKILL),
        "excluded_domains": excluded_list,
        "excluded_domain_count": len(excluded_list),
        "available_domains": len(_DOMAIN_TO_SKILL) - len(excluded_list),
        "always_loaded_domains": sorted(CORE_DOMAINS),
        "skill_domains_discovered": total_skills,
    }


__all__ = [
    "CORE_DOMAINS",
    "ENV_EXCLUDE_DOMAINS",
    "bundled_domains",
    "filter_skill_names",
    "parse_domains",
    "resolve_excluded_domains",
    "skill_name_for_domain",
    "surface_summary",
]
