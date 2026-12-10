---
name: godot-node
description: >-
  Domain skill — Add a typed node with initial properties. Delete a node with undo support. Duplicate a node and its owned children. Reparent a node while preserving ownership. Set an existing node property. Return stored and editable node properties. Create and assign a Resource to a node property. Assign an imported, bounded project PNG to an existing native TextureRect.texture or Button.icon with undo and readback. Pending imports never report assignment. Apply a Control anchor preset. Rename an edited-scene node. Connect a signal between scene nodes. Disconnect a signal connection. Return groups for a node. Replace group membership for a node. Find edited-scene nodes in a group.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot node add_node delete_node duplicate_node move_node update_property get_node_properties add_resource assign_ui_texture set_anchor_preset rename_node connect_signal disconnect_signal get_node_groups set_node_groups find_nodes_in_group"
    tags: "godot,node,game-development"
    tools: tools.yaml
---

# Godot Node

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

`assign_ui_texture` accepts only `node_path` (relative to the edited scene) and `texture_path` (a contained lowercase `.png` path). Targets must be native TextureRect or Button nodes without attached scripts. PNGs are limited to 16 MiB, 4096 pixels per side and 4,194,304 total pixels. Finish the normal editor Lossless import with mipmaps disabled first; `import_pending` means no assignment. Retry after import completes, including after changing PNG bytes. The tool preserves PNG resource references and existing cached scene references, checks native pixels, and registers undo only for a changed assignment. Save the scene with `save_scene` for persistence. See `docs/ui-texture.md` in the source repository for the full contract.
