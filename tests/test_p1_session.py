import json
import threading
import time
from unittest.mock import patch

import pytest

from services.scan_session import ScanSession, ResumeMismatch, request_control
from services.message_tracker import FrameMessageTracker
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit
VIEW = {'fingerprint': 'pixels', 'title': 'synthetic-chat', 'bounds': [0, 0, 500, 400]}


def committed(tmp_path):
    session = ScanSession.create(tmp_path, {'direction': 'up', 'privacy_mode': 'protect-self'})
    tracker = FrameMessageTracker()
    messages = [message('已落盘')]
    tracker.assign(messages, 'pixels')
    session.commit(messages, tracker.snapshot(), VIEW, {'written_messages': 1})
    return session


def wait_status(session, status):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if json.loads(session.path.read_text())['status'] == status:
            return
        time.sleep(.01)
    raise AssertionError('status not acknowledged')


def test_restart_preserves_identity_options_view_and_committed_records(tmp_path):
    session = committed(tmp_path)
    loaded = ScanSession(session.path)
    assert loaded.messages[0].stable_key() == session.messages[0].stable_key()
    assert loaded.state['options'] == session.state['options']
    loaded.validate_view(VIEW)
    with pytest.raises(ResumeMismatch):
        loaded.validate_view(dict(VIEW, title='different-chat'))
    assert loaded.journal.read_bytes() == session.journal.read_bytes()
    assert loaded.state['status'] == 'needs_position'


def test_pause_is_acknowledged_after_commit_and_resume_same_worker(tmp_path):
    session = committed(tmp_path)
    request_control(session.path, 'pause')
    result = []
    thread = threading.Thread(target=lambda: result.append(session.boundary(lambda: VIEW)))
    thread.start()
    wait_status(session, 'paused')
    assert len(ScanSession(session.path).messages) == 1
    request_control(session.path, 'resume')
    thread.join(2)
    assert not thread.is_alive() and result == [True]
    assert session.state['status'] == 'running'


def test_resume_mismatch_keeps_data_and_does_not_scroll(tmp_path):
    session = committed(tmp_path)
    request_control(session.path, 'pause')
    errors = []
    def run():
        try:
            session.boundary(lambda: dict(VIEW, fingerprint='changed'))
        except ResumeMismatch as exc:
            errors.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    wait_status(session, 'paused')
    request_control(session.path, 'resume')
    thread.join(2)
    assert errors and not thread.is_alive()
    assert len(ScanSession(session.path).messages) == 1


def test_stop_from_paused_returns_without_relaunch(tmp_path):
    session = committed(tmp_path)
    request_control(session.path, 'pause')
    result = []
    thread = threading.Thread(target=lambda: result.append(session.boundary(lambda: VIEW)))
    thread.start()
    wait_status(session, 'paused')
    request_control(session.path, 'stop')
    thread.join(2)
    assert result == [False] and session.stop_requested


def test_failed_checkpoint_does_not_acknowledge_uncommitted_tail(tmp_path):
    session = committed(tmp_path)
    committed_bytes = session.state['committed_bytes']
    with patch('services.scan_session.write_json', side_effect=OSError('synthetic disk failure')):
        with pytest.raises(OSError):
            session.commit([message('未确认')], session.state['tracker'], VIEW, {})
    assert session.journal.stat().st_size > committed_bytes
    loaded = ScanSession(session.path)
    assert [m.content for m in loaded.messages] == ['已落盘']
    loaded.commit([message('重试')], loaded.state['tracker'], VIEW, {})
    assert [m.content for m in ScanSession(session.path).messages] == ['已落盘', '重试']


def test_second_writer_and_duplicate_task_id_are_rejected(tmp_path):
    session = committed(tmp_path)
    with session.lock():
        with pytest.raises(RuntimeError):
            with ScanSession(session.path).lock():
                pass
    with pytest.raises(FileExistsError):
        ScanSession.create(tmp_path, {}, session.state['task_id'])


def test_session_persists_the_wechat_display_timezone(tmp_path):
    session = ScanSession.create(tmp_path, {'timezone': 'Asia/Shanghai'})
    assert session.state['reference_time'].endswith('+08:00')
