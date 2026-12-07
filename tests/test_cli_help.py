"""Published CLI entry points must render their help without errors."""

import json
import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
CLI_SCRIPTS = sorted(
    entry["path"]
    for entry in MANIFEST["files"]
    if entry["path"].startswith("cli/") and entry["path"].endswith(".py")
)


@pytest.mark.parametrize("script", CLI_SCRIPTS)
def test_published_cli_help_exits_successfully(script):
    result = subprocess.run(
        [sys.executable, script, "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, (
        f"{script} --help exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
