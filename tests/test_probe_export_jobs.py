"""Offline artifact guards; not a substitute for native/browser execution."""

import hashlib
import struct

import pytest
from probe_export_jobs import inspect_clean_pck


def fixture(path, version=3, name="res://project.binary", config=b"ECFG-clean", flags=0):
    raw = bytearray(512 + len(config))
    raw[:32] = struct.pack("<4sIIIIIQ", b"GDPC", version, 4, 6, 3, flags, 0)
    if version in (3, 4):
        struct.pack_into("<Q", raw, 32, 128)
        offset = 128
    else:
        offset = 96
    name = name.encode()
    entry = (
        struct.pack("<II", 1, len(name))
        + name
        + struct.pack("<QQ", 512, len(config))
        + hashlib.md5(config).digest()
        + struct.pack("<I", 0)
    )
    raw[offset : offset + len(entry)] = entry
    raw[512:] = config
    path.write_bytes(raw)
    return path


@pytest.mark.parametrize("version", [2, 3, 4])
def test_clean_pck_formats(tmp_path, version):
    result = inspect_clean_pck(fixture(tmp_path / "test.pck", version=version))
    assert result["entries"] == ["res://project.binary"]


@pytest.mark.parametrize(
    "params",
    [
        {"config": b"autoload/DccMcpRuntimePeer"},
        {"name": "res://addons/control.gd"},
        {"name": "res://export_probe.gd"},
        {"name": "res://web-complete/index.pck"},
        {"flags": 1},
    ],
)
def test_control_pollution_rejected(tmp_path, params):
    with pytest.raises(ValueError):
        inspect_clean_pck(fixture(tmp_path / "test.pck", **params))


def test_truncated_pck_rejected(tmp_path):
    path = fixture(tmp_path / "test.pck")
    path.write_bytes(path.read_bytes()[:150])
    with pytest.raises(ValueError):
        inspect_clean_pck(path)


def test_all_probe_calls_are_present_in_loaded_skill_schemas():
    import ast
    from pathlib import Path

    import probe_export_jobs
    import yaml

    root = Path(__file__).parents[1]
    declared = {"load_skill"}  # Official Core bootstrap action.
    for skill in probe_export_jobs.REQUIRED_SKILLS:
        schema = yaml.safe_load(
            (root / "src/dcc_mcp_godot/skills" / skill / "tools.yaml").read_text()
        )
        declared.update(tool["name"] for tool in schema["tools"])
    source = ast.parse(Path(probe_export_jobs.__file__).read_text())
    called = {
        node.args[0].value
        for node in ast.walk(source)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "call"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert called <= declared, called - declared
    assert {
        "start_export_job",
        "get_export_job",
        "cancel_export_job",
        "execute_editor_script",
    } <= called


def test_probe_requires_exact_host_and_template_identity():
    import ast
    from pathlib import Path

    import probe_export_jobs

    source = ast.parse(Path(probe_export_jobs.__file__).read_text())
    arguments = {
        node.arg
        for node in ast.walk(source)
        if isinstance(node, ast.arg) and node.arg in {"engine_version", "template_id"}
    }
    assert arguments == {"engine_version", "template_id"}
    report = ast.unparse(source)
    assert "'engine_version': engine_version" in report
    assert "'template_id': template_id" in report


def test_browser_executable_accepts_explicit_path(monkeypatch, tmp_path):
    import probe_export_jobs

    browser = tmp_path / "browser.exe"
    browser.write_bytes(b"fixture")
    monkeypatch.setenv("DCC_MCP_BROWSER_EXECUTABLE", str(browser))
    assert probe_export_jobs.browser_executable() == str(browser.resolve())


def test_engine_tuple_requires_major_minor_patch():
    import probe_export_jobs

    assert probe_export_jobs.engine_tuple("4.7.0-stable") == (4, 7, 0)
    with pytest.raises(ValueError):
        probe_export_jobs.engine_tuple("4.7-stable")


def test_fixture_preset_has_native_required_empty_fields():
    import ast
    import configparser
    from pathlib import Path

    import probe_export_jobs

    source = ast.parse(Path(probe_export_jobs.__file__).read_text())
    literals = [
        node.value
        for node in ast.walk(source)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("[preset.0]\n")
    ]
    assert len(literals) == 1
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(literals[0])
    assert {
        "name",
        "platform",
        "runnable",
        "export_filter",
        "include_filter",
        "exclude_filter",
        "export_path",
        "script_export_mode",
    } <= set(parser["preset.0"])
    assert parser["preset.0"]["include_filter"] == '""'
    assert parser["preset.0"]["export_path"] == '""'


def test_fixture_cleans_native_memory_before_freezing_export_baseline():
    import ast
    from pathlib import Path

    import probe_export_jobs

    tree = ast.parse(Path(probe_export_jobs.__file__).read_text())
    scripts = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("@tool\n")
    ]
    assert len(scripts) == 1
    script = scripts[0]
    assert 'for key in ["autoload/DccMcpRuntimePeer", "editor_plugins/enabled"]:' in script
    assert "ProjectSettings.set_setting(key, null)" in script
    assert "ProjectSettings.save()" in script
    assert "if before != after:" in script
    assert "FileAccess.WRITE" not in script


def test_export_probe_waits_for_backend_readiness_before_editor_script():
    import ast
    from pathlib import Path

    import probe_export_jobs

    source = ast.parse(Path(probe_export_jobs.__file__).read_text())
    body = ast.unparse(source)
    assert "_wait_for_ready(server.mcp_url)" in body
    assert body.index("_wait_for_ready(server.mcp_url)") < body.index("execute_editor_script")
    assert all(bit in body for bit in probe_export_jobs.READINESS_BITS)


def test_wait_for_ready_refuses_partial_readiness(monkeypatch):
    import json

    import probe_export_jobs

    partial = {
        "process": True,
        "dcc": False,
        "skill_catalog": True,
        "dispatcher": True,
        "host_execution_bridge": False,
        "main_thread_executor": False,
    }
    calls = {"n": 0}

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(partial).encode("utf-8")

    def _urlopen(_url, timeout=10):
        calls["n"] += 1
        if calls["n"] > 2:
            raise RuntimeError("stop polling")
        return _Response()

    monkeypatch.setattr(probe_export_jobs.urllib.request, "urlopen", _urlopen)
    monkeypatch.setattr(probe_export_jobs.time, "sleep", lambda _s: None)
    monkeypatch.setattr(probe_export_jobs.time, "monotonic", lambda: 0.0)
    with pytest.raises(RuntimeError, match="stop polling"):
        probe_export_jobs._wait_for_ready("http://127.0.0.1:1/mcp")
