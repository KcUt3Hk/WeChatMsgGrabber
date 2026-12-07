"""Published CLI entry points must render their help without errors."""

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.release_manifest import source_files


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]
# Use the release input list instead of the checked-in manifest, so a newly
# added cli/*.py is covered before the manifest is regenerated for a release.
CLI_SCRIPTS = sorted(
    path
    for path in source_files(ROOT)
    if path.startswith("cli/") and path.endswith(".py")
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
