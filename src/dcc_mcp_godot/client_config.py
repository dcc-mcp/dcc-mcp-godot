"""Loopback-only MCP client configuration generation for the Godot adapter.

A supported MCP client is configured by writing a small config file that points
at an HTTP MCP endpoint.  This module owns the single source of truth for those
snippets: it resolves the stable gateway endpoint, enforces that every emitted
endpoint is loopback-only, and renders the ready-to-copy config for each
supported client.

The generated config never contains a non-loopback host, credentials, or an
arbitrary path.  An endpoint is accepted only when its host is ``localhost`` or
a literal loopback IP address; anything else is rejected before rendering.
The same catalog is mirrored by the in-editor panel (``client_config.gd``) and a
contract test keeps the two in sync.
"""

from __future__ import annotations

import ipaddress
import json
import os
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

from dcc_mcp_core.skill import skill_error, skill_success

SERVER_NAME = "dcc-mcp-godot"
DEFAULT_GATEWAY_PORT = 9765
GATEWAY_PORT_ENV = "DCC_MCP_GATEWAY_PORT"
MCP_PATH = "/mcp"

# Client catalog. ``format`` selects the serializer used for ``snippet``;
# ``target`` is the conventional config file the snippet is written to.
SUPPORTED_CLIENTS: tuple[dict[str, str], ...] = (
    {
        "id": "claude-code",
        "name": "Claude Code",
        "target": ".mcp.json",
        "format": "json",
    },
    {
        "id": "codex",
        "name": "Codex",
        "target": "~/.codex/config.toml",
        "format": "toml",
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "target": ".cursor/mcp.json",
        "format": "json",
    },
)

_CLIENTS_BY_ID = {client["id"]: client for client in SUPPORTED_CLIENTS}
_LOOPBACK_HOSTNAMES = frozenset({"localhost"})


class ClientConfigError(ValueError):
    """Raised for an unsupported client or a non-loopback endpoint."""


def supported_clients() -> list[dict[str, str]]:
    """Return the client catalog with stable identifiers and target files."""
    return [dict(client) for client in SUPPORTED_CLIENTS]


def resolve_gateway_endpoint(
    gateway_port: Optional[int] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    """Build the stable loopback gateway endpoint.

    ``gateway_port`` takes precedence; otherwise ``DCC_MCP_GATEWAY_PORT`` is
    honoured and an invalid or out-of-range value falls back to 9765.  The result
    is always a loopback URL and is passed through :func:`validate_loopback_endpoint`.
    """
    env = environ if environ is not None else os.environ
    port = gateway_port
    if port is None:
        raw = env.get(GATEWAY_PORT_ENV, "").strip()
        try:
            port = int(raw) if raw else DEFAULT_GATEWAY_PORT
        except ValueError:
            port = DEFAULT_GATEWAY_PORT
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        port = DEFAULT_GATEWAY_PORT
    return validate_loopback_endpoint(f"http://127.0.0.1:{port}{MCP_PATH}")


def validate_loopback_endpoint(endpoint: str) -> str:
    """Return *endpoint* unchanged when it is loopback-only, else raise.

    Only ``http``/``https`` URLs whose host is ``localhost`` or a literal loopback
    IP address are accepted.  User info, non-loopback IPs, and names that merely
    look like loopback (for example ``localhost.example.com`` or ``127.0.0.1.``)
    are rejected, so a generated snippet can never point off-host.
    """
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ClientConfigError("An MCP endpoint is required")
    value = endpoint.strip()
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ClientConfigError(f"Malformed MCP endpoint: {exc}") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ClientConfigError("The MCP endpoint must use http or https")
    if "@" in parsed.netloc:
        raise ClientConfigError("The MCP endpoint must not contain credentials")
    try:
        # Accessing hostname/port re-parses the netloc and raises ValueError for
        # malformed IPv6 (for example a missing bracket). Normalise that into the
        # same tool error as every other bad endpoint instead of leaking it.
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ClientConfigError(f"Malformed MCP endpoint: {exc}") from exc
    if not host:
        raise ClientConfigError("The MCP endpoint is missing a host")
    if port is not None and not 1 <= port <= 65535:
        raise ClientConfigError("The MCP endpoint port must be between 1 and 65535")
    if not _is_loopback_host(host):
        raise ClientConfigError(
            "Only loopback MCP endpoints are allowed; refusing a non-loopback host"
        )
    return value


def _is_loopback_host(host: str) -> bool:
    lowered = host.lower()
    if lowered in _LOOPBACK_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _toml_string(value: str) -> str:
    """Quote a value for a TOML basic string with minimal, safe escaping."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def generate_client_config(
    client: str,
    *,
    endpoint: Optional[str] = None,
    gateway_port: Optional[int] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Generate a loopback-only config for one supported client.

    Args:
        client: One of the IDs in :data:`SUPPORTED_CLIENTS`.
        endpoint: An explicit loopback endpoint (the stable gateway endpoint is
            used when omitted).  Useful for a per-instance endpoint.
        gateway_port: Override the gateway port used for the default endpoint.
        environ: Optional environment mapping, mainly for tests.

    Returns:
        A dict with the client metadata, validated ``endpoint``, structured
        ``config``, a copyable ``snippet`` (JSON or TOML text), and a short
        ``instructions`` string describing the manual equivalent.
    """
    catalog = _CLIENTS_BY_ID.get(client)
    if catalog is None:
        supported = ", ".join(sorted(_CLIENTS_BY_ID))
        raise ClientConfigError(f"Unsupported MCP client {client!r}; choose one of: {supported}")

    resolved = validate_loopback_endpoint(
        endpoint if endpoint is not None else resolve_gateway_endpoint(gateway_port, environ)
    )
    config = _render_config(client, resolved)
    snippet = _render_snippet(catalog["format"], config)
    return {
        "client": client,
        "name": catalog["name"],
        "server_name": SERVER_NAME,
        "endpoint": resolved,
        "target": catalog["target"],
        "format": catalog["format"],
        "config": config,
        "snippet": snippet,
        "loopback": True,
        "instructions": (
            f"Save the snippet to {catalog['target']} (merge into an existing file), "
            f"then restart {catalog['name']}. The endpoint stays on this machine."
        ),
    }


def _render_config(client: str, endpoint: str) -> dict[str, Any]:
    server = {"url": endpoint}
    if client == "claude-code":
        server = {"type": "http", "url": endpoint}
    # Codex's config.toml uses [mcp_servers.<name>] with a url key; the other
    # clients use an "mcpServers" JSON object. The structured dict mirrors the
    # on-disk shape; ``snippet`` is the exact text to copy.
    key = "mcp_servers" if client == "codex" else "mcpServers"
    return {key: {SERVER_NAME: server}}


def _render_snippet(config_format: str, config: Mapping[str, Any]) -> str:
    if config_format == "json":
        return json.dumps(config, indent=2) + "\n"
    if config_format == "toml":
        server = config["mcp_servers"][SERVER_NAME]
        return f"[mcp_servers.{SERVER_NAME}]\nurl = {_toml_string(server['url'])}\n"
    raise ClientConfigError(f"Unknown config format {config_format!r}")


def build_client_config_result(
    client: str = "",
    *,
    endpoint: Optional[str] = None,
    gateway_port: Optional[int] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Return an MCP tool result envelope for a ``client_config`` call."""
    try:
        generated = generate_client_config(
            client,
            endpoint=endpoint,
            gateway_port=gateway_port,
            environ=environ,
        )
    except ClientConfigError as exc:
        return skill_error(
            str(exc),
            "invalid_client_config",
            prompt="Choose a supported client and a loopback MCP endpoint.",
            supported_clients=supported_clients(),
        )
    return skill_success(
        f"Loopback MCP config for {generated['name']} generated.",
        **generated,
    )


def register_client_config_tool(server: Any, *, dcc_name: str = SERVER_NAME) -> None:
    """Register the ``client_config`` MCP tool on an inner server.

    Mirrors Core's inline-tool pattern (diagnostics/checkpoint): the tool is a
    plain registry entry with a Python handler and an empty ``source_file`` so
    no YAML skill can overwrite it with a missing-source definition.  It is
    best-effort — a stub server without a registry or handler support is skipped.
    """
    registry = getattr(server, "registry", None)
    if registry is None:
        return
    name = "client_config"
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "client": {
                "type": "string",
                "enum": [item["id"] for item in SUPPORTED_CLIENTS],
                "description": "Client to configure: claude-code, codex, or cursor.",
            },
            "endpoint": {
                "type": "string",
                "maxLength": 500,
                "description": "Optional loopback HTTP MCP endpoint (defaults to the gateway).",
            },
        },
        "required": ["client"],
    }

    def _handle(params: Any) -> dict[str, Any]:
        args = json.loads(params) if isinstance(params, str) else (params or {})
        if not isinstance(args, dict):
            return skill_error("Parameters must be an object", "invalid_client_config")
        return build_client_config_result(
            str(args.get("client", "")),
            endpoint=args.get("endpoint"),
        )

    try:
        registry.register(
            name=name,
            description=(
                "Generate a loopback-only MCP client config for Claude Code, Codex, "
                "or Cursor, pointing at the running Godot gateway or an instance."
            ),
            input_schema=json.dumps(schema),
            dcc=dcc_name,
            category="config",
            version="1.0.0",
            source_file="",
        )
    except Exception:
        return
    try:
        server.register_handler(name, _handle)
    except Exception:
        return
