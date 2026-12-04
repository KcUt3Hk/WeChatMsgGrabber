from datetime import datetime, timedelta
import hashlib
import json

import pytest
from PIL import Image, ImageDraw

from models.data_models import Rectangle
from services.message_tracker import FrameMessageTracker
from services.view_fingerprint import region_pixel_fingerprints
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def frame(amount='100', extra=False, animation=0):
    image = Image.new('RGB', (350, 300), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((270, 10, 330, 70), fill=(animation, 30, 180))
    rows = [('same', 40), ('same', 100), ('amount '+amount, 160)]
    if extra:
        rows.append(('same', 220))
    messages = []
    for text, y in rows:
        draw.text((25, y+5), text, fill='black')
        messages.append(message(text, original_region=Rectangle(20, y, 160, 30)))
    return image, messages


def assign(tracker, image, rows, **kwargs):
    return tracker.assign(rows, hashlib.sha256(image.tobytes()).hexdigest(), frame_size=image.size,
                          region_fingerprints=region_pixel_fingerprints(image, rows), **kwargs)


def restored():
    image, rows = frame()
    tracker = FrameMessageTracker()
    assign(tracker, image, rows)
    return FrameMessageTracker.restore(json.loads(json.dumps(tracker.snapshot()))), rows


def test_validated_stationary_restart_keeps_distinct_identical_replies():
    tracker, old = restored()
    image, new = frame(animation=255)
    assert assign(tracker, image, new, stationary=True) == []
    assert [m.dedup_id for m in new] == [m.dedup_id for m in old]
    assert len({m.dedup_id for m in new}) == 3


def test_visual_keys_alone_do_not_claim_unknown_frames_are_stationary():
    tracker, old = restored()
    image, new = frame(animation=255)
    assert len(assign(tracker, image, new)) == 3
    assert not {m.dedup_id for m in old} & {m.dedup_id for m in new}


def test_changed_digit_pixels_remain_fresh_even_if_ocr_repeats_old_text():
    tracker, old = restored()
    image, new = frame('101', animation=255)
    new[-1].content = new[-1].raw_ocr_text = old[-1].content
    assert assign(tracker, image, new, stationary=True) == [new[-1]]
    assert new[-1].dedup_id != old[-1].dedup_id


def test_ocr_variant_of_identical_pixels_does_not_create_a_duplicate():
    tracker, old = restored()
    image, new = frame(animation=255)
    new[-1].content = new[-1].raw_ocr_text = 'amount 101'
    assert assign(tracker, image, new, stationary=True) == []
    assert new[-1].dedup_id == old[-1].dedup_id


def test_new_identical_reply_at_another_position_is_preserved():
    tracker, old = restored()
    image, new = frame(extra=True, animation=255)
    assert assign(tracker, image, new, stationary=True) == [new[-1]]
    assert new[-1].dedup_id not in {m.dedup_id for m in old}


def test_legacy_snapshot_without_visual_evidence_stays_conservative():
    tracker, _ = restored()
    data = tracker.snapshot()
    data.pop('previous_region_fingerprints')
    tracker = FrameMessageTracker.restore(data)
    image, new = frame(animation=255)
    assert len(assign(tracker, image, new, stationary=True)) == 3


def test_known_different_message_time_is_not_merged_by_pixel_equality():
    image, old = frame()
    old[-1].message_time = datetime(2026, 1, 1, 10)
    tracker = FrameMessageTracker()
    assign(tracker, image, old)
    image, new = frame(animation=255)
    new[-1].message_time = old[-1].message_time + timedelta(hours=1)
    assert assign(tracker, image, new, stationary=True) == [new[-1]]


def test_same_source_frame_can_reuse_ids_when_ocr_omits_an_observation():
    tracker, old = restored()
    image, new = frame()
    new.pop(1)
    assert assign(tracker, image, new) == []
    assert [m.dedup_id for m in new] == [old[0].dedup_id, old[2].dedup_id]
