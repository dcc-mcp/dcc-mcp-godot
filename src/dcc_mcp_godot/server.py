"""Godot MCP server composition and lifecycle."""

from __future__ import annotations

import os
import signal
import threading
from pathlib import Path
from typing import Any, Optional

from dcc_mcp_core import AdapterReadinessBinder, DccServerOptions, HostExecutionBridge
from dcc_mcp_core.host import QueueDispatcher, StandaloneHost
from dcc_mcp_core.server_base import DccServerBase

from .__version__ import __version__
from .bridge import call_host, get_bridge, start_bridge, stop_bridge
from .client_config import register_client_config_tool
from .context import GodotContextMonitor, GodotContextPublisher
from .dispatcher import GodotBridgeDispatcher
from .domain_policy import (
    cleanup_filtered_skills,
    resolve_excluded_domains,
    staged_filtered_skills,
)
from .export_jobs import configure_export_jobs, shutdown_export_jobs
from .readiness import BridgeReadinessMonitor
from .resources import register_godot_resources

DEFAULT_PORT = 0
_server: Optional["GodotMcpServer"] = None


class GodotMcpServer(DccServerBase):
    """DCC-MCP server backed by the bundled Godot EditorPlugin."""

    def __init__(
        self,
        port: Optional[int] = None,
        *,
        gateway_port: Optional[int] = None,
        registry_dir: Optional[str] = None,
        enable_gateway_failover: bool = True,
        strict_gateway: bool = False,
        enable_file_logging: bool = True,
        enable_job_persistence: bool = True,
        enable_telemetry: bool = True,
        enable_checkpoint_persistence: bool = True,
        enable_checkpoint_tools: bool = True,
        job_retention_hours: Optional[int] = None,
        checkpoint_path: Optional[str] = None,
    ) -> None:
        """Compose Godot with Core's public gateway and observability options.

        Identity, bundled skills and the host execution bridge belong to this
        adapter. Log and job paths use Core's documented process environment;
        see ``docs/server-configuration.md``. Construction does not start the
        bridge, host driver or MCP listener; call ``start`` explicitly.

        Domain exclusion and progressive-stub visibility are resolved from
        environment configuration; see ``domain_policy.py`` and the CLI.
        """
        self._excluded_domains = resolve_excluded_domains()
        # Core's built-in search_skills/list_skills tools read the native skill
        # catalog directly and ignore adapter-level allowlists. Stage a filtered
        # copy of the bundled skills so excluded domains never enter discovery.
        source_skills = Path(__file__).resolve().parent / "skills"
        self._filtered_skills = staged_filtered_skills(source_skills, self._excluded_domains)
        skills_dir = self._filtered_skills or source_skills
        self._export_jobs_directory = (
            Path(
                registry_dir
                or os.environ.get(
                    "DCC_MCP_REGISTRY_DIR", str(Path.home() / ".dcc-mcp" / "registry")
                )
            )
            / "godot-export-jobs"
        )
        self._host_dispatcher = QueueDispatcher()
        self._host_driver = StandaloneHost(
            self._host_dispatcher,
            thread_name="dcc-mcp-godot-host",
        )
        execution_bridge = HostExecutionBridge(
            dispatcher=GodotBridgeDispatcher(),
            host_dispatcher=self._host_dispatcher,
            default_thread_affinity="main",
            default_execution="sync",
            default_timeout_hint_secs=60,
        )
        options = DccServerOptions.from_env(
            "godot",
            skills_dir,
            port=port,
            server_name="dcc-mcp-godot",
            server_version=__version__,
            execution_bridge=execution_bridge,
            gateway_port=gateway_port,
            registry_dir=registry_dir,
            enable_gateway_failover=enable_gateway_failover,
            strict_gateway=strict_gateway,
            enable_file_logging=enable_file_logging,
            enable_job_persistence=enable_job_persistence,
            enable_telemetry=enable_telemetry,
            enable_checkpoint_persistence=enable_checkpoint_persistence,
            enable_checkpoint_tools=enable_checkpoint_tools,
            job_retention_hours=job_retention_hours,
            checkpoint_path=checkpoint_path,
        )
        self._godot_options = options
        # Stub visibility follows Core's documented resolution (global / per-DCC
        # env, then config). Keep Core's original default of advertising the full
        # progressive surface: hiding stubs is an explicit opt-in via --hide-stubs
        # or DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST=1, because no verified
        # client cap requires the reduced default (VS Code's cap is 128 > 78).
        super().__init__(options=options)
        # Register the loopback-only client-config tool next to Core's built-ins,
        # before start(). It is a Python-handler registry entry with no external
        # source file, so loading YAML skills cannot silently override it.
        register_client_config_tool(self._server, dcc_name=options.dcc_name)
        self._readiness_binder = AdapterReadinessBinder(
            self,
            dcc_ready_probe=self._bridge_connected,
        )
        self._godot_resources = register_godot_resources(
            self,
            call_host=call_host,
            is_connected=self._bridge_connected,
        )
        self._readiness_monitor = BridgeReadinessMonitor(
            self._readiness_binder,
            self._bridge_connected,
            on_disconnect=self._godot_resources.invalidate_context,
        )
        # The snapshot read may span a disconnect. Capture the cache generation
        # before the read so a late snapshot cannot revive invalidated state.
        self._context_publisher = GodotContextPublisher(
            call_host=call_host,
            publish=self.update_gateway_metadata,
            on_snapshot=self._godot_resources.update_context,
            generation_provider=lambda: self._godot_resources.connection_generation,
        )
        self._context_monitor = GodotContextMonitor(
            self._context_publisher,
            is_connected=self._bridge_connected,
        )

    @property
    def options(self) -> DccServerOptions:
        """Resolved, immutable construction options for launch controllers."""
        return self._godot_options

    @property
    def excluded_domains(self) -> frozenset[str]:
        """Bundled domains excluded from this server's advertised tool surface."""
        return self._excluded_domains

    def surface_report(self) -> dict[str, Any]:
        """Return a serializable summary of the resolved tool surface."""
        from .domain_policy import surface_summary

        return surface_summary(len(self.list_skills()), self._excluded_domains)

    def register_builtin_actions(self, *args: Any, **kwargs: Any) -> None:
        """Discover skills, blocking any domain excluded by policy."""
        from .domain_policy import skill_name_for_domain

        excluded_skills = {
            skill_name_for_domain(domain)
            for domain in self._excluded_domains
            if skill_name_for_domain(domain)
        }
        if excluded_skills:

            def _block_excluded(skill: Any) -> Any:
                name = skill["name"] if isinstance(skill, dict) else getattr(skill, "name", "")
                if name in excluded_skills:
                    raise ValueError(f"Godot domain excluded by policy: {name}")
                return skill

            self.set_skill_load_transform(_block_excluded)
        super().register_builtin_actions(*args, **kwargs)

    def start(self, **kwargs: Any) -> Any:
        export_configured = False
        core_started = False
        try:
            start_bridge()
            configure_export_jobs(self._export_jobs_directory)
            export_configured = True
            self._host_driver.start()
            self._readiness_monitor.start()
            handle = super().start(**kwargs)
            core_started = True
            self._context_monitor.start()
            return handle
        except Exception:
            try:
                if export_configured:
                    shutdown_export_jobs()
            finally:
                try:
                    self._context_monitor.stop()
                finally:
                    try:
                        self._readiness_monitor.stop()
                    finally:
                        try:
                            if core_started:
                                super().stop()
                        finally:
                            try:
                                self._host_driver.stop()
                            finally:
                                stop_bridge()
            self._cleanup_filtered_skills()
            raise

    def stop(self) -> None:
        try:
            shutdown_export_jobs()
        finally:
            try:
                self._context_monitor.stop()
                self._readiness_monitor.stop()
                super().stop()
            finally:
                try:
                    self._host_driver.stop()
                finally:
                    stop_bridge()
        self._cleanup_filtered_skills()

    def _cleanup_filtered_skills(self) -> None:
        """Remove the staged filtered skills directory, if one was created."""
        staged = getattr(self, "_filtered_skills", None)
        if staged is not None:
            cleanup_filtered_skills(staged, Path(__file__).resolve().parent / "skills")
            self._filtered_skills = None

    def _version_string(self) -> str:
        return os.environ.get("DCC_MCP_GODOT_VERSION", "unknown")

    @staticmethod
    def _bridge_connected() -> bool:
        """Return the current process-wide bridge state, including after restart."""
        return get_bridge().is_connected()


def start_server(port: Optional[int] = None) -> GodotMcpServer:
    global _server
    if _server is None or not _server.is_running:
        _server = GodotMcpServer(port)
        _server.register_builtin_actions()
        _server.start()
    return _server


def stop_server() -> None:
    global _server
    if _server is not None:
        _server.stop()
        _server = None


def main() -> None:
    """Run the standalone adapter until interrupted."""
    stopped = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    start_server()
    try:
        stopped.wait()
    finally:
        stop_server()


if __name__ == "__main__":
    main()
