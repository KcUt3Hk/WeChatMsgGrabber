#!/usr/bin/env python3
"""Reproducible, synthetic capacity probe for merge_exports --aggressive-dedup.

Each merge runs in its own subprocess. RSS is sampled from the child process,
so input generation and output validation do not enter the reported peak.
"""

import argparse
import csv
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cli.merge_exports import _aggressive_key  # noqa: E402


def record(index: int) -> dict:
    """Ten-row cycle: six unique, two duplicates, one other sender, one long."""
    group, slot = divmod(index, 10)
    if slot < 6:
        sender, content = "发送者甲", f"合成消息 {group:05d}-{slot}"
    elif slot < 8:
        sender, content = "发送者甲", f"合成消息 {group:05d}-{slot - 6}"
    elif slot == 8:
        sender, content = "发送者乙", f"合成消息 {group:05d}-2"
    else:
        sender = "发送者甲"
        content = f"长文本 {group:05d} " + ("中文 Unicode 🌍🙂 café\n" * 32)
    stamp = (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index)).isoformat()
    return {
        "id": f"synthetic-{index:06d}",
        "conversation_id": "synthetic-capacity",
        "sender": sender,
        "content": content,
        "message_time": stamp,
    }


def make_input(path: Path, count: int) -> tuple[list[str], dict]:
    if count % 10:
        raise ValueError("Size must be a multiple of ten for exact category ratios")
    first_by_key = {}
    expected_ids = []
    with path.open("w", encoding="utf-8") as stream:
        stream.write("[\n")
        for index in range(count):
            row = record(index)
            key = _aggressive_key(row)
            if key not in first_by_key:
                first_by_key[key] = row["id"]
                expected_ids.append(row["id"])
            if index:
                stream.write(",\n")
            json.dump(row, stream, ensure_ascii=False, separators=(",", ":"))
        stream.write("\n]\n")
    assert len(expected_ids) == count * 8 // 10
    return expected_ids, {
        "unique": count * 6 // 10,
        "same_sender_same_content_duplicate": count * 2 // 10,
        "other_sender_same_content": count // 10,
        "long_unicode_emoji": count // 10,
    }


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def run_merge(input_path: Path, outdir: Path) -> dict:
    outdir.mkdir()
    command = [
        sys.executable, str(ROOT / "cli/merge_exports.py"),
        "--inputs", str(input_path), "--outdir", str(outdir),
        "--formats", "json,csv", "--aggressive-dedup",
        "--filename-prefix", "synthetic_aggressive",
    ]
    started = time.perf_counter()
    proc = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    child = psutil.Process(proc.pid)
    peak = 0
    # Polling at 10 ms catches transient RSS above the post-exit resource value.
    while proc.poll() is None:
        try:
            peak = max(peak, child.memory_info().rss)
        except psutil.NoSuchProcess:
            break
        time.sleep(0.01)
    stdout, stderr = proc.communicate()
    elapsed = time.perf_counter() - started
    if proc.returncode:
        raise RuntimeError(f"merge exit {proc.returncode}: {stdout.decode(errors='replace')} {stderr.decode(errors='replace')}")
    return {
        "wall_seconds": round(elapsed, 3),
        "sampled_peak_rss_bytes": peak,
        "sample_interval_seconds": 0.01,
        "stdout": stdout.decode(errors="replace").splitlines()[-1],
    }


def verify_outputs(outdir: Path, expected_ids: list[str]) -> dict:
    json_path = outdir / "synthetic_aggressive.json"
    csv_path = outdir / "synthetic_aggressive.csv"
    with json_path.open(encoding="utf-8") as stream:
        rows = json.load(stream)
    assert isinstance(rows, list)
    ids = [row["id"] for row in rows]
    assert ids == expected_ids, "JSON did not retain exactly the first row for each aggressive key"
    assert len({_aggressive_key(row) for row in rows}) == len(rows)
    with csv_path.open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert [row["id"] for row in csv_rows] == expected_ids, "CSV rows differ from expected IDs"
    assert [row["sender"] for row in csv_rows] == [row["sender"] for row in rows]
    assert [row["content"] for row in csv_rows] == [row["content"] for row in rows]
    return {
        "output_count": len(rows),
        "json_parseable": True,
        "csv_parseable": True,
        "retained_expected_ids": True,
        "output_bytes": {"json": json_path.stat().st_size, "csv": csv_path.stat().st_size},
        "output_sha256": {"json": digest(json_path), "csv": digest(csv_path)},
    }


def probe(workdir: Path, sizes: list[int]) -> dict:
    results = []
    for count in sizes:
        case = workdir / str(count)
        case.mkdir()
        input_path = case / "synthetic_input.json"
        expected_ids, categories = make_input(input_path, count)
        runs = []
        for attempt in (1, 2):
            outdir = case / f"run{attempt}"
            measured = run_merge(input_path, outdir)
            measured.update(verify_outputs(outdir, expected_ids))
            runs.append(measured)
        assert runs[0]["output_sha256"] == runs[1]["output_sha256"], "Repeat output hashes differ"
        results.append({
            "input_count": count,
            "categories": categories,
            "expected_count": len(expected_ids),
            "input_bytes": input_path.stat().st_size,
            "input_sha256": digest(input_path),
            "runs": runs,
            "repeat_output_sha256_equal": True,
        })
        print(f"{count}: {len(expected_ids)} retained, {runs[0]['wall_seconds']}s / {runs[1]['wall_seconds']}s", flush=True)
    return {
        "scope": "synthetic_cli_aggressive_dedup_json_csv",
        "date": "2026-12-05",
        "machine": {
            "system": platform.system(),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "psutil": psutil.__version__,
        },
        "merge_source_sha256": digest(ROOT / "cli/merge_exports.py"),
        "sampling_note": "Child RSS sampled every 10 ms; a brief peak between samples may be missed.",
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "benchmarks/quality_v2/aggressive_dedup_20261205.json")
    parser.add_argument("--sizes", type=int, nargs="+", default=[30000, 100000])
    parser.add_argument("--workdir", type=Path, help="Keep generated input and output in a new empty directory")
    args = parser.parse_args()
    if args.workdir:
        args.workdir.mkdir(parents=True, exist_ok=False)
        result = probe(args.workdir, args.sizes)
    else:
        with tempfile.TemporaryDirectory(prefix="dedup-capacity-") as directory:
            result = probe(Path(directory), args.sizes)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
