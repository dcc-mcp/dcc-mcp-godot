"""Central write-confinement policy for project writes.

General-purpose tools may write only to ordinary project files.  Project
configuration (``project.godot``, ``override.cfg``) and Godot's private cache
(``.godot/``) are reserved for the editor and the installer, never for an
AI-facing write tool.  The policy is deliberately shared by the adapter (which
guards the paths it publishes to) and by the GDScript host (the authoritative
editor-side check); the contract tests assert the two agree.

The check is path-form agnostic: it accepts ``res://`` resource paths, plain
project-relative paths, and the globalized absolute paths that Godot hands to
the adapter during screenshot finalization.  What it rejects everywhere is a
traversal segment or any protected path component at any depth.
"""

from __future__ import annotations

from pathlib import Path

WRITE_CONFINEMENT_VIOLATION = "write_confinement_violation"

# Every protected name is matched at any depth. A nested "res://x/project.godot"
# is rejected just as the top-level file is; Godot never treats a nested copy as
# a separate, safe file.
_PROTECTED_COMPONENTS = frozenset({"project.godot", "override.cfg", ".godot"})


def _components(value: str) -> list[str]:
    """Split on both separators, dropping empties and ``.`` segments."""
    return [part for part in value.replace("\\", "/").casefold().split("/") if part and part != "."]


def write_confinement_error(path: str | Path) -> str | None:
    """Return a stable denial message when ``path`` is not writable, else ``None``.

    The message is a plain fixed string so it can be surfaced to callers without
    echoing private paths.
    """
    text = str(path)
    if not text or text.strip() != text:
        return "Write path must be a non-empty file path"
    parts = _components(text)
    if not parts:
        return "Write path must be a non-empty file path"
    if ".." in parts:
        return "Write path must not contain '..' traversal segments"
    # URL/URI forms other than res:// are never valid project write targets.
    # A single-letter prefix followed by ':' is a Windows drive, not a scheme.
    head = parts[0]
    if ":" in head and not (len(head) == 2 and head[0].isalpha()):
        if head.split(":", 1)[0].casefold() != "res":
            return "Write path must be a resource or relative project path"
    for part in parts:
        if part in _PROTECTED_COMPONENTS:
            if part == ".godot":
                return "Write to Godot's private .godot/ directory is forbidden"
            return "Write to project configuration is forbidden"
    return None


def is_write_confined(path: str | Path) -> bool:
    """True when a general-purpose tool may write ``path``."""
    return write_confinement_error(path) is None


__all__ = [
    "WRITE_CONFINEMENT_VIOLATION",
    "is_write_confined",
    "write_confinement_error",
]
