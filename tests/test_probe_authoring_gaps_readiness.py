"""Unit coverage for the authoring-gaps probe readiness gate.

The probe runs against a real editor on CI, where a connection to the loopback
bridge is not the same as a ready backend. These tests pin the decision logic
without needing a Godot host, so a regression that drops the gate fails fast in
the ordinary unit matrix instead of as a flaky editor smoke.
"""

from __future__ import annotations

import probe_authoring_gaps as probe


def _ready_report() -> dict:
    return {bit: True for bit in probe.READY_BITS}


def test_connected_bridge_without_execution_bits_is_not_ready() -> None:
    # The exact report from the failing CI run: the bridge was connected and
    # process/skill_catalog/dispatcher were true, but the host execution path
    # was still red, so the first tools/call was refused with -32002.
    ci_refusal = {
        "process": True,
        "dcc": False,
        "skill_catalog": True,
        "dispatcher": True,
        "host_execution_bridge": False,
        "main_thread_executor": False,
    }
    assert probe.readiness_ready(ci_refusal) is False


def test_readiness_needs_every_execution_bit() -> None:
    ready = _ready_report()
    assert probe.readiness_ready(ready) is True
    for bit in probe.READY_BITS:
        assert probe.readiness_ready({**ready, bit: False}) is False
    assert probe.readiness_ready({}) is False
    assert probe.readiness_ready(None) is False


def test_readyz_endpoint_derives_from_mcp_url() -> None:
    assert probe.readyz_url("http://127.0.0.1:1234/mcp") == "http://127.0.0.1:1234/v1/readyz"


def test_probe_waits_for_readiness_before_any_tool_call() -> None:
    # The wait must sit between the bridge connection check and the first
    # tools/call, otherwise the gate cannot prevent the -32002 refusal.
    source = (probe.ROOT / "tests" / "probe_authoring_gaps.py").read_text(encoding="utf-8")
    connected = source.index('check(bridge.get_bridge().is_connected(), "bridge connection")')
    waited = source.index("wait_for_ready(server.mcp_url)")
    first_call = source.index('call("read_project_file"')
    assert connected < waited < first_call
