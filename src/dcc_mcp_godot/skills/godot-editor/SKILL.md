---
name: godot-editor
description: >-
  Domain skill — Return errors captured by the DCC-MCP editor plugin. Capture the selected editor viewport to a PNG. Capture one offscreen 2D Control or textured Sprite2D by node path, reframing to fit and restoring pan/zoom. Render a scene offscreen to a PNG and report the rendering method and unique-color count you judge a frame by. Both are diagnostics, not proof. Requires a windowed host. The call is refused under --headless instead of returning a blank frame, and a requested rendering_method that is not the active one is an error, never a silent fallback. See docs/scene-preview.md for the per-platform support matrix. Capture game pixels on the runtime thread and encode the PNG in the adapter. Run one @tool method with an observational budget and optional caller-driven chunks. Clear errors captured by the DCC-MCP editor plugin. Return node signals and their connections. Reload the DCC-MCP editor plugin. Rescan project files and reload changed scripts. Return recent DCC-MCP editor and runtime messages. Return the current editor scene-tree selection. Set the editor selection by node paths.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot editor get_editor_errors get_editor_screenshot capture_target_screenshot render_scene_preview get_game_screenshot execute_editor_script clear_output get_signals reload_plugin reload_project get_output_log get_editor_selection set_editor_selection"
    tags: "godot,editor,game-development"
    tools: tools.yaml
---

# Godot Editor

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

Screenshots copy pixels on the Godot thread and finalize PNG encoding in the adapter. Responses include measured `elapsed_ms`, `budget_ms`, and `budget_exceeded`; the budget is fail-closed for traversal work but cannot preempt user GDScript. Use `chunked=true` and caller-provided cursors for long editor scripts. `render_scene_preview` renders a `.tscn`/`.scn` offscreen and returns `rendering_method` and `unique_colors` with every frame: it needs a windowed host (`--headless` degrades to `rendering/dummy` and is refused, not silently blanked), and it errors instead of rendering when a requested `rendering_method` is not the one actually active. Platform coverage is per launch path and is measured or explicitly not measured, so see `docs/scene-preview.md` before promising headless or unattended rendering. `capture_target_screenshot` captures one offscreen 2D `Control` or textured `Sprite2D` by `node_path` relative to the edited scene: it centers the target and fits ~80% of the capture (aspect ratio preserved), renders the target alone into a real offscreen viewport for verifiable pixels, waits for real editor frames, and restores the original pan and zoom after both success and failure. It needs a windowed host (headless rendering is refused). Targets must already be in the open scene; runtime targets use the game screenshot path instead.
