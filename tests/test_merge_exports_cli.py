"""合并 CLI 的格式校验与文件输出回归。"""

import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.unit
SCRIPT = Path(__file__).resolve().parents[1] / "cli" / "merge_exports.py"


def run_merge(tmp_path, *args):
    source = tmp_path / "batch.jsonl"
    source.write_text('{"sender":"A","content":"hello"}\n', encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--inputs", "batch.jsonl", "--outdir", "out",
         "--filename-prefix", "merged", *args],
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
    )


@pytest.mark.parametrize("formats, diagnostic", [
    ("txt", "txt"), ("json,txt", "txt"), (" , ", "至少"),
])
def test_invalid_formats_fail_before_export(tmp_path, formats, diagnostic):
    result = run_merge(tmp_path, "--formats", formats)
    assert result.returncode == 2
    assert "--formats" in result.stderr and diagnostic in result.stderr
    assert not result.stdout
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("args, extensions", [
    ([], {"json", "csv"}),
    (["--formats", " MD ,Json, csv,MD "], {"json", "csv", "md"}),
])
def test_valid_formats_write_requested_files(tmp_path, args, extensions):
    result = run_merge(tmp_path, *args)
    assert result.returncode == 0, result.stderr
    outputs = list((tmp_path / "out").iterdir())
    assert {path.name for path in outputs} == {f"merged.{ext}" for ext in extensions}
    assert all("hello" in path.read_text(encoding="utf-8") for path in outputs)
