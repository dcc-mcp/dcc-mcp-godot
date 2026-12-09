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

Use these editor-integrated tools after opening the target Godot project. Paths must remain under `res://`.

`camera_2d_configure` creates a Camera2D under `parent_path` when `node_path` is omitted, or configures the named Camera2D. A non-Camera2D target is rejected, never replaced. Limits are inclusive edges; set `limits_enabled` before relying on them. Damping uses Godot's native position/rotation smoothing; follow is expressed as `follow_node_path` relative to the edited scene root. `current` activates the camera through Godot's `make_current()` rather than a writable property. All inputs are validated before a camera is created, so a rejected follow target or property leaves the scene unchanged. This tool only authors editor properties; verify actual follow behaviour in a running game.
