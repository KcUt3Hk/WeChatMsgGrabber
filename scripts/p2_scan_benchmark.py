#!/usr/bin/env python3
"""Full production capture-path benchmark and wall-clock OCR replay soak.

Only desktop capture/scroll is replaced; images are checked synthetic fixtures.
Never imports a desktop driver or reads an actual window.
"""
import argparse
import csv
import hashlib
import json
import logging
import math
from pathlib import Path
import sys
import time
import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont
from models.config import OutputConfig
from models.data_models import Rectangle
from services.message_codec import message_record, csv_record
from services.message_parser import MessageParser, ParseOptions
from services.message_tracker import FrameMessageTracker
from services.ocr_processor import OCRProcessor
from services.scan_session import ScanSession, request_control, write_json
from services.storage_manager import StorageManager
from scripts.recognition_benchmark import edit_distance, runtime_context, round_timings

PROTOCOL = 'p2-capture-v1'
DATASET = Path(__file__).resolve().parents[1] / 'benchmarks/p1_synthetic_v1'
FORMATS = ['json', 'csv', 'txt', 'md']
PIPELINE_SOURCES = ['services/advanced_scroll_controller.py', 'services/auto_scroll_controller.py',
                    'services/image_preprocessor.py', 'services/ocr_processor.py',
                    'services/message_parser.py', 'services/message_tracker.py',
                    'services/frame_motion.py', 'services/scan_session.py',
                    'services/view_fingerprint.py',
                    'services/storage_manager.py', 'services/message_codec.py',
                    'services/image_validator.py', 'scripts/p2_scan_benchmark.py']


def pipeline_context():
    root = Path(__file__).resolve().parents[1]
    return dict(runtime_context(), protocol=PROTOCOL, python=sys.version.split()[0], pipeline_source_sha256={
        name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in PIPELINE_SOURCES})



def load_frames(dataset=DATASET, split='holdout'):
    data = (Path(dataset) / 'manifest.json').read_bytes()
    manifest = json.loads(data)
    frames = [f for f in manifest['frames'] if split == 'all' or f['split'] == split]
    for frame in frames:
        path = Path(dataset) / frame['image']
        if hashlib.sha256(path.read_bytes()).hexdigest() != frame['sha256']:
            raise ValueError('Synthetic fixture checksum mismatch')
    return frames, hashlib.sha256(data).hexdigest()


def spatial_pairs(expected, predicted):
    """Match glyph boxes inside detected containers; no text/type-based matching.

    >=80% truth coverage and container area <=12x truth area, or IoU >=.5.
    Greedy highest IoU first, one-to-one. A spanning/multi-bubble box cannot
    count twice. This protocol is separate from historical P1 IoU-only scores.
    """
    candidates = []
    for gi, truth in enumerate(expected):
        a = truth['box']
        for pi, result in enumerate(predicted):
            b = result['box']
            if not b:
                continue
            inter = max(0, min(a[0]+a[2], b[0]+b[2])-max(a[0], b[0])) * max(0, min(a[1]+a[3], b[1]+b[3])-max(a[1], b[1]))
            aa, ba = a[2]*a[3], b[2]*b[3]
            overlap = inter / max(aa+ba-inter, 1)
            if overlap >= .5 or (inter / max(aa, 1) >= .8 and ba <= aa*12):
                candidates.append((overlap, gi, pi))
    pairs, used_g, used_p = [], set(), set()
    for _, gi, pi in sorted(candidates, reverse=True):
        if gi not in used_g and pi not in used_p:
            pairs.append((gi, pi)); used_g.add(gi); used_p.add(pi)
    return pairs


def prediction(messages, scale=(1, 1)):
    return [{'content': m.content, 'message_type': m.message_type.value, 'sender': m.sender,
             'box': [m.original_region.x/scale[0], m.original_region.y/scale[1],
                     m.original_region.width/scale[0], m.original_region.height/scale[1]]
             if m.original_region else None} for m in messages]


class ReplayPipeline:
    def __init__(self, output, privacy='protect-self', engine=None):
        # Fail closed if production code attempts a real desktop operation.
        # Dedicated command only; never replace modules inside the GUI process.
        for name in ('pyautogui', 'pygetwindow'):
            sys.modules[name] = types.ModuleType(name)
        from services.advanced_scroll_controller import AdvancedScrollController
        self.scan = AdvancedScrollController(enable_watchdog=False)
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.session = ScanSession.create(self.output, {'privacy_mode': privacy, 'replay': True})
        self.scan.session = self.session
        self.scan.privacy_mode = privacy
        self.scan._images_output_dir = str(self.output)
        self.image = None
        self.scan.capture_current_view = lambda: self.image.copy()
        self.scan.get_chat_area_bounds = lambda: Rectangle(0, 0, self.image.width, self.image.height)
        self.scan.ocr = engine or OCRProcessor()
        self.scan.ocr.config.enable_paddlex_offline = True
        if not self.scan.ocr.is_engine_ready() and not self.scan.ocr.initialize_engine():
            raise RuntimeError('Real OCR initialization failed')
        config = OutputConfig(directory=str(self.output), enable_deduplication=False,
                              exclude_fields=[], exclude_system_messages=False, exclude_time_only=False)
        self.storage = StorageManager(config)
        self.realtime = self.output / 'realtime.jsonl'
        self.seen = set()
        self.scan.on_state_captured = self.commit
        self.export_count = self.resume_count = self.pause_count = 0

    def commit(self, state):
        fresh = [m for m in state.get('messages', []) if m.stable_key() not in self.seen]
        self.session.commit(fresh, state['tracker'], state['view'], state['counts'])
        self.storage.append_messages_to_file(fresh, str(self.realtime), 'json')
        self.seen.update(m.stable_key() for m in fresh)

    def scene(self, scene, direction):
        self.scan.message_tracker = FrameMessageTracker(direction, scene)
        self.scan._motion_image = None

    def capture(self, image):
        self.image = image
        self.scan.parser = MessageParser(ParseOptions(left_right_split_x=min(image.width, 1400)//2))
        state = self.scan._capture_scroll_state(self.session.state['frames']+1)
        self.scan._prune_history_images(keep_last=3)
        return state

    def resume(self):
        recovered = ScanSession(self.session.path)
        if [message_record(m, internal=True) for m in recovered.messages] != [message_record(m, internal=True) for m in self.session.messages]:
            raise AssertionError('Checkpoint recovery differs from committed messages')
        self.session = recovered
        self.scan.session = recovered
        self.scan.message_tracker = FrameMessageTracker.restore(recovered.state['tracker'])
        recovered.validate_view(self.scan._current_view())
        self.resume_count += 1

    def pause_resume(self):
        import threading
        request_control(self.session.path, 'pause')
        before = self.session.journal.read_bytes()
        frames = self.session.state['frames']
        errors = []
        def boundary():
            try:
                assert self.session.boundary(self.scan._current_view)
            except BaseException as exc:
                errors.append(exc)
        thread = threading.Thread(target=boundary)
        thread.start()
        deadline = time.monotonic()+5
        while json.loads(self.session.path.read_text())['status'] != 'paused':
            if time.monotonic() > deadline:
                raise AssertionError('Pause was not acknowledged')
            time.sleep(.02)
        time.sleep(.15)
        if before != self.session.journal.read_bytes() or frames != self.session.state['frames']:
            raise AssertionError('Paused checkpoint advanced')
        request_control(self.session.path, 'resume')
        thread.join(5)
        if thread.is_alive() or errors:
            raise AssertionError('Resume boundary failed')
        self.pause_count += 1

    def verify_exports(self):
        paths = self.storage.save_messages_multiple(self.session.messages, 'replay', FORMATS)
        by_type = {p.suffix: p for p in paths}
        records = [message_record(m) for m in self.session.messages]
        if json.loads(by_type['.json'].read_text()) != records:
            raise AssertionError('Final JSON differs')
        lines = [json.loads(line) for line in self.realtime.read_text().splitlines()] if self.realtime.exists() else []
        if lines != records:
            raise AssertionError('Realtime JSONL differs')
        with by_type['.csv'].open(newline='') as f:
            rows = list(csv.DictReader(f))
        normalized = [{k: str(v) if v is not None else '' for k,v in csv_record(message_record(m)).items()} for m in self.session.messages]
        if rows != normalized:
            raise AssertionError('CSV fields differ')
        import re
        from collections import Counter
        time_pattern = r" \(采集: ([^;]+); 来源: ([^;]*); 精度: ([^)]*)\)"
        expected_times = Counter((m.timestamp.isoformat(), m.time_source, m.time_precision)
                                 for m in self.session.messages)
        for suffix, prefix in [('.txt', r'^\['), ('.md', r'^- \[')]:
            content = by_type[suffix].read_text()
            if len(re.findall(prefix, content, re.MULTILINE)) != len(records):
                raise AssertionError('Human-readable export record count differs')
            if Counter(re.findall(time_pattern, content)) != expected_times:
                raise AssertionError('Human-readable export timestamps differ')
        if len({m.stable_key() for m in self.session.messages}) != len(records):
            raise AssertionError('Duplicate durable identity')
        for m in self.session.messages:
            if m.content.endswith('.png') and not Path(m.content).is_file():
                raise AssertionError('Referenced media missing')
        # Only keep the most recent verified snapshots to bound soak disk growth.
        for suffix in ('.json', '.csv', '.txt', '.md'):
            for old in self.output.glob('replay_*'+suffix):
                if old != by_type[suffix]:
                    old.unlink()
        self.export_count += 1
        return len(records)


def run_benchmark(output, split='holdout', privacy='protect-self', dataset=DATASET):
    frames, digest = load_frames(dataset, split)
    pipe = ReplayPipeline(output, privacy)
    totals = dict(expected=0, predicted=0, matched=0, type_correct=0, text_expected=0,
                  text_as_media=0, text_correct=0, char_errors=0, characters=0,
                  media_expected=0, media_predicted=0, media_correct=0, sender_correct=0)
    details, trackers, motions, truth_seen, emitted, expected_unique = [], {}, {}, set(), set(), set()
    duplicate = unmatched = 0
    ambiguous_excluded = 0
    for frame in frames:
        scene = frame['scene_id']
        if scene in trackers:
            pipe.scan.message_tracker = FrameMessageTracker.restore(trackers[scene])
            pipe.scan._motion_image = motions[scene]
        else:
            pipe.scene(scene, frame['direction'])
        with Image.open(Path(dataset)/frame['image']) as source:
            image = source.convert('RGB')
        t0 = time.perf_counter()
        state = pipe.capture(image)
        trackers[scene] = state['tracker']
        motions[scene] = pipe.scan._motion_image
        predicted = prediction(state['messages'], (state['screenshot'].width/image.width,
                                                     state['screenshot'].height/image.height))
        expected = [g for g in frame['messages'] if privacy != 'protect-self' or not g['privacy_excluded']]
        pairs = spatial_pairs(expected, predicted)
        row = dict(expected=len(expected), predicted=len(predicted), matched=len(pairs), type_correct=0,
                   text_expected=sum(g['message_type']=='text' for g in expected), text_as_media=0,
                   text_correct=0, char_errors=0, characters=0,
                   media_expected=sum(g['message_type'] in {'image','sticker'} for g in expected),
                   media_predicted=sum(g['message_type'] in {'image','sticker'} for g in predicted),
                   media_correct=0, sender_correct=0)
        mapped = {pi: expected[gi] for gi, pi in pairs}
        for gi, pi in pairs:
            g, p = expected[gi], predicted[pi]
            row['type_correct'] += g['message_type'] == p['message_type']
            row['sender_correct'] += g['sender'] == p['sender']
            row['media_correct'] += g['message_type'] in {'image','sticker'} and g['message_type'] == p['message_type']
            row['text_as_media'] += g['message_type']=='text' and p['message_type'] in {'image','sticker'}
            row['text_correct'] += g['message_type']=='text' and p['message_type']=='text'
        for gi, g in enumerate(expected):
            if g['message_type'] == 'text':
                pi = next((pi for gj,pi in pairs if gj==gi), None)
                actual = predicted[pi]['content'] if pi is not None else ''
                row['characters'] += len(g['content'])
                row['char_errors'] += edit_distance(g['content'], actual)
        # P1 short frames have identical pixels but different truth IDs. Keep
        # classification/localization scoring, exclude only impossible identities.
        if frame['scenario'] == 'short':
            ambiguous_excluded += len(expected)
        else:
            expected_unique.update(g['id'] for g in expected)
            for pi, message in enumerate(state['messages']):
                key = message.stable_key()
                if key in emitted:
                    continue
                emitted.add(key)
                if pi not in mapped:
                    unmatched += 1
                else:
                    truth = mapped[pi]['id']
                    duplicate += truth in truth_seen
                    truth_seen.add(truth)
        for key, value in row.items():
            totals[key] += value
        details.append(dict(frame_id=frame['frame_id'], elapsed_ms=(time.perf_counter()-t0)*1000, **row))
        print(json.dumps(dict(frame_id=frame['frame_id'], **row)), flush=True)
    pipe.resume()
    pipe.pause_resume()
    count = pipe.verify_exports()
    pipe.session.finish('completed')
    ratio = lambda a,b: totals[a]/totals[b] if totals[b] else None
    result = dict(protocol=PROTOCOL, scope='synthetic_capture_path_real_ocr', dataset_sha256=digest,
                  split=split, privacy_mode=privacy, frame_count=len(frames), totals=totals,
                  message_recall=ratio('matched','expected'), message_precision=ratio('matched','predicted'),
                  type_accuracy=ratio('type_correct','matched'), media_precision=ratio('media_correct','media_predicted'),
                  media_recall=ratio('media_correct','media_expected'), text_character_error_rate=ratio('char_errors','characters'),
                  duplicate_emissions=duplicate, unmatched_emissions=unmatched,
                  unique_missing=len(expected_unique-truth_seen), unique_expected=len(expected_unique),
                  ambiguous_identity_observations_excluded=ambiguous_excluded,
                  durable_records=count, export_verified=True, runtime=pipeline_context(), frames=details)
    write_json(Path(output)/'benchmark.json', round_timings(result))
    return result


def run_soak(output, seconds=7200, interval=2, privacy='protect-self', dataset=DATASET):
    if seconds <= 0 or interval < 0:
        raise ValueError('Positive duration and nonnegative interval required')
    import psutil
    from datetime import datetime
    frames, digest = load_frames(dataset, 'all')
    pipe = ReplayPipeline(output, privacy)
    started = datetime.now().astimezone().isoformat()
    start = time.monotonic()
    process = psutil.Process()
    samples, latencies = [], []
    steps = cold_cycles = 0
    status = 'failed'
    initial_rss = process.memory_info().rss
    try:
        while time.monotonic()-start < seconds:
            frame = frames[steps % len(frames)]
            # Each replay is a distinct synthetic conversation, then a stationary
            # repeat tests cached output and durable deduplication in that scope.
            pipe.scene(f'replay-{steps}', frame['direction'])
            with Image.open(Path(dataset)/frame['image']) as source:
                image = source.convert('RGB')
            # Vary recognized text rather than a border pixel that preprocessing
            # can erase. Every round must exercise the actual inference engine.
            scale = 2 if image.width > 1400 else 1
            draw = ImageDraw.Draw(image)
            y = image.height-60*scale
            draw.rectangle((12*scale,y-8*scale,420*scale,image.height-8*scale),fill='white')
            draw.text((22*scale,y), f'Replay {steps:06d}',
                      font=ImageFont.load_default(size=24*scale),fill='black')
            if steps % len(frames) == 0:
                pipe.scan.ocr._region_results_cache.clear()
                pipe.scan.ocr._ocr_cache.clear()
                pipe.scan.ocr._full_image_cache.clear()
                cold_cycles += 1
            t0 = time.monotonic()
            pipe.capture(image)
            before = len(pipe.session.messages)
            pipe.capture(image)
            if len(pipe.session.messages) != before:
                raise AssertionError('Stationary replay duplicated a durable message')
            latencies.append((time.monotonic()-t0)*1000)
            steps += 1
            if steps == 1 or time.monotonic()-samples[-1]['elapsed_seconds']-start >= 60:
                pipe.resume()
                pipe.pause_resume()
                records = pipe.verify_exports()
                engine_calls = pipe.scan.ocr.get_metrics()['counters']['ocr_engine_calls']
                if samples and engine_calls <= samples[-1]['ocr_engine_calls']:
                    raise AssertionError('Real OCR inference did not advance during the sample interval')
                sample = dict(ocr_engine_calls=engine_calls, cold_cycles=cold_cycles, elapsed_seconds=round(time.monotonic()-start,3), steps=steps,
                              frames=pipe.session.state['frames'], records=records,
                              rss_bytes=process.memory_info().rss,
                              region_cache_entries=len(pipe.scan.ocr._region_results_cache),
                              crop_cache_entries=len(pipe.scan.ocr._ocr_cache))
                samples.append(sample)
                write_json(Path(output)/'progress.json', sample)
                print(json.dumps(sample), flush=True)
            remaining = seconds-(time.monotonic()-start)
            if remaining > 0:
                time.sleep(min(interval, remaining))
        pipe.resume()
        pipe.pause_resume()
        records = pipe.verify_exports()
        request_control(pipe.session.path, 'stop')
        if pipe.session.boundary(pipe.scan._current_view):
            raise AssertionError('Stop request was ignored')
        pipe.session.finish('stopped')
        status = 'passed'
    finally:
        elapsed = time.monotonic()-start
        result = dict(protocol=PROTOCOL, status=status, scope='synthetic_capture_path_real_ocr',
                      started_at=started, ended_at=datetime.now().astimezone().isoformat(),
                      requested_seconds=seconds, elapsed_seconds=round(elapsed,3),
                      duration_met=elapsed >= seconds, dataset_sha256=digest, privacy_mode=privacy,
                      steps=steps, cold_cycles=cold_cycles, varied_text_frames=steps, frames=pipe.session.state['frames'], durable_records=len(pipe.session.messages),
                      initial_rss_bytes=initial_rss, final_rss_bytes=process.memory_info().rss,
                      peak_rss_bytes=max([initial_rss,process.memory_info().rss]+[s['rss_bytes'] for s in samples]),
                      pause_resume_checks=pipe.pause_count, checkpoint_reload_checks=pipe.resume_count,
                      export_checks=pipe.export_count, latency_ms_median=sorted(latencies)[len(latencies)//2] if latencies else None,
                      latency_ms_p95=sorted(latencies)[max(0,math.ceil(.95*len(latencies))-1)] if latencies else None,
                      counts=pipe.scan.counts, ocr_metrics=pipe.scan.ocr.get_metrics(),
                      runtime=pipeline_context(), samples=samples,
                      limitations=['No native window capture or OS scrolling',
                                   'Synthetic counter text and periodic cold caches supplement a finite corpus',
                                   'Distinct replay scopes do not measure historical semantic duplicate rate'])
        write_json(Path(output)/'stability.json', round_timings(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['benchmark','soak'], default='benchmark')
    parser.add_argument('--output', required=True)
    parser.add_argument('--split', choices=['dev','holdout','all'], default='holdout')
    parser.add_argument('--privacy', choices=['protect-self','full-local'], default='protect-self')
    parser.add_argument('--seconds', type=float, default=7200)
    parser.add_argument('--interval', type=float, default=2)
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    if args.mode == 'benchmark':
        result = run_benchmark(args.output, args.split, args.privacy)
        print(json.dumps({k:v for k,v in result.items() if k not in {'frames','runtime'}}, ensure_ascii=False))
    else:
        result = run_soak(args.output, args.seconds, args.interval, args.privacy)
        print(json.dumps({k:v for k,v in result.items() if k not in {'samples','runtime'}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
