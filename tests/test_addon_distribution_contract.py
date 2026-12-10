"""Distribution surfaces stay consistent with the receipt-owned lifecycle."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "plugin.gd"
INSTALL = ROOT / "src" / "dcc_mcp_godot" / "install.py"
CLI = ROOT / "src" / "dcc_mcp_godot" / "cli.py"


def test_in_editor_update_entry_is_a_pointer_to_the_supported_cli_path():
    plugin = PLUGIN.read_text(encoding="utf-8")
    assert "const MENU_UPDATE_ID" in plugin
    assert '"How to update..."' in plugin
    assert "OS.shell_open(UPDATE_GUIDE_URL)" in plugin
    assert "install.md#upgrade" in plugin
    # A pointer must not silently mutate files or claim an in-editor verifier.
    handler = plugin.split("elif id == MENU_UPDATE_ID:", 1)[1].split("func ", 1)[0]
    assert handler.strip() == "OS.shell_open(UPDATE_GUIDE_URL)"


def test_adopt_verb_is_wired_through_cli_and_lifecycle():
    cli = CLI.read_text(encoding="utf-8")
    install = INSTALL.read_text(encoding="utf-8")
    assert '"adopt"' in cli
    assert '"adopt"' in install
    assert "def _run_adopt" in install
    assert "verify_copied_addon" in install


def test_manual_install_docs_cover_receipt_validity_and_telemetry():
    guide = (ROOT / "install.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "dcc-mcp-godot adopt" in guide
    assert "dcc-mcp-godot adopt" in readme
    assert "AssetLib" in guide and "AssetLib" in readme
    assert "sha256" in guide.lower()
    assert "receipt-owned" in guide
    assert "DCC_MCP_DISABLE_TELEMETRY" in guide


def test_manual_install_docs_match_byte_identical_adoption():
    """Docs must not tell users to open Godot or enable the plugin before adopt.

    Godot 4.4+ generates ``.gd.uid`` sidecars for ``class_name`` scripts, which
    the byte-identical verifier rejects; docs must describe the editor-closed
    path and make clear that adopt enables the plugin itself.
    """
    guide = (ROOT / "install.md").read_text(encoding="utf-8")
    manual = guide.split("## Manual install from a release archive", 1)[1].split(
        "## Status and repair", 1
    )[0]
    assert "Close the Godot editor" in manual
    assert "Do not open the project between extraction and adoption" in manual
    assert ".gd.uid" in manual
    assert "enables the plugin" in manual
    assert "you do not need to enable the plugin" in manual
