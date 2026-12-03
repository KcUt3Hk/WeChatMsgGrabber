from copy import deepcopy
from dataclasses import replace
from datetime import datetime

import pytest

from models.data_models import Rectangle, TextRegion
from services.message_parser import MessageParser, ParseOptions
from services.message_tracker import FrameMessageTracker
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def frame(texts, positions):
    return [message(t, original_region=Rectangle(20, y, 120, 24))
            for t, y in zip(texts, positions)]


@pytest.mark.parametrize("direction", ["up", "down"])
def test_overlap_preserves_multiplicity(direction):
    tracker = FrameMessageTracker(direction, "synthetic-chat")
    if direction == "down":
        first = frame(["起点", "收到", "收到", "结束"], [20, 120, 220, 320])
        second = frame(["收到", "收到", "结束", "新内容"], [20, 120, 220, 320])
    else:
        first = frame(["收到", "收到", "结束"], [20, 120, 220])
        second = frame(["新内容", "收到", "收到", "结束"], [20, 120, 220, 320])
    original = tracker.assign(first, "frame-one")
    fresh = tracker.assign(second, "frame-two")
    assert [m.content for m in fresh] == ["新内容"]
    assert len({m.stable_key() for m in original + second}) == len(first) + 1
    assert len({m.stable_key() for m in first if m.content == "收到"}) == 2


def test_identical_frame_keeps_two_identical_bubbles():
    tracker = FrameMessageTracker()
    first = frame(["收到", "收到"], [20, 120])
    tracker.assign(first, "exact-pixel-hash")
    second = frame(["收到", "收到"], [20, 120])
    assert tracker.assign(second, "exact-pixel-hash") == []
    assert [m.stable_key() for m in first] == [m.stable_key() for m in second]
    assert first[0].stable_key() != first[1].stable_key()


@pytest.mark.parametrize("positions", [[20, 120], [120, 220]])
def test_repeated_only_frames_are_ambiguous(positions):
    tracker = FrameMessageTracker("up")
    tracker.assign(frame(["收到", "收到"], [20, 120]), "one")
    assert len(tracker.assign(frame(["收到", "收到"], positions), "two")) == 2


def test_no_geometry_or_inconsistent_motion_does_not_delete():
    tracker = FrameMessageTracker("down")
    tracker.assign(frame(["a", "b", "c"], [20, 120, 220]), "one")
    assert len(tracker.assign(frame(["b", "c"], [20, 200]), "two")) == 2
    assert len(tracker.assign([message("b"), message("c")], "three")) == 2


def test_conversations_and_missing_ids_do_not_collide():
    a, b = message(mid="same-id", conversation_id="chat-a"), message(mid="same-id", conversation_id="chat-b")
    assert a.stable_key() != b.stable_key()
    a.id = b.id = ""
    a.conversation_id = b.conversation_id = ""
    assert a.stable_key() != b.stable_key()
    assert deepcopy(a).stable_key() == a.stable_key()


def test_known_different_message_times_do_not_match():
    tracker = FrameMessageTracker("down")
    first = frame(["a", "b", "c"], [20, 120, 220])
    second = frame(["b", "c"], [20, 120])
    for m in first:
        m.message_time = datetime(2026, 1, 1, 10)
    for m in second:
        m.message_time = datetime(2026, 1, 1, 11)
    tracker.assign(first, "one")
    assert len(tracker.assign(second, "two")) == 2


def test_real_parser_frames_link_without_content_only_dedup():
    parser = MessageParser(ParseOptions(left_right_split_x=500))
    regions = [TextRegion(t, Rectangle(20, y, 120, 24), .99)
               for t, y in zip(["收到", "收到", "下一条"], [20, 120, 220])]
    tracker = FrameMessageTracker("down")
    a = parser.parse(regions)
    b = parser.parse([replace(r, bounding_box=replace(r.bounding_box)) for r in regions])
    assert len(a) == 3
    assert len(tracker.assign(a, "same-frame")) == 3
    assert tracker.assign(b, "same-frame") == []


def test_repeated_pattern_with_multiple_possible_offsets_is_retained():
    tracker = FrameMessageTracker("down")
    tracker.assign(frame(["a", "b", "a", "b"], [120, 220, 320, 420]), "one")
    # Either a 100px or 300px move could explain the identical pattern.
    assert len(tracker.assign(frame(["a", "b", "a", "b"], [20, 120, 220, 320]), "two")) == 4


def boxed(text, bounds, **kwargs):
    return message(text, original_region=Rectangle(*bounds) if bounds else None, **kwargs)


def test_measured_jitter_and_interrupted_overlap_reuses_identities():
    # Only numeric geometry comes from native acceptance; all text is synthetic.
    tracker = FrameMessageTracker("up", "jitter-fixture")
    first = [boxed("日期锚点甲", (241, 47, 107, 19)),
             boxed("中间识别内容变化", (430, 400, 100, 29)),
             boxed("收到", (55, 485, 32, 15)), boxed("无框页脚", None)]
    tracker.assign(first, "first")
    second = [boxed("新发现的较早消息", (54, 201, 170, 28)),
              boxed("日期锚点甲", (237, 266, 107, 22)),
              boxed("中间识别结果改变", (417, 629, 98, 26)),
              boxed("收到", (45, 700, 37, 21)),
              boxed("新识别的一条", (47, 759, 211, 28))]
    fresh = tracker.assign(second, "second")
    assert [m.content for m in fresh] == ["新发现的较早消息", "中间识别结果改变", "新识别的一条"]
    assert second[1].stable_key() == first[0].stable_key()
    assert second[3].stable_key() == first[2].stable_key()


@pytest.mark.parametrize("direction", ["up", "down"])
def test_jitter_over_three_frames_and_checkpoint(direction):
    tracker = FrameMessageTracker(direction, "jitter-sequence")
    frames = [
        [boxed("锚点甲", (54, 201, 170, 28)), boxed("锚点乙", (242, 262, 101, 17))],
        [boxed("锚点甲", (57, 493, 168, 22)), boxed("锚点乙", (242, 554, 101, 17))],
        [boxed("锚点甲", (44, 826, 170, 27)), boxed("锚点乙", (232, 890, 102, 17))],
    ]
    if direction == "down":
        frames.reverse()
    tracker.assign(frames[0], "one")
    tracker = FrameMessageTracker.restore(tracker.snapshot())
    assert tracker.assign(frames[1], "two") == []
    assert tracker.assign(frames[2], "three") == []
    assert len({f[0].stable_key() for f in frames}) == 1


def test_small_ocr_edit_can_support_motion_but_keeps_its_own_identity():
    tracker = FrameMessageTracker("up")
    first = [boxed("唯一的精确文本", (54, 201, 170, 28)),
             boxed("synthetic anchor 123", (237, 266, 107, 22))]
    tracker.assign(first, "one")
    second = [boxed("唯一的精确文本", (57, 493, 168, 22)),
              boxed("synthetic anchor 12", (242, 554, 101, 17))]
    fresh = tracker.assign(second, "two")
    assert fresh == [second[1]]
    assert second[0].stable_key() == first[0].stable_key()
    assert second[1].stable_key() != first[1].stable_key()


def test_whitespace_jitter_matches_after_geometry_confirmation():
    tracker = FrameMessageTracker("up")
    first = [boxed("2026/12/01 10:30", (242, 445, 100, 14)),
             boxed("短句", (57, 493, 168, 22))]
    tracker.assign(first, "one")
    second = [boxed("2026/12/01\n10:30", (232, 781, 101, 14)),
              boxed("短句", (44, 826, 170, 27))]
    assert tracker.assign(second, "two") == []


@pytest.mark.parametrize("change", ["single", "sender", "direction", "geometry", "order", "fuzzy_only"])
def test_uncertain_jitter_alignment_preserves_observations(change):
    tracker = FrameMessageTracker("up")
    first = [boxed("synthetic anchor 123", (54, 201, 170, 28)),
             boxed("synthetic marker 456", (242, 262, 101, 17))]
    second = [boxed("synthetic anchor 123", (57, 493, 168, 22)),
              boxed("synthetic marker 456", (232, 554, 102, 17))]
    if change == "single":
        second.pop()
    elif change == "sender":
        second[1].sender = "另一个发送方"
    elif change == "direction":
        for m in second:
            m.original_region.y -= 600
    elif change == "geometry":
        second[1].original_region.width = 240
    elif change == "order":
        second.reverse()
    else:
        second[0].content = "synthetic anchor 124"
        second[1].content = "synthetic marker 457"
    # Use otherwise-consistent motion; each case removes one independent guarantee.
    if change not in {"direction", "order"} and len(second) == 2:
        second[1].original_region.y = 554
    tracker.assign(first, "one")
    assert tracker.assign(second, "two") == second


def test_legitimate_repeat_inside_confirmed_overlap_keeps_separate_identity():
    tracker = FrameMessageTracker("up")
    first = frame(["收到", "不同的锚点"], [220, 320])
    tracker.assign(first, "one")
    second = frame(["收到", "收到", "不同的锚点"], [20, 520, 620])
    assert tracker.assign(second, "two") == [second[0]]
    assert second[0].stable_key() != second[1].stable_key()


def test_multiple_offsets_remain_ambiguous_with_jitter():
    tracker = FrameMessageTracker("down")
    first = frame(["甲", "乙", "甲", "乙"], [120, 220, 320, 420])
    second = [boxed(t, (x, y, 120, h)) for t, x, y, h in
              [("甲", 24, 23, 26), ("乙", 17, 118, 22),
               ("甲", 25, 322, 25), ("乙", 18, 420, 24)]]
    tracker.assign(first, "one")
    assert tracker.assign(second, "two") == second


def test_displacement_consensus_covers_measured_thirteen_pixel_spread():
    tracker = FrameMessageTracker('up')
    old = [boxed(t, bounds) for t, bounds in [
        ('甲一', (429, 30, 44, 22)), ('乙二', (422, 51, 58, 22)),
        ('丙三', (222, 86, 96, 64)), ('丁四', (53, 358, 378, 99)),
        ('戊五', (228, 493, 70, 17))]]
    new = [boxed(t, bounds) for t, bounds in [
        ('甲一', (438, 308, 41, 23)), ('乙二', (428, 331, 59, 22)),
        ('丙三', (222, 367, 99, 68)), ('丁四', (54, 649, 379, 100)),
        ('戊五', (230, 780, 68, 17))]]
    tracker.assign(old, 'one')
    assert tracker.assign(new, 'two') == []


@pytest.mark.parametrize('reverse', [False, True])
def test_clipped_top_requires_two_exact_anchors_and_visible_edge_agreement(reverse):
    first = [boxed('合成的多行消息完整内容', (57, 5, 153, 89)),
             boxed('独立锚点甲', (228, 245, 82, 22)),
             boxed('独立锚点乙', (52, 293, 143, 25))]
    second = [boxed('合成的多行消息完整内容', (55, 252, 227, 145)),
              boxed('独立锚点甲', (246, 563, 86, 18)),
              boxed('独立锚点乙', (56, 615, 151, 21))]
    if reverse:
        first, second = second, first
    tracker = FrameMessageTracker('down' if reverse else 'up')
    tracker.assign(first, 'one', frame_size=(560, 876))
    tracker = FrameMessageTracker.restore(tracker.snapshot())
    assert tracker.assign(second, 'two', frame_size=(560, 876)) == []


@pytest.mark.parametrize('case', ['no_viewport', 'one_anchor', 'not_at_edge', 'wrong_visible_edge', 'time_conflict'])
def test_uncertain_clipped_message_is_retained(case):
    first = [boxed('合成的多行消息完整内容', (57, 5, 153, 89)),
             boxed('独立锚点甲', (228, 245, 82, 22)),
             boxed('独立锚点乙', (52, 293, 143, 25))]
    second = [boxed('合成的多行消息完整内容', (55, 252, 227, 145)),
              boxed('独立锚点甲', (246, 563, 86, 18)),
              boxed('独立锚点乙', (56, 615, 151, 21))]
    size = None if case == 'no_viewport' else (560, 876)
    if case == 'one_anchor':
        first.pop()
        second.pop()
    elif case == 'not_at_edge':
        first[0].original_region.y = 40
    elif case == 'wrong_visible_edge':
        second[0].original_region.height += 60
    elif case == 'time_conflict':
        first[0].message_time = datetime(2026, 1, 1, 10)
        second[0].message_time = datetime(2026, 1, 1, 11)
    tracker = FrameMessageTracker('up')
    tracker.assign(first, 'one', frame_size=size)
    assert second[0] in tracker.assign(second, 'two', frame_size=size)


def test_clipped_bottom_matches_only_after_confirmed_motion():
    first = [boxed('独立锚点甲', (228, 245, 82, 22)),
             boxed('独立锚点乙', (52, 293, 143, 25)),
             boxed('合成的底部多行完整消息', (55, 500, 227, 145))]
    second = [boxed('独立锚点甲', (246, 563, 86, 18)),
              boxed('独立锚点乙', (56, 615, 151, 21)),
              boxed('合成的底部多行完整消息', (57, 820, 153, 56))]
    tracker = FrameMessageTracker('up')
    tracker.assign(first, 'one', frame_size=(560, 876))
    assert tracker.assign(second, 'two', frame_size=(560, 876)) == []


@pytest.mark.parametrize('gap', ['missing', 'changed_ocr'])
@pytest.mark.parametrize('missing_frames', [1, 2])
def test_reappearing_text_bridges_bad_observations_and_restart(gap, missing_frames):
    tracker = FrameMessageTracker('up')
    first = frame(['锚点甲', '锚点乙', '短文本'], [20, 120, 220])
    tracker.assign(first, 'one', frame_size=(560, 876))
    second = frame(['锚点甲', '锚点乙'], [220, 320])
    if gap == 'changed_ocr':
        second += frame(['短文木'], [420])
    tracker.assign(second, 'two', frame_size=(560, 876))
    if missing_frames == 2:
        tracker.assign(frame(['锚点甲', '锚点乙'], [320, 420]), 'gap', frame_size=(560, 876))
    tracker = FrameMessageTracker.restore(tracker.snapshot())
    extra = 100 if missing_frames == 2 else 0
    third = frame(['锚点甲', '锚点乙', '短文本'], [420 + extra, 520 + extra, 620 + extra])
    assert tracker.assign(third, 'three', frame_size=(560, 876)) == []
    assert third[-1].stable_key() == first[-1].stable_key()


@pytest.mark.parametrize('reason', ['motion_unknown', 'expired', 'different_position'])
def test_gap_recovery_does_not_merge_unproven_repeats(reason):
    tracker = FrameMessageTracker('up')
    first = frame(['锚点甲', '锚点乙', '合法重复'], [20, 120, 220])
    tracker.assign(first, 'one', frame_size=(560, 2000))
    tracker.assign(frame(['锚点甲', '锚点乙'], [220, 320]), 'two', frame_size=(560, 2000))
    y = 420
    if reason == 'motion_unknown':
        tracker.assign(frame(['无法对齐'], [20]), 'unknown', frame_size=(560, 2000))
    elif reason == 'expired':
        for i in range(3):
            tracker.assign(frame(['锚点甲', '锚点乙'], [y, y + 100]), f'gap-{i}', frame_size=(560, 2000))
            y += 200
    repeated_y = y + (500 if reason == 'different_position' else 200)
    third = frame(['锚点甲', '锚点乙', '合法重复'], [y, y + 100, repeated_y])
    assert third[-1] in tracker.assign(third, 'last', frame_size=(560, 2000))
    assert third[-1].stable_key() != first[-1].stable_key()


@pytest.mark.parametrize('hint', [None, -100, float('nan'), 900])
def test_missing_or_invalid_pixel_evidence_keeps_single_anchor(hint):
    tracker = FrameMessageTracker('up')
    tracker.assign(frame(['单一短句'], [20]), 'one', frame_size=(560, 876))
    second = frame(['单一短句'], [220])
    assert tracker.assign(second, 'two', frame_size=(560, 876), pixel_shift=hint) == second


def test_independent_pixel_evidence_links_single_anchor_without_global_text_dedup():
    tracker = FrameMessageTracker('up')
    old = frame(['单一短句'], [20])
    tracker.assign(old, 'one', frame_size=(560, 876))
    new = frame(['单一短句', '单一短句'], [50, 220])
    assert tracker.assign(new, 'two', frame_size=(560, 876), pixel_shift=200) == [new[0]]
    assert new[1].stable_key() == old[0].stable_key()
    assert new[0].stable_key() != new[1].stable_key()


def test_pixel_motion_handles_measured_ocr_container_resize_and_offset():
    tracker = FrameMessageTracker('up')
    first = [boxed('合成多行容器的完整消息', (44, 221, 120, 94)),
             boxed('独立锚点', (235, 349, 84, 19))]
    second = [boxed('合成多行容器的完整消息', (44, 549, 198, 149)),
              boxed('独立锚点', (236, 728, 85, 22))]
    tracker.assign(first, 'one', frame_size=(560, 876))
    assert tracker.assign(second, 'two', frame_size=(560, 876), pixel_shift=344) == []


def test_pixel_motion_does_not_choose_between_two_nearby_identical_replies():
    tracker = FrameMessageTracker('up')
    tracker.assign(frame(['同文短句'], [20]), 'one', frame_size=(560, 876))
    second = frame(['同文短句', '同文短句'], [210, 240])
    assert tracker.assign(second, 'two', frame_size=(560, 876), pixel_shift=200) == second
