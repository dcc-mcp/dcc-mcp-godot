"""Read-only ``godot://`` resource contract tests."""

from __future__ import annotations

import json

from dcc_mcp_godot.resources import (
    EDITOR_STATE_URI,
    NODE_PROPERTIES_URI,
    PROJECT_INFO_URI,
    RESOURCE_DESCRIPTIONS,
    SCENE_TREE_URI,
    SELECTION_URI,
    GodotResourceProvider,
)


def _payload(result: dict[str, str]) -> dict:
    assert result["mimeType"] == "application/json"
    return json.loads(result["text"])


class _FakeHost:
    def __init__(self, replies: dict[str, object]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method: str, params: dict | None) -> object:
        self.calls.append((method, params or {}))
        if method not in self.replies:
            raise RuntimeError(f"no host reply for {method}")
        return self.replies[method]


def test_list_resources_exposes_all_read_only_uris() -> None:
    provider = GodotResourceProvider(lambda _method, _params: {})
    listed = {item["uri"] for item in provider.list_resources()}
    assert listed == set(RESOURCE_DESCRIPTIONS)
    for uri in listed:
        assert uri.startswith("godot://")
    # Every URI is genuinely read-only: no mutation verb in the description.
    assert all("set_" not in item["description"].lower() for item in provider.list_resources())


def test_editor_state_reuses_cached_context_snapshot() -> None:
    host = _FakeHost({})
    provider = GodotResourceProvider(host)
    provider.update_context(
        {
            "version": "4.4.1",
            "display_name": "Demo",
            "scene": "res://main.tscn",
            "documents": ["res://main.tscn"],
            "selection": [{"path": "Player", "type": "CharacterBody2D"}],
        }
    )
    result = _payload(provider(EDITOR_STATE_URI))
    assert result["source"] == "context-snapshot"
    assert result["version"] == "4.4.1"
    assert result["scene"] == "res://main.tscn"
    assert result["selection"] == [{"path": "Player", "type": "CharacterBody2D"}]
    # The cached snapshot short-circuits the host entirely.
    assert host.calls == []


def test_editor_state_falls_back_to_live_read_when_no_cache() -> None:
    host = _FakeHost(
        {
            "context.snapshot": {
                "version": "4.5",
                "display_name": "Live",
                "scene": "",
                "documents": [],
                "selection": [],
            }
        }
    )
    provider = GodotResourceProvider(host)
    result = _payload(provider(EDITOR_STATE_URI))
    assert result["source"] == "live-read"
    assert result["version"] == "4.5"
    assert host.calls == [("context.snapshot", {})]


def test_resources_are_read_only_host_calls() -> None:
    host = _FakeHost(
        {
            "capability.get_scene_tree": {"scene_path": "res://main.tscn", "source": "edited"},
            "capability.get_project_info": {"name": "Demo"},
            "capability.get_editor_selection": {
                "selected": [{"path": "Player", "name": "Player", "type": "Node2D"}]
            },
            "capability.get_node_properties": {"properties": {"position": [0, 0]}},
        }
    )
    provider = GodotResourceProvider(host)
    assert _payload(provider(SCENE_TREE_URI))["scene_path"] == "res://main.tscn"
    assert _payload(provider(PROJECT_INFO_URI))["name"] == "Demo"
    assert _payload(provider(SELECTION_URI))["selection"]["selected"][0]["path"] == "Player"
    node = _payload(provider(NODE_PROPERTIES_URI))
    assert node["node_path"] == "Player"
    # No mutation verbs are ever sent to the host.
    assert all(
        method.startswith("capability.get_")
        for method, _ in host.calls
        if method != "capability.get_editor_selection"
    )
    assert all("set_" not in method for method, _ in host.calls)


def test_unknown_resource_returns_explicit_error() -> None:
    provider = GodotResourceProvider(lambda _method, _params: {})
    result = _payload(provider("godot://unknown"))
    assert result["error"] == "unknown-resource"
    assert result["ok"] is False


def test_host_failure_returns_error_without_raising() -> None:
    def _fail(_method: str, _params: dict) -> dict:
        raise RuntimeError("down")

    provider = GodotResourceProvider(_fail)
    result = _payload(provider(SCENE_TREE_URI))
    assert result["error"] == "editor-unavailable"
    assert result["ok"] is False


def test_invalidate_context_forces_fresh_read_after_disconnect() -> None:
    host = _FakeHost(
        {
            "context.snapshot": {
                "version": "4.7",
                "display_name": "Live",
                "scene": "res://main.tscn",
                "documents": [],
                "selection": [],
            }
        }
    )
    provider = GodotResourceProvider(host)
    provider.update_context(
        {
            "version": "4.4.1",
            "display_name": "Stale",
            "scene": "res://old.tscn",
            "documents": [],
            "selection": [],
        }
    )
    assert _payload(provider(EDITOR_STATE_URI))["source"] == "context-snapshot"
    assert host.calls == []

    provider.invalidate_context()
    result = _payload(provider(EDITOR_STATE_URI))
    assert result["source"] == "live-read"
    assert result["display_name"] == "Live"
    assert host.calls == [("context.snapshot", {})]
