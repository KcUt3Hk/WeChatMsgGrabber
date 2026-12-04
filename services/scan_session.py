"""Batch-boundary control and durable, restartable local scan sessions."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from services.atomic_io import atomic_text_writer, export_lock, sync_directory
from services.message_codec import message_record, message_from_record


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
        self.messages = self._read_committed()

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
                 'frames': 0, 'tracker': None, 'view': None, 'counts': {}, 'last_command': None}
        write_json(directory / 'checkpoint.json', state)
        return cls(directory / 'checkpoint.json')

    def _read_committed(self):
        offset = self.state['committed_bytes']
        if offset < 0 or self.journal.stat().st_size < offset:
            raise ValueError('Checkpoint journal is missing committed data')
        with self.journal.open('rb') as f:
            data = f.read(offset)
        if data and not data.endswith(b'\n'):
            raise ValueError('Checkpoint does not end at a record boundary')
        return [message_from_record(json.loads(line)) for line in data.splitlines()]

    def lock(self):
        return export_lock(self.directory)

    def save(self):
        write_json(self.path, self.state)

    def commit(self, messages, tracker, view, counts):
        payload = ''.join(json.dumps(message_record(m, internal=True), ensure_ascii=False) + '\n'
                          for m in messages).encode('utf-8')
        # Discard only bytes not acknowledged by the previous checkpoint.
        with self.journal.open('r+b') as f:
            f.truncate(self.state['committed_bytes'])
            f.seek(0, 2)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
            offset = f.tell()
        candidate = dict(self.state, committed_bytes=offset, tracker=tracker,
                         view=view, frames=self.state['frames'] + 1, counts=counts, status='running')
        write_json(self.path, candidate)
        self.state = candidate
        self.messages.extend(messages)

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
