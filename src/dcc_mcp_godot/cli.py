"""Canonical Godot adapter command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import addon_manifest, bridge, install, install_project, server, unattended
from .bridge_auth import BridgeAuthError, default_token_file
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


def _security_main(verb: str, rest: list[str]) -> int:
    """Handle the security-maintenance subcommands with machine-readable output."""
    if verb in {"rotate-token", "revoke-token"}:
        # Parse before touching the credential file: --help must not rotate or
        # revoke, and unknown arguments must fail instead of being ignored.
        parser = argparse.ArgumentParser(prog=f"dcc-mcp-godot {verb}")
        parser.parse_args(rest)
        try:
            if verb == "rotate-token":
                import hashlib

                token = bridge.rotate_bridge_token()
                fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]
                # Never print the token itself: it is shared with the editor
                # through the owner-only file. A short fingerprint is enough.
                print(
                    json.dumps(
                        {
                            "status": "ok",
                            "scope": "token_file",
                            "token_file": str(default_token_file()),
                            "token_fingerprint": fingerprint,
                        }
                    )
                )
            else:
                removed = bridge.revoke_bridge_token()
                print(json.dumps({"status": "ok", "scope": "token_file", "revoked": removed}))
        except bridge.BridgeTokenConfigurationError as exc:
            # In a separate CLI process the running server may use an explicit
            # env token this process cannot see; the guard rejects that case.
            print(json.dumps({"status": "error", "reason": "explicit_token", "message": str(exc)}))
            return 2
        except (BridgeAuthError, OSError, RuntimeError, ValueError) as exc:
            # Credential-file policy (private directory, symlink target) and
            # filesystem failures must be machine-readable, not a traceback.
            print(json.dumps({"status": "error", "reason": "token_file", "message": str(exc)}))
            return 1
        return 0
    if verb == "verify-addon":
        # ``addon_source`` belongs to install_project, not addon_manifest. Use
        # its real binding so a no-path verification targets the packaged addon.
        root = install_project.addon_source() if not rest else Path(rest[0])
        document = addon_manifest.load_manifest(root)
        if document is None:
            print(json.dumps({"ok": False, "problems": ["manifest_missing"]}))
            return 1
        # Enforce signatures whenever a signing key is configured, matching the
        # policy in ``addon_manifest``'s own CLI. Without a key, plain checksum
        # verification remains available for unsigned development manifests.
        key = os.environ.get(addon_manifest.SIGNING_KEY_ENV)
        report = addon_manifest.verify_manifest(root, document, require_signature=bool(key))
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 1
    raise SystemExit(f"unknown security command: {verb}")


def main(argv: Sequence[str] | None = None) -> int:
    """Route lifecycle verbs while preserving the historical no-argument server."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] in LIFECYCLE_VERBS:
        return install.main(arguments)
    if arguments and arguments[0] in {
        "rotate-token",
        "revoke-token",
        "verify-addon",
    }:
        return _security_main(arguments[0], arguments[1:])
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
