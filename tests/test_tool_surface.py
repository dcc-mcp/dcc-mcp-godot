"""Integration contracts for the reduced always-loaded tool surface."""

from __future__ import annotations

import os

from dcc_mcp_godot import server as server_module
from dcc_mcp_godot.domain_policy import ENV_EXCLUDE_DOMAINS
from dcc_mcp_godot.resources import GODOT_RESOURCE_PREFIX

STUB_ENV = "DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST"


def _name(item):
    return item["name"] if isinstance(item, dict) else getattr(item, "name", "")


def _build_server():
    return server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )


def test_server_advertises_full_surface_by_default(monkeypatch) -> None:
    monkeypatch.delenv(STUB_ENV, raising=False)
    server = _build_server()
    try:
        # Core's original default is preserved: no verified client cap requires
        # hiding the progressive stubs (VS Code's cap is 128 > 78 tools).
        assert server._config.exclude_skill_stubs_from_tools_list is False
        assert STUB_ENV not in os.environ
    finally:
        server.stop()


def test_explicit_stub_env_is_respected(monkeypatch) -> None:
    monkeypatch.setenv(STUB_ENV, "1")
    server = _build_server()
    try:
        # Explicit opt-in hides stubs; the adapter must not overwrite it.
        assert server._config.exclude_skill_stubs_from_tools_list is True
        assert os.environ[STUB_ENV] == "1"
    finally:
        server.stop()


def test_explicit_recovery_env_is_respected(monkeypatch) -> None:
    monkeypatch.setenv(STUB_ENV, "0")
    server = _build_server()
    try:
        # The documented recovery setting keeps the full surface visible.
        assert server._config.exclude_skill_stubs_from_tools_list is False
        assert os.environ[STUB_ENV] == "0"
    finally:
        server.stop()


def test_server_resolves_domain_exclusion_from_env(monkeypatch) -> None:
    monkeypatch.setenv(ENV_EXCLUDE_DOMAINS, "vfx, animation")
    server = server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )
    try:
        assert server.excluded_domains == frozenset({"vfx", "animation"})
        report = server.surface_report()
        assert report["excluded_domains"] == ["animation", "vfx"]
    finally:
        server.stop()


def test_excluded_domains_cannot_be_loaded(monkeypatch) -> None:
    monkeypatch.setenv(ENV_EXCLUDE_DOMAINS, "vfx")
    server = server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )
    try:
        server.register_builtin_actions()
        assert server.load_skill("godot-vfx") is False
        assert server.is_skill_loaded("godot-vfx") is False
        # A permitted domain still loads.
        assert server.load_skill("godot-editor") is True
        actions = {_name(action) for action in server.list_actions()}
        assert any(name.startswith("godot_editor__") for name in actions)
        assert not any(name.startswith("godot_vfx__") for name in actions)
    finally:
        server.stop()


def test_server_registers_read_only_godot_resources() -> None:
    server = server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )
    try:
        provider = server._godot_resources
        uris = {item["uri"] for item in provider.list_resources()}
        assert all(uri.startswith(GODOT_RESOURCE_PREFIX) for uri in uris)
        assert "godot://editor/state" in uris
        assert "godot://scene/tree" in uris
        assert "godot://project/info" in uris
        assert "godot://node/properties" in uris
        assert "godot://editor/selection" in uris
    finally:
        server.stop()


def test_excluded_domains_are_removed_from_discovery(monkeypatch) -> None:
    """Excluded skills stay out of the native skill catalog used by search tools."""
    monkeypatch.setenv(ENV_EXCLUDE_DOMAINS, "vfx")
    server = server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )
    staged = None
    try:
        staged = server._filtered_skills
        assert staged is not None and staged.is_dir()
        assert not (staged / "godot-vfx").exists()
        assert (staged / "godot-editor").is_dir()
        assert server.options.builtin_skills_dir == staged
    finally:
        server.stop()
    assert staged is not None and not staged.exists()  # cleaned up on stop


def test_no_exclusion_uses_original_skills_directory(monkeypatch) -> None:
    monkeypatch.delenv(ENV_EXCLUDE_DOMAINS, raising=False)
    server = server_module.GodotMcpServer(
        port=0,
        gateway_port=0,
        enable_gateway_failover=False,
        enable_file_logging=False,
        enable_job_persistence=False,
        enable_telemetry=False,
        enable_checkpoint_persistence=False,
        enable_checkpoint_tools=False,
    )
    try:
        assert server._filtered_skills is None
    finally:
        server.stop()
