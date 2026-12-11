"""Hatchling build hook that stamps a release checksum manifest into the wheel.

The manifest is generated at *build* time from the exact addon bytes that ship,
so it travels with the release artifact and can be verified against the
installed tree. It is generated into a temporary directory and force-included,
never written into the source addon (which would make verification circular and
pollute live fixtures). An optional ``DCC_MCP_ADDON_SIGNING_KEY`` signs the
manifest with HMAC-SHA256; without it the manifest still detects corruption.
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

ADDON_RELATIVE = Path("src") / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
_MANIFEST_NAME = ".dcc-mcp-manifest.json"


class AddonManifestBuildHook(BuildHookInterface):
    """Generate the addon manifest into a build dir and force-include it."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        root = Path(self.root)
        addon_dir = root / ADDON_RELATIVE
        if not addon_dir.is_dir():  # pragma: no cover - misconfigured build
            return

        # Load the project's manifest module by path: the build hook runs in an
        # isolated environment where the project package may not be importable.
        module_path = root / "src" / "dcc_mcp_godot" / "addon_manifest.py"
        spec = importlib.util.spec_from_file_location("_release_addon_manifest", module_path)
        if spec is None or spec.loader is None:  # pragma: no cover - defensive
            return
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        staging = Path(tempfile.mkdtemp(prefix="dcc-mcp-godot-release-manifest-"))
        key = os.environ.get("DCC_MCP_ADDON_SIGNING_KEY")
        document = module.build_manifest(
            addon_dir, signing_key=key.encode("utf-8") if key else None
        )
        manifest_path = staging / _MANIFEST_NAME
        manifest_path.write_text(
            json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )

        wheel_addon = "dcc_mcp_godot/godot_addon/addons/dcc_mcp_godot"
        build_data.setdefault("force_include", {})[str(manifest_path)] = (
            f"{wheel_addon}/{_MANIFEST_NAME}"
        )
