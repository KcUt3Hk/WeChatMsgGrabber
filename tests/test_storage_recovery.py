import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from models.config import OutputConfig
from services.atomic_io import atomic_text_writer, export_lock
from services.storage_manager import StorageManager
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def storage(tmp_path, **kwargs):
    return StorageManager(OutputConfig(directory=str(tmp_path), **kwargs))


def test_second_format_failure_publishes_nothing_and_retry_is_complete(tmp_path):
    s = storage(tmp_path)
    messages = [message(), message("第二条")]
    original = s._write_messages

    def fail_csv(msgs, fmt, prefix, **kwargs):
        if fmt == "csv":
            raise OSError("synthetic format failure")
        return original(msgs, fmt, prefix, **kwargs)

    with patch.object(s, "_write_messages", side_effect=fail_csv):
        with pytest.raises(OSError):
            s.save_messages_multiple(messages, "batch", ["json", "csv"])
    assert not list(tmp_path.glob("batch_*"))
    assert not (tmp_path / ".dedup_index.json").exists()
    paths = storage(tmp_path).save_messages_multiple(messages, "batch", ["json", "csv"])
    assert len(json.loads(paths[0].read_text())) == 2
    assert len(paths[1].read_text().splitlines()) == 3


@pytest.mark.parametrize("failure", ["publish", "index", "interrupt"])
def test_prepared_transaction_recovers_after_restart(tmp_path, failure):
    s = storage(tmp_path)
    messages = [message(), message("第二条")]
    if failure == "index":
        patcher = patch.object(s, "_save_dedup_index", side_effect=OSError("synthetic index failure"))
    else:
        real_link = os.link
        calls = []

        def fail_second(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise KeyboardInterrupt() if failure == "interrupt" else OSError("synthetic publish failure")
            return real_link(source, target)

        patcher = patch("services.storage_manager.os.link", side_effect=fail_second)
    with patcher:
        with pytest.raises((OSError, KeyboardInterrupt)):
            s.save_messages_multiple(messages, "batch", ["json", "csv"])
    assert list(tmp_path.glob(".export-*/manifest.json"))
    paths = storage(tmp_path).save_messages_multiple(messages, "batch", ["json", "csv"])
    assert len(json.loads(paths[0].read_text())) == 2
    assert len(paths[1].read_text().splitlines()) == 3
    assert len(list(tmp_path.glob("batch_*.json"))) == 1
    assert len(list(tmp_path.glob("batch_*.csv"))) == 1
    assert not list(tmp_path.glob(".export-*/manifest.json"))
    assert storage(tmp_path)._load_dedup_index() == {m.stable_key() for m in messages}


def test_atomic_replace_failure_keeps_previous_index(tmp_path):
    s = storage(tmp_path)
    a, b = message(), message("另一条")
    s.save_messages([a])
    original = os.replace

    def fail_index(source, target):
        if Path(target).name == ".dedup_index.json":
            raise OSError("synthetic replace failure")
        return original(source, target)

    with patch("services.atomic_io.os.replace", side_effect=fail_index):
        with pytest.raises(OSError):
            s.save_messages([b])
    assert s._load_dedup_index() == {a.stable_key()}
    paths = storage(tmp_path).save_messages([b])
    assert json.loads(paths.read_text())[0]["id"] == b.id
    assert storage(tmp_path)._load_dedup_index() == {a.stable_key(), b.stable_key()}


def test_legacy_index_preserved_and_versioned_without_false_filtering(tmp_path):
    legacy = tmp_path / ".dedup_index.json"
    m = message()
    legacy.write_text(json.dumps([m.id]))
    path = storage(tmp_path).save_messages([m])
    assert len(json.loads(path.read_text())) == 1
    backups = list(tmp_path.glob(".dedup_index.v1-*.json"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text()) == [m.id]
    assert json.loads(legacy.read_text())["version"] == 2


def test_corrupt_index_blocks_export_without_reset(tmp_path):
    s = storage(tmp_path)
    index = tmp_path / ".dedup_index.json"
    index.write_text("broken")
    with pytest.raises(ValueError):
        s.save_messages([message()])
    assert index.read_text() == "broken"
    assert not list(tmp_path.glob("extraction_*"))


def test_conflicting_target_is_never_overwritten(tmp_path):
    s = storage(tmp_path)
    m = message()
    with patch.object(s, "_save_dedup_index", side_effect=OSError("synthetic")):
        with pytest.raises(OSError):
            s.save_messages([m])
    target = next(tmp_path.glob("extraction_*.json"))
    target.write_text("external edit")
    with pytest.raises(FileExistsError):
        storage(tmp_path).save_messages([m])
    assert target.read_text() == "external edit"


def test_concurrent_writer_is_rejected(tmp_path):
    # Separate file descriptions in one process also contend for flock.
    with export_lock(tmp_path):
        with pytest.raises(RuntimeError, match="Another export"):
            storage(tmp_path).save_messages([message()])
    assert storage(tmp_path).save_messages([message()]).exists()


def test_atomic_write_leaves_no_partial_file(tmp_path):
    path = tmp_path / "result.txt"
    path.write_text("old complete result")
    with pytest.raises(OSError):
        with atomic_text_writer(path) as f:
            f.write("partial")
            raise OSError("synthetic")
    assert path.read_text() == "old complete result"
    assert not list(tmp_path.glob(".write-*"))


def test_disk_full_during_flush_keeps_previous_file(tmp_path):
    import errno
    path = tmp_path / "index.json"
    path.write_text("previous complete state")
    with patch("services.atomic_io.os.fsync", side_effect=OSError(errno.ENOSPC, "synthetic disk full")):
        with pytest.raises(OSError):
            with atomic_text_writer(path) as f:
                f.write("new state")
    assert path.read_text() == "previous complete state"
    assert not list(tmp_path.glob(".write-*"))


def test_index_scope_and_opt_in_aggressive_dedup(tmp_path):
    s = storage(tmp_path, aggressive_dedup=True)
    a = message(conversation_id="chat-a")
    b = message(conversation_id="chat-b")
    c = message(conversation_id="chat-a")
    result = json.loads(s.save_messages([a, b, c]).read_text())
    assert len(result) == 2


def test_clearing_index_allows_explicit_reexport(tmp_path):
    s = storage(tmp_path)
    m = message()
    s.save_messages([m])
    assert json.loads(s.save_messages([m]).read_text()) == []
    s.clear_dedup_index()
    assert len(json.loads(s.save_messages([m]).read_text())) == 1


@pytest.mark.parametrize("prefix", ["../escape", "/absolute", "..", ""])
def test_output_prefix_cannot_escape_directory(tmp_path, prefix):
    with pytest.raises(ValueError):
        storage(tmp_path).save_messages([message()], prefix)


def test_abrupt_process_exit_releases_lock_and_recovers(tmp_path):
    code = """
import os, sys
from models.config import OutputConfig
from services.storage_manager import StorageManager
from tests.test_p0_regressions import message
s = StorageManager(OutputConfig(directory=sys.argv[1]))
s._save_dedup_index = lambda _: os._exit(33)
s.save_messages([message(mid='synthetic-crash-message')], 'crash')
"""
    proc = subprocess.run([sys.executable, "-c", code, str(tmp_path)],
                          capture_output=True, timeout=20)
    assert proc.returncode == 33, proc.stderr.decode()
    result = storage(tmp_path).save_messages([message(mid="synthetic-crash-message")], "crash")
    assert len(json.loads(result.read_text())) == 1
    assert len(list(tmp_path.glob("crash_*.json"))) == 1


def test_other_process_cannot_write_while_directory_locked(tmp_path):
    code = """
import sys
from models.config import OutputConfig
from services.storage_manager import StorageManager
try:
    StorageManager(OutputConfig(directory=sys.argv[1])).save_messages([])
except RuntimeError:
    sys.exit(23)
sys.exit(0)
"""
    with export_lock(tmp_path):
        proc = subprocess.run([sys.executable, "-c", code, str(tmp_path)],
                              capture_output=True, timeout=20)
    assert proc.returncode == 23, proc.stderr.decode()


def test_recovery_does_not_remove_unrelated_hidden_directory(tmp_path):
    custom = tmp_path / ".export-custom"
    custom.mkdir()
    note = custom / "keep.txt"
    note.write_text("keep")
    storage(tmp_path).save_messages([message()])
    assert note.read_text() == "keep"


def test_abandoned_staging_without_manifest_is_cleaned(tmp_path):
    abandoned = tmp_path / (".export-" + "a" * 32)
    abandoned.mkdir()
    (abandoned / "json").write_text("partial")
    storage(tmp_path).save_messages([message()])
    assert not abandoned.exists()


def test_recovery_signature_uses_internal_identity_even_when_export_fields_excluded(tmp_path):
    s = storage(tmp_path, exclude_fields=['id', 'dedup_key', 'timestamp', 'captured_at',
                                         'conversation_id', 'dedup_id'])
    a, b = message(), message()
    with patch.object(s, '_save_dedup_index', side_effect=OSError('synthetic')):
        with pytest.raises(OSError):
            s.save_messages([a])
    result = storage(tmp_path, exclude_fields=s.config.exclude_fields).save_messages([b])
    assert len(json.loads(result.read_text())) == 1
    assert len(list(tmp_path.glob('extraction_*.json'))) == 2


def test_media_flush_failure_cannot_leave_partial_png(tmp_path):
    from PIL import Image
    from services.atomic_io import atomic_image_save
    path = tmp_path / 'image.png'
    with patch('services.atomic_io.os.fsync', side_effect=OSError('synthetic disk full')):
        with pytest.raises(OSError):
            atomic_image_save(Image.new('RGB', (20, 20), 'blue'), path)
    assert not path.exists()
    assert not list(tmp_path.glob('.image-*'))
