import pytest

from models.data_models import Rectangle
from scripts.live_wechat_acceptance import review_repeat_candidates, summarize_overlap
from services.message_codec import message_record
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def record(y):
    return message_record(message('同一短句', original_region=Rectangle(50, y, 100, 20)), internal=True)


def test_distinct_co_visible_replies_are_valid_repeats():
    a, b = record(10), record(110)
    frames = [{'tracker': {'previous': [a, b]}}]
    assert review_repeat_candidates([a, b], frames) == {
        'exported_repeat_candidates': 1, 'co_visible_distinct_groups': 1, 'unresolved_repeat_groups': 0}


@pytest.mark.parametrize('overlapping_boxes', [False, True])
def test_key_uniqueness_does_not_prove_semantic_dedup(overlapping_boxes):
    a, b = record(10), record(10 if overlapping_boxes else 110)
    frames = ([{'tracker': {'previous': [a, b]}}] if overlapping_boxes
              else [{'tracker': {'previous': [a]}}, {'tracker': {'previous': [b]}}])
    result = review_repeat_candidates([a, b], frames)
    assert result['co_visible_distinct_groups'] == 0
    assert result['unresolved_repeat_groups'] == 1


@pytest.mark.parametrize('stable,verified,expected', [(True, False, (0, 1)),
                                                   (False, False, (0, 0)),
                                                   (False, True, (1, 0))])
def test_animation_is_not_counted_as_verified_scroll(stable, verified, expected):
    a = record(10)
    v1 = {'fingerprint': 'a', 'bounds': [0, 0, 500, 600], 'title': 'synthetic'}
    v2 = dict(v1, fingerprint='b')
    if stable:
        v1['stable_media'] = v2['stable_media'] = {'version': 1, 'fingerprint': 'same',
                                                  'size': [500, 600], 'boxes': [[20, 20, 50, 50]]}
    frames = [{'frame': 1, 'view': v1, 'tracker': {'previous': [a]},
               'counts': {'verified_motion_frames': 0}},
              {'frame': 2, 'view': v2, 'tracker': {'previous': [a]},
               'counts': {'verified_motion_frames': int(verified)}}]
    result = summarize_overlap([a], frames)
    assert (result['moving_linked_observations'], result['same_view_linked_observations']) == expected
