"""Build a reviewed source snapshot without copying local data or Git history."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4
import zipfile

from scripts.privacy_scan import scan_repository

ROOT_FILES = {
    'README.md', 'CHANGELOG.md', 'RELEASE_NOTES.md', 'NOTICE', 'LICENSE', 'VERSION',
    'requirements.txt', 'requirements-common.txt', 'requirements-test.txt', 'requirements-dev.txt',
    'constraints-py312.txt',
    'pytest.ini', 'config.example.json', 'ui_config.example.json', '.gitignore',
}
SCRIPT_FILES = {
    'privacy_scan.py', 'prepare_release.py', 'release_manifest.py', 'first_run_model_smoke.py',
    'recognition_benchmark.py', 'live_wechat_acceptance.py', 'p2_scan_benchmark.py', 'quality_benchmark.py', 'quality_memory_probe.py', 'long_run_memory_probe.py',
}
TREE_SUFFIXES = {
    'cli': {'.py'}, 'controllers': {'.py'}, 'models': {'.py'},
    'services': {'.py'}, 'ui': {'.py'}, 'tests': {'.py', '.md'}, 'docs': {'.md'},
    '.github/workflows': {'.yml', '.yaml'},
    'benchmarks/p1_synthetic_v1': {'.json', '.md', '.png'},
    'benchmarks/p2_capture_v1': {'.json', '.md'},
    'benchmarks/quality_v2': {'.json', '.md', '.png'},
}
REQUIRED = {'README.md', 'VERSION', 'requirements.txt', 'requirements-common.txt',
            'requirements-test.txt', 'constraints-py312.txt', 'pytest.ini', 'ui/simple_gui.py', 'cli/auto_wechat_scan.py',
            'scripts/privacy_scan.py', 'scripts/prepare_release.py', 'scripts/release_manifest.py'}


def source_files(source):
    source = Path(source).resolve()
    selected = set()
    for name in ROOT_FILES:
        p = source / name
        if p.exists() or p.is_symlink():
            selected.add(p)
    for name in SCRIPT_FILES:
        p = source / 'scripts' / name
        if p.exists() or p.is_symlink():
            selected.add(p)
    probe = source / 'benchmarks' / 'dedup_capacity_probe.py'
    if probe.parent.is_symlink():
        raise ValueError('Symlinks are not allowed in release inputs')
    if probe.exists() or probe.is_symlink():
        selected.add(probe)
    for directory, suffixes in TREE_SUFFIXES.items():
        root = source / directory
        if root.is_symlink():
            raise ValueError('Symlinks are not allowed in release inputs')
        for p in root.rglob('*'):
            if p.is_symlink():
                raise ValueError('Symlinks are not allowed in release inputs')
            if p.is_file() and p.suffix in suffixes:
                selected.add(p)
    for p in selected:
        if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(source):
            raise ValueError('Release input is not a regular in-project file')
    paths = sorted(p.relative_to(source).as_posix() for p in selected)
    if REQUIRED - set(paths):
        raise ValueError('Required release source files are missing')
    return paths


def validate_images(source, paths):
    """Only checksum-matched synthetic benchmark PNGs may enter a release."""
    images = [p for p in paths if p.endswith('.png')]
    if not images:
        return
    from PIL import Image
    allowed = {}
    for directory in ('benchmarks/p1_synthetic_v1', 'benchmarks/quality_v2'):
        dataset = Path(source) / directory
        if not (dataset / 'manifest.json').is_file():
            continue
        manifest = json.loads((dataset / 'manifest.json').read_text())
        if directory.endswith('quality_v2') and (manifest.get('kind') != 'synthetic' or manifest.get('protocol') != 'quality-v2'):
            raise ValueError('Only the frozen synthetic quality dataset is allowed')
        allowed.update({directory+'/'+f['image']:f['sha256'] for f in manifest['frames']})
    for name in images:
        if name not in allowed or hashlib.sha256((Path(source) / name).read_bytes()).hexdigest() != allowed[name]:
            raise ValueError('Unexpected or modified benchmark image')
        with Image.open(Path(source) / name) as im:
            if im.format != 'PNG':
                raise ValueError('Only synthetic PNGs are allowed')
            im.verify()
        with Image.open(Path(source) / name) as im:
            im.load()
            if im.getexif() or set(im.info) - {'dpi'}:
                raise ValueError('Image metadata requires review')


def build_snapshot(source, destination, *, private_terms=()):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if destination.is_symlink() or source == destination.resolve() or source.is_relative_to(destination.resolve()):
        raise ValueError('Release destination cannot replace the source or an ancestor')
    for directory in TREE_SUFFIXES:
        if destination.resolve().is_relative_to(source / directory):
            raise ValueError('Release destination cannot be inside an input tree')
    if destination.exists() and not (destination / 'RELEASE_MANIFEST.json').is_file():
        raise FileExistsError('Refusing to replace an unrecognized directory')
    paths = source_files(source)
    validate_images(source, paths)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.release-stage-', dir=destination.parent))
    try:
        for name in paths:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((source / name).read_bytes())
            target.chmod(0o644)
        errors, warnings = scan_repository(str(staging), fail_on_warning=True, private_terms=private_terms)
        if errors or warnings:
            raise ValueError('Release privacy audit failed; sensitive values are not printed')
        records = [{'path': name, 'size': (staging / name).stat().st_size,
                    'sha256': hashlib.sha256((staging / name).read_bytes()).hexdigest()} for name in paths]
        digest = hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()
        manifest = {'version': 1, 'file_count': len(records), 'tree_sha256': digest, 'files': records}
        (staging / 'RELEASE_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n')
        # Previous recognized builds are recoverable; arbitrary user directories are never removed.
        previous = None
        if destination.exists():
            previous = destination.with_name(destination.name + '.previous-' + uuid4().hex[:8])
            destination.rename(previous)
        try:
            staging.rename(destination)
        except BaseException:
            if previous is not None:
                previous.rename(destination)
            raise
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def source_archive(snapshot, archive):
    snapshot, archive = Path(snapshot), Path(archive)
    manifest = verify_snapshot(snapshot)
    paths = [r['path'] for r in manifest['files']] + ['RELEASE_MANIFEST.json']
    archive.parent.mkdir(parents=True, exist_ok=True)
    temporary = archive.with_name('.' + archive.name + '.' + uuid4().hex + '.tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for name in paths:
                info = zipfile.ZipInfo('WeChatMsgGrabber/' + name, date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, (snapshot / name).read_bytes())
        os.replace(temporary, archive)
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(archive.read_bytes()).hexdigest()


def verify_snapshot(snapshot, *, private_terms=()):
    snapshot = Path(snapshot).resolve()
    manifest = json.loads((snapshot / 'RELEASE_MANIFEST.json').read_text())
    records = manifest['files']
    declared = [r['path'] for r in records]
    expected = source_files(snapshot)
    actual = sorted(p.relative_to(snapshot).as_posix() for p in snapshot.rglob('*')
                    if p.is_file() and p.name != 'RELEASE_MANIFEST.json')
    if declared != expected or actual != expected or len(declared) != manifest['file_count']:
        raise ValueError('Snapshot contents differ from the approved file list')
    for r in records:
        p = snapshot / r['path']
        if p.stat().st_size != r['size'] or hashlib.sha256(p.read_bytes()).hexdigest() != r['sha256']:
            raise ValueError('Snapshot changed after review')
    if hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest() != manifest['tree_sha256']:
        raise ValueError('Snapshot manifest is inconsistent')
    validate_images(snapshot, expected)
    errors, warnings = scan_repository(str(snapshot), fail_on_warning=True, private_terms=private_terms)
    if errors or warnings:
        raise ValueError('Snapshot privacy audit failed')
    return manifest
