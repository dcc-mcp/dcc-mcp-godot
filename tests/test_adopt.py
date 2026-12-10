"""A copied addon can be adopted into the receipt-owned lifecycle, fail-closed."""

import json
import shutil
from pathlib import Path

import pytest

from dcc_mcp_godot import adopt as adopt_module
from dcc_mcp_godot import install as install_module
from dcc_mcp_godot.install_project import ReceiptError, addon_source


def _copy_addon(project: Path) -> Path:
    destination = project / "addons" / "dcc_mcp_godot"
    shutil.copytree(addon_source(), destination)
    return destination


def test_verify_copied_addon_accepts_an_identical_copy(tmp_path: Path):
    destination = _copy_addon(tmp_path)
    result = adopt_module.verify_copied_addon(destination)
    assert "plugin.cfg" in result["matched_files"]
    assert result["adapter_version"]


def test_verify_copied_addon_rejects_missing_extra_and_changed_files(tmp_path: Path):
    complete = _copy_addon(tmp_path)
    assert adopt_module.verify_copied_addon(complete)["matched_files"]

    (complete / "extra.gd").write_text("extra", encoding="utf-8")
    with pytest.raises(ReceiptError, match="addon_unexpected_file"):
        adopt_module.verify_copied_addon(complete)
    (complete / "extra.gd").unlink()

    (complete / "plugin.cfg").unlink()
    with pytest.raises(ReceiptError, match="addon_incomplete"):
        adopt_module.verify_copied_addon(complete)

    shutil.copytree(addon_source(), complete, dirs_exist_ok=True)
    (complete / "plugin.gd").write_text("extends Node\n", encoding="utf-8")
    with pytest.raises(ReceiptError, match="addon_file_mismatch"):
        adopt_module.verify_copied_addon(complete)


def test_adopt_writes_a_receipt_validated_by_install_project(tmp_path: Path):
    from dcc_mcp_godot.install_project import validate_receipt

    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    destination = _copy_addon(tmp_path)
    receipt = adopt_module.adopt_copied_addon(
        tmp_path,
        destination,
        plugin_config_action="preexisting",
        godot={"path": "godot4", "version": "4.4.1"},
        python=Path("python"),
    )
    assert receipt.is_file()
    loaded, owned = validate_receipt(tmp_path)
    assert loaded["adapter_version"]
    assert owned
    assert len(owned) == len(adopt_module._packaged_files())


def test_adopt_cli_dry_run_is_zero_write(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    _copy_addon(tmp_path)

    code = install_module.main(["adopt", str(tmp_path), "--dry-run", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["status"] == "planned"
    assert payload["steps"][1]["status"] == "planned"
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()
    assert "res://addons/dcc_mcp_godot/plugin.cfg" not in (tmp_path / "project.godot").read_text(
        encoding="utf-8"
    )


def test_adopt_cli_requires_explicit_confirmation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    _copy_addon(tmp_path)

    code = install_module.main(["adopt", str(tmp_path), "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 10
    assert payload["verify"]["failure_reason"] == "confirmation_required"
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()


def test_adopt_cli_enables_plugin_and_records_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    project_file = tmp_path / "project.godot"
    project_file.write_text('[application]\nconfig/name="Adopt"\n', encoding="utf-8")
    _copy_addon(tmp_path)

    code = install_module.main(["adopt", str(tmp_path), "--yes", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 50
    assert payload["install_state"] == "installed"
    assert "res://addons/dcc_mcp_godot/plugin.cfg" in project_file.read_text(encoding="utf-8")
    assert Path(payload["receipt_path"]).is_file()


def test_adopt_cli_rejects_a_partial_copy_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "stale.gd").write_text("stale", encoding="utf-8")

    code = install_module.main(["adopt", str(tmp_path), "--yes", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 30
    assert payload["verify"]["failure_reason"] in {"addon_unexpected_file", "addon_incomplete"}
    assert (destination / "stale.gd").read_text(encoding="utf-8") == "stale"
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()


def test_cli_routes_adopt_verb(monkeypatch: pytest.MonkeyPatch):
    cli = __import__("importlib").import_module("dcc_mcp_godot.cli")
    received: list[list[str]] = []

    def run_install(arguments: list[str]) -> int:
        received.append(arguments)
        return 0

    monkeypatch.setattr(install_module, "main", run_install)
    assert cli.main(["adopt", "project", "--yes", "--json"]) == 0
    assert received == [["adopt", "project", "--yes", "--json"]]


def test_adopted_addon_can_be_uninstalled_by_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    _copy_addon(tmp_path)
    install_module.main(["adopt", str(tmp_path), "--yes", "--json"])
    capsys.readouterr()

    code = install_module.main(["uninstall", str(tmp_path), "--yes", "--json"])

    assert code == 0
    assert not (tmp_path / "addons" / "dcc_mcp_godot").exists()
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()


def test_adopt_rolls_back_new_receipt_after_readback_failure_and_allows_retry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    """A failed adopt must not leave an orphan receipt that blocks the next try."""
    project_file = tmp_path / "project.godot"
    original = '[application]\nconfig/name="Adopt"\n'
    project_file.write_text(original, encoding="utf-8")
    _copy_addon(tmp_path)
    receipt = tmp_path / ".dcc-mcp" / "receipts" / "godot.json"

    failed = {"done": False}
    real_inspect = install_module._inspect_install

    def fail_once_after_receipt(project: Path):
        state = real_inspect(project)
        # Simulate a post-commit readback failure: report an incomplete install
        # once the adopt attempt has written its receipt.
        if not failed["done"] and state["receipt"] is not None:
            failed["done"] = True
            state["install_state"] = "partial"
        return state

    monkeypatch.setattr(install_module, "_inspect_install", fail_once_after_receipt)

    code = install_module.main(["adopt", str(tmp_path), "--yes", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 30
    assert payload["status"] == "failed"
    assert payload["steps"][1]["rollback"] == "restored"
    assert payload["verify"]["failure_reason"] == "install_readback_failed"
    assert project_file.read_text(encoding="utf-8") == original
    assert not receipt.exists()

    # A normal retry now succeeds because no receipt was left behind.
    monkeypatch.setattr(install_module, "_inspect_install", real_inspect)
    code = install_module.main(["adopt", str(tmp_path), "--yes", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 50
    assert payload["install_state"] == "installed"
    assert receipt.is_file()


def test_verify_returns_exact_byte_digests(tmp_path: Path):
    """The verifier hands the receipt writer the digest of the bytes it checked."""
    import hashlib

    destination = _copy_addon(tmp_path)
    result = adopt_module.verify_copied_addon(destination)
    digests = result["digests"]
    assert digests
    for relative in result["matched_files"]:
        assert (
            digests[relative] == hashlib.sha256((destination / relative).read_bytes()).hexdigest()
        )


def test_adopt_receipt_is_bound_to_verified_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A file changed between verification and receipt commit fails closed."""
    import hashlib

    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    destination = _copy_addon(tmp_path)
    tampered = b"tampered by a concurrent writer\n"
    real_write_receipt = adopt_module.install_project.write_receipt

    def mutate_before_commit(*args, **kwargs):
        # The tree has already passed verification; a concurrent edit now
        # changes plugin.gd before write_receipt hashes it. The recorded digest
        # must reject the changed bytes instead of accepting them as valid.
        (destination / "plugin.gd").write_bytes(tampered)
        return real_write_receipt(*args, **kwargs)

    monkeypatch.setattr(adopt_module.install_project, "write_receipt", mutate_before_commit)
    with pytest.raises(ReceiptError, match="owned_file_changed_since_verify"):
        adopt_module.adopt_copied_addon(
            tmp_path,
            destination,
            plugin_config_action="preexisting",
            godot={"path": "godot4", "version": "4.4.1"},
            python=Path("python"),
        )

    assert (destination / "plugin.gd").read_bytes() == tampered
    assert (
        hashlib.sha256(tampered).hexdigest()
        != hashlib.sha256((addon_source() / "plugin.gd").read_bytes()).hexdigest()
    )
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()


def test_verify_rejects_symlinked_addon_root_before_resolving(tmp_path: Path):
    """A symlinked addon root fails closed even though its target is a valid copy."""
    external = tmp_path / "external_addon"
    shutil.copytree(addon_source(), external)
    addons = tmp_path / "addons"
    addons.mkdir()
    (addons / "dcc_mcp_godot").symlink_to(external, target_is_directory=True)

    with pytest.raises(ReceiptError, match="destination_path_linked"):
        adopt_module.verify_copied_addon(addons / "dcc_mcp_godot", project=tmp_path)


def test_adopt_cli_rejects_symlinked_addon_root_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """The CLI adopt path surfaces a linked addon as a fail-closed verification error."""
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    external = tmp_path / "external_addon"
    shutil.copytree(addon_source(), external)
    addons = tmp_path / "addons"
    addons.mkdir()
    (addons / "dcc_mcp_godot").symlink_to(external, target_is_directory=True)

    code = install_module.main(["adopt", str(tmp_path), "--dry-run", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 30
    assert payload["verify"]["failure_reason"] == "destination_path_linked"
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()


def test_adopt_rollback_preserves_a_concurrently_replaced_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    """Identity-bound rollback must not delete a receipt written by someone else."""
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    _copy_addon(tmp_path)
    receipt = tmp_path / ".dcc-mcp" / "receipts" / "godot.json"
    foreign_bytes = b'{"receipt_type": "foreign-owner"}\n'

    real_inspect = install_module._inspect_install
    replaced = {"done": False}

    def fail_after_receipt_with_foreign_writer(project: Path):
        state = real_inspect(project)
        if state["receipt"] is not None and not replaced["done"]:
            replaced["done"] = True
            # A concurrent writer replaces our receipt just before rollback.
            receipt.parent.mkdir(parents=True, exist_ok=True)
            receipt.write_bytes(foreign_bytes)
            state["install_state"] = "partial"
        return state

    monkeypatch.setattr(install_module, "_inspect_install", fail_after_receipt_with_foreign_writer)

    code = install_module.main(["adopt", str(tmp_path), "--yes", "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 30
    assert payload["status"] == "failed"
    assert payload["steps"][1]["rollback"] == "incomplete"
    assert receipt.read_bytes() == foreign_bytes


def test_remove_receipt_if_unchanged_rejects_changed_content(tmp_path: Path):
    """The receipt-removal helper refuses to delete a changed receipt."""
    from dcc_mcp_godot.install_project import remove_receipt_if_unchanged

    receipt = tmp_path / ".dcc-mcp" / "receipts" / "godot.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_bytes(b'{"owner": "us"}\n')
    with pytest.raises(ReceiptError, match="receipt_changed"):
        remove_receipt_if_unchanged(tmp_path, b'{"owner": "someone-else"}\n')
    assert receipt.exists()

    remove_receipt_if_unchanged(tmp_path, b'{"owner": "us"}\n')
    assert not receipt.exists()
