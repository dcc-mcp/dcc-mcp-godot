"""Adopt a copied addon into the receipt-owned install lifecycle.

The AssetLib and release-archive paths install by copying files, which produces
a valid addon with no receipt. This module provides the bridge back to the
normal lifecycle: it verifies that the copied tree is byte-for-byte identical
to the addon shipped by this adapter version, then writes the same SHA-256
receipt that ``install`` writes. It never modifies addon files, so a foreign or
tampered copy fails closed instead of being silently replaced or claimed.
"""

from __future__ import annotations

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


def verify_copied_addon(destination: Path) -> dict[str, Any]:
    """Fail-closed comparison of a copied addon against the packaged source.

    Returns a descriptor with the matched relative paths. Any extra, missing,
    or differing file, or any unsafe filesystem entry, raises ``ReceiptError``.
    """
    packaged = _packaged_files()
    destination = destination.resolve()
    install_project._ensure_tree_safe(destination)

    actual: set[str] = set()
    for path in destination.rglob("*"):
        relative = path.relative_to(destination).as_posix()
        if path.is_dir():
            continue
        if relative not in packaged:
            raise ReceiptError("addon_unexpected_file")
        if install_project.read_regular_bytes(path, "owned_file_not_regular") != packaged[relative]:
            raise ReceiptError("addon_file_mismatch")
        actual.add(relative)

    missing = set(packaged) - actual
    if missing:
        raise ReceiptError("addon_incomplete")
    return {"matched_files": sorted(actual), "adapter_version": __version__}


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
    was created for a later receipt-owned uninstall.
    """
    verify_copied_addon(destination)
    project = project.resolve()
    destination = destination.resolve()
    if not os.path.lexists(destination):
        raise ReceiptError("addon_missing")
    return install_project.write_receipt(
        project,
        destination,
        plugin_config_action=plugin_config_action,
        godot=godot,
        python=python,
    )


__all__ = ["adopt_copied_addon", "verify_copied_addon"]
