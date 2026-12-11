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

import getpass
import hmac
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Any

try:  # pragma: no cover - available on Windows installs via pywin32
    import win32security  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - non-Windows / minimal install
    win32security = None  # type: ignore[assignment]

# GENERIC_ALL lives in win32con on some pywin32 versions; avoid a second hard
# import by falling back to its documented value when the attribute is absent.
_GENERIC_ALL = getattr(win32security, "GENERIC_ALL", 0x10000000)

TOKEN_ENV = "DCC_MCP_GODOT_BRIDGE_TOKEN"
TOKEN_FILE_ENV = "DCC_MCP_GODOT_BRIDGE_TOKEN_FILE"
TOKEN_HELLO_FIELD = "auth_token"
TOKEN_MIN_LENGTH = 32
# A credential is a short token, never a large blob. Bound the read so a
# world-writable-but-owner-only file cannot force a large allocation on the
# bridge event loop during every watchdog poll.
TOKEN_MAX_BYTES = 4096
DEFAULT_TOKEN_PATH = "bridge.token"
_DEFAULT_TOKEN_DIR_NAME = "dcc-mcp-godot"
_DEFAULT_TOKEN_FILE_NAME = "bridge.token"
_REVOKED_SUFFIX = ".revoked"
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
    # An unpaired surrogate from a decoded hello cannot be encoded; reject it
    # instead of raising UnicodeEncodeError outside the normal auth response.
    try:
        presented_bytes = presented.encode("utf-8")
        expected_bytes = expected.encode("utf-8")
    except UnicodeError:
        return False
    return hmac.compare_digest(presented_bytes, expected_bytes)


def _token_dir_name() -> str:
    """Return a per-account directory name so co-tenant users never collide.

    The editor re-derives the same directory from environment variables, so the
    normalization must be reproducible across processes and runtimes. Only
    ASCII word characters survive: this matches the GDScript editor's
    ``[^A-Za-z0-9_-]`` regular expression and avoids depending on Unicode
    ``str.isalnum()`` tables that differ between Python versions.
    """
    raw = getpass.getuser() or "unknown"
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", raw)
    return f"{_DEFAULT_TOKEN_DIR_NAME}-{safe}"


def _current_user_sid():  # pragma: no cover - Windows-only helper
    if win32security is None:
        return None
    try:
        return win32security.LookupAccountName(None, getpass.getuser())[0]
    except Exception:
        # An unknown account name must not crash bridge startup; callers treat
        # a missing SID as "cannot prove privacy" and fail closed where needed.
        return None


def _acl_is_private(path: Path) -> bool:  # pragma: no cover - Windows-only helper
    """True when the Windows DACL grants no access to a *different user account*.

    ``GetAce()`` returns ``((ace_type, ace_flags), mask, sid)``; the ACE type is
    the first element of the nested header tuple. The previous code compared
    that tuple to the integer ``ACCESS_ALLOWED_ACE_TYPE``, so normal allow ACEs
    were skipped and a credential file readable by another account passed.

    OS well-known SIDs (SYSTEM, Administrators, Everyone, Authenticated Users,
    Users, ...) are permitted: they are present on any standard directory and
    the bridge cannot remove them from its own token file without breaking
    normal operation. What must be rejected is an explicit grant to another
    concrete account (an S-1-5-21 domain/machine user SID with RID >= 1000).
    """
    if win32security is None:
        return False
    try:
        sid = _current_user_sid()
        security = win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
        dacl = security.GetSecurityDescriptorDacl()
        if dacl is None or sid is None:
            return False
        current = win32security.ConvertSidToStringSid(sid)
        for index in range(dacl.GetAceCount()):
            (ace_type, _flags), _mask, ace_sid = dacl.GetAce(index)[:3]
            if ace_type != win32security.ACCESS_ALLOWED_ACE_TYPE:
                continue
            grantee = win32security.ConvertSidToStringSid(ace_sid)
            # A user/machine account SID ends in a relative identifier. Built-in
            # groups and well-known service SIDs use low RIDs or non-21 authorities.
            parts = grantee.split("-")
            if not grantee.startswith("S-1-5-21-") or len(parts) != 8:
                continue
            if int(parts[-1]) < 1000:
                continue
            if grantee != current:
                return False
        return True
    except Exception:
        return False


def _apply_private_acl(path: Path) -> None:  # pragma: no cover - Windows-only helper
    """Replace a credential path's DACL with an owner-only one."""
    if win32security is None:
        return
    sid = _current_user_sid()
    if sid is None:
        return
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, _GENERIC_ALL, sid)
    security = win32security.GetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION)
    security.SetSecurityDescriptorDacl(1, dacl, 0)
    win32security.SetFileSecurity(str(path), win32security.DACL_SECURITY_INFORMATION, security)


def _token_parent_is_private(path: Path) -> bool:
    """True when the containing directory satisfies the reader policy."""
    try:
        info = os.stat(path.parent)
    except OSError:
        return False
    if os.name != "nt":
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return False
    elif not _acl_is_private(path.parent):
        return False
    return True


def temp_root_candidates() -> list[str]:
    """Return temp-directory candidates in the order the editor also checks.

    ``tempfile.gettempdir()`` tries env candidates in TMPDIR/TEMP/TMP order and
    skips ones that are missing or unusable. Exposing the order lets the
    GDScript editor mirror the selection and find the same token file when it
    is launched independently without ``TOKEN_FILE_ENV``.
    """
    return [
        value
        for value in (os.environ.get("TMPDIR"), os.environ.get("TEMP"), os.environ.get("TMP"))
        if value
    ]


def default_token_dir() -> Path:
    """Return a directory whose permissions satisfy ``_token_file_is_private``.

    A bare ``/tmp`` is world-writable (mode 1777), so a credential placed
    directly in it would be rejected by the privacy check on every watchdog
    poll and the bridge would revoke its own token. Create an owner-only
    subdirectory and validate it before use so a pre-created or linked
    directory is never adopted. The name includes the account so two users
    sharing a temp root never resolve to the same directory.
    """
    base = Path(tempfile.gettempdir()) / _token_dir_name()
    if not base.exists():
        # Create with the restrictive mode up front: never chmod a path that
        # already exists, because it may be a symlink to another user's data.
        if os.name != "nt":  # pragma: no cover - POSIX mode bits
            previous_umask = os.umask(0o077)
            try:
                base.mkdir(parents=True, exist_ok=True, mode=_OWNER_DIR_ONLY)
            finally:
                os.umask(previous_umask)
        else:  # pragma: no cover - Windows-only branch
            base.mkdir(parents=True, exist_ok=True)
    try:
        info = base.lstat()
    except OSError as exc:  # pragma: no cover - unreadable temp dir
        raise RuntimeError("Unable to create a private bridge token directory") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("Bridge token directory is not a directory")
    if os.name == "nt":  # pragma: no cover - Windows-only branch
        _apply_private_acl(base)
        if not _acl_is_private(base):
            raise RuntimeError("Bridge token directory is not private")
    else:
        owner = getattr(info, "st_uid", None)
        current_uid = getattr(os, "getuid", lambda: None)()
        if owner is not None and current_uid is not None and owner != current_uid:
            raise RuntimeError("Bridge token directory is not owned by this user")
        if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            # Existing directory with permissive mode: tightening our own
            # directory is safe now that identity and ownership are verified.
            try:
                base.chmod(_OWNER_DIR_ONLY)
            except OSError as exc:  # pragma: no cover - best effort on non-POSIX
                raise RuntimeError("Bridge token directory is not owner-only") from exc
    return base


def default_token_file() -> Path:
    """Return the platform-appropriate owner-only token file location."""
    configured = os.environ.get(TOKEN_FILE_ENV)
    if configured:
        return Path(configured)
    return default_token_dir() / _DEFAULT_TOKEN_FILE_NAME


def write_token_file(path: Path, token: str) -> None:
    """Publish ``token`` to an owner-only file, replacing any previous token.

    Reject a destination the reader would refuse; otherwise a rotation would
    report success and the watchdog would revoke the active credential on its
    next poll. The bytes are written through the descriptor ``mkstemp`` created,
    never by reopening the pathname, so a concurrent swap cannot redirect them.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not _token_parent_is_private(path):
        raise BridgeAuthError("bridge token directory is not private")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        if os.name != "nt":
            try:
                os.fchmod(descriptor, _OWNER_ONLY)
            except OSError:  # pragma: no cover - best effort
                pass
        else:  # pragma: no cover - Windows has no os.fchmod
            _apply_private_acl(temporary)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1  # ownership transferred to the stream
            stream.write(token)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        clear_revocation(path)
        if os.name == "nt":  # pragma: no cover - Windows-only branch
            _apply_private_acl(path)
        else:
            try:
                path.chmod(_OWNER_ONLY)
            except OSError:  # pragma: no cover - best effort
                pass
    finally:
        if descriptor != -1:
            os.close(descriptor)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            # The temporary file may already have been moved into place.
            pass


def _stat_is_private(info: os.stat_result) -> bool:
    """Shared privacy predicate for lstat/fstat results."""
    if not stat.S_ISREG(info.st_mode):
        return False
    attributes = int(getattr(info, "st_file_attributes", 0))
    reparse = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    if attributes & reparse:
        return False
    owner = getattr(info, "st_uid", None)
    current_uid = getattr(os, "getuid", lambda: None)()
    if owner is not None and current_uid is not None and owner != current_uid:
        return False
    if os.name != "nt" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        return False
    return True


def _token_file_is_private(path: Path) -> bool:
    """True only for a regular, non-linked file owned by this user and private.

    A token file is a credential: adopting a symlink, a file owned by another
    user, or a world-readable file would let a different local process read or
    redirect the bridge credential. On Windows the ACL is checked in addition
    to the regular-file and reparse-point checks.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not _stat_is_private(info) or not _token_parent_is_private(path):
        return False
    if os.name == "nt":  # pragma: no cover - Windows-only branch
        return _acl_is_private(path)
    return True


def _read_token_file_once(path: Path) -> tuple[str | None, bool]:
    """Read one candidate. Returns ``(token, replaced)``.

    ``replaced`` is True when the file was swapped between ``lstat`` and the
    open, so the caller can retry instead of treating a concurrent rotation as
    a revocation. A non-regular entry is rejected *before* the open: opening a
    FIFO with no writer would block the bridge watchdog indefinitely.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    if os.name != "nt":  # pragma: no cover - POSIX only
        flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        link_info = os.lstat(path)
    except OSError:
        return None, False
    # Check the entry type before the blocking open. O_NONBLOCK covers a race
    # where the entry becomes a FIFO between lstat and open; fstat below still
    # refuses it after the descriptor is acquired.
    if not _stat_is_private(link_info):
        return None, False
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None, False
    try:
        opened = os.fstat(descriptor)
        if (getattr(opened, "st_ino", None), getattr(opened, "st_dev", None)) != (
            getattr(link_info, "st_ino", None),
            getattr(link_info, "st_dev", None),
        ):
            return None, True
        if not _stat_is_private(opened):
            return None, False
        if os.name == "nt" and not _acl_is_private(path):  # pragma: no cover
            return None, False
        # Read one byte beyond the cap so an oversized credential is rejected
        # before a large allocation or decode on the bridge event loop.
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            raw = stream.read(TOKEN_MAX_BYTES + 1)
        if len(raw) > TOKEN_MAX_BYTES:
            return None, False
        token = raw.decode("utf-8").strip()
    except (OSError, UnicodeError):
        return None, False
    finally:
        if descriptor != -1:
            os.close(descriptor)
    return (token if len(token) >= TOKEN_MIN_LENGTH else None), False


def read_token_file(path: Path) -> str | None:
    """Read a stored token, or ``None`` when absent or unusable.

    Validate and read the *same* open descriptor: the privacy check applies to
    the file actually read, not to a pathname that could be swapped in between
    an ``lstat`` and a second open. A concurrent rotation is retried a small
    bounded number of times so the new token is adopted instead of treated as
    a revocation. The same checks apply on every watchdog poll, so a credential
    replaced behind the bridge's back is never adopted.
    """
    if not _token_parent_is_private(path):
        return None
    for _attempt in range(3):
        token, replaced = _read_token_file_once(path)
        if not replaced:
            return token
    # A replacement kept winning the race; fail closed rather than trusting an
    # unverified credential.
    return None


def load_or_create_token(path: Path) -> str:
    """Load the current token or mint and persist a new one atomically.

    A revocation marker left by :func:`revoke_token_file` means the operator
    intentionally removed the credential and has not rotated since. Do not
    silently mint a replacement: that would resume accepting connections after
    a restart. Rotating via :func:`write_token_file` clears the marker.
    """
    existing = read_token_file(path)
    if existing is not None:
        return existing
    if path.with_suffix(_REVOKED_SUFFIX).exists():
        raise BridgeAuthError("bridge token was revoked; rotate it before connecting")
    token = generate_token()
    write_token_file(path, token)
    return token


def revoke_token_file(path: Path) -> bool:
    """Revoke the stored token so the bridge refuses all future connections.

    The credential is removed and a marker is persisted beside it so a later
    server restart cannot mistake the absence for first use and reissue one.
    Rotating clears the marker.
    """
    try:
        path.unlink()
    except FileNotFoundError:
        # Nothing new was revoked; the return value keeps its historical
        # meaning even though a marker from an earlier revoke may remain.
        return False
    marker = path.with_suffix(_REVOKED_SUFFIX)
    try:
        marker.write_text("revoked\n", encoding="ascii")
    except OSError as exc:  # pragma: no cover - unwritable directory
        raise BridgeAuthError("unable to persist bridge token revocation") from exc
    return True


def clear_revocation(path: Path) -> None:
    """Clear a persisted revocation marker when a new token is published."""
    try:
        path.with_suffix(_REVOKED_SUFFIX).unlink(missing_ok=True)
    except OSError:  # pragma: no cover - best effort
        pass


__all__ = [
    "TOKEN_ENV",
    "TOKEN_FILE_ENV",
    "TOKEN_HELLO_FIELD",
    "TOKEN_MIN_LENGTH",
    "TOKEN_MAX_BYTES",
    "DEFAULT_TOKEN_PATH",
    "BridgeAuthError",
    "clear_revocation",
    "temp_root_candidates",
    "generate_token",
    "load_or_create_token",
    "read_token_file",
    "revoke_token_file",
    "token_matches",
    "write_token_file",
]
