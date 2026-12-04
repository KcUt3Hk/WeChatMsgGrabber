import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from scripts.release_manifest import REQUIRED, build_snapshot, source_archive, verify_snapshot
from scripts.privacy_scan import scan_repository

pytestmark = pytest.mark.unit


@pytest.fixture
def source(tmp_path):
    root = tmp_path / 'source'
    for name in REQUIRED:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('# synthetic fixture\n')
    (root / 'VERSION').write_text('0.0.0-test\n')
    return root


def test_release_excludes_private_data_keeps_ci_and_builds_reproducibly(source, tmp_path):
    private_files = ['config.json', 'ui_config.json', '.git/config', '.env', 'tmp/cache.json',
                     'reports/messages.json', 'output/messages.jsonl', 'services/old.py.backup', 'metrics.json']
    for name in private_files:
        p = source / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('private fixture')
    workflow = source / '.github/workflows/tests.yml'
    workflow.parent.mkdir(parents=True)
    workflow.write_text('name: Synthetic workflow\n')
    destination = source / 'dist/github-release'
    first = build_snapshot(source, destination)
    assert all(not (destination / name).exists() for name in private_files)
    assert (destination / '.github/workflows/tests.yml').is_file()
    assert not (destination / 'dist').exists()
    second = build_snapshot(source, destination)
    assert first == second
    assert list(destination.parent.glob('github-release.previous-*'))
    a, b = tmp_path / 'a.zip', tmp_path / 'b.zip'
    assert source_archive(destination, a) == source_archive(destination, b)
    assert a.read_bytes() == b.read_bytes()
    with zipfile.ZipFile(a) as z:
        assert all(info.date_time == (2026, 1, 1, 0, 0, 0) and not info.extra for info in z.infolist())


def test_private_terms_never_appear_in_scan_output_or_public_rule(source, tmp_path, capsys):
    term = 'Synthetic Private Person'
    (source / 'README.md').write_text(term)
    with pytest.raises(ValueError, match='privacy audit'):
        build_snapshot(source, tmp_path / 'destination', private_terms=[term])
    assert term not in capsys.readouterr().out
    assert not (tmp_path / 'destination').exists()


@pytest.mark.parametrize('placement', ['source', 'ancestor', 'input_tree', 'unrecognized_directory'])
def test_release_refuses_unsafe_destination(source, tmp_path, placement):
    destination = {'source': source, 'ancestor': tmp_path, 'input_tree': source / 'docs/release',
                   'unrecognized_directory': tmp_path / 'unrecognized'}[placement]
    if placement == 'unrecognized_directory':
        destination.mkdir()
        (destination / 'preserve.txt').write_text('original')
    with pytest.raises((ValueError, FileExistsError)):
        build_snapshot(source, destination)
    assert (source / 'README.md').exists()
    if placement == 'unrecognized_directory':
        assert (destination / 'preserve.txt').read_text() == 'original'


def test_symlink_cannot_leak_outside_file(source, tmp_path):
    secret = tmp_path / 'private.txt'
    secret.write_text('private fixture')
    (source / 'README.md').unlink()
    (source / 'README.md').symlink_to(secret)
    with pytest.raises(ValueError, match='regular'):
        build_snapshot(source, tmp_path / 'destination')


@pytest.mark.parametrize('tamper', ['changed', 'extra', 'traversal'])
def test_archive_refuses_post_review_changes(source, tmp_path, tamper):
    destination = tmp_path / 'destination'
    build_snapshot(source, destination)
    if tamper == 'changed':
        (destination / 'README.md').write_text('changed after review')
    elif tamper == 'extra':
        (destination / 'config.json').write_text('private fixture')
    else:
        p = destination / 'RELEASE_MANIFEST.json'
        data = json.loads(p.read_text())
        data['files'][0]['path'] = '../outside.txt'
        p.write_text(json.dumps(data))
    archive = tmp_path / 'release.zip'
    with pytest.raises(ValueError):
        source_archive(destination, archive)
    assert not archive.exists()


def test_unreadable_text_fails_privacy_scan_without_raw_bytes(tmp_path, capsys):
    (tmp_path / 'invalid.md').write_bytes(b'\xff\xfe')
    errors, _ = scan_repository(str(tmp_path), fail_on_warning=True)
    assert any(e.pattern == 'unreadable_text' for e in errors)
    assert 'rule=unreadable_text' in capsys.readouterr().out


def test_secret_detection_does_not_echo_a_credential(tmp_path, capsys):
    credential = ''.join(['gh', 'p_', 'A' * 32])
    (tmp_path / 'file.py').write_text('credential = ' + repr(credential))
    errors, _ = scan_repository(str(tmp_path), fail_on_warning=True)
    assert any(e.pattern == 'github_token' for e in errors)
    assert credential not in capsys.readouterr().out


@pytest.mark.parametrize('metadata', [False, True])
def test_only_verified_synthetic_png_without_metadata_can_be_published(source, tmp_path, metadata):
    from PIL import Image, PngImagePlugin
    dataset = source / 'benchmarks/p1_synthetic_v1'
    dataset.mkdir(parents=True)
    image = dataset / 'synthetic.png'
    info = PngImagePlugin.PngInfo()
    if metadata:
        info.add_text('description', 'synthetic metadata')
    Image.new('RGB', (100, 100), 'white').save(image, pnginfo=info)
    (dataset / 'manifest.json').write_text(json.dumps({'frames': [
        {'image': 'synthetic.png', 'sha256': hashlib.sha256(image.read_bytes()).hexdigest()}]}))
    if metadata:
        with pytest.raises(ValueError, match='metadata'):
            build_snapshot(source, tmp_path / 'destination')
    else:
        build_snapshot(source, tmp_path / 'destination')
        assert verify_snapshot(tmp_path / 'destination')['file_count'] > 0


@pytest.mark.parametrize('protocol', ['quality-v2','unreviewed'])
def test_quality_dataset_requires_its_explicit_synthetic_protocol(source,tmp_path,protocol):
    from PIL import Image
    folder=source/'benchmarks/quality_v2';folder.mkdir(parents=True)
    picture=folder/'scene.png';Image.new('RGB',(40,40),'white').save(picture)
    (folder/'manifest.json').write_text(json.dumps({'kind':'synthetic','protocol':protocol,'frames':[
        {'image':picture.name,'sha256':hashlib.sha256(picture.read_bytes()).hexdigest()}]}))
    target=tmp_path/'approved'
    if protocol=='unreviewed':
        with pytest.raises(ValueError,match='frozen synthetic'):
            build_snapshot(source,target)
    else:
        manifest=build_snapshot(source,target)
        assert 'benchmarks/quality_v2/scene.png' in {f['path'] for f in manifest['files']}
        verify_snapshot(target)
