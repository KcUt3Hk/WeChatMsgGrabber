#!/usr/bin/env python3
"""Generate deterministic synthetic scenes and measure parser or real OCR output."""
import argparse
import hashlib
import json
import logging
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image, ImageDraw, ImageFont
from models.data_models import Rectangle, TextRegion
from services.message_parser import MessageParser, ParseOptions

SCENARIOS = ['light', 'dark', 'retina', 'short', 'english_numbers', 'multiline',
             'media', 'share_quote', 'relative_time', 'overlap_down', 'overlap_up', 'privacy']
REFERENCE = '2026-01-01T12:00:00+08:00'


def generate(destination, font_path):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    frames = []
    for scenario in SCENARIOS:
        for index in range(5):
            group, phase = index // 2, index % 2
            scale = 2 if scenario == 'retina' else 1
            width, height = 900 * scale, 1100 * scale
            font = ImageFont.truetype(str(font_path), 24 * scale)
            dark = scenario == 'dark'
            im = Image.new('RGB', (width, height), '#252525' if dark else '#f2f2f2')
            draw = ImageDraw.Draw(im)
            scene = f'{scenario}-scene-{group}'
            expected, regions = [], []
            direction = 'up' if scenario == 'overlap_up' else 'down'
            for slot in range(6):
                item = slot + (phase if scenario == 'overlap_down' else -phase if scenario == 'overlap_up' else phase * 6)
                sender = '对方' if item % 2 == 0 else '我'
                x, y = (35 if sender == '对方' else 510) * scale, (100 + slot * 150) * scale
                text = f'合成记录 {group} 项目 {item}'
                kind, lines = 'text', None
                if scenario == 'short':
                    text = '收到' if item % 3 else '好的'
                elif scenario == 'english_numbers':
                    text = f'Amount {100 + group * 10 + item}'
                elif scenario == 'multiline':
                    text = f'第一行 记录 {group}-{item}\n第二行 测试内容'
                elif scenario == 'relative_time' and slot == 0:
                    text, kind, sender = '昨天 10:00', 'system', '系统'
                    x = 340 * scale
                elif scenario == 'share_quote' and slot in {1, 3}:
                    text = f'小红书\n合成分享标题 {group}-{item}\n查看笔记'
                    kind = 'share'
                elif scenario == 'media' and slot in {1, 3}:
                    kind = 'image' if slot == 1 else 'sticker'
                    text = ''
                if kind in {'image', 'sticker'}:
                    box = [x, y, 280 * scale, 105 * scale]
                    draw.rounded_rectangle((x, y, x + box[2], y + box[3]), radius=12 * scale, fill='#527fbe')
                    draw.ellipse((x + 80 * scale, y + 15 * scale, x + 150 * scale, y + 85 * scale), fill='#f1bc48')
                    regions.append({'text': '', 'box': box, 'confidence': .99, 'type': kind})
                else:
                    lines = text.split('\n')
                    boxes = []
                    bubble_color = '#c8f5c8' if sender == '我' else '#555555' if dark else '#ffffff'
                    draw.rounded_rectangle((x - 10 * scale, y - 12 * scale, x + 330 * scale, y + 110 * scale),
                                           radius=12 * scale, fill=bubble_color)
                    for line_index, line in enumerate(lines):
                        ly = y + line_index * 30 * scale
                        bounds = draw.textbbox((x, ly), line, font=font)
                        draw.text((x, ly), line, font=font, fill='#eeeeee' if dark and sender == '对方' else '#101010')
                        line_box = [bounds[0], bounds[1], bounds[2] - bounds[0], bounds[3] - bounds[1]]
                        boxes.append(line_box)
                        regions.append({'text': line, 'box': line_box, 'confidence': .99, 'type': 'text'})
                    bx, by = min(b[0] for b in boxes), min(b[1] for b in boxes)
                    box = [bx, by, max(b[0]+b[2] for b in boxes)-bx, max(b[1]+b[3] for b in boxes)-by]
                expected.append({'id': f'{scene}-message-{item}', 'sender': sender, 'content': text,
                                 'message_type': kind, 'box': box, 'order': slot,
                                 'visible_time': '昨天 10:00' if scenario == 'relative_time' and slot == 0 else None,
                                 'privacy_excluded': sender == '我' and kind not in {'image', 'sticker'},
                                 'message_time': '2025-12-31T10:00:00+08:00' if scenario == 'relative_time' else None})
            name = f'{scenario}-{index}.png'
            im.save(destination / name)
            frames.append({'frame_id': name[:-4], 'scene_id': scene, 'scenario': scenario,
                           'split': 'dev' if group == 0 else 'holdout', 'direction': direction,
                           'image': name, 'sha256': hashlib.sha256((destination/name).read_bytes()).hexdigest(),
                           'captured_at': REFERENCE, 'size': [width, height],
                           'messages': expected, 'ocr_regions': regions})
    manifest = {'version': 1, 'kind': 'synthetic', 'seed': 0,
                'font_name': Path(font_path).name,
                'font_sha256': hashlib.sha256(Path(font_path).read_bytes()).hexdigest(), 'frames': frames}
    (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def iou(a, b):
    if a is None or b is None:
        return 0.0
    x, y = max(a[0], b[0]), max(a[1], b[1])
    w = max(0, min(a[0]+a[2], b[0]+b[2])-x)
    h = max(0, min(a[1]+a[3], b[1]+b[3])-y)
    overlap = w*h
    return overlap / (a[2]*a[3]+b[2]*b[3]-overlap) if overlap else 0.0


def edit_distance(a, b):
    row = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        following = [i]
        for j, cb in enumerate(b, 1):
            following.append(min(following[-1]+1, row[j]+1, row[j-1]+(ca != cb)))
        row = following
    return row[-1]


def match_pairs(expected, predicted):
    pairs = sorted(((iou(g['box'], p.get('box')), gi, pi)
                    for gi, g in enumerate(expected) for pi, p in enumerate(predicted)), reverse=True)
    used_g, used_p, matches = set(), set(), []
    for overlap, gi, pi in pairs:
        if overlap >= .5 and gi not in used_g and pi not in used_p:
            used_g.add(gi); used_p.add(pi); matches.append((gi, pi))
    return matches, used_g, used_p


def score(expected, predicted):
    matches, used_g, used_p = match_pairs(expected, predicted)
    errors = sum(edit_distance(expected[gi]['content'], predicted[pi]['content']) for gi, pi in matches)
    errors += sum(len(g['content']) for gi, g in enumerate(expected) if gi not in used_g)
    errors += sum(len(p['content']) for pi, p in enumerate(predicted) if pi not in used_p)
    media = {'image', 'sticker'}
    return {'expected': len(expected), 'predicted': len(predicted), 'matched': len(matches),
            'sender_correct': sum(expected[g].get('sender') == predicted[p].get('sender') for g, p in matches),
            'type_correct': sum(expected[g]['message_type'] == predicted[p]['message_type'] for g, p in matches),
            'char_errors': errors, 'characters': sum(len(g['content']) for g in expected),
            'media_expected': sum(g['message_type'] in media for g in expected),
            'media_predicted': sum(p['message_type'] in media for p in predicted),
            'media_correct': sum(expected[g]['message_type'] == predicted[p]['message_type']
                                 and expected[g]['message_type'] in media for g, p in matches)}


def run(dataset, mode, split='holdout', privacy='full-local'):
    from dataclasses import asdict
    from services.image_preprocessor import ImagePreprocessor
    manifest_path = Path(dataset) / 'manifest.json'
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    totals, details = {}, []
    trackers, expected_unique, emitted_keys, observed_truth = {}, set(), set(), set()
    duplicate_emissions = false_emissions = 0
    from services.message_tracker import FrameMessageTracker
    initialization_ms = 0.0
    engine = None
    if mode == 'ocr':
        from services.ocr_processor import OCRProcessor
        engine = OCRProcessor()
        engine.config.enable_paddlex_offline = True
        initial = time.perf_counter()
        if not engine.initialize_engine():
            raise RuntimeError('Real OCR engine initialization failed; no OCR baseline produced')
        initialization_ms = (time.perf_counter()-initial)*1000
    for frame in manifest['frames']:
        if split != 'all' and frame['split'] != split:
            continue
        path = Path(dataset) / frame['image']
        if hashlib.sha256(path.read_bytes()).hexdigest() != frame['sha256']:
            raise ValueError('Benchmark image checksum differs from annotations')
        image = Image.open(path).convert('RGB')
        t0 = time.perf_counter()
        boxes = ImagePreprocessor().privacy_regions(image) if privacy == 'protect-self' else []
        if mode == 'parser':
            regions = [TextRegion(r['text'], Rectangle(*r['box']), r['confidence'], r['type'])
                       for r in frame['ocr_regions']]
        else:
            if privacy == 'protect-self':
                image = ImagePreprocessor().apply_privacy_protection(image)
            regions = [r for r, _ in engine.detect_and_process_regions(image)]
        if privacy == 'protect-self':
            regions = [r for r in regions if not any(iou([r.bounding_box.x, r.bounding_box.y,
                       r.bounding_box.width, r.bounding_box.height],
                       [b.x, b.y, b.width, b.height]) > 0 for b in boxes)]
        parser = MessageParser(ParseOptions(left_right_split_x=image.width//2))
        messages = parser.parse(regions, captured_at=datetime.fromisoformat(frame['captured_at']))
        tracker = trackers.setdefault(frame['scene_id'], FrameMessageTracker(frame['direction'], frame['scene_id']))
        tracker.assign(messages, hashlib.sha256(image.tobytes()).hexdigest(), frame_size=image.size)
        predicted = [{'content': m.content, 'message_type': m.message_type.value, 'sender': m.sender,
                      'box': [m.original_region.x, m.original_region.y, m.original_region.width, m.original_region.height]
                      if m.original_region else None} for m in messages]
        expected = [g for g in frame['messages'] if privacy != 'protect-self' or not g['privacy_excluded']]
        expected_unique.update(g['id'] for g in expected)
        pairs, _, matched_p = match_pairs(expected, predicted)
        mapped = {pi: expected[gi]['id'] for gi, pi in pairs}
        for pi, m in enumerate(messages):
            key = m.stable_key()
            if key in emitted_keys:
                continue
            emitted_keys.add(key)
            if pi not in mapped:
                false_emissions += 1
            else:
                duplicate_emissions += int(mapped[pi] in observed_truth)
                observed_truth.add(mapped[pi])
        result = score(expected, predicted)
        for key, value in result.items():
            totals[key] = totals.get(key, 0) + value
        details.append(dict(frame_id=frame['frame_id'], scenario=frame['scenario'],
                            elapsed_ms=(time.perf_counter()-t0)*1000, **result))
    ratio = lambda a, b: totals.get(a, 0)/totals[b] if totals.get(b) else None
    elapsed = sorted(d['elapsed_ms'] for d in details)
    return {'dataset_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
            'initialization_ms': initialization_ms,
            'latency_ms_median': elapsed[len(elapsed)//2] if elapsed else None,
            'latency_ms_p95': elapsed[max(0, __import__('math').ceil(.95*len(elapsed))-1)] if elapsed else None,
            'unique_expected': len(expected_unique), 'unique_emitted': len(emitted_keys),
            'duplicate_emissions': duplicate_emissions, 'unmatched_emissions': false_emissions,
            'unique_missing': len(expected_unique - observed_truth),
            'packages': runtime_context()['packages'] if engine else {},
            'ocr_config': asdict(engine.config) if engine else None,
            'mode': 'parser_oracle_regions' if mode == 'parser' else 'ocr_real',
            'split': split, 'privacy_mode': privacy, 'python': platform.python_version(),
            'frame_count': len(details), 'totals': totals,
            'message_recall': ratio('matched', 'expected'), 'message_precision': ratio('matched', 'predicted'),
            'type_accuracy_on_matches': ratio('type_correct', 'matched'),
            'sender_accuracy_on_matches': ratio('sender_correct', 'matched'),
            'character_error_rate': ratio('char_errors', 'characters'),
            'media_precision': ratio('media_correct', 'media_predicted'),
            'media_recall': ratio('media_correct', 'media_expected'), 'frames': details}


def round_timings(value):
    if isinstance(value, dict):
        return {key: round(item, 3) if isinstance(item, float) and 'ms' in key
                else round_timings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [round_timings(item) for item in value]
    return value


def runtime_context():
    from importlib.metadata import version, PackageNotFoundError
    root = Path(__file__).resolve().parent.parent
    packages = {}
    for name in ['paddleocr', 'paddlepaddle', 'numpy', 'Pillow', 'opencv-python', 'opencv-python-headless', 'opencv-contrib-python']:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            pass
    paths = ['scripts/recognition_benchmark.py', 'services/ocr_processor.py',
             'services/message_parser.py', 'services/message_tracker.py', 'services/message_times.py']
    return {'system': platform.system(), 'machine': platform.machine(), 'packages': packages,
            'opencv_loaded_version': __import__('cv2').__version__,
            'source_sha256': {p: hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['generate', 'run'])
    parser.add_argument('--dataset', default='benchmarks/p1_synthetic_v1')
    parser.add_argument('--font')
    parser.add_argument('--mode', choices=['parser', 'ocr'], default='parser')
    parser.add_argument('--split', choices=['dev', 'holdout', 'all'], default='holdout')
    parser.add_argument('--privacy', choices=['full-local', 'protect-self'], default='full-local')
    parser.add_argument('--output', default='reports/p1-benchmark.json')
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    if args.action == 'generate':
        if not args.font:
            parser.error('--font must point to a CJK font')
        manifest = generate(args.dataset, args.font)
        print(json.dumps({'frames': len(manifest['frames']), 'messages': sum(len(f['messages']) for f in manifest['frames'])}))
    else:
        result = run(args.dataset, args.mode, args.split, args.privacy)
        result['runtime_context'] = runtime_context()
        result = round_timings(result)
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps({k: v for k, v in result.items() if k != 'frames'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
