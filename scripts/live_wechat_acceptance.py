#!/usr/bin/env python3
"""Bounded native acceptance: no typing, clicking chat items, or sending messages."""
import argparse
import csv
import json
import logging
import os
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services.scan_session import request_control
from services.message_codec import read_records, csv_record


def review_repeat_candidates(rows, frames):
    """Separate proven co-visible occurrences from unresolved same-text exports.

    This checks the observed sample only; it is not an OCR recall measurement.
    """
    groups = defaultdict(set)
    for row in rows:
        normalized = ''.join(unicodedata.normalize('NFKC', row['content']).split())
        groups[(row['sender'], row['message_type'], normalized)].add(row['dedup_key'])
    repeats = [ids for ids in groups.values() if len(ids) > 1]
    co_visible = 0
    for ids in repeats:
        for frame in frames:
            observations = [r for r in frame['tracker']['previous'] if r['dedup_key'] in ids]
            if len(observations) != len(ids) or {r['dedup_key'] for r in observations} != ids:
                continue
            boxes = [r.get('original_region') for r in observations]
            if not all(b and b['width'] > 0 and b['height'] > 0 for b in boxes):
                continue
            boxes.sort(key=lambda b: b['y'])
            if all(a['y'] + a['height'] < b['y'] for a, b in zip(boxes, boxes[1:])):
                co_visible += 1
                break
    return {'exported_repeat_candidates': len(repeats),
            'co_visible_distinct_groups': co_visible,
            'unresolved_repeat_groups': len(repeats) - co_visible}


def summarize_overlap(rows, frames):
    from services.view_fingerprint import views_match
    frames = sorted(frames, key=lambda f: f['frame'])
    moving_links = same_view_links = 0
    for a, b in zip(frames, frames[1:]):
        old_ids = {r['dedup_key'] for r in a['tracker']['previous']}
        linked = sum(r['dedup_key'] in old_ids for r in b['tracker']['previous'])
        if views_match(a['view'], b['view']):
            same_view_links += linked
        elif b['counts'].get('verified_motion_frames', 0) > a['counts'].get('verified_motion_frames', 0):
            moving_links += linked
    return {'frames': len(frames), 'moving_linked_observations': moving_links,
            'same_view_linked_observations': same_view_links,
            **review_repeat_candidates(rows, frames)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--chat-area', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    from AppKit import NSRunningApplication
    from services.capture_guard import require_frontmost_wechat
    from models.data_models import Rectangle
    import Quartz
    if dict(Quartz.CGSessionCopyCurrentDictionary() or {}).get('CGSSessionScreenIsLocked', False):
        raise RuntimeError('Screen is locked; manual unlock required')
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(args.pid)
    if not app or app.bundleIdentifier() not in {'com.tencent.xinWeChat', 'com.tencent.WeChat'}:
        raise RuntimeError('Selected PID is not WeChat')
    area = Rectangle(*map(int, args.chat_area.split(',')))
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    guard_logger = logging.getLogger('services.capture_guard')
    guard_handler = logging.FileHandler(root / 'window_guard.log')
    os.chmod(root / 'window_guard.log', 0o600)
    guard_handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    guard_logger.addHandler(guard_handler)
    old_guard_level, old_guard_propagate = guard_logger.level, guard_logger.propagate
    guard_logger.setLevel(logging.DEBUG)
    guard_logger.propagate = False
    output = root / 'scan'
    task_id = uuid4().hex
    checkpoint = output / '.sessions' / task_id / 'checkpoint.json'
    result = {'task_id': task_id, 'checks': {}, 'phase': 'starting'}
    worker = None
    log = (root / 'native_scan.log').open('w')
    os.chmod(log.name, 0o600)
    frames = {}
    trace = (root / 'observed_frames.jsonl').open('w')
    os.chmod(trace.name, 0o600)

    def state():
        try:
            current = json.loads(checkpoint.read_text())
            number = current.get('frames', 0)
            if number and number not in frames:
                record = {'frame': number, 'view': current['view'],
                          'counts': current['counts'], 'tracker': current['tracker']}
                frames[number] = record
                trace.write(json.dumps(record, ensure_ascii=False) + '\n')
                trace.flush()
            return current
        except FileNotFoundError:
            return {}

    def wait_for(predicate, label, timeout=240):
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            current = state()
            if predicate(current):
                print(json.dumps({'event': label, 'status': current.get('status'),
                                  'frames': current.get('frames'),
                                  'counts': current.get('counts')}, ensure_ascii=False), flush=True)
                return current
            if worker.poll() is not None:
                raise RuntimeError(f'Worker exited during {label}: {worker.returncode}; status={current.get("status")}')
            time.sleep(.05)
        raise TimeoutError(label)

    def wait_worker(timeout=60):
        limit = time.monotonic() + timeout
        while worker.poll() is None:
            state()
            if time.monotonic() >= limit:
                raise subprocess.TimeoutExpired(worker.args, timeout)
            time.sleep(.05)
        state()

    def launch(resume=False):
        visible = require_frontmost_wechat(area)
        if visible['kCGWindowOwnerPID'] != args.pid:
            raise RuntimeError('Visible WeChat PID differs from selected PID')
        command = [sys.executable, '-u', 'cli/auto_wechat_scan.py']
        if resume:
            command += ['--resume', str(checkpoint)]
        else:
            command += ['--chat-area', args.chat_area, '--window-title', 'WeChat',
                        '--output', str(output), '--task-id', task_id,
                        '--filename-prefix', 'native_acceptance', '--max-scrolls', '6',
                        '--max-scrolls-per-minute', '20', '--scroll-delay', '.5',
                        '--formats', 'json,csv,txt,md', '--skip-empty', '--direction', 'up']
        return subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)

    try:
        worker = launch()
        result['phase'] = 'first-batch'
        first = wait_for(lambda s: s.get('frames', 0) >= 1, 'first_batch_committed')
        request_control(checkpoint, 'pause')
        paused = wait_for(lambda s: s.get('status') == 'paused', 'pause_acknowledged')
        paused_pid = worker.pid
        time.sleep(.9)
        still = state()
        result['checks']['pause_keeps_committed_bytes_and_frames'] = all(
            still[k] == paused[k] for k in ['committed_bytes', 'frames'])
        request_control(checkpoint, 'resume')
        advanced = wait_for(lambda s: s.get('frames', 0) > paused['frames'], 'continued_same_process')
        result['checks']['resume_uses_same_pid'] = worker.pid == paused_pid
        request_control(checkpoint, 'stop')
        wait_worker()
        if worker.returncode != 0 or state()['status'] != 'stopped':
            raise RuntimeError('Graceful stop failed')
        result['checks']['graceful_stop'] = True
        stopped = state()
        result['phase'] = 'restart'
        worker = launch(resume=True)
        restored = wait_for(lambda s: s.get('frames', 0) > stopped['frames'], 'restart_from_checkpoint')
        request_control(checkpoint, 'stop')
        wait_worker()
        if worker.returncode != 0 or state()['status'] != 'stopped':
            raise RuntimeError('Restart stop failed')
        result['checks']['restart_retains_task_id'] = state()['task_id'] == task_id
        result['phase'] = 'export-validation'
        stream = output / f'native_acceptance_{task_id}.jsonl'
        snapshots = list(output.glob('native_acceptance_*.json'))
        final = max(snapshots, key=lambda p: p.stat().st_mtime_ns)
        rows, realtime = read_records(final), read_records(stream)
        csv_file = next(p for p in output.glob('native_acceptance_*.csv')
                        if p.stat().st_mtime_ns == max(q.stat().st_mtime_ns for q in output.glob('native_acceptance_*.csv')))
        with csv_file.open(newline='') as f:
            csv_rows = list(csv.DictReader(f))
        result['checks']['json_jsonl_records_equal'] = rows == realtime
        result['checks']['csv_row_count_matches'] = len(csv_rows) == len(rows)
        expected_csv = [{k: str(v) for k, v in csv_record(row).items()} for row in rows]
        result['checks']['csv_all_fields_match'] = csv_rows == expected_csv
        result['checks']['no_duplicate_message_keys'] = len({r['dedup_key'] for r in rows}) == len(rows)
        result['checks']['capture_time_fields_present'] = all(r['captured_at'] == r['timestamp'] for r in rows)
        result['exported_rows'] = len(rows)
        result['message_types'] = {kind: sum(r['message_type'] == kind for r in rows)
                                   for kind in sorted({r['message_type'] for r in rows})}
        result['checks']['all_committed_frames_observed'] = sorted(frames) == list(range(1, state()['frames'] + 1))
        result['overlap_evidence'] = summarize_overlap(rows, frames.values())
        result['observed_repeat_review_pass'] = (
            result['overlap_evidence']['moving_linked_observations'] > 0
            and result['checks']['all_committed_frames_observed']
            and result['overlap_evidence']['unresolved_repeat_groups'] == 0)
        result['phase'] = 'finished'
        result['functional_pass'] = bool(rows) and all(result['checks'].values())
    except BaseException as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        result['functional_pass'] = False
        if worker and worker.poll() is None:
            if checkpoint.exists():
                request_control(checkpoint, 'stop')
            try:
                wait_worker()
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=10)
        print(json.dumps({'event': 'acceptance_failed', 'phase': result['phase'], 'error': result['error']}, ensure_ascii=False), flush=True)
    finally:
        result['checkpoint_status'] = state().get('status')
        path = root / 'functional_result.json'
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        os.chmod(path, 0o600)
        log.close()
        trace.close()
        guard_logger.removeHandler(guard_handler)
        guard_handler.close()
        guard_logger.setLevel(old_guard_level)
        guard_logger.propagate = old_guard_propagate
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result['functional_pass'] and result.get('observed_repeat_review_pass') else 1


if __name__ == '__main__':
    sys.exit(main())
