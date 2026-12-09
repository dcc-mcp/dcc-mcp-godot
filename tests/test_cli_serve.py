"""CLI parsing for the reduced tool surface options."""

from __future__ import annotations

import os

import pytest

from dcc_mcp_godot import cli
from dcc_mcp_godot.domain_policy import ENV_EXCLUDE_DOMAINS
from dcc_mcp_godot.server import main as server_main

STUBS_ENV = "DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST"


@pytest.fixture(autouse=True)
def _isolate_cli_env():
    """CLI writes these env vars directly; restore them after every test.

    ``monkeypatch.delenv`` cannot be used here because an already-absent var
    records no undo entry, so a direct ``os.environ[...]`` write during the
    test would leak into later tests.
    """
    names = (ENV_EXCLUDE_DOMAINS, STUBS_ENV)
    original = {name: os.environ.get(name) for name in names}
    for name in names:
        os.environ.pop(name, None)
    yield
    for name, value in original.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def test_serve_flag_sets_exclude_domains_env(monkeypatch) -> None:
    monkeypatch.delenv(ENV_EXCLUDE_DOMAINS, raising=False)
    monkeypatch.setattr(cli.server, "main", lambda: None)
    cli.main(["serve", "--exclude-domains", "vfx,animation"])
    assert os.environ[ENV_EXCLUDE_DOMAINS] == "vfx,animation"


def test_serve_flag_without_value_keeps_env_unchanged(monkeypatch) -> None:
    monkeypatch.setenv(ENV_EXCLUDE_DOMAINS, "audio")
    monkeypatch.setattr(cli.server, "main", lambda: None)
    cli.main(["serve"])
    assert os.environ[ENV_EXCLUDE_DOMAINS] == "audio"


def test_hide_stubs_flag_enables_env_policy(monkeypatch) -> None:
    monkeypatch.setattr(cli.server, "main", lambda: None)
    cli.main(["serve", "--hide-stubs"])
    assert os.environ["DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST"] == "1"


def test_serve_without_flag_leaves_stub_env_unchanged(monkeypatch) -> None:
    monkeypatch.setattr(cli.server, "main", lambda: None)
    monkeypatch.delenv(STUBS_ENV, raising=False)
    cli.main(["serve"])
    assert STUBS_ENV not in os.environ


def test_hide_stubs_does_not_clobber_explicit_recovery_env(monkeypatch) -> None:
    monkeypatch.setattr(cli.server, "main", lambda: None)
    monkeypatch.setenv(STUBS_ENV, "0")
    cli.main(["serve", "--hide-stubs"])
    assert os.environ[STUBS_ENV] == "0"


def test_serve_rejects_unknown_domain(monkeypatch) -> None:
    monkeypatch.setattr(cli.server, "main", lambda: None)
    with pytest.raises(ValueError, match="unknown Godot domain"):
        cli.main(["serve", "--exclude-domains", "not-a-domain"])


def test_no_arguments_still_starts_server_without_cli_env_writes(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli.server, "main", lambda: calls.append(True))
    monkeypatch.delenv(ENV_EXCLUDE_DOMAINS, raising=False)
    monkeypatch.delenv("DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST", raising=False)
    assert cli.main([]) == 0
    assert calls == [True]
    assert ENV_EXCLUDE_DOMAINS not in os.environ
    assert "DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST" not in os.environ


def test_server_main_signature_is_forward_compatible() -> None:
    # server.main() must stay a zero-argument callable for the CLI and entry point.
    assert server_main.__code__.co_argcount == 0
