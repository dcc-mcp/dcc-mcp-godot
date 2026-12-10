"""Unit coverage for the real-export probe readiness gate.

The real-export CI lane is the only path that calls tools against a freshly
started editor without first checking /v1/readyz. A connected loopback bridge
is not a ready backend: until the adapter publishes every host execution bit,
tools/call is refused with -32002. These tests pin that gate without needing a
Godot host.
"""

from __future__ import annotations

import probe_export_jobs as probe


def _ready_report() -> dict:
    return {bit: True for bit in probe.READY_BITS}


def test_readiness_needs_every_execution_bit() -> None:
    ready = _ready_report()
    # The exact refusal from the failing CI run: process/catalog/dispatcher
    # were true, but the host execution path was still red.
    ci_refusal = {
        "process": True,
        "dcc": False,
        "skill_catalog": True,
        "dispatcher": True,
        "host_execution_bridge": False,
        "main_thread_executor": False,
    }
    assert all(bool(ci_refusal.get(bit)) for bit in probe.READY_BITS) is False
    assert all(bool(ready.get(bit)) for bit in probe.READY_BITS) is True
    for bit in probe.READY_BITS:
        assert all(bool({**ready, bit: False}.get(b)) for b in probe.READY_BITS) is False


def test_probe_waits_for_readiness_before_any_tool_call() -> None:
    # The wait must sit between the bridge connection check and the first
    # tools/call path, otherwise the gate cannot prevent the -32002 refusal.
    source = (probe.Path(__file__).parents[0] / "probe_export_jobs.py").read_text(encoding="utf-8")
    connected = source.index("while not get_bridge().is_connected()")
    waited = source.index("wait_for_backend_ready(server.mcp_url)")
    first_inventory = source.index("inventory()", waited)
    assert connected < waited < first_inventory
