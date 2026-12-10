---
name: godot-filesystem
description: >-
  Domain skill — Read a bounded UTF-8 text file under res://. Write a bounded UTF-8 text file under res://. Search project text files for a literal query. Move a project file under res://. Rename a project file under res://. Reimport an existing project asset. Scan the project filesystem for external changes. Introspect a ClassDB class and its properties, methods and signals.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot filesystem read_project_file write_project_file search_project_files move_project_file rename_project_file reimport_project_file scan_project_files get_class_info"
    tags: "godot,filesystem,game-development"
    tools: tools.yaml
---

# Godot Filesystem

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

All paths must resolve below `res://` without `..`; symlinks that escape the project are refused. `read_project_file` accepts text files up to 1,000,000 bytes and reports `truncated` when a file is larger; do not write a truncated read back, since that would lose the tail of the file. `write_project_file` requires `content` (pass an empty string to truncate deliberately), creates missing parent directories, and rescans the editor filesystem; it overwrites the target, so read it first. `move_project_file` and `rename_project_file` refuse to overwrite an existing destination. They rename only the file on disk and rescan the project: scenes or resources that reference the old path are NOT updated, so use these only for unreferenced text/asset files or fix references yourself before saving. `reimport_project_file` runs a native reimport of an existing asset to completion; it does not create files. `get_class_info` is read-only ClassDB introspection and reports whether the class exists.
