"""Rotatable, revocable credentials for the local Godot bridge.

The bridge stays bound to loopback; a token adds an application-layer check so
an unrelated local process cannot connect and drive the editor.  A token is
generated automatically when the bridge starts and shared with the editor
through an owner-only file.  Operators can rotate or revoke it explicitly.

The file lives next to the socket endpoint under an owner-only directory.  It
is never passed on the command line or committed to a project.  When the token
file is present the bridge is fail-closed: every connection must present the
current token in its ``hello`` message before any method is dispatched.
"""

from __future__ import annotations

import hmac
import os
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Any

TOKEN_ENV = "DCC_MCP_GODOT_BRIDGE_TOKEN"
TOKEN_FILE_ENV = "DCC_MCP_GODOT_BRIDGE_TOKEN_FILE"
TOKEN_HELLO_FIELD = "auth_token"
TOKEN_MIN_LENGTH = 32
_DEFAULT_TOKEN_FILE_NAME = "dcc-mcp-godot-bridge.token"
# 256-bit tokens make guessing or brute forcing infeasible.
_TOKEN_BYTES = 32
_OWNER_ONLY = stat.S_IRUSR | stat.S_IWUSR


class BridgeAuthError(Exception):
    """Raised when a bridge connection fails authentication."""


def generate_token() -> str:
    """Return a fresh, high-entropy bridge token."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def token_matches(presented: Any, expected: str) -> bool:
    """Constant-time comparison for a presented token against the active one."""
    if not isinstance(presented, str) or not presented:
        return False
    return hmac.compare_digest(presented, expected)


def default_token_file() -> Path:
    """Return the platform-appropriate owner-only token file location."""
    configured = os.environ.get(TOKEN_FILE_ENV)
    if configured:
        return Path(configured)
    base = Path(tempfile.gettempdir())
    return base / _DEFAULT_TOKEN_FILE_NAME


def write_token_file(path: Path, token: str) -> None:
    """Publish ``token`` to an owner-only file, replacing any previous token."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write through a temporary file in the same directory so a concurrent
    # reader never observes a partially written token.
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        # Close the raw descriptor before touching the file by path: Windows
        # refuses to replace or unlink a file that still has an open handle, and
        # ``os.fchmod`` does not exist there at all. Restricting permissions by
        # path is portable and best-effort on non-POSIX hosts; the token file
        # still lives in the owner's private temp directory.
        os.close(descriptor)
        try:
            os.chmod(temporary, _OWNER_ONLY)
        except OSError:
            pass
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(token)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            path.chmod(_OWNER_ONLY)
        except OSError:
            # Best effort on platforms without POSIX permissions.
            pass
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            # The temporary file may already have been moved into place.
            pass


def read_token_file(path: Path) -> str | None:
    """Read a stored token, or ``None`` when absent or unusable."""
    try:
        token = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    return token if len(token) >= TOKEN_MIN_LENGTH else None


def load_or_create_token(path: Path) -> str:
    """Load the current token or mint and persist a new one atomically."""
    existing = read_token_file(path)
    if existing is not None:
        return existing
    token = generate_token()
    write_token_file(path, token)
    return token


def revoke_token_file(path: Path) -> bool:
    """Remove the stored token so the bridge refuses all future connections."""
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


__all__ = [
    "TOKEN_ENV",
    "TOKEN_FILE_ENV",
    "TOKEN_HELLO_FIELD",
    "BridgeAuthError",
    "generate_token",
    "load_or_create_token",
    "read_token_file",
    "revoke_token_file",
    "token_matches",
    "write_token_file",
]
