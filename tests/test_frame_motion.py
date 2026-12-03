import random

import pytest
from PIL import Image, ImageDraw

from services.frame_motion import verified_vertical_shift

pytestmark = pytest.mark.unit


def synthetic_page(seed=7):
    rng = random.Random(seed)
    image = Image.new('RGB', (560, 1800), (240, 240, 240))
    draw = ImageDraw.Draw(image)
    for _ in range(500):
        x, y = rng.randrange(20, 530), rng.randrange(20, 1780)
        draw.rectangle((x, y, x + rng.randrange(3, 15), y + rng.randrange(3, 12)), fill=(40, 40, 40))
    return image


@pytest.mark.parametrize('direction,first,second,expected', [('up', 300, 50, 250), ('down', 50, 300, -250)])
def test_pixel_features_confirm_scroll_independently_of_ocr(direction, first, second, expected):
    image = synthetic_page()
    a = image.crop((0, first, 560, first + 876))
    b = image.crop((0, second, 560, second + 876))
    assert verified_vertical_shift(a, b, direction) == pytest.approx(expected, abs=2)


@pytest.mark.parametrize('case', ['stationary', 'unrelated', 'blank', 'wrong_direction', 'resized', 'small_patch'])
def test_insufficient_pixel_evidence_does_not_authorize_matching(case):
    image = synthetic_page()
    a, b = image.crop((0, 300, 560, 1176)), image.crop((0, 50, 560, 926))
    direction = 'up'
    if case == 'stationary':
        b = a.copy()
    elif case == 'unrelated':
        b = synthetic_page(81).crop((0, 50, 560, 926))
    elif case == 'blank':
        a, b = Image.new('RGB', (560, 876), 'white'), Image.new('RGB', (560, 876), 'white')
    elif case == 'wrong_direction':
        direction = 'down'
    elif case == 'resized':
        b = b.resize((500, 876))
    else:
        small = a.crop((0, 100, 100, 200))
        a, b = Image.new('RGB', (560, 876), 'white'), Image.new('RGB', (560, 876), 'white')
        a.paste(small, (10, 100))
        b.paste(small, (10, 350))
    assert verified_vertical_shift(a, b, direction) is None


def test_repeating_visual_pattern_cannot_choose_a_scroll_offset():
    tile = synthetic_page().crop((0, 0, 560, 150))
    page = Image.new('RGB', (560, 1800))
    for y in range(0, 1800, 150):
        page.paste(tile, (0, y))
    assert verified_vertical_shift(page.crop((0, 300, 560, 1176)),
                                   page.crop((0, 50, 560, 926)), 'up') is None
