from unittest.mock import Mock

import pytest
from PIL import Image

from models.data_models import Rectangle
from services.ocr_processor import OCRProcessor
from tests.test_p0_regressions import amount_image

pytestmark = pytest.mark.unit


@pytest.fixture
def processor():
    p = OCRProcessor()
    p.ocr_engine = Mock()
    # Return the v2 Paddle-compatible nested structure, without loading any model.
    p.ocr_engine.ocr.side_effect = lambda _: [[[[[0, 0], [10, 0], [10, 10], [0, 10]], ["synthetic text", .99]]]]
    return p


def test_full_cache_changes_digit_and_reuses_only_exact_image(processor, monkeypatch):
    monkeypatch.setenv("WECHATMSGG_ENABLE_FULL_PHASH", "1")
    p = processor
    a, b = amount_image(100), amount_image(101)
    first = p.process_image(a, preprocess=False)
    assert first.text == "synthetic text"
    first.text = "consumer mutation"
    assert p.process_image(a.copy(), preprocess=False).text == "synthetic text"
    p.process_image(b, preprocess=False)
    assert p.ocr_engine.ocr.call_count == 2


@pytest.mark.parametrize("attribute,value", [("confidence_threshold", .995), ("language", "en"),
                                          ("preprocess_max_side", 1024)])
def test_config_changes_invalidate_full_and_region_cache(processor, attribute, value):
    p = processor
    image = amount_image(100)
    old = p._cache_key(image, max_regions=50)
    p.process_image(image, preprocess=False)
    setattr(p.config, attribute, value)
    assert p._cache_key(image, max_regions=50) != old
    p.process_image(image, preprocess=False)
    assert p.ocr_engine.ocr.call_count == 2


def test_pixel_mode_size_engine_and_limit_are_part_of_identity(processor):
    p = processor
    a = Image.new("RGB", (10, 10), "white")
    key = p._cache_key(a, max_regions=50)
    assert p._cache_key(a.convert("L"), max_regions=50) != key
    assert p._cache_key(a.resize((5, 20)), max_regions=50) != key
    assert p._cache_key(a, max_regions=1) != key
    p.ocr_engine = object()
    assert p._cache_key(a, max_regions=50) != key


def test_region_cache_separates_frames_and_protects_mutable_boxes(processor, monkeypatch):
    p = processor
    monkeypatch.setattr(p.preprocessor, "detect_content_roi", lambda im: Rectangle(0, 0, *im.size))
    detect = Mock(return_value=[])
    monkeypatch.setattr(p.preprocessor, "detect_text_regions", detect)
    a, b = amount_image(100), amount_image(101)
    p.detect_and_process_regions(a)
    p.detect_and_process_regions(a.copy())
    assert detect.call_count == 1
    p.detect_and_process_regions(b)
    assert detect.call_count == 2
    p.detect_and_process_regions(b, max_regions=1)
    assert detect.call_count == 3


def test_cached_regions_are_not_modified_by_consumers(processor):
    from models.data_models import TextRegion, OCRResult
    p = processor
    image = amount_image(100)
    box = Rectangle(1, 2, 3, 4)
    p._region_results_cache[p._cache_key(image, max_regions=50)] = [
        (TextRegion("original", box, .99), OCRResult("original", .99, [box], 0))]
    result = p.detect_and_process_regions(image)
    result[0][0].bounding_box.x = 900
    assert p.detect_and_process_regions(image)[0][0].bounding_box.x == 1


def test_crop_cache_reuses_same_crop_but_invalidates_changed_text(processor, monkeypatch):
    p = processor
    monkeypatch.setattr(p.preprocessor, "detect_content_roi", lambda im: Rectangle(0, 0, *im.size))
    monkeypatch.setattr(p.preprocessor, "detect_text_regions", lambda im, **kw: [Rectangle(80, 80, 200, 80)])
    monkeypatch.setattr(p.preprocessor, "refine_crop", lambda im, **kw: Rectangle(0, 0, *im.size))
    monkeypatch.setattr(p.preprocessor, "preprocess_for_ocr", lambda im, **kw: im)
    a, b = amount_image(100), amount_image(101)
    assert p.detect_and_process_regions(a)
    same_crop = a.copy()
    same_crop.putpixel((0, 0), (0, 0, 0))  # Different frame, identical OCR crop.
    assert p.detect_and_process_regions(same_crop)
    assert p.ocr_engine.ocr.call_count == 1
    assert p.detect_and_process_regions(b)
    assert p.ocr_engine.ocr.call_count == 2
    p.config.confidence_threshold = .8
    assert p.detect_and_process_regions(b)
    assert p.ocr_engine.ocr.call_count == 3
