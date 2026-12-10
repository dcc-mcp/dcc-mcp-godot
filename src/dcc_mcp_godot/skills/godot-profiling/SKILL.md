---
name: godot-profiling
description: >-
  Domain skill — Return runtime Performance monitor values. Return editor process memory and frame summary.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot profiling get_performance_monitors get_editor_performance"
    tags: "godot,profiling,game-development"
    tools: tools.yaml
---

# Godot Profiling

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.
