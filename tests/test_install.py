import importlib
import json
import subprocess
from pathlib import Path

import pytest

from dcc_mcp_godot import install as install_module
from dcc_mcp_godot import install_verify
from dcc_mcp_godot.install import PLUGIN_PATH, install_addon, main
from dcc_mcp_godot.install_contract import INSTALL_SOP_DOCUMENT_SCHEMA_VERSION


def _published_artifact_revision():
    """The ``-vN`` revision of Core's published schema artifact, or ``None``.

    Read from the artifact's canonical ``$id`` rather than imported from Core, so
    the assertion below holds across the whole supported Core range instead of
    depending on a symbol Core has already renamed once.
    """
    try:
        from dcc_mcp_godot.install_contract import load_install_sop_schema

        schema = load_install_sop_schema()
    except (ImportError, RuntimeError, TypeError, ValueError):
        return None
    if not isinstance(schema, dict):
        return None
    identifier = schema.get("$id")
    if not isinstance(identifier, str) or "-v" not in identifier:
        return None
    try:
        return int(identifier.rsplit("-v", 1)[-1].split(".", 1)[0])
    except ValueError:
        return None


def test_standard_install_dry_run_returns_plan_without_writing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )

    exit_code = main(
        [
            "install",
            str(tmp_path),
            "--dcc-path",
            str(godot),
            "--dry-run",
            "--yes",
            "--json",
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    # The report field is pinned by the shipped schema, and is deliberately not
    # the schema *artifact* revision (the ``-vN`` suffix, 2 since Core 0.20.34):
    # that counter never belongs in a report document. Asserting the field
    # against the emitted constant proved nothing, which is how a report the
    # schema rejects stayed green here.
    assert payload["schema_version"] == INSTALL_SOP_DOCUMENT_SCHEMA_VERSION
    assert payload["schema_version"] == 1
    # Core only separates the artifact revision from the document version from
    # 0.20.34 on, and the declared floor is 0.19.45; below that both are 1 and a
    # report has nothing to get wrong, so only assert the two apart when they
    # are actually distinguishable.
    artifact_revision = _published_artifact_revision()
    if artifact_revision is not None and artifact_revision != INSTALL_SOP_DOCUMENT_SCHEMA_VERSION:
        assert payload["schema_version"] != artifact_revision
    assert payload["dcc_type"] == "godot"
    assert payload["status"] == "planned"
    assert payload["verify"]["directly_usable"] is False
    assert not (tmp_path / "addons" / "dcc_mcp_godot").exists()


def test_canonical_console_routes_standard_lifecycle_verbs(monkeypatch: pytest.MonkeyPatch):
    cli = importlib.import_module("dcc_mcp_godot.cli")
    received: list[list[str]] = []

    def run_install(arguments: list[str]) -> int:
        received.append(arguments)
        return 40

    monkeypatch.setattr(install_module, "main", run_install)

    assert cli.main(["verify", "project", "--json"]) == 40
    assert received == [["verify", "project", "--json"]]


def test_standard_install_enables_plugin_and_records_receipt(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    project_file = tmp_path / "project.godot"
    project_file.write_text('[application]\nconfig/name="Install test"\n', encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
        raising=False,
    )

    exit_code = main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])

    assert exit_code == 50
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "requires_restart"
    assert payload["verify"]["directly_usable"] is False
    assert (tmp_path / "addons" / "dcc_mcp_godot" / "plugin.cfg").is_file()
    assert "res://addons/dcc_mcp_godot/plugin.cfg" in project_file.read_text(encoding="utf-8")
    assert Path(payload["receipt_path"]).is_file()


def test_status_reports_a_complete_receipt_owned_install(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    project_file = tmp_path / "project.godot"
    project_file.write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()

    exit_code = main(["status", str(tmp_path), "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["install_state"] == "installed"
    assert payload["verify"]["directly_usable"] is False


def test_verify_fails_closed_when_no_live_godot_instance_is_ready(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()

    monkeypatch.setattr(
        install_verify,
        "run_probe_command",
        lambda command: subprocess.CompletedProcess(command, 0, "", ""),
    )
    monkeypatch.setattr(
        install_verify,
        "query_runtime_state",
        lambda *_args, **_kwargs: {
            "entries": [
                {
                    "dcc_type": "godot",
                    "instance_id": "idle-instance",
                    "mcp_url": "http://idle-instance/mcp",
                }
            ]
        },
    )
    monkeypatch.setattr(
        install_verify,
        "_call_core_tool",
        lambda *_args, **_kwargs: {
            "success": False,
            "status": "probe_failed",
            "message": "no ready instance",
        },
    )

    exit_code = main(["verify", str(tmp_path), "--json"])

    assert exit_code == 40
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert payload["verify"] == {
        "directly_usable": False,
        "failure_stage": "readiness",
        "failure_reason": "no ready instance",
    }


def test_verify_binds_the_typed_ping_to_the_matching_project_instance(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()

    monkeypatch.setattr(
        install_verify,
        "run_probe_command",
        lambda command: subprocess.CompletedProcess(command, 0, "", ""),
    )
    monkeypatch.setattr(
        install_verify,
        "query_runtime_state",
        lambda *_args, **_kwargs: {
            "entries": [
                {
                    "dcc_type": "godot",
                    "instance_id": "wrong-instance",
                    "mcp_url": "http://wrong-instance/mcp",
                },
                {
                    "dcc_type": "godot",
                    "instance_id": "right-instance",
                    "mcp_url": "http://right-instance/mcp",
                },
            ]
        },
    )

    def probe(url: str, tool: str, _arguments: object, **_kwargs: object) -> dict[str, object]:
        if tool.endswith("get_project_info"):
            project_path = str(tmp_path if "right-instance" in url else tmp_path / "other")
            return {
                "success": True,
                "result": {"structuredContent": {"context": {"project_path": project_path}}},
            }
        return {"success": True, "result": {}}

    monkeypatch.setattr(install_verify, "_call_core_tool", probe, raising=False)

    exit_code = main(["verify", str(tmp_path), "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verify"]["directly_usable"] is True
    assert payload["instance_id"] == "right-instance"


def test_verify_uses_core_readiness_when_external_cli_is_absent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()
    monkeypatch.setattr(
        install_verify,
        "run_probe_command",
        lambda command: subprocess.CompletedProcess(command, 0, "", ""),
    )
    registry_attempts: list[int] = []

    def query_registry(*_args: object, **_kwargs: object) -> dict[str, object]:
        registry_attempts.append(1)
        if len(registry_attempts) == 1:
            raise PermissionError("registry is briefly locked")
        return {
            "entries": [
                {
                    "dcc_type": "godot",
                    "role": "runtime",
                    "instance_id": "godot-instance",
                    "mcp_url": "http://127.0.0.1:1/mcp",
                }
            ]
        }

    monkeypatch.setattr(install_verify, "query_runtime_state", query_registry)

    def probe(_url: str, tool: str, _arguments: object, **_kwargs: object) -> dict[str, object]:
        if tool.endswith("get_project_info"):
            return {
                "success": True,
                "result": {"structuredContent": {"context": {"project_path": str(tmp_path)}}},
            }
        return {"success": True, "result": {}}

    monkeypatch.setattr(install_verify, "_call_core_tool", probe, raising=False)

    exit_code = main(["verify", str(tmp_path), "--instance-id", "godot-instance", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verify"]["directly_usable"] is True
    assert payload["instance_id"] == "godot-instance"
    assert len(registry_attempts) == 2


def test_uninstall_consumes_receipt_and_preserves_unowned_project_content(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    project_file = tmp_path / "project.godot"
    project_file.write_text('[application]\nconfig/name="Keep me"\n', encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()
    unrelated = tmp_path / "addons" / "user_addon" / "plugin.cfg"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("[plugin]\n", encoding="utf-8")

    exit_code = main(["uninstall", str(tmp_path), "--yes", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert not (tmp_path / "addons" / "dcc_mcp_godot").exists()
    assert not (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").exists()
    assert unrelated.is_file()
    config = project_file.read_text(encoding="utf-8")
    assert 'config/name="Keep me"' in config
    assert PLUGIN_PATH not in config


def test_upgrade_replaces_owned_files_while_preserving_unowned_extras(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    command = [str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"]
    main(["install", *command])
    capsys.readouterr()
    stale = tmp_path / "addons" / "dcc_mcp_godot" / "removed_in_upgrade.gd"
    stale.write_text("stale", encoding="utf-8")

    exit_code = main(["upgrade", *command])

    assert exit_code == 50
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "requires_restart"
    assert stale.read_text(encoding="utf-8") == "stale"
    assert (tmp_path / "addons" / "dcc_mcp_godot" / "plugin.cfg").is_file()


def test_mutating_lifecycle_requires_explicit_yes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")

    exit_code = main(["install", str(tmp_path), "--json"])

    assert exit_code == 10
    payload = json.loads(capsys.readouterr().out)
    assert payload["verify"]["failure_reason"] == "confirmation_required"
    assert not (tmp_path / "addons" / "dcc_mcp_godot").exists()


def test_uninstall_dry_run_is_zero_write(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])
    capsys.readouterr()

    exit_code = main(["uninstall", str(tmp_path), "--dry-run", "--yes", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "planned"
    assert (tmp_path / "addons" / "dcc_mcp_godot" / "plugin.cfg").is_file()
    assert (tmp_path / ".dcc-mcp" / "receipts" / "godot.json").is_file()


def test_unowned_partial_install_fails_closed_without_overwrite(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    partial = tmp_path / "addons" / "dcc_mcp_godot"
    partial.mkdir(parents=True)
    (partial / "stale.gd").write_text("stale", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )

    exit_code = main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])

    assert exit_code == 30
    payload = json.loads(capsys.readouterr().out)
    assert payload["verify"]["failure_reason"] == "ownership_conflict"
    assert (partial / "stale.gd").read_text(encoding="utf-8") == "stale"
    assert not (partial / "plugin.cfg").exists()


def test_preflight_checks_the_selected_python_floor_before_writing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    godot = tmp_path / "godot"
    python = tmp_path / "python"
    godot.touch()
    python.touch()

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[0] == str(godot.resolve()):
            return subprocess.CompletedProcess(command, 0, "4.4.1.stable\n", "")
        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps({"python": "3.8.18", "core": "0.20.11"}) + "\n",
            "",
        )

    monkeypatch.setattr(install_module.subprocess, "run", run)

    exit_code = main(
        [
            "install",
            str(tmp_path),
            "--dcc-path",
            str(godot),
            "--python",
            str(python),
            "--yes",
            "--json",
        ]
    )

    assert exit_code == 10
    payload = json.loads(capsys.readouterr().out)
    assert payload["verify"]["failure_reason"] == "preflight_failed"
    assert payload["steps"][0]["error_type"] == "ValueError"
    assert not (tmp_path / "addons" / "dcc_mcp_godot").exists()


def test_failed_receipt_commit_rolls_back_addon_and_project_settings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    project_file = tmp_path / "project.godot"
    original = '[application]\nconfig/name="Rollback"\n'
    project_file.write_text(original, encoding="utf-8")
    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    legacy = destination / "legacy.gd"
    legacy.write_text("keep", encoding="utf-8")
    godot = tmp_path / "godot"
    godot.touch()
    monkeypatch.setattr(
        install_module,
        "_probe_godot",
        lambda _path: {"path": str(godot), "version": "4.4.1", "version_tuple": (4, 4, 1)},
    )
    monkeypatch.setattr(
        install_module,
        "_write_receipt",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("receipt failed")),
    )

    exit_code = main(["install", str(tmp_path), "--dcc-path", str(godot), "--yes", "--json"])

    assert exit_code == 30
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert legacy.read_text(encoding="utf-8") == "keep"
    assert not (destination / "plugin.cfg").exists()
    assert project_file.read_text(encoding="utf-8") == original


def test_install_addon_copies_packaged_plugin(tmp_path: Path):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")

    destination = install_addon(tmp_path)

    assert (destination / "plugin.cfg").is_file()
    assert (destination / "commands.gd").is_file()
    with pytest.raises(FileExistsError):
        install_addon(tmp_path)


def test_install_addon_requires_godot_project(tmp_path: Path):
    with pytest.raises(ValueError, match="project.godot"):
        install_addon(tmp_path)


def test_install_addon_writes_a_verifiable_manifest(tmp_path: Path):
    from dcc_mcp_godot import addon_manifest

    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")

    destination = install_addon(tmp_path)
    document = addon_manifest.load_manifest(destination)
    assert document is not None
    report = addon_manifest.verify_manifest(destination, document)
    assert report["ok"] is True
    assert report["verified_files"] > 0


def test_release_install_refuses_to_regenerate_a_missing_or_invalid_manifest(
    tmp_path: Path, monkeypatch
) -> None:
    """A release payload must fail closed instead of self-certifying its bytes.

    When the packaged addon ships a manifest (as release wheels do), an install
    whose copied manifest is missing or invalid must be refused. Regenerating a
    digest from the staged bytes would make integrity verification circular.
    """
    from dcc_mcp_godot import addon_manifest, install_project

    # This fixture builds an unsigned manifest; a configured signing key would
    # make the verification under test fail for an unrelated reason.
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")
    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")

    # Simulate a release source that ships a manifest. Keep the source separate
    # from the install destination so deleting the destination manifest does not
    # also delete the source manifest.
    source = tmp_path / "release-source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    monkeypatch.setattr(install_project, "addon_source", lambda: source)
    # Release status is independent of manifest presence: force it via metadata
    # so a missing manifest fails closed instead of being misread as dev mode.
    monkeypatch.setattr(install_project, "_source_is_release", lambda: True)
    document = addon_manifest.build_manifest(source)
    manifest_text = json.dumps(document, sort_keys=True, indent=2) + "\n"
    (source / addon_manifest.MANIFEST_NAME).write_text(manifest_text, encoding="utf-8")
    (destination / addon_manifest.MANIFEST_NAME).write_text(manifest_text, encoding="utf-8")

    # A clean release install verifies the shipped manifest without regenerating.
    install_project._write_installed_manifest(destination)
    assert addon_manifest.load_manifest(destination) == document

    # A missing manifest must be refused, not minted from the staged bytes.
    (destination / addon_manifest.MANIFEST_NAME).unlink()
    with pytest.raises(install_project.ReceiptError, match="installed_addon_manifest"):
        install_project._write_installed_manifest(destination)
    assert not (destination / addon_manifest.MANIFEST_NAME).exists()

    # An unreadable/invalid manifest must also be refused.
    (destination / addon_manifest.MANIFEST_NAME).write_text("not json", encoding="utf-8")
    with pytest.raises(install_project.ReceiptError, match="installed_addon_manifest"):
        install_project._write_installed_manifest(destination)
    assert (destination / addon_manifest.MANIFEST_NAME).read_text(encoding="utf-8") == "not json"


def test_receipt_records_shipped_manifest_once(tmp_path: Path, monkeypatch) -> None:
    """A release source shipping a manifest must not duplicate it in the receipt.

    The source loop already records every shipped file. Appending the manifest
    a second time produced ``owned_path_duplicate`` and made a normal wheel
    install impossible to validate.
    """
    from dcc_mcp_godot import addon_manifest, install_project

    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    project = tmp_path / "project"
    project.mkdir()
    (project / "project.godot").write_text("[application]\n", encoding="utf-8")
    destination = project / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)

    source = tmp_path / "source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    document = addon_manifest.build_manifest(source)
    (source / addon_manifest.MANIFEST_NAME).write_text(
        json.dumps(document, sort_keys=True), encoding="utf-8"
    )
    monkeypatch.setattr(install_project, "addon_source", lambda: source)
    # Ship the same manifest bytes into the installed tree.
    import shutil

    for item in source.iterdir():
        if item.is_file():
            shutil.copy2(item, destination / item.name)

    receipt_path = install_project.write_receipt(
        project,
        destination,
        plugin_config_action="entry_added",
        godot={"path": str(tmp_path / "godot"), "version": "4.4.1"},
        python=Path("python"),
    )
    entries = json.loads(receipt_path.read_text(encoding="utf-8"))["owned_files"]
    paths = [entry["path"] for entry in entries]
    assert len(paths) == len(set(paths))
    # The installed tree validates without an owned_path_duplicate error.
    loaded, owned = install_project.validate_receipt(project)
    assert len(owned) == len(paths)


def test_unowned_files_survive_a_release_upgrade(tmp_path: Path, monkeypatch) -> None:
    """An upgrade preserves unowned files and still verifies the release manifest."""
    from dcc_mcp_godot import addon_manifest, install_project

    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    project = tmp_path / "project"
    project.mkdir()
    destination = project / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")

    source = tmp_path / "source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    monkeypatch.setattr(install_project, "addon_source", lambda: source)
    monkeypatch.setattr(install_project, "_source_is_release", lambda: True)
    document = addon_manifest.build_manifest(source)
    manifest = json.dumps(document, sort_keys=True)
    (source / addon_manifest.MANIFEST_NAME).write_text(manifest, encoding="utf-8")

    # An unowned file created by a previous install must be preserved and must
    # not make verification of the owned release files fail.
    (destination / "user-note.txt").write_text("keep me\n", encoding="utf-8")
    (destination / addon_manifest.MANIFEST_NAME).write_text(manifest, encoding="utf-8")

    backup = install_project.stage_addon(destination)
    assert backup is not None
    assert (destination / "user-note.txt").read_text(encoding="utf-8") == "keep me\n"
    assert addon_manifest.load_manifest(destination) is not None


def test_dev_source_tree_still_mints_a_local_manifest(tmp_path: Path, monkeypatch) -> None:
    """Editable/dev checkout (no shipped manifest) still gets a local manifest."""
    from dcc_mcp_godot import addon_manifest, install_project

    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    empty_source = tmp_path / "source"
    empty_source.mkdir()
    monkeypatch.setattr(install_project, "addon_source", lambda: empty_source)
    monkeypatch.setattr(install_project, "_source_is_release", lambda: False)
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    install_project._write_installed_manifest(destination)
    document = addon_manifest.load_manifest(destination)
    assert document is not None
    assert document["signed"] is False


def test_release_install_enforces_signature_policy(tmp_path: Path, monkeypatch) -> None:
    """A configured signing key must make release installs require a valid HMAC.

    Matching checksums in an unsigned replacement manifest are not enough when
    the operator has configured signing enforcement; the same tree is rejected
    by `verify-addon` under that policy.
    """
    from dcc_mcp_godot import addon_manifest, install_project

    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    # The release source defines the files that must be covered by the manifest.
    source = tmp_path / "release-source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    monkeypatch.setattr(install_project, "addon_source", lambda: source)

    # Build an unsigned manifest: valid checksums, no signature.
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)
    document = addon_manifest.build_manifest(destination)
    (destination / addon_manifest.MANIFEST_NAME).write_text(
        json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    assert install_project._verify_shipped_manifest(destination) is True

    # With a key configured, the same unsigned manifest must be rejected.
    monkeypatch.setenv(addon_manifest.SIGNING_KEY_ENV, "test-signing-key")
    assert install_project._verify_shipped_manifest(destination) is False


def test_verify_manifest_rejects_undeclared_release_file(tmp_path: Path, monkeypatch) -> None:
    """A manifest omitting a release-owned file must fail even with extras allowed."""
    from dcc_mcp_godot import addon_manifest, install_project

    source = tmp_path / "release-source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Demo\n", encoding="utf-8")
    (source / "capabilities.gd").write_text("extends Node\n", encoding="utf-8")
    monkeypatch.setattr(install_project, "addon_source", lambda: source)
    monkeypatch.delenv(addon_manifest.SIGNING_KEY_ENV, raising=False)

    # Manifest declares only plugin.cfg; capabilities.gd is omitted.
    declared = {"plugin.cfg": addon_manifest.build_manifest(source)["files"]["plugin.cfg"]}
    document = {
        "schema": addon_manifest.MANIFEST_SCHEMA,
        "algorithm": "sha256",
        "files": declared,
        "signed": False,
    }
    destination = tmp_path / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    for name in ("plugin.cfg", "capabilities.gd"):
        (destination / name).write_bytes((source / name).read_bytes())
    (destination / addon_manifest.MANIFEST_NAME).write_text(
        json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    assert install_project._verify_shipped_manifest(destination) is False


def test_legacy_force_failure_preserves_installed_addon(tmp_path: Path, monkeypatch) -> None:
    """A rejected legacy --force update must leave the old addon in place."""
    from dcc_mcp_godot import install_project

    project = tmp_path / "project"
    destination = project / "addons" / "dcc_mcp_godot"
    destination.mkdir(parents=True)
    (destination / "plugin.cfg").write_text("[plugin]\nname=Installed\n", encoding="utf-8")
    (project / "project.godot").write_text("[application]\n", encoding="utf-8")

    source = tmp_path / "release-source"
    source.mkdir()
    (source / "plugin.cfg").write_text("[plugin]\nname=Update\n", encoding="utf-8")
    monkeypatch.setattr(install_project, "addon_source", lambda: source)

    def _reject(_destination):
        raise install_project.ReceiptError("installed_addon_manifest_missing_or_invalid")

    monkeypatch.setattr(install_project, "_write_installed_manifest", _reject)
    with pytest.raises(install_project.ReceiptError):
        install_project.install_addon(project, overwrite=True)
    assert (destination / "plugin.cfg").read_text(encoding="utf-8") == "[plugin]\nname=Installed\n"
