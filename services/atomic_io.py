"""Durable local-file writes and a fail-fast export lock for macOS/Linux."""
import errno
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def sync_directory(path: Path):
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno not in {errno.EINVAL, errno.ENOTSUP}:
                raise
    finally:
        os.close(fd)


@contextmanager
def atomic_text_writer(path: Path, newline=None):
    path = Path(path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline=newline,
                                         dir=path.parent, prefix=".write-", delete=False) as f:
            tmp = Path(f.name)
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        sync_directory(path.parent)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


@contextmanager
def export_lock(directory: Path):
    # The kernel releases flock on process death. The persistent lock file must
    # not be unlinked: otherwise another process could lock a different inode.
    import fcntl
    with (directory / ".export.lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another export is writing this output directory") from exc
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def atomic_image_save(image, path):
    """Publish a complete PNG before a checkpoint can reference it."""
    path = Path(path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, prefix='.image-', delete=False) as f:
            tmp = Path(f.name)
            image.save(f, format='PNG')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        sync_directory(path.parent)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
