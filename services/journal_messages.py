"""Replayable disk-backed messages and a disposable identity lookup cache."""
import json
import operator
import sqlite3
import tempfile
import weakref
from collections.abc import Sequence
from itertools import islice, zip_longest
from pathlib import Path

from services.message_codec import message_from_record


class MessageSequence(Sequence):
    def __getitem__(self, index):
        if isinstance(index, slice):
            start, stop, step = index.indices(len(self))
            if step > 0:
                return list(islice(self, start, stop, step))
            wanted = range(start, stop, step)
            positions = set(wanted)
            selected = {i: m for i, m in enumerate(self) if i in positions}
            return [selected[i] for i in wanted]
        index = operator.index(index)
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return next(islice(self, index, index + 1))

    def __eq__(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented
        sentinel = object()
        return all(a == b for a, b in zip_longest(self, other, fillvalue=sentinel))


class JournalMessages(MessageSequence):
    """Read only the checkpoint-committed prefix, one record at a time.

    Iterators freeze the prefix at creation. Slices explicitly return lists;
    ordinary iteration, recovery and exports do not retain decoded messages.
    """
    def __init__(self, path, committed_bytes, count=0):
        self.path, self.committed_bytes, self.count = Path(path), committed_bytes, count
        if committed_bytes < 0 or self.path.stat().st_size < committed_bytes:
            raise ValueError('Checkpoint journal is missing committed data')

    def __len__(self):
        return self.count

    def __iter__(self):
        return self._read_prefix(self.committed_bytes)

    def _read_prefix(self, offset):
        with self.path.open('rb') as stream:
            remaining = offset
            while remaining:
                line = stream.readline(remaining)
                if not line or not line.endswith(b'\n'):
                    raise ValueError('Checkpoint does not end at a record boundary')
                remaining -= len(line)
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError('Committed message must be an object')
                yield message_from_record(record)

    def snapshot(self):
        return JournalMessages(self.path, self.committed_bytes, self.count)


class MessageView(MessageSequence):
    def __init__(self, source, iterator_factory):
        if iter(source) is source:
            raise TypeError('A replayable view requires a replayable source')
        self.source = source.snapshot() if isinstance(source, JournalMessages) else source
        self.iterator_factory = iterator_factory
        self.count = None

    def __iter__(self):
        return iter(self.iterator_factory(self.source))

    def __len__(self):
        if self.count is None:
            self.count = sum(1 for _ in self)
        return self.count


def _dispose_index(connection, path):
    try:
        connection.close()
    finally:
        Path(path).unlink(missing_ok=True)


class DiskIdentityIndex:
    """Disposable cache; journal/checkpoint commits never depend on its durability."""
    def __init__(self, directory):
        import os
        fd, path = tempfile.mkstemp(prefix='.identity-', suffix='.sqlite3', dir=directory)
        os.close(fd)
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self._cleanup = weakref.finalize(self, _dispose_index, self.connection, path)
        self.connection.execute('PRAGMA cache_size=-512')
        self.connection.execute('PRAGMA mmap_size=0')
        self.connection.execute('PRAGMA temp_store=FILE')
        self.connection.execute('PRAGMA journal_mode=OFF')
        self.connection.execute('CREATE TABLE identities (key TEXT PRIMARY KEY) WITHOUT ROWID')

    def __contains__(self, key):
        return self.connection.execute('SELECT 1 FROM identities WHERE key=?', (key,)).fetchone() is not None

    def __len__(self):
        return self.connection.execute('SELECT COUNT(*) FROM identities').fetchone()[0]

    def update(self, keys):
        with self.connection:
            self.connection.executemany('INSERT OR IGNORE INTO identities VALUES (?)', ((k,) for k in keys))

    def close(self):
        self._cleanup()
