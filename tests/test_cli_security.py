"""Tests for the security-maintenance CLI verbs."""

from __future__ import annotations

import json

from dcc_mcp_godot import cli


def test_rotate_token_prints_public_safe_status(capsys, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cli, "default_token_file", lambda: tmp_path / "token")
    monkeypatch.setattr(
        cli.bridge, "rotate_bridge_token", lambda _path=None: "rotated-token-value"
    )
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
    addon_manifest.write_manifest(addon)

    code = cli.main(["verify-addon", str(addon)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True


def test_verify_addon_fails_when_manifest_missing(capsys, tmp_path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    code = cli.main(["verify-addon", str(empty)])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
