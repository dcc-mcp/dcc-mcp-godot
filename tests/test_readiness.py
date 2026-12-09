import logging

from dcc_mcp_godot.readiness import BridgeReadinessMonitor


class RecordingBinder:
    def __init__(self):
        self.states = []

    def mark_dispatcher_ready(self, ready, **kwargs):
        self.states.append({"dispatcher": ready, **kwargs})


def test_bridge_readiness_tracks_disconnect_and_reconnect():
    connected = [False]
    binder = RecordingBinder()
    monitor = BridgeReadinessMonitor(binder, lambda: connected[0])

    assert monitor.refresh() is False
    assert binder.states[-1] == {
        "dispatcher": True,
        "dcc_ready": False,
        "host_execution_bridge_ready": False,
        "main_thread_executor_ready": False,
    }

    connected[0] = True
    assert monitor.refresh() is True
    assert binder.states[-1]["dcc_ready"] is True
    assert binder.states[-1]["host_execution_bridge_ready"] is True
    assert binder.states[-1]["main_thread_executor_ready"] is True

    monitor.stop()
    assert binder.states[-1]["dcc_ready"] is False


def test_bridge_readiness_logs_only_transitions_with_failing_bits(caplog):
    connected = [False]
    monitor = BridgeReadinessMonitor(RecordingBinder(), lambda: connected[0])

    with caplog.at_level(logging.INFO, logger="dcc_mcp_godot.readiness"):
        monitor.refresh()
        monitor.refresh()
        connected[0] = True
        monitor.refresh()
        monitor.refresh()
        connected[0] = False
        monitor.refresh()

    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "Godot readiness transition: ready=false "
        "failing_bits=dcc,host_execution_bridge,main_thread_executor",
        "Godot readiness transition: ready=true failing_bits=none",
        "Godot readiness transition: ready=false "
        "failing_bits=dcc,host_execution_bridge,main_thread_executor",
    ]


def test_bridge_readiness_invokes_on_disconnect_only_once_per_transition():
    connected = [True]
    invalidations = []
    monitor = BridgeReadinessMonitor(
        RecordingBinder(),
        lambda: connected[0],
        on_disconnect=lambda: invalidations.append(True),
    )

    assert monitor.refresh() is True
    assert invalidations == []
    connected[0] = False
    assert monitor.refresh() is False
    assert invalidations == [True]
    # Repeated refresh while disconnected must not repeat the invalidation.
    assert monitor.refresh() is False
    assert invalidations == [True]
    connected[0] = True
    assert monitor.refresh() is True
    connected[0] = False
    assert monitor.refresh() is False
    assert invalidations == [True, True]
