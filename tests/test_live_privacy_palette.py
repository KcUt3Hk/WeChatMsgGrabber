"""Use observed palette values only; never check real conversation pixels into git."""
import numpy as np
import pytest
from PIL import Image, ImageDraw
from services.image_preprocessor import ImagePreprocessor

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('color', [(176, 240, 167), (175, 240, 166), (200, 245, 200), (40, 110, 55)])
@pytest.mark.parametrize('mode', ['RGB', 'RGBA'])
def test_green_palette_masks_glyph_holes_and_matches_exclusion_boxes(color, mode):
    image = Image.new(mode, (400, 180), 'white')
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((50, 40, 330, 120), radius=12, fill=color)
    draw.text((80, 60), 'synthetic privacy text', fill='black')
    p = ImagePreprocessor()
    boxes = p.privacy_regions(image)
    assert len(boxes) == 1
    protected = np.array(p.apply_privacy_protection(image).convert('RGB'))
    b = boxes[0]
    assert np.all(protected[b.y:b.y+b.height, b.x:b.x+b.width] == 224)
    assert image.getpixel((50, 50)) != (224, 224, 224)


def test_gray_background_and_black_text_are_not_green_regions():
    image = Image.new('RGB', (400, 180), (240, 240, 240))
    ImageDraw.Draw(image).text((20, 30), 'retain incoming text', fill='black')
    assert ImagePreprocessor().privacy_regions(image) == []


@pytest.mark.parametrize('bundle', ['com.apple.finder', None, 'unrelated.app'])
def test_other_foreground_apps_are_rejected(bundle):
    from services.capture_guard import assert_wechat_bundle
    with pytest.raises(RuntimeError):
        assert_wechat_bundle(bundle)


def test_wechat_foreground_bundle_is_accepted():
    from services.capture_guard import assert_wechat_bundle
    assert_wechat_bundle('com.tencent.xinWeChat')


def test_macos_pixel_scroll_does_not_send_hundreds_of_lines(monkeypatch):
    import sys
    from unittest.mock import Mock
    from services.native_scroll import scroll_pixels
    native = Mock(kCGScrollEventUnitPixel=0, kCGHIDEventTap=0)
    monkeypatch.setitem(sys.modules, 'Quartz', native)
    backend = Mock()
    scroll_pixels(180, 500, 400, backend, platform='darwin')
    native.CGEventCreateScrollWheelEvent.assert_called_once_with(None, 0, 1, 180)
    backend.scroll.assert_not_called()
    backend.moveTo.assert_called_once_with(500, 400, duration=.1)
