"""Synthetic regressions for ordinary text falsely classified as media."""
from unittest.mock import Mock
import pytest
from PIL import Image, ImageDraw, ImageFont
from models.data_models import Rectangle, TextRegion, MessageType, OCRResult
from services.message_parser import MessageParser
from services.ocr_processor import OCRProcessor
from services.image_preprocessor import ImagePreprocessor
from scripts.p2_scan_benchmark import spatial_pairs

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('text', ['收到', '好的', 'OK', '谢谢', '晚安', '哈哈哈', '嗯', '😄',
                                 '请发图片', '这个 image 文件', 'photo 100', 'img123',
                                 '???', '123:45', '语音方案已确认', 'audio sample', 'left side', '合约扫码详情'])
@pytest.mark.parametrize('height,confidence', [(24,.99),(80,.45),(320,.8)])
def test_text_content_size_and_confidence_never_establish_media(text,height,confidence):
    messages = MessageParser().parse([TextRegion(text, Rectangle(30,40,260,height),confidence)])
    assert len(messages) == 1
    assert messages[0].message_type == MessageType.TEXT
    assert messages[0].content == text


@pytest.mark.parametrize('kind', ['image','sticker'])
def test_explicit_media_evidence_survives_text_safety(kind):
    messages = MessageParser().parse([TextRegion('合成内容',Rectangle(30,40,180,100),.9,kind)])
    assert messages[0].message_type.value == kind


@pytest.mark.parametrize('text', ['OK','A','??','收到'])
def test_ocr_region_short_low_confidence_text_is_not_retyped(text, monkeypatch):
    p = OCRProcessor()
    p.ocr_engine = object()
    monkeypatch.setattr(p.preprocessor,'detect_content_roi',lambda im: Rectangle(0,0,*im.size))
    monkeypatch.setattr(p.preprocessor,'detect_text_regions',lambda im,**kw: [Rectangle(20,20,120,80)])
    monkeypatch.setattr(p,'process_image',lambda *a,**kw: OCRResult(text,.45,[],0))
    results = p.detect_and_process_regions(Image.new('RGB',(400,300),'white'))
    assert len(results) == 1
    assert results[0][0].text == text
    assert results[0][0].type == 'text'


def test_grayscale_region_detection_matches_rgb_and_does_not_swallow_gap_error(caplog):
    image = Image.new('RGB',(600,400),'#eeeeee')
    draw = ImageDraw.Draw(image)
    draw.rectangle((30,50,400,180),fill='white')
    draw.text((50,60),'First synthetic line',font=ImageFont.load_default(size=28),fill='black')
    draw.text((50,130),'Second synthetic line',font=ImageFont.load_default(size=28),fill='black')
    pre = ImagePreprocessor()
    rgb = pre.detect_text_regions(image,filter_text_bubbles=False)
    gray = pre.detect_text_regions(image.convert('L'),filter_text_bubbles=False)
    assert rgb and gray
    assert not any('Text region detection failed' in r.message for r in caplog.records)


def test_container_scoring_is_one_to_one_and_rejects_oversized_boxes():
    expected = [{'box':[10,10,100,20]}, {'box':[10,60,100,20]}]
    assert len(spatial_pairs(expected,[{'box':[5,5,120,80]}])) == 1
    assert spatial_pairs(expected,[{'box':[0,0,500,500]}]) == []


def test_empty_untyped_geometry_is_unknown():
    messages = MessageParser().parse([TextRegion('',Rectangle(20,40,180,120),.1)])
    assert messages[0].message_type == MessageType.UNKNOWN


def test_media_does_not_absorb_nearby_text():
    messages = MessageParser().parse([
        TextRegion('正常文本',Rectangle(20,20,180,24),.99),
        TextRegion('图片上的文字',Rectangle(20,75,180,100),.99,'image')])
    assert [m.message_type.value for m in messages] == ['text','image']
    assert messages[0].content == '正常文本'
