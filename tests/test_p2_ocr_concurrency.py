"""A shared predictor must not mix the state of concurrent input images."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from PIL import Image
from services.ocr_processor import OCRProcessor

pytestmark = pytest.mark.unit


class StatefulPredictor:
    def __init__(self):
        self.current = None
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def ocr(self, pixels, **kwargs):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak,self.active)
            self.current = str(int(pixels[0,0,0]))
        time.sleep(.025)
        text = self.current
        with self.lock:
            self.active -= 1
        return [[[[[0,0],[50,0],[50,20],[0,20]],[text,.99]]]]


class LazyPredictor(StatefulPredictor):
    def ocr(self, pixels, **kwargs):
        yield from super().ocr(pixels, **kwargs)


@pytest.mark.parametrize('factory', [StatefulPredictor, LazyPredictor])
def test_concurrent_regions_cannot_share_mutable_predictor_state(factory):
    p = OCRProcessor()
    p.ocr_engine = factory()
    def recognize(value):
        image = Image.new('RGB',(160,80),(value,value,value))
        return p.process_image(image,preprocess=False).text
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = [40,80,120,160]
        results = list(pool.map(recognize,values))
    assert results == [str(v) for v in values]
    assert p.ocr_engine.peak == 1


def test_full_and_region_ocr_share_the_same_predictor_guard():
    p = OCRProcessor()
    p.ocr_engine = StatefulPredictor()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(p.process_image,Image.new('RGB',(160,80),(40,40,40)),False)
        b = pool.submit(p.extract_text_regions,Image.new('RGB',(160,80),(80,80,80)),False)
        assert a.result().text == '40'
        assert b.result()[0].text == '80'
    assert p.ocr_engine.peak == 1
