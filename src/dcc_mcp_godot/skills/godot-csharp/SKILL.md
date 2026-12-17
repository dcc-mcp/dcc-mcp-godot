---
name: godot-csharp
description: >-
  Domain skill — List project C# .cs files with class and namespace metadata. Read a bounded project C# .cs file as text. Create a C# .cs file from source or a safe class template. Replace source or perform an exact search/replace edit in a C# .cs file. Attach a project C# script to a scene node. Compile-check a C# project against its .csproj and return structured build errors and warnings; a failed or unavailable build is never reported as valid.
license: MIT
compatibility: "Godot 4.4+; dcc-mcp-core 0.19+"
allowed-tools: "python"
metadata:
  dcc-mcp:
    dcc: godot
    layer: domain
    version: "0.1.0"
    search-hint: "Godot csharp list_csharp_scripts read_csharp_script create_csharp_script edit_csharp_script attach_csharp_script validate_csharp_script"
    tags: "godot,csharp,game-development"
    tools: tools.yaml
---

# Godot Csharp

Use these editor-integrated tools after opening the target Godot project. Resource and filesystem paths must remain under `res://`; `node_path` values are scene-tree paths relative to the edited scene.

## C#/.NET script contract

These tools target Godot's C#/.NET scripting path alongside GDScript. All paths must be project resource paths under `res://` without `..` or symlink components; writes also refuse project configuration and Godot's private `.godot/` directory. `create_csharp_script` writes a safe class template when no source is supplied and refuses to overwrite an existing file unless `overwrite` is true. `edit_csharp_script` needs either `source` or a unique `search`/`replace` pair (set `replace_all` to replace a non-unique match). `attach_csharp_script` attaches the compiled script to a node of the edited scene; it fails structurally when the running editor has no .NET/C# support or the script is not a compiled CSharpScript.

`validate_csharp_script` needs only `csproj` (a project-relative `.csproj` file name) and an optional `timeout_seconds` (5-300, default 120). It always builds the connected editor project: there is no `project_path` parameter, so a caller cannot name an arbitrary project. It runs a bounded `dotnet build` with fixed arguments (never arbitrary commands) and returns structured diagnostics with `file`, `line`, `column`, `severity`, `code` and `message`; `valid` is true only when the build succeeds with no errors. A missing `.csproj`, missing `dotnet`, an unavailable editor context, a timeout, or a non-zero build exit is always reported as `valid: false` with an error status, never as an error response. Compiler warnings are reported but do not by themselves make the build invalid. The build runs with the project as its working directory and redirects all artifacts to a temporary directory, so nothing is written into the project; save and reopen affected scenes after attaching a recompiled script.
