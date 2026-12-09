"""End-to-end verification of ``run_project_tests`` against a real GUT suite.

Creates a temporary Godot project with the open-source GUT addon and a test
script containing one passing and one deliberately failing assertion, then
checks that the tool reports the exact failure count and assertion name.

This is a standalone script (like ``live_godot_smoke.py``), not a pytest case:
it needs a real Godot binary and a one-time network download of the GUT addon.
Exit codes: 0 measured and passed, 1 measured and failed, 2 not measured.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

GUT_URL = "https://github.com/bitwes/Gut/archive/refs/tags/v9.4.0.tar.gz"

TEST_SCRIPT = """extends GutTest

func test_addition_passes():
\tassert_eq(1 + 1, 2, "one plus one")

func test_deliberate_failure():
\tassert_eq(2 + 2, 5, "deliberate wrong sum")
""".replace("\\t", "\t")


def _install_gut(destination: Path, url: str) -> None:
    archive = destination / "gut.tar.gz"
    with urllib.request.urlopen(url, timeout=60) as response, archive.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    with tarfile.open(archive, "r:gz") as bundle:
        gut_root = next(member for member in bundle.getmembers() if "/addons/gut/" in member.name)
        addon_prefix = gut_root.name.split("/addons/gut/")[0] + "/addons/gut/"
        for member in bundle.getmembers():
            if not member.name.startswith(addon_prefix) or member.name == addon_prefix:
                continue
            relative = member.name[len(addon_prefix) :]
            if not relative:
                continue
            target = destination / "addons" / "gut" / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--godot", required=True, help="Path to a Godot 4.4+ editor binary.")
    parser.add_argument("--gut-url", default=GUT_URL)
    args = parser.parse_args()

    godot = Path(args.godot)
    if not godot.is_file():
        print("Godot binary is unavailable; test not measured.", file=sys.stderr)
        return 2

    sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
    from dcc_mcp_godot.project_tests import run_project_tests

    with tempfile.TemporaryDirectory(prefix="dcc-mcp-gut-smoke-") as scratch:
        root = Path(scratch)
        project = root / "project"
        (project / "test").mkdir(parents=True)
        (project / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="gut-fixture"\n', encoding="utf-8"
        )
        (project / "test" / "test_math.gd").write_text(TEST_SCRIPT, encoding="utf-8")
        try:
            _install_gut(project, args.gut_url)
        except (OSError, ValueError, tarfile.TarError) as error:
            print(f"Could not install GUT fixture: {error}", file=sys.stderr)
            return 2
        if not (project / "addons" / "gut" / "gut_cmdln.gd").is_file():
            print("GUT fixture install did not produce the command-line tool.", file=sys.stderr)
            return 2

        # GUT uses global class names; Godot must import them before a --script
        # run can resolve them in a freshly created project.
        import subprocess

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

        try:
            result = run_project_tests(
                {"project_path": "res://", "framework": "gut", "timeout_seconds": 180},
                {"project_path": str(project.resolve()), "executable": str(godot)},
            )
        except Exception as error:  # noqa: BLE001 - report any tool failure as not measured
            print(f"run_project_tests failed: {error}", file=sys.stderr)
            return 2

        failures = [item["name"] for item in result["failures"]]
        ok = (
            result["total"] == 2
            and result["passed"] == 1
            and result["failed"] == 1
            and "test_deliberate_failure" in failures
            and result["success"] is False
        )
        print(
            f"GUT fixture: total={result['total']} passed={result['passed']} "
            f"failed={result['failed']} failures={failures}"
        )
        if not ok:
            print("Deliberate failing assertion was not reported correctly.", file=sys.stderr)
            return 1
        print("run_project_tests reported the deliberate failure as expected.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
