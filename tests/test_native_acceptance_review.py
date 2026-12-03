import pytest

from models.data_models import Rectangle
from scripts.live_wechat_acceptance import review_repeat_candidates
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
