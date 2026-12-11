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

import os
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


def resolved_path_is_within(path: str | Path, project_root: str | Path) -> bool:
    """True when ``path`` resolves to a location inside ``project_root``.

    ``Path.resolve()`` follows symlinks in every existing component, so this
    closes the escape route where a project-looking path redirects the actual
    write outside the project. Symlink loops and missing paths resolve without
    raising on modern Python and are compared by containment, never by string
    prefix. ``project_root`` is resolved the same way so a symlinked project
    directory itself remains the trusted boundary.
    """
    try:
        target = Path(path).resolve()
        root = Path(project_root).resolve()
    except (OSError, RuntimeError):
        return False
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def path_has_symlink(path: str | Path, stop_at: str | Path | None = None) -> bool:
    """True when any existing component of ``path`` up to ``stop_at`` is a link.

    This is the adapter-side companion to the GDScript symlink walk: it refuses
    a write target that reaches through a symlink even when the resolved
    destination happens to remain inside the project, keeping the two hosts on
    the same fail-closed rule. Only existing components are inspected; a path
    whose leaf does not exist yet simply has no link at that leaf.
    """
    candidate = Path(path)
    stop = Path(stop_at).resolve() if stop_at is not None else None
    parts: list[Path] = []
    current = candidate
    # Collect from the leaf upwards so we can stop at the project boundary
    # without ever inspecting the parent directories of the project itself.
    while True:
        if stop is not None:
            try:
                if current.resolve() == stop:
                    break
            except (OSError, RuntimeError):
                pass
        parts.append(current)
        if current.parent == current:
            break
        current = current.parent
    for part in reversed(parts):
        if stop is not None and part.resolve() == stop:
            continue
        try:
            info = os.lstat(part)
        except OSError:
            continue
        import stat as _stat

        if _stat.S_ISLNK(info.st_mode):
            return True
    return False


__all__ = [
    "WRITE_CONFINEMENT_VIOLATION",
    "is_write_confined",
    "path_has_symlink",
    "resolved_path_is_within",
    "write_confinement_error",
]
