"""Fast CLI checks that never initialize or download an OCR model."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = pytest.mark.unit
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "first_run_model_smoke.py"


def run_smoke(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )


def test_help() -> None:
    result = run_smoke("--help")
    assert result.returncode == 0
    assert "--root" in result.stdout and "--font" in result.stdout


@pytest.mark.parametrize("case", ["unset", "wrong_root"])
def test_isolation_guard(tmp_path: Path, case: str) -> None:
    root = tmp_path / "first-run"
    env = os.environ.copy()
    env.pop("PADDLE_PDX_CACHE_HOME", None)
    env.pop("HOME", None)
    if case == "wrong_root":
        env["PADDLE_PDX_CACHE_HOME"] = str(tmp_path / "other" / "paddlex")
        env["HOME"] = str(root / "home")
    result = run_smoke("--root", str(root), env=env)
    assert result.returncode == 2
    assert "PADDLE_PDX_CACHE_HOME must be" in result.stderr
    assert "HOME must be" in result.stderr


def test_missing_font_before_model_import(tmp_path: Path) -> None:
    root = tmp_path / "first-run"
    env = os.environ.copy()
    env["PADDLE_PDX_CACHE_HOME"] = str(root / "paddlex")
    env["HOME"] = str(root / "home")
    result = run_smoke("--root", str(root), "--font", "/nonexistent", env=env)
    assert result.returncode == 3
    assert "use --font" in result.stderr
    assert not (root / "ocr_sample.png").exists()
