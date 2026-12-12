import json
import re
from pathlib import Path

from dcc_mcp_godot import __version__
from dcc_mcp_godot.install import MIN_CORE_VERSION

ROOT = Path(__file__).parents[1]
PLUGIN_CFG = (
    ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "plugin.cfg"
)
MIN_CORE_TEXT = "0.22.2"


def test_version_metadata_is_synchronized():
    assert f'version = "{__version__}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    manifest = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    assert manifest["."] == __version__


def test_core_floor_is_at_least_0_22_2_everywhere():
    # The published requirement, the installer preflight and the operator docs
    # must not drift apart: a stale floor would let an unsupported Core through
    # while the package metadata claims a newer baseline.
    assert MIN_CORE_VERSION >= (0, 22, 2)

    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f"dcc-mcp-core>={MIN_CORE_TEXT},<1.0.0" in project
    assert re.search(r"dcc-mcp-core>=0\.(\d+)\.(\d+)", project).group(0) == (
        f"dcc-mcp-core>={MIN_CORE_TEXT}"
    )

    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert f'specifier = ">={MIN_CORE_TEXT},<1.0.0"' in lock

    install_code = (ROOT / "src" / "dcc_mcp_godot" / "install.py").read_text(encoding="utf-8")
    assert f"dcc-mcp-core {MIN_CORE_TEXT} or newer is required" in install_code

    for relative in ("install.md", "docs/server-configuration.md"):
        document = (ROOT / relative).read_text(encoding="utf-8")
        assert MIN_CORE_TEXT in document
        assert "or newer" in document


def test_readme_makes_dccmcp_the_standard_cli_path():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "`dccmcp` is the standard control path" in readme
    assert "`dcc-mcp-cli` executable remains a compatibility alias" in readme
    assert "[CLI repository](https://github.com/dcc-mcp/dcc-mcp-cli#install)" in readme
    # The legacy install-only alias is a host-side fallback, not the main path.
    assert "host-side fallback" in readme
    assert "dccmcp list" in readme


def test_legacy_install_instructions_use_the_registered_plugin_name():
    name = re.search(r'^name="([^"]+)"', PLUGIN_CFG.read_text(encoding="utf-8"), re.MULTILINE)
    assert name is not None
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert f"enable **{name.group(1)}** under **Project Settings > Plugins**" in readme


def _plugin_cfg_version_line():
    match = re.search(r'^version="[^"]+".*$', PLUGIN_CFG.read_text(encoding="utf-8"), re.MULTILINE)
    assert match is not None, "plugin.cfg must declare a version"
    return match.group(0)


def test_addon_plugin_cfg_version_matches_the_package():
    # The addon version is what users read in Godot's plugin manager and quote in
    # bug reports, so it must never drift from the released package version.
    version = re.search(r'"([^"]+)"', _plugin_cfg_version_line()).group(1)
    assert version == __version__


def test_release_please_owns_the_addon_plugin_cfg_version():
    # release-please only rewrites lines carrying the marker, and only files
    # listed in extra-files, so both halves of the wiring are pinned here.
    assert "x-release-please-version" in _plugin_cfg_version_line()
    config = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
    extra_files = config["packages"]["."]["extra-files"]
    assert {
        "type": "generic",
        "path": "src/dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot/plugin.cfg",
    } in extra_files


def test_addon_and_roguelike_templates_are_packaged():
    addon = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    assert (addon / "plugin.cfg").is_file()
    assert 'name="DCC Buddy for Godot Engine"' in (addon / "plugin.cfg").read_text(encoding="utf-8")
    icon = addon / "dcc-buddy-godot.svg"
    assert icon.read_bytes() == (ROOT / "docs/assets/dcc-buddy-godot-icon-dark.svg").read_bytes()
    assert icon.name in (addon / "plugin.gd").read_text(encoding="utf-8")
    assert (addon / "plugin.gd").is_file()
    assert (addon / "commands.gd").is_file()
    assert (addon / "client_config.gd").is_file()
    assert (addon / "templates" / "roguelike" / "game.gd").is_file()
    assert (addon / "templates" / "roguelike" / "ci_smoke.gd").is_file()
    assert (addon / "templates" / "vfx" / "stylized_fire.gdshader").is_file()
    for filename in (
        "dynamic_fire.gd",
        "dynamic_fire.gdshader",
        "spell_projectile.gd",
        "spell_trail.gdshader",
        "spellcasting_demo.gd",
        "spellcasting_demo.tscn",
        "combat_effect.gd",
        "combat_ring.gdshader",
        "attack_slash.tscn",
        "spell_impact.tscn",
        "magic_aura.tscn",
        "fire_projectile.tscn",
        "mesh_fire.tscn",
        "particle_fire.tscn",
        "combat_vfx_gallery.gd",
        "combat_vfx_gallery.tscn",
    ):
        assert (addon / "templates" / "vfx" / filename).is_file()
    assert (
        ROOT / "src" / "dcc_mcp_godot" / "schemas" / "playtest_actions_manifest_v1.schema.json"
    ).is_file()


def test_godot_export_skill_ships_cross_platform_packaging_guidance():
    skill = ROOT / "src" / "dcc_mcp_godot" / "skills" / "godot-export"
    skill_text = (skill / "SKILL.md").read_text(encoding="utf-8")
    guide_path = skill / "references" / "platform-packaging.md"

    assert "references/platform-packaging.md" in skill_text
    assert guide_path.is_file()

    guide = guide_path.read_text(encoding="utf-8")
    for platform in ("Windows", "macOS", "Linux", "Web", "Android"):
        assert f"## {platform}" in guide
    assert "C:/Windows/Fonts" in guide
    assert "bundled font" in guide.lower()
    assert "CJK" in guide
    assert "exported artifact" in guide


def test_release_workflow_uses_trusted_publishing_environment():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "name: pypi" in workflow
    # The publish action is pinned to an immutable commit SHA; only the action
    # identity matters here, not which tag or SHA pins it.
    assert "pypa/gh-action-pypi-publish@" in workflow
    assert "ref: ${{ needs.release-please.outputs.tag_name }}" in workflow


def test_install_sop_is_public_and_canonical_console_is_packaged():
    guide = (ROOT / "install.md").read_text(encoding="utf-8")
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")

    for verb in ("install", "status", "verify", "uninstall", "upgrade", "adopt"):
        assert f"dcc-mcp-godot {verb}" in guide
    for platform in ("Windows", "macOS", "Linux"):
        assert platform in guide
    assert 'dcc-mcp-godot = "dcc_mcp_godot.cli:main"' in project
    assert 'dcc-mcp-godot-install = "dcc_mcp_godot.install:main"' in project


def test_hatchling_132_is_an_executable_isolated_build_contract():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert 'requires = ["hatchling>=1.26"]' in project
    assert 'python -m pip install "hatchling==1.32.0" build twine' in workflow
    assert "python -m build --no-isolation" in workflow
    assert "python -m twine check dist/*" in workflow


def test_release_wheel_stamps_a_verifiable_addon_manifest():
    """The build hook must ship a manifest generated from the exact addon bytes."""
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.hatch.build.hooks.custom]" in project
    assert 'path = "hatch_build.py"' in project

    import importlib.util
    import tempfile

    module_path = ROOT / "src" / "dcc_mcp_godot" / "addon_manifest.py"
    spec = importlib.util.spec_from_file_location("_manifest_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    addon = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
    staging = Path(tempfile.mkdtemp(prefix="dcc-mcp-manifest-test-"))
    document = module.build_manifest(addon)
    (staging / module.MANIFEST_NAME).write_text(
        json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    report = module.verify_manifest(addon, module.load_manifest(staging))
    assert report["ok"] is True
    assert report["verified_files"] > 0
