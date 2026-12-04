"""Batch-boundary control and durable, restartable local scan sessions."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from services.atomic_io import atomic_text_writer, export_lock, sync_directory
from services.message_codec import message_record, message_from_record
from services.journal_messages import JournalMessages, DiskIdentityIndex


class ResumeMismatch(RuntimeError):
    pass


def write_json(path, data):
    with atomic_text_writer(Path(path)) as f:
        json.dump(data, f, ensure_ascii=False)


def request_control(checkpoint, action):
    if action not in {'pause', 'resume', 'stop'}:
        raise ValueError('Invalid scan action')
    write_json(Path(checkpoint).parent / 'control.json', {'action': action, 'nonce': uuid4().hex})


class ScanSession:
    def __init__(self, checkpoint):
        self.path = Path(checkpoint)
        self.directory = self.path.parent
        self.journal = self.directory / 'messages.jsonl'
        self.state = json.loads(self.path.read_text())
        if self.state.get('version') != 1:
            raise ValueError('Unsupported scan checkpoint')
        self.stop_requested = False
        self.messages = JournalMessages(self.journal, self.state['committed_bytes'])
        self.identities = DiskIdentityIndex(self.directory)
        count = 0
        def committed_keys():
            nonlocal count
            for message in self.messages:
                count += 1
                yield message.stable_key()
        try:
            self.identities.update(committed_keys())
            if self.state.get('message_count', count) != count:
                raise ValueError('Checkpoint message count differs from committed journal')
        except BaseException:
            self.identities.close()
            raise
        self.messages.count = count

    @classmethod
    def create(cls, output_dir, options, task_id=None):
        task_id = task_id or uuid4().hex
        if len(task_id) != 32 or any(c not in '0123456789abcdef' for c in task_id):
            raise ValueError('task-id must be 32 lowercase hex characters')
        directory = Path(output_dir) / '.sessions' / task_id
        directory.mkdir(parents=True, mode=0o700, exist_ok=False)
        # The canonical journal contains local recovery metadata, not a public export.
        with (directory / 'messages.jsonl').open('xb') as f:
            os.chmod(f.name, 0o600)
            f.flush()
            os.fsync(f.fileno())
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(options['timezone']) if options.get('timezone') else None
        now = datetime.now().astimezone(zone).isoformat()
        state = {'version': 1, 'task_id': task_id, 'options': options,
                 'reference_time': now, 'status': 'starting', 'committed_bytes': 0,
                 'frames': 0, 'message_count': 0, 'tracker': None, 'view': None, 'counts': {}, 'last_command': None}
        write_json(directory / 'checkpoint.json', state)
        return cls(directory / 'checkpoint.json')

    def _read_committed(self):
        return self.messages.snapshot()

    def new_messages(self, messages):
        local = set()
        for message in messages:
            key = message.stable_key()
            if key not in local and key not in self.identities:
                local.add(key)
                yield message

    def lock(self):
        return export_lock(self.directory)

    def save(self):
        write_json(self.path, self.state)

    def commit(self, messages, tracker, view, counts):
        keys = []
        # Discard only bytes not acknowledged by the previous checkpoint.
        with self.journal.open('r+b') as f:
            f.truncate(self.state['committed_bytes'])
            f.seek(0, 2)
            for message in messages:
                f.write((json.dumps(message_record(message, internal=True), ensure_ascii=False) + '\n').encode('utf-8'))
                keys.append(message.stable_key())
            f.flush()
            os.fsync(f.fileno())
            offset = f.tell()
        candidate = dict(self.state, committed_bytes=offset, tracker=tracker,
                         view=view, frames=self.state['frames'] + 1,
                         message_count=len(self.messages) + len(keys), counts=counts, status='running')
        write_json(self.path, candidate)
        self.state = candidate
        self.messages.committed_bytes = offset
        self.messages.count = candidate['message_count']
        self.identities.update(keys)

    def validate_view(self, view):
        expected = self.state.get('view')
        from services.view_fingerprint import views_match
        if expected is not None and not views_match(expected, view):
            self.state['status'] = 'needs_position'
            self.save()
            raise ResumeMismatch('聊天或视口与检查点不匹配；请恢复最后位置后再继续。已落盘消息保持不变。')

    def command(self):
        path = self.directory / 'control.json'
        if not path.exists():
            return None
        command = json.loads(path.read_text())
        if command.get('nonce') == self.state.get('last_command'):
            return None
        self.state['last_command'] = command['nonce']
        return command['action']

    def boundary(self, view_getter):
        action = self.command()
        if self.stop_requested or action == 'stop':
            self.stop_requested = True
            return False
        if action != 'pause':
            return True
        self.state['status'] = 'paused'
        self.save()  # UI acknowledges pause only after this durable state exists.
        paused_at = time.monotonic()
        while True:
            action = self.command()
            if self.stop_requested or action == 'stop' or time.monotonic() - paused_at >= 1800:
                self.stop_requested = True
                return False
            if action == 'resume':
                self.validate_view(view_getter())
                self.state['status'] = 'running'
                self.save()
                return True
            time.sleep(.1)

    def finish(self, status):
        self.state['status'] = status
        self.save()
