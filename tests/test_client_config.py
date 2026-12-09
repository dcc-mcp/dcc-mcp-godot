"""Contract tests for loopback-only MCP client config generation."""

from __future__ import annotations

import json
import os
import re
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
    assert 'host == "127.0.0.1"' in source
    assert "_is_loopback(endpoint)" in source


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


def test_editor_panel_script_is_shipped_in_the_addon():
    assert PANEL_PATH.is_file()
    addon_cfg = (
        ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot" / "plugin.gd"
    )
    source = addon_cfg.read_text(encoding="utf-8")
    assert "client_config.gd" in source
    assert "MENU_CLIENT_CONFIG_ID" in source
