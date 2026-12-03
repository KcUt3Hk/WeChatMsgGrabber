import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image
from scripts.recognition_benchmark import score, iou, edit_distance

pytestmark = pytest.mark.unit
DATASET = Path(__file__).resolve().parents[1] / 'benchmarks' / 'p1_synthetic_v1'


def test_synthetic_fixture_size_labels_and_split_integrity():
    manifest = json.loads((DATASET/'manifest.json').read_text())
    frames = manifest['frames']
    assert len(frames) == 60
    assert sum(len(f['messages']) for f in frames) == 360
    assert len({m['id'] for f in frames for m in f['messages']}) >= 300
    dev = {f['scene_id'] for f in frames if f['split'] == 'dev'}
    holdout = {f['scene_id'] for f in frames if f['split'] == 'holdout'}
    assert dev.isdisjoint(holdout)
    assert len({f['scenario'] for f in frames}) == 12
    for frame in frames:
        path = DATASET / frame['image']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == frame['sha256']
        with Image.open(path) as image:
            assert list(image.size) == frame['size']
        for msg in frame['messages']:
            x, y, w, h = msg['box']
            assert w > 0 and h > 0 and x >= 0 and y >= 0
            assert x+w <= frame['size'][0] and y+h <= frame['size'][1]
            assert {'order', 'visible_time', 'sender', 'privacy_excluded'} <= msg.keys()


def test_scoring_penalizes_missing_extra_and_wrong_type_instead_of_assuming_truth():
    expected = [{'content': '100', 'box': [0, 0, 20, 20], 'message_type': 'text', 'sender': '我'},
                {'content': '', 'box': [40, 0, 20, 20], 'message_type': 'image', 'sender': '对方'}]
    predicted = [{'content': '101', 'box': [0, 0, 20, 20], 'message_type': 'image', 'sender': '对方'},
                 {'content': 'extra', 'box': [100, 0, 20, 20], 'message_type': 'text', 'sender': '对方'}]
    result = score(expected, predicted)
    assert result['matched'] == 1 and result['type_correct'] == 0
    assert result['sender_correct'] == 0 and result['media_correct'] == 0
    assert result['char_errors'] == 6
    assert edit_distance('100', '101') == 1
    assert iou([0, 0, 20, 20], [100, 0, 20, 20]) == 0
