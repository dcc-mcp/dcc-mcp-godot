"""Contract tests for loopback-only MCP client config generation."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from dcc_mcp_godot.client_config import (
    DEFAULT_GATEWAY_PORT,
    SUPPORTED_CLIENTS,
    ClientConfigError,
    build_client_config_result,
    generate_client_config,
    resolve_gateway_endpoint,
    supported_clients,
    validate_loopback_endpoint,
)

ROOT = Path(__file__).parents[1]
PANEL_PATH = (
    ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "client_config.gd"
)
CLIENTS = [client["id"] for client in SUPPORTED_CLIENTS]


@pytest.mark.parametrize("client", CLIENTS)
def test_generates_config_for_every_supported_client(client):
    result = generate_client_config(client)
    assert result["client"] == client
    assert result["endpoint"] == f"http://127.0.0.1:{DEFAULT_GATEWAY_PORT}/mcp"
    assert result["loopback"] is True
    assert result["server_name"] == "dcc-mcp-godot"
    assert result["snippet"].strip()
    assert result["target"].endswith((".json", ".toml"))
    assert result["instructions"]


@pytest.mark.parametrize("client", CLIENTS)
def test_every_generated_endpoint_is_loopback_only(client):
    result = generate_client_config(client)
    # Every URL appearing in the rendered config/snippet is loopback.
    urls = re.findall(r"https?://[^\s\"'}\]]+", result["snippet"])
    assert urls, "the snippet must contain the endpoint"
    for url in urls:
        assert validate_loopback_endpoint(url) == url
        host = url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
        assert host.lower() in {"127.0.0.1", "localhost", "[::1]"}


def test_claude_code_and_cursor_snippets_are_json_with_http_transport():
    claude = generate_client_config("claude-code")
    cursor = generate_client_config("cursor")
    for result in (claude, cursor):
        parsed = json.loads(result["snippet"])
        server = parsed["mcpServers"]["dcc-mcp-godot"]
        assert server["url"] == result["endpoint"]
    assert claude["config"]["mcpServers"]["dcc-mcp-godot"]["type"] == "http"


def test_codex_snippet_is_toml_with_mcp_servers_table():
    codex = generate_client_config("codex")
    assert codex["format"] == "toml"
    assert codex["snippet"].startswith("[mcp_servers.dcc-mcp-godot]\n")
    assert f'url = "{codex["endpoint"]}"' in codex["snippet"]
    assert "mcp_servers" in codex["config"]


def test_explicit_loopback_instance_endpoint_is_used():
    result = generate_client_config("cursor", endpoint="http://localhost:9100/mcp")
    assert result["endpoint"] == "http://localhost:9100/mcp"
    assert "http://localhost:9100/mcp" in result["snippet"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://example.com/mcp",
        "http://localhost.evil.example/mcp",
        "http://192.168.1.5/mcp",
        "http://127.0.0.1.evil/mcp",
        "ftp://127.0.0.1/mcp",
        "http://user@127.0.0.1/mcp",
        "not-a-url",
        "",
    ],
)
def test_non_loopback_or_malformed_endpoints_are_rejected(endpoint):
    with pytest.raises(ClientConfigError):
        generate_client_config("claude-code", endpoint=endpoint)


def test_ipv6_loopback_is_accepted():
    assert validate_loopback_endpoint("http://[::1]:9765/mcp").endswith("/mcp")
    assert validate_loopback_endpoint("http://[0:0:0:0:0:0:0:1]:9765/mcp").endswith("/mcp")


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:0/mcp",  # port zero cannot be connected to
        "http://127.0.0.1:65536/mcp",  # one past the valid range
        "http://127.0.0.1:99999/mcp",
        "http://[::1]:65536/mcp",
        "http://[::1/mcp",  # missing ] used to leak ValueError: Invalid IPv6 URL
        "http://[::1:9765/mcp",
        "http://127.0.0.1:abc/mcp",
    ],
)
def test_invalid_port_or_malformed_ipv6_is_rejected(endpoint):
    with pytest.raises(ClientConfigError):
        validate_loopback_endpoint(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://127.0.0.1:0/mcp",
        "http://[::1/mcp",
    ],
)
def test_tool_returns_invalid_client_config_for_bad_port_or_ipv6(endpoint):
    # A bad endpoint must never escape as a traceback or a success envelope.
    result = build_client_config_result("claude-code", endpoint=endpoint)
    assert result["success"] is False
    assert result["error"] == "invalid_client_config"


def test_gateway_port_override_and_environment_fallback():
    assert resolve_gateway_endpoint(gateway_port=8123) == "http://127.0.0.1:8123/mcp"
    assert (
        resolve_gateway_endpoint(environ={"DCC_MCP_GATEWAY_PORT": "9999"})
        == "http://127.0.0.1:9999/mcp"
    )
    assert (
        resolve_gateway_endpoint(environ={"DCC_MCP_GATEWAY_PORT": "invalid"})
        == f"http://127.0.0.1:{DEFAULT_GATEWAY_PORT}/mcp"
    )


def test_tool_result_success_and_failure_envelopes():
    ok = build_client_config_result("codex")
    assert ok["success"] is True
    assert ok["context"]["client"] == "codex"
    bad = build_client_config_result("unsupported")
    assert bad["success"] is False
    assert bad["error"] == "invalid_client_config"


def test_generated_config_dict_matches_rendered_snippet():
    for client in CLIENTS:
        if client == "codex":
            continue  # TOML is rendered from a table, not a JSON dump.
        result = generate_client_config(client)
        assert json.loads(result["snippet"]) == result["config"]


def test_editor_panel_catalog_matches_python_catalog():
    source = PANEL_PATH.read_text(encoding="utf-8")
    block = re.search(r"const CLIENTS: Array\[Dictionary\] = \[(.*?)\]", source, re.S)
    assert block is not None, "editor panel must declare the client catalog"
    panel_ids = re.findall(r'"id":\s*"([^"]+)"', block.group(1))
    panel_names = re.findall(r'"name":\s*"([^"]+)"', block.group(1))
    panel_targets = re.findall(r'"target":\s*"([^"]+)"', block.group(1))
    panel_formats = re.findall(r'"format":\s*"([^"]+)"', block.group(1))
    python = supported_clients()
    assert panel_ids == [c["id"] for c in python]
    assert panel_names == [c["name"] for c in python]
    assert panel_targets == [c["target"] for c in python]
    assert panel_formats == [c["format"] for c in python]


def test_editor_panel_rejects_non_loopback_endpoints():
    source = PANEL_PATH.read_text(encoding="utf-8")
    assert 'host == "localhost"' in source
    assert "_is_loopback_host(" in source
    assert "_is_loopback(endpoint)" in source
    # The panel must parse host and port separately to accept both the tool's
    # host:port endpoints and bracketed IPv6 loopback addresses.
    assert '"host": host' in source
    assert '"port": port' in source
    assert 'host.begins_with("127.")' not in source


def test_editor_panel_invalidates_stale_snippet_on_input_change():
    source = PANEL_PATH.read_text(encoding="utf-8")
    assert "_on_client_selected" in source
    assert "item_selected.connect(_on_client_selected)" in source
    assert "text_changed.connect(_on_endpoint_changed)" in source
    # Both callbacks must clear the output so the copy button cannot copy a
    # snippet generated for a different client or endpoint.
    selected = re.search(r"func _on_client_selected\(.*?\n(.*?)\nfunc ", source, re.S)
    assert selected and "_invalidate_output()" in selected.group(1)
    assert "func _invalidate_output()" in source
    assert '_output.text = ""' in source


# Endpoints the panel must accept (the two entries the reviewer flagged are the
# host:port localhost and the IPv6 loopback address) and reject (the 127. prefix
# must not accept non-loopback lookalikes).
PANEL_LOOPBACK_CASES = {
    "http://localhost:9765/mcp": True,
    "http://127.0.0.1:9100/mcp": True,
    "http://[::1]:9765/mcp": True,
    "http://[0:0:0:0:0:0:0:1]/mcp": True,
    "http://127.evil.example/mcp": False,
    "http://localhost.evil.com/mcp": False,
    "http://127.0.0.1./mcp": False,
    "http://192.168.1.5/mcp": False,
    "http://127.0.0.1:99999/mcp": False,
    "http://user@127.0.0.1/mcp": False,
}


def _godot_binary() -> str | None:
    explicit = os.environ.get("DCC_MCP_GODOT_BINARY")
    if explicit and Path(explicit).is_file():
        return explicit
    return shutil.which("godot") or shutil.which("godot4")


def test_editor_panel_loopback_behaviour_on_real_godot():
    """Exercise both entry points with a real Godot host when one is available.

    The panel is GDScript, so a string-only contract test cannot catch a wrong
    host/port split. This probe instantiates the shipped script and checks the
    validator against the endpoints the tool accepts. CI's ``godot-latest`` job
    provides the binary; a host without Godot skips rather than claims coverage.
    """
    godot = _godot_binary()
    if not godot:
        pytest.skip("no Godot binary available for the GDScript behaviour probe")
    smoke = ROOT / "tests" / "godot_project" / "client_config_loopback_smoke.gd"
    with tempfile.TemporaryDirectory(prefix="client-config-probe-") as temporary:
        project = Path(temporary)
        (project / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="client config probe"\n',
            encoding="utf-8",
        )
        shutil.copyfile(PANEL_PATH, project / "client_config.gd")
        shutil.copyfile(smoke, project / "client_config_loopback_smoke.gd")
        completed = subprocess.run(
            [
                godot,
                "--headless",
                "--path",
                str(project),
                "--script",
                str(project / "client_config_loopback_smoke.gd"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
        )
    outcomes: dict[str, bool] = {}
    for line in completed.stdout.splitlines():
        if line.startswith("CASE "):
            _, name, value = line.split(" ", 2)
            outcomes[name] = value == "true"
    for endpoint, expected in PANEL_LOOPBACK_CASES.items():
        case = f"loopback:{endpoint}"
        assert case in outcomes, (
            f"GDScript probe produced no result for {endpoint!r}; "
            f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )
        assert outcomes[case] is expected, f"wrong loopback decision for {endpoint!r}"
    # The two stale-interaction cases must pass: switching clients or editing
    # the endpoint invalidates a previously generated snippet.
    for case in (
        "generate_produces_snippet",
        "client_switch_clears_snippet",
        "endpoint_edit_clears_snippet",
    ):
        assert outcomes.get(case) is True, (
            f"GDScript probe did not confirm {case}; "
            f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )


def test_preview_fixture_copies_every_preloaded_addon_script():
    """The resource-preview fixture must copy client_config.gd, which plugin.gd
    preloads. Omitting it made the whole addon fail to resolve and skipped the
    windowed preview lane in CI."""
    addon_dir = PANEL_PATH.parent
    plugin = (addon_dir / "plugin.gd").read_text(encoding="utf-8")
    preloaded = re.findall(r'preload\("res://addons/dcc_mcp_godot/([^"]+\.gd)"\)', plugin)
    assert preloaded, "plugin.gd must declare its preloads"
    probe = (ROOT / "tests" / "probe_resource_previews.py").read_text(encoding="utf-8")
    for name in preloaded:
        assert f'"{name}"' in probe, f"preview fixture must copy preloaded script {name}"


def test_supported_clients_returns_copies():
    first = supported_clients()
    first[0]["id"] = "mutated"
    assert supported_clients()[0]["id"] == "claude-code"


def test_client_config_tool_is_registered_on_the_server():
    """The tool must be available before start(), beside Core's built-ins."""
    from dcc_mcp_godot.server import GodotMcpServer

    saved = {
        name: os.environ.get(name)
        for name in (
            "DCC_MCP_LOG_DIR",
            "DCC_MCP_REGISTRY_DIR",
            "DCC_MCP_JOB_STORAGE_PATH",
            "DCC_MCP_DISABLE_TELEMETRY",
            "DCC_MCP_DISABLE_JOB_PERSISTENCE",
            "DCC_MCP_CHECKPOINT_IN_MEMORY",
            "DCC_MCP_DISABLE_FILE_LOGGING",
        )
    }
    try:
        os.environ.update(
            {
                "DCC_MCP_LOG_DIR": str(ROOT / ".test-logs"),
                "DCC_MCP_REGISTRY_DIR": str(ROOT / ".test-registry"),
                "DCC_MCP_JOB_STORAGE_PATH": str(ROOT / ".test-jobs.sqlite"),
                "DCC_MCP_DISABLE_TELEMETRY": "1",
                "DCC_MCP_DISABLE_JOB_PERSISTENCE": "1",
                "DCC_MCP_CHECKPOINT_IN_MEMORY": "1",
                "DCC_MCP_DISABLE_FILE_LOGGING": "1",
            }
        )
        server = GodotMcpServer(
            port=0,
            enable_file_logging=False,
            enable_job_persistence=False,
            enable_telemetry=False,
            enable_checkpoint_persistence=False,
        )
        try:
            actions = [
                a for a in server.registry.list_actions() if a.get("name") == "client_config"
            ]
            assert len(actions) == 1
            action = actions[0]
            assert action["category"] == "config"
            assert action["source_file"] == ""
            assert set(action["input_schema"]["properties"]) == {"client", "endpoint"}
            assert server._server.has_handler("client_config")
        finally:
            server.stop()
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def test_documentation_covers_supported_clients_and_loopback_guarantee():
    docs = (ROOT / "docs" / "client-configuration.md").read_text(encoding="utf-8")
    for client in supported_clients():
        assert client["name"] in docs
        assert client["id"] in docs
    assert "http://127.0.0.1:9765/mcp" in docs
    assert "client_config" in docs
    assert "Configure MCP client" in docs
    assert "loopback" in docs.lower()
    assert "Manual equivalent" in docs
    # Every documented call example must scope the tool to the Godot host;
    # an unscoped call can route to another online host and fail with
    # ACTION_NOT_FOUND in a multi-host environment.
    call_lines = [line for line in docs.splitlines() if "dccmcp call client_config" in line]
    assert call_lines, "docs must include client_config call examples"
    for line in call_lines:
        assert "--dcc-type godot" in line, f"call example not scoped to Godot: {line}"


def test_editor_panel_script_is_shipped_in_the_addon():
    assert PANEL_PATH.is_file()
    addon_cfg = (
        ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "plugin.gd"
    )
    source = addon_cfg.read_text(encoding="utf-8")
    assert "client_config.gd" in source
    assert "MENU_CLIENT_CONFIG_ID" in source
