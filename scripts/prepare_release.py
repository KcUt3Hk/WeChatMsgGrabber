#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import argparse
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = PROJECT_ROOT / "dist" / "github-release"
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.release_manifest import build_snapshot, source_archive

def run_privacy_scan(base_dir: Path) -> int:
    cmd = [sys.executable, str(PROJECT_ROOT / "scripts" / "privacy_scan.py"), "--base-dir", str(base_dir), "--fail-on-warning"]
    return subprocess.call(cmd)

def copy_tree_sanitized(src: Path, dst: Path, *, private_terms=()):
    return build_snapshot(src, dst, private_terms=private_terms)

def main() -> int:
    parser = argparse.ArgumentParser(description='Build an audited source snapshot and reproducible ZIP')
    parser.add_argument('--output', type=Path, default=DIST_DIR)
    parser.add_argument('--denylist-file', type=Path, help='Private local terms; never published')
    args = parser.parse_args()
    terms = args.denylist_file.read_text().splitlines() if args.denylist_file else ()
    manifest = copy_tree_sanitized(PROJECT_ROOT, args.output, private_terms=terms)
    version = (PROJECT_ROOT / 'VERSION').read_text().strip()
    archive = args.output.parent / f'WeChatMsgGrabber-{version}-source.zip'
    digest = source_archive(args.output, archive)
    print(f"Audited source snapshot: {manifest['file_count']} files; tree SHA256 {manifest['tree_sha256']}")
    print(f"Source ZIP SHA256 {digest}")
    print('No repository upload is performed by this command.')
    return 0

if __name__ == "__main__":
    sys.exit(main())

