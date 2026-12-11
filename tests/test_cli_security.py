"""Tests for the security-maintenance CLI verbs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dcc_mcp_godot import cli


def test_rotate_token_prints_public_safe_status(capsys, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cli, "default_token_file", lambda: tmp_path / "token")
    monkeypatch.setattr(cli.bridge, "rotate_bridge_token", lambda _path=None: "rotated-token-value")
    code = cli.main(["rotate-token"])
    output = capsys.readouterr().out
    payload = json.loads(output)
    assert code == 0
    assert payload["status"] == "ok"
    assert "token_fingerprint" in payload
    assert "rotated-token-value" not in output


def test_revoke_token_reports_result(capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli.bridge, "revoke_bridge_token", lambda _path=None: True)
    code = cli.main(["revoke-token"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["revoked"] is True


def test_verify_addon_reports_integrity(capsys, monkeypatch, tmp_path) -> None:
    from dcc_mcp_godot import addon_manifest

    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    # Keep this unsigned-verification case isolated from a configured key.
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)
    addon_manifest.write_manifest(addon)

    code = cli.main(["verify-addon", str(addon)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True


def test_verify_addon_without_path_uses_packaged_addon(capsys, monkeypatch, tmp_path) -> None:
    """The no-path branch must resolve the addon via install_project."""
    from dcc_mcp_godot import addon_manifest

    addon = tmp_path / "packaged"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    document = addon_manifest.build_manifest(addon)
    (addon / addon_manifest.MANIFEST_NAME).write_text(
        json.dumps(document, sort_keys=True), encoding="utf-8"
    )
    monkeypatch.setattr(cli.install_project, "addon_source", lambda: addon)
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    code = cli.main(["verify-addon"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True


def test_verify_addon_enforces_signature_when_key_configured(capsys, monkeypatch, tmp_path) -> None:
    """A configured signing key must make verify-addon require a valid HMAC."""
    from dcc_mcp_godot import addon_manifest

    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    addon_manifest.write_manifest(addon)  # unsigned manifest
    monkeypatch.setenv(addon_manifest.SIGNING_KEY_ENV, "release-secret")

    code = cli.main(["verify-addon", str(addon)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert "signature_required" in payload["problems"]


def test_verify_addon_fails_when_manifest_missing(capsys, tmp_path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    code = cli.main(["verify-addon", str(empty)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False


def test_rotate_token_refuses_explicit_env_token(capsys, monkeypatch) -> None:
    """A standalone CLI must not claim rotation when an env token is configured."""
    monkeypatch.setenv("DCC_MCP_GODOT_BRIDGE_TOKEN", "x" * 40)
    # The real guard must fire before any token file is written; no monkeypatch
    # of rotate_bridge_token, or the guard under test would be bypassed.
    code = cli.main(["rotate-token"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 2
    assert payload["status"] == "error"
    assert payload["reason"] == "explicit_token"


def test_rotate_token_reports_policy_failure_as_json(capsys, monkeypatch, tmp_path) -> None:
    """Credential-file policy failures must be JSON, not a traceback."""
    monkeypatch.setattr(cli, "default_token_file", lambda: tmp_path / "token")

    def _raise(_path=None):
        from dcc_mcp_godot.bridge_auth import BridgeAuthError

        raise BridgeAuthError("bridge token directory is not private")

    monkeypatch.setattr(cli.bridge, "rotate_bridge_token", _raise)
    code = cli.main(["rotate-token"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["status"] == "error"
    assert payload["reason"] == "token_file"


def test_revoke_token_help_does_not_delete_credential(capsys, monkeypatch, tmp_path) -> None:
    """--help must be parsed before any credential-changing side effect."""

    called = []
    monkeypatch.setattr(cli.bridge, "revoke_bridge_token", lambda: called.append(True) or True)
    with pytest.raises(SystemExit) as exc:
        cli.main(["revoke-token", "--help"])
    assert exc.value.code == 0
    assert called == []
    assert "usage" in capsys.readouterr().out.lower()


def test_verify_addon_rejects_unreadable_declared_file(capsys, monkeypatch, tmp_path) -> None:
    """An unreadable declared file must be a JSON failure, not a traceback."""
    from dcc_mcp_godot import addon_manifest

    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    doc = addon_manifest.build_manifest(addon)
    (addon / addon_manifest.MANIFEST_NAME).write_text(
        json.dumps(doc, sort_keys=True), encoding="utf-8"
    )
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    def _raise(*_a, **_k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_bytes", _raise)
    code = cli.main(["verify-addon", str(addon)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert any(p.startswith("unreadable:") for p in payload["problems"])
