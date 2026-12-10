"""Adopt a copied addon into the receipt-owned install lifecycle.

The AssetLib and release-archive paths install by copying files, which produces
a valid addon with no receipt. This module provides the bridge back to the
normal lifecycle: it verifies that the copied tree is byte-for-byte identical
to the addon shipped by this adapter version, then writes the same SHA-256
receipt that ``install`` writes. It never modifies addon files, so a foreign or
tampered copy fails closed instead of being silently replaced or claimed.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from . import install_project
from .__version__ import __version__
from .install_project import ReceiptError


def _packaged_files() -> dict[str, bytes]:
    """Map packaged relative paths to their exact bytes."""
    source = install_project.addon_source()
    files: dict[str, bytes] = {}
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        files[path.relative_to(source).as_posix()] = install_project.read_regular_bytes(
            path, "addon_source_not_regular"
        )
    if not files:
        raise ReceiptError("owned_files_empty")
    return files


def _resolve_copied_addon(project: Path, destination: Path) -> Path:
    """Validate the unresolved destination path, then resolve it once.

    The link check must run before ``resolve()`` so a symlinked addon root (or a
    linked parent on the path to it) fails closed rather than being followed to
    a location that would later trip ``receipt_root_mismatch``.
    """
    install_project.ensure_real_path(project, destination)
    return destination.resolve()


def verify_copied_addon(destination: Path, *, project: Path | None = None) -> dict[str, Any]:
    """Fail-closed comparison of a copied addon against the packaged source.

    Returns a descriptor with the matched relative paths and their exact-byte
    digests. Any extra, missing, or differing file, or any unsafe filesystem
    entry, raises ``ReceiptError``. When ``project`` is supplied, the unresolved
    destination path and its parent chain are checked for links before resolve.
    """
    packaged = _packaged_files()
    destination = (
        _resolve_copied_addon(project, destination)
        if project is not None
        else destination.resolve()
    )
    install_project._ensure_tree_safe(destination)

    actual: set[str] = set()
    digests: dict[str, str] = {}
    for path in destination.rglob("*"):
        relative = path.relative_to(destination).as_posix()
        if path.is_dir():
            continue
        if relative not in packaged:
            raise ReceiptError("addon_unexpected_file")
        content = install_project.read_regular_bytes(path, "owned_file_not_regular")
        if content != packaged[relative]:
            raise ReceiptError("addon_file_mismatch")
        digests[relative] = hashlib.sha256(content).hexdigest()
        actual.add(relative)

    missing = set(packaged) - actual
    if missing:
        raise ReceiptError("addon_incomplete")
    return {
        "matched_files": sorted(actual),
        "digests": digests,
        "adapter_version": __version__,
    }


def adopt_copied_addon(
    project: Path,
    destination: Path,
    *,
    plugin_config_action: str,
    godot: dict[str, Any],
    python: Path,
) -> Path:
    """Write a valid receipt for an already-copied, verified addon.

    The caller must have enabled the plugin in ``project.godot`` and pass the
    resulting ``plugin_config_action`` so the receipt can record how the marker
    was created for a later receipt-owned uninstall. The tree is verified here
    against the packaged source and its exact-byte digests are handed to the
    receipt writer, so a concurrent edit between verification and commit is
    rejected instead of being recorded as valid. The unresolved destination and
    its parent chain are also checked for links before any path resolution.
    """
    verification = verify_copied_addon(destination, project=project)
    destination = _resolve_copied_addon(project, destination)
    if not os.path.lexists(destination):
        raise ReceiptError("addon_missing")
    return install_project.write_receipt(
        project.resolve(),
        destination,
        plugin_config_action=plugin_config_action,
        godot=godot,
        python=python,
        expected_digests=verification["digests"],
    )


__all__ = ["adopt_copied_addon", "verify_copied_addon"]
