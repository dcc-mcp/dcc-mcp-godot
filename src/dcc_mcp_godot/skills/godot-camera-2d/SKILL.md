---
name: godot-camera-2d
description: >-
  Domain skill — Configure Camera2D limits, damping, follow and offsets.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot camera-2d camera_2d_configure"
    tags: "godot,camera-2d,game-development"
    tools: tools.yaml
---

# Godot Camera 2D

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

`camera_2d_configure` creates a Camera2D under `parent_path` when `node_path` is omitted, or configures the named Camera2D. A non-Camera2D target is rejected, never replaced. Limits are inclusive edges; set `limits_enabled` before relying on them. `drag_enabled` sets both native drag axes; `zoom` components must be non-zero. Damping uses Godot's native position/rotation smoothing; follow is expressed as `follow_node_path` relative to the edited scene root, reparents with local transform preserved, and is scoped to the camera's own viewport. `current` activates the camera through Godot's `make_current()` rather than a writable property. Creation and configuration share one undo action, and all inputs are validated before the camera is created, so one undo removes the whole camera and a rejected property leaves the scene unchanged. This tool only authors editor properties; verify actual follow behaviour in a running game.
