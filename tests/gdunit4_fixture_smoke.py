"""End-to-end verification of ``run_project_tests`` against a real gdUnit4 suite.

Creates a temporary Godot project with the open-source gdUnit4 addon and a test
script containing one passing and one deliberately failing assertion, then calls
the tool through the adapter dispatch entry (the same path the MCP tool uses)
and checks the exact failure count and assertion name.

This is a standalone script (like ``gut_fixture_smoke.py``), not a pytest case:
it needs a real Godot binary and a one-time network download of the gdUnit4
addon. Exit codes: 0 measured and passed, 1 measured and failed, 2 not measured.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from unittest.mock import patch

GDUNIT_URL = "https://github.com/godot-gdunit-labs/gdUnit4/archive/refs/tags/v6.2.3.tar.gz"

TEST_SCRIPT = """extends GdUnitTestSuite

func test_addition_passes():
\tassert_int(1 + 1).is_equal(2)

func test_deliberate_failure():
\tassert_int(2 + 2).is_equal(5)
""".replace("\\t", "\t")


def _install_gdunit(destination: Path, url: str) -> None:
    archive = destination / "gdunit4.tar.gz"
    with urllib.request.urlopen(url, timeout=60) as response, archive.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    with tarfile.open(archive, "r:gz") as bundle:
        addon_member = next(
            member
            for member in bundle.getmembers()
            if member.name.endswith("/addons/gdUnit4") and member.isdir()
        )
        prefix = addon_member.name + "/"
        for member in bundle.getmembers():
            if not member.name.startswith(prefix) or member.name == prefix:
                continue
            relative = member.name[len(prefix) :]
            if not relative:
                continue
            target = destination / "addons" / "gdUnit4" / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--godot", required=True, help="Path to a Godot 4.4+ editor binary.")
    parser.add_argument("--gdunit-url", default=GDUNIT_URL)
    args = parser.parse_args()

    godot = Path(args.godot)
    if not godot.is_file():
        print("Godot binary is unavailable; test not measured.", file=sys.stderr)
        return 2

    sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
    from dcc_mcp_godot import capability_dispatch as dispatch

    with tempfile.TemporaryDirectory(prefix="dcc-mcp-gdunit4-smoke-") as scratch:
        root = Path(scratch)
        project = root / "project"
        (project / "test").mkdir(parents=True)
        (project / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="gdunit4-fixture"\n',
            encoding="utf-8",
        )
        (project / "test" / "test_math.gd").write_text(TEST_SCRIPT, encoding="utf-8")
        try:
            _install_gdunit(project, args.gdunit_url)
        except (OSError, ValueError, tarfile.TarError, StopIteration) as error:
            print(f"Could not install gdUnit4 fixture: {error}", file=sys.stderr)
            return 2
        if not (project / "addons" / "gdUnit4" / "bin" / "GdUnitCmdTool.gd").is_file():
            print("gdUnit4 fixture install did not produce the command-line tool.", file=sys.stderr)
            return 2

        # gdUnit4 uses global class names; Godot must import them before a
        # --script run can resolve them in a freshly created project.
        prepared = subprocess.run(
            [str(godot), "--headless", "--path", str(project), "--import"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=180,
            check=False,
        )
        if prepared.returncode != 0:
            print("Godot could not import the fixture project.", file=sys.stderr)
            return 2

        context = {
            "project_path": str(project.resolve()),
            "executable": str(godot),
            "engine_version": "4.7.2.stable",
        }
        try:
            # Go through the adapter dispatch entry, the same path the MCP tool
            # uses, so flag construction and report location are both covered.
            with patch.object(dispatch, "call_host", return_value=context):
                response = dispatch.dispatch(
                    "run_project_tests", {"framework": "gdunit4", "timeout_seconds": 180}
                )
        except Exception as error:  # noqa: BLE001 - report any tool failure as not measured
            print(f"run_project_tests failed: {error}", file=sys.stderr)
            return 2

        result = response.get("context", {})
        if response.get("error"):
            print(f"run_project_tests reported an error: {response['error']}", file=sys.stderr)
            return 1
        failures = [item["name"] for item in result.get("failures", [])]
        ok = (
            result.get("total") == 2
            and result.get("passed") == 1
            and result.get("failed") == 1
            and "test_deliberate_failure" in failures
            and result.get("success") is False
        )
        print(
            f"gdUnit4 fixture: total={result.get('total')} passed={result.get('passed')} "
            f"failed={result.get('failed')} failures={failures}"
        )
        if not ok:
            print("Deliberate failing assertion was not reported correctly.", file=sys.stderr)
            return 1
        print("run_project_tests reported the deliberate failure as expected.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
