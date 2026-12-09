# Tool surface and read-only resources

The adapter exposes hundreds of Godot operations as independently loadable
skills. Only a small, stable set of tools is advertised at connection time; the
long tail stays reachable through skill loading and read-only resources. This
keeps the always-loaded tool count low enough for clients with a hard tool cap.

## Always-loaded surface

All Godot operations are still present — nothing is removed. What changes is
how they are advertised:

- Progressive `__skill__*` and `__group__*` stubs are hidden from `tools/list`
  by default. Clients discover domains with `list_skills` / `search_skills`
  and activate them with `load_skill`, then call the domain's named tools.
- The core diagnostics, introspection, recipes, job, and skill-management
  tools remain advertised, so discovery and loading always work.
- To restore the historical verbose surface for debugging, start with
  `dcc-mcp-godot serve --show-stubs` (or set
  `DCC_MCP_GODOT_EXCLUDE_STUBS_FROM_TOOLS_LIST=0`).

## Domain exclusion

Tool-capped clients can drop entire skill domains from the advertised catalog:

```bash
dcc-mcp-godot serve --exclude-domains vfx,animation
```

- The flag accepts a comma- or space-separated list of domain names. The full
  `godot-<domain>` skill name is also accepted.
- The same setting is available as `DCC_MCP_GODOT_EXCLUDE_DOMAINS` for
  controllers that do not use the CLI. An explicit flag overrides the env var.
- A domain marked for exclusion cannot be loaded, so none of its tools appear
  in `tools/list`. Its read-only resources remain available (see below).
- Unknown domain names are rejected at startup rather than silently ignored.
- Four core read domains — `editor`, `node`, `project-management`, and
  `scene-management` — are always kept. Excluding them is ignored with a
  warning, because they carry the entry points the reduced surface relies on.

Exclusion is a surface/configuration concern only: no host capability is
removed, so a controller can still reach an operation through its bridge
capability with an explicit load outside the excluded policy.

## Read-only resources

Cheap editor reads are mirrored as MCP resources. Resource reads do not count
against a client's tool budget, and every resource is read-only. Each returns
a JSON body with `mimeType: application/json`.

| URI | Contents |
| --- | --- |
| `godot://editor/state` | Engine version, project name, edited scene, open documents, and current selection — from the same context snapshot the server already publishes |
| `godot://scene/tree` | Hierarchy of the edited scene, including whether the answer came from the editor or from disk |
| `godot://node/properties` | Stored and editable properties of the current selection's first node |
| `godot://project/info` | Project name/path, engine version, main and current scene, viewport, and autoloads |
| `godot://editor/selection` | Nodes currently selected in the editor scene tree (paths, names, types) |

Example:

```text
resources/read { "uri": "godot://editor/state" }
```

`godot://editor/state` reuses the cached editor context snapshot when one is
available and otherwise performs one bounded `context.snapshot` host read. The
other resources call the same read-only host capabilities as their tool
counterparts; no read duplicates rendering or mutation logic. A disconnected
editor or unknown URI returns an explicit JSON error instead of empty success.

## Editor selection

Two tools in the `godot-editor` skill expose the editor's live scene-tree
selection, when the EditorPlugin is connected:

- `get_editor_selection` — returns the selected nodes with paths, names, and
  types.
- `set_editor_selection` — replaces the selection with the given `node_paths`
  under the edited scene; invalid or missing nodes are rejected.

The same selection is included in `godot://editor/state` and available through
`godot://editor/selection`. Without a connected editor, resource reads report
`editor-unavailable` rather than inventing a selection.
