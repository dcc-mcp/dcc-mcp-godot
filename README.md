# DCC Buddy for Godot Engine

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dcc-buddy-godot-dark.svg">
    <img src="docs/assets/dcc-mcp-godot.svg" alt="DCC Buddy for Godot Engine" width="600">
  </picture>
</p>

<!-- dcc-mcp-agent-quickstart:start -->
## Use Godot with AI agents

Install the official DCC Buddy Agent Skill. Codex users can use the native plugin
marketplace:

```powershell
codex plugin marketplace add dcc-mcp/dcc-mcp-agent-plugins
codex plugin add dcc-mcp@dcc-mcp
```

For Claude Code, CodeBuddy, Cursor, Gemini CLI, and other supported agents, use
the [official installation guide](https://github.com/dcc-mcp/dcc-mcp-agent-plugins#install). Start Godot,
enable this adapter, and verify that the running instance is registered:

```powershell
dccmcp list
```

Then ask your agent:

```text
Use dcc-mcp to inspect the current Godot project.
```

The list must include `dcc_type=godot`. If it does not, follow the
[connection troubleshooting guide](https://github.com/dcc-mcp/dcc-mcp-agent-plugins#adapter-connection-troubleshooting).
<!-- dcc-mcp-agent-quickstart:end -->

<!-- dcc-mcp-coverage-pointer:start -->
<!-- Generated from dcc-mcp-catalog.yml by scripts/generate_adapter_pointer.py in dcc-mcp/dcc-mcp-core. Do not edit by hand. -->
## Part of the DCC Buddy host matrix

**dcc-mcp-godot** — Godot Engine adapter and game-authoring skills for DCC Buddy.

It is one of **49 host adapters** in the DCC Buddy catalog. Every adapter speaks the
same MCP protocol and builds on the same core runtime contract; each one exposes the
tools its own host needs on top of that.

- [All host adapters and install metadata](https://dcc-mcp.github.io/ecosystem)
- [Host matrix on the core README](https://github.com/dcc-mcp/dcc-mcp-core#readme)
- [Showcase](https://dcc-mcp.github.io/showcase)

This block is generated from the catalog entry in
[`dcc-mcp-catalog.yml`](https://github.com/dcc-mcp/dcc-mcp-core/blob/main/dcc-mcp-catalog.yml).
Re-run the generator after changing the catalog.
<!-- dcc-mcp-coverage-pointer:end -->

## Security

The bridge and MCP gateway bind to loopback only. A rotating token authenticates the
editor's bridge connection, shared through an owner-only local file; rotate or revoke it
with `dcc-mcp-godot rotate-token` / `revoke-token`. AI-facing write tools refuse to touch
`project.godot`, `override.cfg`, or `.godot/`. Addon installs carry a SHA-256 manifest that
the in-editor `verify_addon_integrity` capability checks; run `dcc-mcp-godot verify-addon`
from the command line as well. See [SECURITY.md](SECURITY.md) for the disclosure process.

For embedded controllers, see [Server configuration](docs/server-configuration.md).
For the reduced always-loaded tool surface, domain exclusion, and read-only
`godot://` resources, see [Tool surface](docs/tool-surface.md).
For imported PNG assignment to UI nodes, see [UI textures](docs/ui-texture.md).
For offscreen scene rendering, its inputs and outputs, and the per-platform support
matrix, see [Scene previews](docs/scene-preview.md).

## Agent workflow

AI agents use `dccmcp` for discovery and calls; the default local profile may
call an instance directly, while gateway routing is available. IDE users may
continue to use the MCP endpoint. Prefer typed skills and tools over raw scripts.

### Install or update the CLI

`dccmcp` is the standard control path for every shell-capable agent. The
`dcc-mcp-cli` executable remains a compatibility alias for existing automation.
Install the official standalone release from the
[CLI repository](https://github.com/dcc-mcp/dcc-mcp-cli#install). If `dccmcp`
is missing, ask the user before running one of the official installers:

```bash
# Linux/macOS
curl -fL https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.sh -o install-cli.sh
sh ./install-cli.sh

# Windows PowerShell
Invoke-WebRequest https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.ps1 -OutFile .\install-cli.ps1
& .\install-cli.ps1
```

Keep an official build current through the release manifest:

```bash
dccmcp update check
dccmcp update
```

`update` downloads and stages the latest CLI for the next launch. It does not
update a running `dcc-mcp-server`; update that server in its own environment.

```bash
dccmcp dcc-types
dccmcp list
dccmcp search --query "<task>" --dcc-type godot
# Follow the returned next_step to load a skill or describe a tool.
dccmcp call <tool-slug> --json '{"key":"value"}'
```

`dcc-types` reports release-catalog support; `list` reports live sessions. If a
search returns a `next_step`, follow it to load a skill, describe the tool, or
call it as directed. For post-task improvement, route task calls with
`--require-gateway --agent-session-id <task-id>`, then query
`dccmcp stats --range 24h --session-id <task-id>`. Direct local MCP calls are
not included in gateway statistics. Pass the bounded evidence to the
`review_skill_improvement` prompt from `dcc-mcp-skills-creator`.

For release packaging, load `godot-build-optimization` after choosing the
target export preset. It scans the project, generates a version-aware
`custom.py` and optional `.gdbuild` profile in a staging directory, and records
artifact sizes and SHA-256 digests. Generated disable flags remain hypotheses
until the packaged build is launched and smoke-tested.


Godot 4 editor adapter for the DCC Model Context Protocol ecosystem. It ships a GDScript
`EditorPlugin`, an `EngineDebugger` runtime peer, 177 skill-qualified tool entries, and a tested 2D
arena-roguelike skill.

## Install

Install the official CLI first, as described under
[Install or update the CLI](#install-or-update-the-cli); the adapter wheel does
not provide it. Then install the adapter lifecycle into a Godot project. The
canonical agent-first, three-platform path is documented in
[`install.md`](install.md). It provides plan-first JSON, staged project updates,
receipts, repair, live verification, upgrade, and receipt-owned uninstall.

```bash
python -m pip install dcc-mcp-godot
dcc-mcp-godot install /path/to/project --dcc-path /path/to/godot --dry-run --json
dcc-mcp-godot install /path/to/project --dcc-path /path/to/godot --yes --json
```

Start the adapter and confirm the running instance is registered through the CLI:

```bash
dcc-mcp-godot serve
dccmcp list
```

For hosts where the lifecycle installer cannot run, the legacy install-only
alias remains as a host-side fallback:

```bash
dcc-mcp-godot-install /path/to/project
```

When using only that legacy alias, enable **DCC Buddy for Godot Engine** under
**Project Settings > Plugins**. The compatible `dcc-mcp-godot` form also serves:

```bash
dcc-mcp-godot
```

### Release artifacts and AssetLib

The CI release workflow builds a standalone `dcc-mcp-godot-<version>.zip` addon
archive and a `.sha256` sidecar, and attaches both to each GitHub Release. These
attachments first appear on the next published release; earlier releases do not
include them. Publication to the Godot AssetLib is **pending** and is not yet
available. For a manual copy from a release archive, extract it into the project
and adopt it into the receipt-owned lifecycle so `status`, `upgrade`,
`uninstall` and `verify` keep working:

```bash
dcc-mcp-godot adopt /path/to/project --dry-run --json
dcc-mcp-godot adopt /path/to/project --yes --json
```

`adopt` never overwrites addon files: it accepts only a complete, byte-identical
copy and writes the same receipt as `install`. The plugin toolbar's **How to
update...** entry opens the documented CLI upgrade path. See
[`install.md`](install.md#manual-install-from-a-release-archive) for the full
manual install, upgrade, and receipt flow. Telemetry is opt-out and
collects no project or file content; no adapter-specific telemetry is added.

Each adapter instance uses an OS-assigned MCP port and registers it for CLI discovery.
Connect through the stable gateway at `http://127.0.0.1:9765/mcp`; set
`DCC_MCP_GODOT_PORT` only when a fixed direct endpoint is required. The plugin connects
to the loopback bridge at `ws://127.0.0.1:3847`; override the bridge port with
`DCC_MCP_GODOT_BRIDGE_PORT` before starting both processes.

For embedded controllers, see [Server configuration](docs/server-configuration.md).
For the reduced always-loaded tool surface, domain exclusion, and read-only
`godot://` resources, see [Tool surface](docs/tool-surface.md).
For imported PNG assignment to UI nodes, see [UI textures](docs/ui-texture.md).
For offscreen scene rendering, its inputs and outputs, and the per-platform support
matrix, see [Scene previews](docs/scene-preview.md).

## Using skills

1. Search skills for the required domain, such as `Godot animation`, `Godot runtime`, or
   `Godot TileMap`.
2. Load only the returned domain skill. Tools remain deferred until their skill is loaded.
3. Inspect the project or scene before mutating it, then save and validate the result.
4. Load `godot-runtime`, `godot-input`, or `godot-testing-qa` after starting the game when
   live inspection, input simulation, or QA assertions are required.

Load `godot-testing-qa` and call `test_run` to discover and run your project's own
`res://tests/test_*.gd` GDScript suites in the editor and receive structured pass/fail
results. See the [GDScript test-suite API](docs/test-suite-api.md) for the base class,
assertions, lifecycle hooks, result shape, and a worked example.

The original `godot-project`, `godot-scene`, and `godot-roguelike` skills remain available.

## Capability skills

The adapter groups 172 fine-grained tools into 24 independently loadable domains:

| Domains | Tools |
| --- | ---: |
| Project, scene management, node, script, editor | 49 |
| Input and runtime | 27 |
| Animation and AnimationTree | 14 |
| 3D scene, physics, particles, navigation, audio | 29 |
| TileMap, Theme/UI, shader, resource | 25 |
| VFX | 5 |
| Batch/refactor, analysis, testing/QA, profiling, export | 23 |

Runtime tools use the official `EditorDebuggerPlugin` and `EngineDebugger` channel, so input
events and game-node operations run in the game process rather than the editor process. Enabling
the plugin registers the bundled runtime peer as an autoload; disabling it removes the autoload.

Scene edits use Godot's undo manager and file operations are restricted to `res://` with size and
extension checks. `execute_editor_script` only calls a method on an existing `@tool` project
script. The compatibility tool execute_game_script is not an allowlist: it is a broad public-method
call on an existing runtime node. It must not be used for playtest or RL control, and neither broad
tool accepts raw source for immediate evaluation.

Load `godot-shader` to create a complete animated 3D fire with `create_fire_vfx`.
It combines a subdivided cylinder, two procedural noise textures, a color gradient,
vertex motion, and dissolve. Shader parameters accept checked scalar, vector, color,
and project texture values. See [Shader VFX](src/dcc_mcp_godot/skills/godot-shader/references/shader-vfx.md)
for the executable reference, or start with the independent
[Shader usage manual](docs/shader-manual.md).

Load `godot-vfx` for billowing particle fire, sparks, lighting, and animated spellcasting.
`create_dynamic_fire_vfx` builds an editable particle effect; `create_spell_projectile`
adds travel, impact, and cleanup; `create_spellcasting_demo` installs a portable scene
with an articulated mage and an animation-keyed release event. It also accepts an
imported skinned mage with a `Cast` animation and a `RightCastSocket` bone.
See [Spell VFX](src/dcc_mcp_godot/skills/godot-vfx/references/spell-vfx.md)
for reusable recipes, the Hyper3D asset workflow, texture sourcing, and renderer checks.

For reuse across games, `install_combat_vfx_library` installs native scene presets
for melee slashes, impact rings, magic-circle auras, fire projectiles, mesh fire,
and particle fire. The
installed scenes have relative dependencies and run without the adapter.
`create_combat_vfx` places an adjustable effect in the current scene. The shared
play/stop/finished lifecycle supports one-shot cleanup and persistent attached
auras. See [Combat VFX](src/dcc_mcp_godot/skills/godot-vfx/references/combat-vfx.md)
and [Gameplay integration](src/dcc_mcp_godot/skills/godot-vfx/references/combat-integration.md)
for animation events, combat ownership, and a reusable acceptance checklist.

For bounded playtest control, use `execute_typed_action`. It accepts only the strict
`input_action` and exact script-digest-bound `set_property` variants declared in the fixed
`res://.dcc-mcp/playtest-actions.v1.json` project manifest. Calls bind the project, session,
process-unique redacted runtime ID, authority, manifest ID, and manifest SHA-256; replacement,
identity drift, reparse points, extra fields, exhausted budgets, and rate limits fail closed.
The host verifies the exact setter effect and script digest on both sides of mutation. Rejected or
cancelled actions do not consume authority; a cancelled or orphaned claimed mutation is rolled
back before its reservation expires. The editor forwards a typed mutation only after an exact
request-digest authorization handshake; a timeout that wins before authorization leaves a
terminal fence, so a delayed WebSocket commit is rejected before reaching the runtime.
Read [Typed playtest actions](docs/playtest-actions.md) before enabling this path. This foundation
does not provide episodes, rewards, trajectories, NPC control, an RL trainer, or another recorder.

### Main-thread work budgets

`get_game_scene_tree`, `get_game_node_properties`, and `find_ui_elements` accept opaque `cursor`
values returned as `next_cursor`. Their `max_nodes` or `max_properties` limits are clamped to 128,
and the default page is 64 items. Each read reports its measured `elapsed_ms`, requested/clamped
`budget_ms` (1–50, default 40), and `budget_exceeded`. When the budget is exhausted the response
is an incomplete page; continue with the returned cursor and never infer a complete snapshot. Do
not construct or retain a second host-side job. Legacy calls without a cursor still return the
original top-level fields, plus the first bounded page and continuation metadata.

`get_game_screenshot` reads the viewport and copies its RGB8/RGBA8 bytes on the Godot runtime
thread. The existing adapter execution thread then encodes and atomically replaces the requested
PNG; `include_base64=true` also encodes that PNG there. No Godot `Image` resource crosses threads.

`get_editor_screenshot` and `capture_frames` use the same immutable raw-pixel handoff; PNG encoding
is never performed on the editor or game thread. `capture_frames` may return fewer frames than
requested when its budget is exhausted; resume with `start_index=next_index`.

### Unattended scene rendering

`render_scene_preview` renders a `.tscn`/`.scn` offscreen and returns `{path, width, height,
bytes}` plus `rendering_method` and `unique_colors`, so a caller can check which backend produced
the frame and that it carries real shading. Both are diagnostics, not proof: they rule out a blank
frame or a foreign backend, not a frame that renders the wrong scene.

The host must be **windowed**. Under `--headless` Godot degrades to `rendering/dummy`, where an
offscreen `SubViewport` reads back nothing; the tool refuses instead of returning a blank PNG that
looks like success. To run without a visible window, launch the host through the unattended
launcher, which starts a windowed editor and, on Windows, places the whole process on a private
desktop so nothing appears on the interactive desktop:

```bash
dcc-mcp-godot unattended --godot /path/to/godot --project /path/to/project --timeout 300 --json
```

Off Windows the launcher reports `mode=plain`: the host still renders, but its window is part of
the current desktop. Ask for a `rendering_method` that is not the one actually active and the tool
errors instead of silently rendering on another backend — cross-renderer frames differ enough to
invalidate any comparison baseline. Never hide the host by minimizing: under `gl_compatibility` a
minimized window reports success while rendering an entirely black frame.

Pixels are staged raw by the host and encoded by the adapter, so the PNG encode stays off the
Godot thread.

Support is per platform, and every row is either measured or explicitly not measured:
windowed, hidden-window and private-desktop runs are measured on Windows; the Xvfb lane is
measured on Linux; macOS has no host and is unmeasured; a host with no logon session is
unmeasured everywhere. "Unattended" never means headless — see the full matrix, the acceptance
tiers and the measured noise floors in [Scene previews](docs/scene-preview.md).

`execute_editor_script` accepts `budget_ms` from 1 to 50 and reports `elapsed_ms` plus
`budget_exceeded`; this is an observational contract and cannot preempt GDScript. With
`chunked=true`, the existing method must return `{done: bool, next_cursor?: value}`. An incomplete
chunk returns a machine-executable `next_step` that calls the same path and method with the next
cursor. The adapter does not add a script executor, timer, thread, or job registry.

## Real Godot CI

Bridge requests and responses have a finite UTF-8 wire budget, distinct from
source-file size limits. See [Bridge capacity and recovery](docs/bridge-capacity.md)
for legacy-addon behavior, structured size errors and the focused live test.

CI resolves the official `godotengine/godot` latest stable GitHub release and downloads the Linux
editor (reusing the existing cache when present). It starts the packaged MCP server and EditorPlugin, sends real JSON-RPC `load_skill`,
paginated `tools/list`, `tools/call`, and `jobs_get_status` requests, creates and edits a scene,
starts the game, verifies the runtime scene tree, then runs the generated gameplay simulation and
requires `ROGUELIKE_SMOKE_OK`.

Run the same smoke locally:

```bash
python tools/download_latest_godot.py --output .godot-bin
python tests/live_godot_smoke.py --godot /path/to/Godot
```

## Development

```bash
python -m pip install -e ".[dev]"
pytest
ruff check src tests tools
ruff format --check src tests tools
python tools/lint_skills.py
python -m build
python -m twine check dist/*
```
