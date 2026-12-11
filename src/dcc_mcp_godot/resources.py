"""Read-only ``godot://`` MCP resources for cheap editor state queries.

These resources do not consume the MCP tool budget. They reuse the existing
editor context snapshot and the same host reads the read-only tools use; they
never duplicate rendering or mutation logic. All hosts calls are read-only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

GODOT_RESOURCE_SCHEME = "godot"
GODOT_RESOURCE_PREFIX = f"{GODOT_RESOURCE_SCHEME}://"
JSON_MIME = "application/json"

# Every URI this provider serves. Registered as a bare scheme so clients can
# discover them through ``resources/list``; an unknown path is answered with an
# explicit error instead of an empty success.
EDITOR_STATE_URI = "godot://editor/state"
SCENE_TREE_URI = "godot://scene/tree"
NODE_PROPERTIES_URI = "godot://node/properties"
PROJECT_INFO_URI = "godot://project/info"
SELECTION_URI = "godot://editor/selection"

RESOURCE_DESCRIPTIONS: dict[str, str] = {
    EDITOR_STATE_URI: (
        "Live Godot editor state: engine version, project name, edited scene, "
        "open documents, and selected nodes."
    ),
    SCENE_TREE_URI: "Hierarchy of the edited Godot scene (read-only).",
    NODE_PROPERTIES_URI: (
        "Stored and editable properties of the selected (or requested) scene node."
    ),
    PROJECT_INFO_URI: (
        "Godot project metadata: name, path, engine version, main and current "
        "scene, viewport, and autoloads."
    ),
    SELECTION_URI: "Nodes currently selected in the Godot editor scene tree.",
}

# The editor state resource reuses the exact snapshot published to gateway
# metadata; this is the same shape GodotContextPublisher already consumes.
_CONTEXT_FIELDS = ("version", "display_name", "scene", "documents", "selection")


def _json_text(payload: Mapping[str, Any]) -> dict[str, str]:
    return {"mimeType": JSON_MIME, "text": json.dumps(payload, sort_keys=True)}


def _error_text(uri: str, reason: str) -> dict[str, str]:
    return _json_text({"error": reason, "uri": uri, "ok": False})


def _state_from_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Project only the documented editor-state fields from a context snapshot."""
    state: dict[str, Any] = {}
    for field in _CONTEXT_FIELDS:
        fallback: Any = [] if field == "documents" else ""
        state[field] = snapshot.get(field, fallback)
    return state


class GodotResourceProvider:
    """Callable resource producer installed through ``server.resources()``.

    ``call_host`` is the same adapter-to-editor bridge used by the read-only
    tools. The provider is intentionally synchronous: core invokes producers
    on a worker thread, and the bridge enforces its own timeouts.
    """

    def __init__(
        self,
        call_host: Callable[[str, dict[str, Any] | None], Any],
        *,
        is_connected: Callable[[], bool] | None = None,
    ) -> None:
        self._call_host = call_host
        self._is_connected = is_connected
        self._last_context: dict[str, Any] = {}
        self._generation = 0

    @property
    def connection_generation(self) -> int:
        """Monotonic epoch, advanced on every disconnect.

        A snapshot captured before an advance must never revive the cache
        afterwards, even if its host read completes late.
        """
        return self._generation

    def update_context(
        self,
        snapshot: Mapping[str, Any],
        *,
        generation: int | None = None,
    ) -> None:
        """Cache a snapshot for ``godot://editor/state`` when it is still current.

        ``generation`` is the epoch observed *before* the host read began. If a
        disconnect invalidated the connection in the meantime, the late snapshot
        is discarded instead of overwriting the cleared cache. The connection
        probe is a second guard at this single write point.
        """
        if not isinstance(snapshot, Mapping):
            return
        if generation is not None and generation != self._generation:
            return
        if self._is_connected is not None and not self._is_connected():
            return
        self._last_context = dict(snapshot)

    def invalidate_context(self) -> None:
        """Drop the cached snapshot when the editor bridge disconnects.

        A cached snapshot is only valid while the editor that produced it is
        live; serving it after a disconnect would report stale state as current.
        Advancing the generation also rejects any in-flight snapshot captured
        before this point. The next read falls back to a bounded live read,
        which fails explicitly with ``editor-unavailable`` while the editor is
        gone.
        """
        self._last_context = {}
        self._generation += 1

    def list_resources(self) -> list[dict[str, str]]:
        """Return stable ``resources/list`` metadata for the Godot resources."""
        return [
            {
                "uri": uri,
                "name": uri.rsplit("/", 1)[-1].replace("-", " ").title(),
                "description": RESOURCE_DESCRIPTIONS[uri],
                "mimeType": JSON_MIME,
            }
            for uri in sorted(RESOURCE_DESCRIPTIONS)
        ]

    def _editor_state(self, uri: str) -> dict[str, str]:
        snapshot = dict(self._last_context)
        if snapshot:
            # A cached snapshot is only safe while a live editor connection
            # exists. Rotation briefly drops the socket; the readiness poll can
            # miss a falling edge if the editor reconnects within one tick, so
            # verify at read time instead of serving a retired editor's state.
            if self._is_connected is not None and not self._is_connected():
                return _error_text(uri, "editor-unavailable")
            state = _state_from_snapshot(snapshot)
            state["source"] = "context-snapshot"
            return _json_text(state)
        generation = self._generation
        try:
            snapshot = self._call_host("context.snapshot", {}) or {}
        except Exception as exc:
            logger.debug("godot://editor/state host read failed: %s", exc)
            return _error_text(uri, "editor-unavailable")
        if not isinstance(snapshot, Mapping) or not str(snapshot.get("version", "")).strip():
            return _error_text(uri, "no-editor-context")
        state = _state_from_snapshot(snapshot)
        state["source"] = "live-read"
        self.update_context(snapshot, generation=generation)
        return _json_text(state)

    def _selection(self, uri: str) -> dict[str, str]:
        try:
            result = self._call_host("capability.get_editor_selection", {}) or {}
        except Exception as exc:
            logger.debug("godot://editor/selection host read failed: %s", exc)
            return _error_text(uri, "editor-unavailable")
        return _json_text({"ok": True, "uri": uri, "selection": result})

    def _scene_tree(self, uri: str) -> dict[str, str]:
        try:
            result = self._call_host("capability.get_scene_tree", {}) or {}
        except Exception as exc:
            logger.debug("godot://scene/tree host read failed: %s", exc)
            return _error_text(uri, "editor-unavailable")
        return _json_text({"ok": True, "uri": uri, **result})

    def _project_info(self, uri: str) -> dict[str, str]:
        try:
            result = self._call_host("capability.get_project_info", {}) or {}
        except Exception as exc:
            logger.debug("godot://project/info host read failed: %s", exc)
            return _error_text(uri, "editor-unavailable")
        return _json_text({"ok": True, "uri": uri, **result})

    def _node_properties(self, uri: str) -> dict[str, str]:
        # Without a node path this resource describes the current selection.
        # The read-only tool accepts the same node_path field.
        try:
            selection = self._call_host("capability.get_editor_selection", {}) or {}
            nodes = selection.get("selected", []) if isinstance(selection, Mapping) else []
            first = nodes[0] if nodes and isinstance(nodes[0], Mapping) else {}
            node_path = str(first.get("path", "."))
            result = (
                self._call_host("capability.get_node_properties", {"node_path": node_path}) or {}
            )
        except Exception as exc:
            logger.debug("godot://node/properties host read failed: %s", exc)
            return _error_text(uri, "editor-unavailable")
        return _json_text({"ok": True, "uri": uri, "node_path": node_path, **result})

    def _read(self, uri: str) -> dict[str, str]:
        handlers: dict[str, Callable[[str], dict[str, str]]] = {
            EDITOR_STATE_URI: self._editor_state,
            SCENE_TREE_URI: self._scene_tree,
            NODE_PROPERTIES_URI: self._node_properties,
            PROJECT_INFO_URI: self._project_info,
            SELECTION_URI: self._selection,
        }
        handler = handlers.get(uri)
        if handler is None:
            return _error_text(uri, "unknown-resource")
        return handler(uri)

    def __call__(self, uri: str) -> dict[str, str]:
        """Return the resource body for one ``godot://`` URI."""
        return self._read(str(uri))


def register_godot_resources(
    server: Any,
    *,
    call_host: Callable[[str, dict[str, Any] | None], Any],
    is_connected: Callable[[], bool] | None = None,
) -> GodotResourceProvider:
    """Register the read-only Godot resources on *server*."""
    provider = GodotResourceProvider(call_host, is_connected=is_connected)
    server.resources().register_producer(GODOT_RESOURCE_PREFIX, provider)
    return provider


__all__ = [
    "EDITOR_STATE_URI",
    "GODOT_RESOURCE_PREFIX",
    "GODOT_RESOURCE_SCHEME",
    "NODE_PROPERTIES_URI",
    "PROJECT_INFO_URI",
    "RESOURCE_DESCRIPTIONS",
    "SCENE_TREE_URI",
    "SELECTION_URI",
    "GodotResourceProvider",
    "register_godot_resources",
]
