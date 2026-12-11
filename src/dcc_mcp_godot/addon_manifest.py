"""Checksum manifest for the bundled Godot addon.

A release manifest enumerates every file in the addon with its SHA-256 digest.
Release engineering signs the manifest with HMAC-SHA256 using a key held out of
the repository (``DCC_MCP_ADDON_SIGNING_KEY``). When no signing key is present,
an unsigned manifest is still generated so installs get integrity checking
against accidental corruption; the in-editor verifier reports the difference
between "signed" and "unsigned" so callers can require signatures when their
policy needs them.

The manifest is stored inside the installed addon as ``.dcc-mcp-manifest.json``
and can be regenerated/verified with ``python -m dcc_mcp_godot.addon_manifest``.
It is intentionally not a project file: Godot never loads it as a script.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

MANIFEST_NAME = ".dcc-mcp-manifest.json"
MANIFEST_SCHEMA = 1
SIGNING_KEY_ENV = "DCC_MCP_ADDON_SIGNING_KEY"
_SIGNATURE_FIELD = "signature"
_ALGORITHM = "sha256"
# Godot regenerates a ``.uid`` metadata file for each script/shader when it
# imports the addon. These are derived editor metadata, not release content:
# tracking them would make every editor launch look like a tampered addon.
GENERATED_SUFFIXES = (".uid",)


def _is_generated(path: Path, root: Path | None = None) -> bool:
    """Only the root manifest is derived; nested same-named files are content.

    A user or nested addon may legitimately ship ``sub/.dcc-mcp-manifest.json``;
    excluding it by basename would make verification report it as missing and
    refuse reload. ``.uid`` metadata remains excluded at every depth.
    """
    if path.name.endswith(GENERATED_SUFFIXES):
        return True
    if path.name != MANIFEST_NAME:
        return False
    if root is None:
        return True
    return path.parent == Path(root)


class ManifestError(ValueError):
    """Raised when a manifest is malformed, stale, or fails verification."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _signature(payload: bytes, key: bytes) -> str:
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _canonical(document: dict[str, Any]) -> bytes:
    """Serialize exactly the fields covered by the signature.

    ``ensure_ascii=False`` emits non-ASCII characters as raw UTF-8, matching
    Godot's ``JSON.stringify`` used by the in-editor HMAC verifier. The default
    ``ensure_ascii=True`` would escape e.g. ``café.gd`` as ``caf\\u00e9.gd`` and
    produce a different signature for an otherwise valid addon.
    """
    signed = {key: value for key, value in document.items() if key != _SIGNATURE_FIELD}
    return json.dumps(signed, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def _relative_files(root: Path) -> list[Path]:
    """Enumerate every regular file under ``root``, refusing directory symlinks.

    ``Path.rglob("*")`` does not follow directory symlinks on Python 3.13+, but
    on older versions it may, and it may omit a linked subtree in other cases.
    Either behavior is unsafe for an integrity check: a linked directory could
    hide undeclared files (verify returns ok while skipping them) or pull files
    from outside the addon into the digest set. Reject any directory symlink
    before filtering, and keep ordinary nested files covered.
    """
    root = Path(root)
    for candidate in root.rglob("*"):
        if candidate.is_symlink() and candidate.is_dir():
            raise ManifestError(
                f"addon contains a directory symlink: {candidate.relative_to(root)}"
            )
    return sorted(
        (path for path in root.rglob("*") if path.is_file() and not _is_generated(path, root)),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def build_manifest(root: Path, *, signing_key: bytes | None = None) -> dict[str, Any]:
    """Build a checksum manifest for all files under ``root``."""
    root = root.resolve()
    if not root.is_dir():
        raise ManifestError("addon directory does not exist")
    files: dict[str, str] = {}
    for path in _relative_files(root):
        data = path.read_bytes()
        rel = path.relative_to(root).as_posix()
        files[rel] = f"{_ALGORITHM}:{_digest(data)}"
    document: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "algorithm": _ALGORITHM,
        "files": files,
        "signed": signing_key is not None,
    }
    if signing_key is not None:
        document[_SIGNATURE_FIELD] = _signature(_canonical(document), signing_key)
    return document


def write_manifest(root: Path, *, signing_key: bytes | None = None) -> Path:
    """Write a fresh manifest into the addon directory and return its path."""
    document = build_manifest(root, signing_key=signing_key)
    path = root / MANIFEST_NAME
    path.write_text(json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return path


def signature_is_valid(document: dict[str, Any], key: bytes | None) -> bool:
    """True only when a signed manifest's HMAC matches ``key``.

    A manifest merely claiming ``signed: true`` is not evidence. Callers that
    require a signature must use this result, not the ``signed`` flag, before
    trusting the manifest.
    """
    if document.get("signed") is not True:
        return False
    signature = document.get(_SIGNATURE_FIELD)
    if not isinstance(signature, str) or len(signature) != 64 or key is None:
        return False
    # compare_digest raises TypeError on non-ASCII str. Validate the hex form
    # first so a malformed manifest yields False, not a traceback.
    if not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    return hmac.compare_digest(signature, _signature(_canonical(document), key))


def verify_manifest(
    root: Path,
    document: dict[str, Any],
    *,
    require_signature: bool = False,
    allow_extra: bool = False,
    required_paths: Iterable[str] = (),
) -> dict[str, Any]:
    """Verify an installed addon against ``document``.

    Returns a structured report. Never raises for a content mismatch; a bad
    file is reported as ``ok: False`` so the in-editor verifier can surface it.
    ``require_signature`` makes an unsigned or badly signed manifest fail.
    ``allow_extra`` skips the "unexpected file" check; it exists solely so an
    install can verify the release-owned files while tolerating the unowned
    files a staged upgrade deliberately preserves. Every other caller (the CLI,
    the in-editor verifier, the build contract) keeps the strict full-tree
    check.
    """
    root = root.resolve()
    problems: list[str] = []
    if document.get("schema") != MANIFEST_SCHEMA:
        problems.append("unsupported_manifest_schema")
    if document.get("algorithm") != _ALGORITHM:
        problems.append("unsupported_algorithm")
    signed = document.get("signed") is True
    signature = document.get(_SIGNATURE_FIELD)
    key = _signing_key_from_env()
    valid_signature = signature_is_valid(document, key)
    if require_signature and not signed:
        problems.append("signature_required")
    if signed:
        if not isinstance(signature, str) or len(signature) != 64:
            problems.append("invalid_signature_format")
        elif key is None:
            problems.append("signing_key_unavailable")
        elif not valid_signature:
            problems.append("signature_mismatch")

    declared = document.get("files")
    if not isinstance(declared, dict):
        declared = {}
        problems.append("invalid_file_table")
    current = {path.relative_to(root).as_posix(): path for path in _relative_files(root)}
    verified = 0
    names = set(declared)
    if not allow_extra:
        names |= set(current)
    # A caller that tolerates preserved extras can still require full coverage
    # of release-owned files: a manifest omitting one must not pass.
    for name in required_paths:
        name = str(name).replace("\\", "/")
        if name in current and name not in declared:
            problems.append(f"undeclared_release_file:{name}")
        names.add(name)
    for name in sorted(names):
        if name not in current:
            problems.append(f"missing:{name}")
            continue
        if name not in declared:
            problems.append(f"unexpected:{name}")
            continue
        expected = declared[name]
        prefix = f"{_ALGORITHM}:"
        # Validate the digest's hex shape before compare_digest: a non-ASCII
        # value would otherwise raise TypeError and break the JSON report.
        if (
            not isinstance(expected, str)
            or not expected.startswith(prefix)
            or not re.fullmatch(r"[0-9a-f]{64}", expected[len(prefix) :])
        ):
            problems.append(f"invalid_digest:{name}")
            continue
        try:
            actual = f"{prefix}{_digest(current[name].read_bytes())}"
        except OSError:
            # A declared but unreadable file is a structured verification
            # failure, not a traceback from the machine-readable CLI.
            problems.append(f"unreadable:{name}")
            continue
        if not hmac.compare_digest(actual, expected):
            problems.append(f"digest_mismatch:{name}")
        else:
            verified += 1

    ok = not problems
    return {
        "ok": ok,
        "signed": signed,
        # Only a successful HMAC comparison may certify signature verification;
        # a missing key, bad format, or mismatch must never report success.
        "signature_verified": valid_signature,
        "verified_files": verified,
        "file_count": len(current),
        "problems": problems,
    }


def load_manifest(root: Path) -> dict[str, Any] | None:
    """Load a manifest file if present and well-formed, else ``None``."""
    path = root / MANIFEST_NAME
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _signing_key_from_env() -> bytes | None:
    value = os.environ.get(SIGNING_KEY_ENV)
    return value.encode("utf-8") if value else None


def _main() -> int:
    """CLI: ``python -m dcc_mcp_godot.addon_manifest <root> [verify]``."""
    import sys

    if len(sys.argv) < 2:
        print("usage: addon_manifest <addon-dir> [verify]")
        return 2
    root = Path(sys.argv[1])
    verify = len(sys.argv) > 2 and sys.argv[2] == "verify"
    if verify:
        document = load_manifest(root)
        if document is None:
            print(json.dumps({"ok": False, "problems": ["manifest_missing"]}))
            return 1
        report = verify_manifest(root, document, require_signature=bool(_signing_key_from_env()))
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 1
    path = write_manifest(root, signing_key=_signing_key_from_env())
    print(f"wrote {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())


__all__ = [
    "MANIFEST_NAME",
    "SIGNING_KEY_ENV",
    "ManifestError",
    "build_manifest",
    "load_manifest",
    "signature_is_valid",
    "verify_manifest",
    "write_manifest",
]
