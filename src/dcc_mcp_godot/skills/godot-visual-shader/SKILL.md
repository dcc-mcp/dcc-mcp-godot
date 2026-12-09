---
name: godot-visual-shader
description: >-
  Domain skill — Create a VisualShader resource under res://. Add a node to a VisualShader graph. Connect two VisualShader graph nodes. Inspect a VisualShader graph.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot visual-shader visual_shader_create visual_shader_add_node visual_shader_connect visual_shader_get_graph"
    tags: "godot,visual-shader,game-development"
    tools: tools.yaml
---

# Godot Visual Shader

Use these editor-integrated tools after opening the target Godot project. Paths must remain under `res://`.

`visual_shader_create` writes a new `.tres`/`.res` and refuses to overwrite an existing path; pick a fresh path or manage replacement outside this tool. Spatial and canvas-item shaders author the fragment graph. Particle shaders have no fragment graph: select the stage with `graph_stage` (`start` by default, also `process`, `collide`, `start_custom`, `process_custom`) before adding nodes or connections. Read back with `visual_shader_get_graph` to verify persistence.
