"""Privacy stays conservative for text, with evidence-based media exceptions."""
import json
from pathlib import Path
import numpy as np
import pytest
from PIL import Image,ImageDraw
from services.image_preprocessor import ImagePreprocessor

pytestmark=pytest.mark.unit


def scene(seed=0):
    im=Image.new('RGB',(760,420),'#eeeeee');d=ImageDraw.Draw(im)
    x,y,w,h=45,55,310,150
    for row in range(h):
        d.line((x,y+row,x+w,y+row),fill=(35+row*100//h,90+row*90//h,185-row*125//h))
    d.polygon([(x,y+h),(x+110,y+20+seed%13),(x+220,y+h)],fill=(45,65,58))
    d.ellipse((x+225,y+15,x+270,y+60),fill=(250,215,70))
    d.rounded_rectangle((425,60,710,190),radius=12,fill=(176,240,167))
    d.text((450,90),'own message: keep private',fill='black')
    return im,(x,y,x+w+1,y+h+1),(430,70,700,180)


@pytest.mark.parametrize('seed',range(6))
def test_irregular_green_in_bounded_image_is_preserved_while_text_is_masked(seed):
    im,photo,own=scene(seed);p=ImagePreprocessor();result=p.apply_privacy_protection(im)
    assert np.array_equal(np.array(result.crop(photo)),np.array(im.crop(photo)))
    assert np.all(np.array(result.crop(own))==224)


@pytest.mark.parametrize('color',[(176,240,167),(200,245,200),(40,110,55)])
@pytest.mark.parametrize('ink',['black','white'])
def test_green_text_inside_a_picture_is_never_exempted(color,ink):
    im,photo,own=scene();d=ImageDraw.Draw(im)
    d.rounded_rectangle((80,75,300,150),radius=10,fill=color)
    d.text((100,100),'private',fill=ink)
    result=ImagePreprocessor().apply_privacy_protection(im)
    assert np.all(np.array(result)[85:140,90:290]==224)


@pytest.mark.parametrize('color',[(176,240,167),(40,110,55)])
def test_ambiguous_solid_green_media_remains_protected(color):
    im=Image.new('RGB',(400,200),'#eeeeee')
    ImageDraw.Draw(im).rectangle((40,40,300,150),fill=color)
    result=ImagePreprocessor().apply_privacy_protection(im)
    assert np.all(np.array(result)[45:145,45:295]==224)


def test_frozen_dev_photo_no_longer_overlaps_a_protected_region():
    root=Path(__file__).resolve().parents[1]/'benchmarks/quality_v2'
    frame=next(f for f in json.loads((root/'manifest.json').read_text())['frames'] if f['scene_id']=='media-0')
    im=Image.open(root/frame['image']).convert('RGB');boxes=ImagePreprocessor().privacy_regions(im)
    for g in frame['messages']:
        if g['message_type']=='image':
            x,y,w,h=g['box']
            assert not any(x<r.x+r.width and x+w>r.x and y<r.y+r.height and y+h>r.y for r in boxes)


@pytest.mark.parametrize('ink',['black','white'])
def test_even_a_thin_glyph_in_an_irregular_green_shape_remains_private(ink):
    im,photo,_=scene();d=ImageDraw.Draw(im)
    d.polygon([(80,80),(190,80),(190,125),(260,125),(260,175),(80,175)],fill=(176,240,167))
    d.line((110,100,110,111),fill=ink,width=1)
    result=ImagePreprocessor().apply_privacy_protection(im)
    assert np.all(np.array(result)[95:120,100:125]==224)


def test_cropped_green_candidate_is_never_exempted():
    im,_,_=scene();im=im.crop((300,150,740,350))
    boxes=ImagePreprocessor().privacy_regions(im)
    assert any(b.x==0 for b in boxes)


def test_sender_uses_frame_width_when_protection_removes_the_right_column():
    from models.data_models import TextRegion,Rectangle
    from services.message_parser import MessageParser
    rows=[TextRegion('较长的对方消息',Rectangle(10,30,270,24),.99)]
    assert MessageParser().parse(rows,frame_width=490)[0].sender=='对方'


def test_explicit_sender_split_still_takes_precedence_and_resize_is_per_call():
    from models.data_models import TextRegion,Rectangle
    from services.message_parser import MessageParser,ParseOptions
    rows=[TextRegion('合成消息',Rectangle(110,30,100,24),.99)]
    p=MessageParser()
    assert p.parse(rows,frame_width=500)[0].sender=='对方'
    assert p.parse(rows,frame_width=240)[0].sender=='我'
    assert MessageParser(ParseOptions(left_right_split_x=100)).parse(rows,frame_width=500)[0].sender=='我'
