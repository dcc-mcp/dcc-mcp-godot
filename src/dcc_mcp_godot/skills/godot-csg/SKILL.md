---
name: godot-csg
description: >-
  Domain skill — Create a primitive CSG shape node below a scene parent. Set a CSG shape boolean operation. Bake CSG geometry into a static MeshInstance3D. Inspect CSG operation, shape properties and bake state.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot csg csg_create csg_set_operation csg_bake csg_get_info"
    tags: "godot,csg,game-development"
    tools: tools.yaml
---

# Godot Csg

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

CSG tools operate on the edited scene. `csg_create` adds a primitive shape with undo; `primitive=cone` maps to a tapered CSGCylinder3D. `csg_set_operation` accepts union, intersection, and subtraction. `csg_bake` bakes a root CSG shape into a static MeshInstance3D sibling using Godot's native bake and is destructive in the scene. Baking hides the source shape in the same undoable action so the baked mesh replaces its visible geometry without stacking; undo restores both and redo re-applies them. A CSG shape that is itself the edited scene root cannot be baked into an owned sibling and is refused before any change. Save and reopen the scene to verify persistence.
