---
name: godot-animation-presets
description: >-
  Domain skill — Apply a deterministic animation curve preset. Add or remove an AnimationTree state-machine transition.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot animation-presets apply_animation_preset transition_animation_state"
    tags: "godot,animation-presets,game-development"
    tools: tools.yaml
---

# Godot Animation Presets

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

`apply_animation_preset` writes scalar float keys and therefore requires an Animation.TYPE_VALUE track; vector and audio tracks are rejected. It overwrites keys at the preset's sample times; undo restores each replaced key's original value and transition. `transition_animation_state` with `remove: true` removes an existing transition and snapshots its settings so undo restores the original transition, not a default one; self, End-outgoing and Start-incoming edges are rejected because Godot does not allow them. All changes are recorded in the editor undo history. Save and reopen the scene to verify persistence.
