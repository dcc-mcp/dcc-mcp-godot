"""Canonical Godot adapter command line."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from . import install, server, unattended
from .domain_policy import ENV_EXCLUDE_DOMAINS, parse_domains

LIFECYCLE_VERBS = {"install", "status", "verify", "uninstall", "upgrade", "adopt"}
_STUB_POLICY_ENV = "DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST"


def _serve_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dcc-mcp-godot serve",
        description="Run the Godot MCP adapter server.",
    )
    parser.add_argument(
        "--exclude-domains",
        default="",
        metavar="DOMAINS",
        help=(
            "Comma/space separated Godot skill domains to exclude from the tool "
            "surface (for example: --exclude-domains vfx,animation). Overrides "
            "DCC_MCP_GODOT_EXCLUDE_DOMAINS. Core read domains cannot be excluded."
        ),
    )
    parser.add_argument(
        "--hide-stubs",
        action="store_true",
        help=(
            "Hide progressive __skill__/* and __group__* stubs from tools/list "
            "for tool-capped clients. Off by default, matching Core's advertised "
            "surface; all operations stay reachable through skill loading."
        ),
    )
    return parser


def _run_serve(arguments: Sequence[str]) -> int:
    options = _serve_parser().parse_args(arguments)
    # The adapter resolves both policies from its documented environment
    # before the Core server config is built. The CLI is the only writer, so
    # programmatic controllers can keep their own environment untouched.
    if options.exclude_domains:
        os.environ[ENV_EXCLUDE_DOMAINS] = ",".join(parse_domains(options.exclude_domains))
    # Never overwrite an explicit controller value. Documented recovery
    # settings such as DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST=0 must stay
    # in force; hiding stubs is an explicit opt-in, not the default.
    if options.hide_stubs and _STUB_POLICY_ENV not in os.environ:
        os.environ[_STUB_POLICY_ENV] = "1"
    server.main()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Route lifecycle verbs while preserving the historical no-argument server."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] in LIFECYCLE_VERBS:
        return install.main(arguments)
    if arguments and arguments[0] == "unattended":
        return unattended.main(arguments[1:])
    if arguments and arguments[0] == "serve":
        return _run_serve(arguments[1:])
    if not arguments:
        server.main()
        return 0
    if arguments[0].startswith("--"):
        return _run_serve(arguments)
    raise SystemExit(f"unknown command: {arguments[0]}")


if __name__ == "__main__":
    raise SystemExit(main())
