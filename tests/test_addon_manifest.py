"""Tests for addon checksum manifests and fail-closed verification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dcc_mcp_godot import addon_manifest


@pytest.fixture
def addon_dir(tmp_path: Path) -> Path:
    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    (addon / "plugin.gd").write_text("@tool\nextends EditorPlugin\n", encoding="utf-8")
    return addon


def test_manifest_covers_every_file_with_sha256(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    assert document["signed"] is False
    assert set(document["files"]) == {"plugin.cfg", "plugin.gd"}
    assert all(value.startswith("sha256:") for value in document["files"].values())


def test_verify_accepts_an_unchanged_addon(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is True
    assert report["verified_files"] == 2


def test_verify_rejects_a_modified_file(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    (addon_dir / "plugin.gd").write_text("tampered", encoding="utf-8")
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is False
    assert any(problem.startswith("digest_mismatch:") for problem in report["problems"])


def test_verify_rejects_a_missing_file(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    (addon_dir / "plugin.gd").unlink()
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is False
    assert "missing:plugin.gd" in report["problems"]


def test_verify_rejects_an_unexpected_file(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    (addon_dir / "extra.gd").write_text("not in release", encoding="utf-8")
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is False
    assert "unexpected:extra.gd" in report["problems"]


def test_signed_manifest_detects_tampering(addon_dir: Path, monkeypatch) -> None:
    monkeypatch.setenv(addon_manifest.SIGNING_KEY_ENV, "release-secret")
    document = addon_manifest.build_manifest(addon_dir, signing_key=b"release-secret")
    assert document["signed"] is True
    report = addon_manifest.verify_manifest(addon_dir, document, require_signature=True)
    assert report["ok"] is True
    assert report["signature_verified"] is True

    document["files"]["plugin.cfg"] = "sha256:" + "0" * 64
    report = addon_manifest.verify_manifest(addon_dir, document, require_signature=True)
    assert report["ok"] is False
    assert "signature_mismatch" in report["problems"]


def test_unsigned_manifest_fails_when_signature_is_required(addon_dir: Path) -> None:
    document = addon_manifest.build_manifest(addon_dir)
    report = addon_manifest.verify_manifest(addon_dir, document, require_signature=True)
    assert report["ok"] is False
    assert "signature_required" in report["problems"]


def test_write_and_load_manifest_roundtrip(addon_dir: Path) -> None:
    path = addon_manifest.write_manifest(addon_dir)
    assert path.name == addon_manifest.MANIFEST_NAME
    loaded = addon_manifest.load_manifest(addon_dir)
    assert loaded is not None
    assert loaded["schema"] == addon_manifest.MANIFEST_SCHEMA
    assert json.loads(path.read_text(encoding="utf-8")) == loaded


def test_in_editor_verifier_is_wired_to_the_manifest() -> None:
    source = (
        Path(__file__).parents[1]
        / "src"
        / "dcc_mcp_godot"
        / "godot_addon"
        / "addons"
        / "dcc_mcp_godot"
        / "capabilities.gd"
    ).read_text(encoding="utf-8")
    assert '"verify_addon_integrity": return _verify_addon_integrity(params)' in source
    assert ".dcc-mcp-manifest.json" in source
    start = source.index("func _verify_addon_integrity(")
    body = source[start : source.index("func _get_export_info(", start)]
    assert "require_signature" in body
    assert "digest_mismatch:" in body
    assert "FileAccess.get_sha256" in body


def test_reload_plugin_is_gated_by_integrity_verification() -> None:
    """The in-editor reload/update path must refuse unverified addon content."""
    source = (
        Path(__file__).parents[1]
        / "src"
        / "dcc_mcp_godot"
        / "godot_addon"
        / "addons"
        / "dcc_mcp_godot"
        / "capabilities.gd"
    ).read_text(encoding="utf-8")
    start = source.index("func _reload_plugin(")
    body = source[start : source.index("func _reload_project(", start)]
    assert "_verify_addon_integrity(" in body
    assert "require_signature" in body
    assert 'integrity.has("__error__")' in body
    assert "refusing to reload" in body
    assert 'return {"reloading": true' in body


def test_generated_uid_metadata_does_not_fail_verification(addon_dir: Path) -> None:
    """Godot creates .uid files on import; they are not release content."""
    document = addon_manifest.build_manifest(addon_dir)
    (addon_dir / "plugin.gd.uid").write_text("uid://created_by_godot_import\n", encoding="utf-8")
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is True, report["problems"]
    assert "plugin.gd.uid" not in document["files"]


def test_hidden_files_are_covered_by_manifest_and_detected_as_extra(
    addon_dir: Path,
) -> None:
    """A dot-prefixed file must not escape the integrity tree check."""
    document = addon_manifest.build_manifest(addon_dir)
    hidden = addon_dir / ".hidden-secret.gd"
    hidden.write_text("extra\n", encoding="utf-8")
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["ok"] is False
    assert "unexpected:.hidden-secret.gd" in report["problems"]


def test_signature_verified_requires_a_successful_hmac(addon_dir: Path, monkeypatch) -> None:
    """A claimed 'signed' flag alone must never certify signature verification."""
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)
    document = addon_manifest.build_manifest(addon_dir, signing_key=b"release-secret")
    # No key available: the signature cannot be verified.
    report = addon_manifest.verify_manifest(addon_dir, document)
    assert report["signed"] is True
    assert report["signature_verified"] is False
    assert "signing_key_unavailable" in report["problems"]
    assert "ok" in report and report["ok"] is False

    # Wrong key: mismatch, still not verified.
    monkeypatch.setenv(addon_manifest.SIGNING_KEY_ENV, "wrong-key")
    report = addon_manifest.verify_manifest(addon_dir, document, require_signature=True)
    assert report["signature_verified"] is False
    assert "signature_mismatch" in report["problems"]

    # Correct key: verified only now.
    monkeypatch.setenv(addon_manifest.SIGNING_KEY_ENV, "release-secret")
    report = addon_manifest.verify_manifest(addon_dir, document, require_signature=True)
    assert report["signature_verified"] is True
    assert report["ok"] is True


def test_non_ascii_digest_and_signature_are_reported_not_raised(tmp_path) -> None:
    """Malformed hex must yield a structured failure, not a traceback."""
    from dcc_mcp_godot import addon_manifest

    (tmp_path / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    clean = addon_manifest.build_manifest(tmp_path)

    bad_digest = dict(clean)
    bad_digest["files"] = {"plugin.cfg": f"{addon_manifest._ALGORITHM}:é"}
    report = addon_manifest.verify_manifest(tmp_path, bad_digest)
    assert report["ok"] is False
    assert "invalid_digest:plugin.cfg" in report["problems"]

    signed = dict(clean)
    signed["signed"] = True
    signed["signature"] = "é" * 64
    assert addon_manifest.signature_is_valid(signed, b"a-key") is False


def test_directory_symlink_is_rejected(tmp_path) -> None:
    """A linked subtree must fail verification instead of being skipped."""
    from dcc_mcp_godot import addon_manifest

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "extra.gd").write_text("x", encoding="utf-8")
    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    try:
        (addon / "linked").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted")
    with pytest.raises(addon_manifest.ManifestError, match="directory symlink"):
        addon_manifest.build_manifest(addon)


def test_nested_manifest_is_not_excluded(tmp_path) -> None:
    """Only the root manifest is derived; nested same-named files are content."""
    from dcc_mcp_godot import addon_manifest

    addon = tmp_path / "addon"
    addon.mkdir()
    (addon / "plugin.cfg").write_text("[plugin]\n", encoding="utf-8")
    sub = addon / "sub"
    sub.mkdir()
    (sub / addon_manifest.MANIFEST_NAME).write_text("content\n", encoding="utf-8")
    document = addon_manifest.build_manifest(addon)
    names = set(document["files"])
    assert f"sub/{addon_manifest.MANIFEST_NAME}" in names
    assert addon_manifest.MANIFEST_NAME not in names
