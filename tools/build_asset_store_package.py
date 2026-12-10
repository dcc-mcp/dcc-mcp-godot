"""Build the standalone Godot addon archive distributed on releases.

The Godot AssetLib expects a ZIP whose root contains ``addons/dcc_mcp_godot``.
This command produces that archive from the packaged addon without depending on
the Python wheel or on a working-tree layout, and emits a SHA-256 sidecar so
manual installs can verify the exact bytes they received.

The archive is reproducible: entry names, timestamps and permissions are fixed,
so two builds of the same addon tree produce byte-identical output.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ADDON = ROOT / "src" / "dcc_mcp_godot" / "godot_addon" / "addons" / "dcc_mcp_godot"
VERSION_PATTERN = re.compile(r'^version="(?P<version>[^"]+)".*$', re.MULTILINE)
ARCHIVE_PREFIX = "addons/dcc_mcp_godot/"
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def read_addon_version(plugin_cfg: Path) -> str:
    """Read the release-managed version from ``plugin.cfg``."""
    match = VERSION_PATTERN.search(plugin_cfg.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"No plugin version found in {plugin_cfg}")
    return match.group("version")


def iter_files(addon_root: Path) -> list[Path]:
    """Return the addon's regular files in deterministic archive order."""
    return sorted(
        (path for path in addon_root.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(addon_root).as_posix(),
    )


def _addon_manifest_document(addon_root: Path) -> dict:
    """Build a checksum manifest for the exact bytes shipped in the archive.

    The in-editor verifier and the standalone install flow fail closed when a
    release addon has no manifest, so the ZIP must carry one. Load the stdlib
    manifest module by path (the builder runs from tools/, not as a package)
    and reuse its exact algorithm with the wheel build hook.
    """
    module_path = ROOT / "src" / "dcc_mcp_godot" / "addon_manifest.py"
    spec = importlib.util.spec_from_file_location("_store_addon_manifest", module_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise RuntimeError("Unable to load the addon manifest module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    key = os.environ.get("DCC_MCP_ADDON_SIGNING_KEY")
    return module.build_manifest(addon_root, signing_key=key.encode("utf-8") if key else None)


def build_package(addon_root: Path, output: Path) -> tuple[str, int, str]:
    """Create a reproducible addon archive plus its SHA-256 sidecar.

    Returns the archive name, file count and digest. The sidecar is named
    ``<output>.sha256`` so consumers can validate the exact bytes downloaded.
    A build-time checksum manifest is included so in-editor verification works
    for manual ZIP installs too.
    """
    addon_root = addon_root.resolve()
    output = output.resolve()
    plugin_cfg = addon_root / "plugin.cfg"
    if not plugin_cfg.is_file():
        raise ValueError(f"Addon root does not contain plugin.cfg: {addon_root}")

    files = iter_files(addon_root)
    if not files:
        raise ValueError(f"Addon root is empty: {addon_root}")

    document = _addon_manifest_document(addon_root)
    manifest_bytes = (json.dumps(document, sort_keys=True, indent=2) + "\n").encode("utf-8")

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            relative = path.relative_to(addon_root).as_posix()
            info = zipfile.ZipInfo(ARCHIVE_PREFIX + relative, date_time=FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes())
        info = zipfile.ZipInfo(ARCHIVE_PREFIX + ".dcc-mcp-manifest.json", date_time=FIXED_TIMESTAMP)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        archive.writestr(info, manifest_bytes)

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="ascii"
    )
    return output.name, len(files) + 1, digest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--addon-root",
        type=Path,
        default=DEFAULT_ADDON,
        help="source addon directory (default: the repository addon)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="output ZIP path (default: dist/dcc-mcp-godot-<version>.zip)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    addon_root = args.addon_root if args.addon_root.is_absolute() else ROOT / args.addon_root
    version = read_addon_version(addon_root / "plugin.cfg")
    output = args.output or ROOT / "dist" / f"dcc-mcp-godot-{version}.zip"
    if not output.is_absolute():
        output = ROOT / output

    filename, file_count, digest = build_package(addon_root, output)
    print(f"package={output}")
    print(f"version={version}")
    print(f"files={file_count}")
    print(f"sha256={digest}")
    print(f"name={filename}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
