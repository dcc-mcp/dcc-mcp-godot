---
name: godot-gridmap
description: >-
  Domain skill — Set one GridMap cell item and orientation. Fill bounded GridMap cells with one item. Clear all cells from a GridMap. Read one GridMap cell item and orientation. Return used GridMap cells, optionally filtered by item. Return mesh-library item ids and names.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot gridmap gridmap_set_item gridmap_fill gridmap_clear gridmap_get_cell gridmap_get_used_cells gridmap_library_items"
    tags: "godot,gridmap,game-development"
    tools: tools.yaml
---

# Godot Gridmap

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

`node_path` is a scene-tree path resolved relative to the edited scene (for example `Grid` or `Level/GridMap`), not a project resource path; reserve `res://` for resource and filesystem parameters. GridMap cells use integer 3D coordinates. `gridmap_set_item` and `gridmap_fill` require an explicit `item`; a non-negative `item` also requires a MeshLibrary assigned to the GridMap, while `item: -1` clears cells and needs no library. Use `gridmap_library_items` to discover valid item ids. An omitted `item` is rejected rather than silently clearing. `gridmap_fill` is bounded by `limit` (default 200, max 2000 cells) to avoid unbounded scene mutation, and `gridmap_clear` removes all cells. Cell coordinates must be within +/-1,048,575 (Godot's per-axis limit); a fill whose start or far corner exceeds it is rejected before any cell changes. Cell writes, fills and clears are recorded in the editor undo history and restore baked meshes on undo. Orientation must be in 0..23 (Godot's 6-axis x 4-rotation encoding); an invalid orientation is rejected before any cell changes. `gridmap_clear`, `gridmap_get_used_cells` and `gridmap_library_items` accept only the parameters their handlers use; extra parameters are rejected. Save and reopen the scene to verify persistence.
