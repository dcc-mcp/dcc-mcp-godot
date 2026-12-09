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
_DEFAULT_TOKEN_DIR_NAME = "dcc-mcp-godot"
_DEFAULT_TOKEN_FILE_NAME = "bridge.token"
# 256-bit tokens make guessing or brute forcing infeasible.
_TOKEN_BYTES = 32
_OWNER_ONLY = stat.S_IRUSR | stat.S_IWUSR
# Owner-only directory bits used for the private token directory on POSIX.
_OWNER_DIR_ONLY = stat.S_IRWXU


class BridgeAuthError(Exception):
    """Raised when a bridge connection fails authentication."""


def generate_token() -> str:
    """Return a fresh, high-entropy bridge token."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def token_matches(presented: Any, expected: str) -> bool:
    """Constant-time comparison for a presented token against the active one.

    Compare UTF-8 bytes rather than ``str`` objects: ``compare_digest`` rejects
    non-ASCII strings, which would make a valid non-ASCII credential fail every
    hello. Encoding both sides keeps the comparison constant-time and correct.
    """
    if not isinstance(presented, str) or not presented or not isinstance(expected, str):
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))


def default_token_dir() -> Path:
    """Return a directory whose permissions satisfy ``_token_file_is_private``.

    A bare ``/tmp`` is world-writable (mode 1777), so a credential placed
    directly in it would be rejected by the privacy check on every watchdog
    poll and the bridge would revoke its own token. Create an owner-only
    subdirectory and validate it before use so a pre-created or linked
    directory is never adopted.
    """
    base = Path(tempfile.gettempdir()) / _DEFAULT_TOKEN_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    try:
        base.chmod(_OWNER_DIR_ONLY)
    except OSError:  # pragma: no cover - best effort on non-POSIX hosts
        pass
    try:
        info = base.lstat()
    except OSError as exc:  # pragma: no cover - unreadable temp dir
        raise RuntimeError("Unable to create a private bridge token directory") from exc
    if os.name != "nt":
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise RuntimeError("Bridge token directory is not owner-only")
        owner = getattr(info, "st_uid", None)
        current_uid = getattr(os, "getuid", lambda: None)()
        if owner is not None and current_uid is not None and owner != current_uid:
            raise RuntimeError("Bridge token directory is not owned by this user")
    return base


def default_token_file() -> Path:
    """Return the platform-appropriate owner-only token file location."""
    configured = os.environ.get(TOKEN_FILE_ENV)
    if configured:
        return Path(configured)
    return default_token_dir() / _DEFAULT_TOKEN_FILE_NAME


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


def _token_file_is_private(path: Path) -> bool:
    """True only for a regular, non-linked file owned by this user and private.

    A token file is a credential: adopting a symlink, a file owned by another
    user, or a world-readable file would let a different local process read or
    redirect the bridge credential. Windows has no useful POSIX mode bits, so
    there ownership and the owner-only temp directory are the practical checks;
    the reparse-point check rejects junctions/symlinks there too.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return False
    # Reject symlinks and junctions and require a regular file.
    if not stat.S_ISREG(info.st_mode):
        return False
    attributes = int(getattr(info, "st_file_attributes", 0))
    reparse = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    if attributes & reparse:
        return False
    # Reject a file owned by a different user when ownership can be checked.
    owner = getattr(info, "st_uid", None)
    current_uid = getattr(os, "getuid", lambda: None)()
    if owner is not None and current_uid is not None and owner != current_uid:
        return False
    # On POSIX, refuse group/world accessibility; a token file is owner-only.
    if os.name != "nt":
        if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            return False
        # The containing directory must not be group/world writable either, or a
        # different user could replace the file even if it is currently private.
        try:
            parent = os.stat(path.parent)
        except OSError:
            return False
        if parent.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return False
    return True


def read_token_file(path: Path) -> str | None:
    """Read a stored token, or ``None`` when absent or unusable.

    The same ownership/permission/symlink checks apply to the initial load and
    to every watchdog poll, so a credential swapped in behind the bridge's back
    is never adopted from an unsafe file.
    """
    if not _token_file_is_private(path):
        return None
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
