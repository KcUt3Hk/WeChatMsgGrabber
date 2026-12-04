"""Independent data integrity and content-preserving layout regressions."""
import hashlib
import json
from pathlib import Path
import pytest
from models.data_models import Rectangle,TextRegion
from services.message_parser import MessageParser,ParseOptions

pytestmark=pytest.mark.unit


def test_frozen_quality_corpus_has_independent_scenes_and_observable_media():
    root=Path(__file__).resolve().parents[1]/'benchmarks/quality_v2'
    manifest=json.loads((root/'manifest.json').read_text());frames=manifest['frames']
    assert len(frames)==144 and sum(len(f['messages']) for f in frames)==720
    dev={f['scene_id'] for f in frames if f['split']=='dev'}
    hold={f['scene_id'] for f in frames if f['split']=='holdout'}
    assert dev.isdisjoint(hold)
    assert len([f for f in frames if f['split']=='holdout'])==72
    for f in frames:
        assert hashlib.sha256((root/f['image']).read_bytes()).hexdigest()==f['sha256']
    from PIL import Image
    frame=next(f for f in frames if f['scenario']=='media')
    im=Image.open(root/frame['image'])
    media=[g for g in frame['messages'] if g['message_type'] in ('image','sticker')]
    crops=[im.crop((g['box'][0],g['box'][1],g['box'][0]+g['box'][2],g['box'][1]+g['box'][3])) for g in media]
    assert crops[0].size!=crops[1].size
    assert len({hashlib.sha256(c.tobytes()).hexdigest() for c in crops})==2


@pytest.mark.parametrize('lines',[
    ['第一段正文','第二段正文','第三段正文'],
    ['Amount','100','Confirmed'],
    ['合成昵称只是正文','12:00','接着讨论'],
])
def test_multiline_text_is_not_invented_as_a_quote(lines):
    p=MessageParser(ParseOptions(left_right_split_x=500))
    result=p.parse([TextRegion('\n'.join(lines),Rectangle(20,50,300,100),.99)])
    assert len(result)==1
    assert result[0].content=='\n'.join(lines)
    assert result[0].quote_meta is None


def test_explicit_quote_preserves_reply_and_structures_original():
    result=MessageParser().parse([TextRegion('引用 合成昵称：参考内容\n本条回复保留',Rectangle(20,50,300,80),.99)])
    assert result[0].content=='本条回复保留'
    assert result[0].quote_meta.original_nickname=='合成昵称'
    assert result[0].quote_meta.quoted_text=='参考内容'


def test_horizontal_words_reassemble_without_merging_columns_or_vertical_lines():
    from services.ocr_layout import text_rows
    rows=text_rows([TextRegion('100',Rectangle(125,10,50,20),.9),
                    TextRegion('Amount',Rectangle(10,10,100,20),.99),
                    TextRegion('Next',Rectangle(10,60,100,20),.99),
                    TextRegion('Other',Rectangle(500,10,100,20),.99)])
    assert [r.text for r in rows]==['Amount 100','Other','Next']
    assert rows[0].bounding_box==Rectangle(10,10,165,20)


def test_geometric_duplicate_removal_preserves_same_text_at_distinct_positions():
    from services.ocr_layout import unique_text_regions
    regions=[TextRegion('重复内容',Rectangle(20,20,120,24),.9),
             TextRegion('重复内容',Rectangle(22,21,120,24),.8),
             TextRegion('重复内容',Rectangle(20,120,120,24),.9),
             TextRegion('内容',Rectangle(80,20,60,24),.99)]
    kept=unique_text_regions(regions)
    assert len(kept)==2
    assert sorted(r.bounding_box.y for r in kept)==[20,120]


def test_process_result_preserves_word_geometry_and_line_order():
    from services.ocr_processor import OCRProcessor
    from PIL import Image
    from unittest.mock import Mock
    p=OCRProcessor();p.ocr_engine=Mock()
    p.ocr_engine.ocr.return_value=[[
        [[[125,10],[175,10],[175,30],[125,30]],['100',.99]],
        [[[10,60],[100,60],[100,80],[10,80]],['Next',.99]],
        [[[10,10],[110,10],[110,30],[10,30]],['Amount',.99]]]]
    result=p.process_image(Image.new('RGB',(400,200),'white'),preprocess=False)
    assert result.text=='Amount 100\nNext'
    assert len(result.text_regions)==3


def test_crop_padding_is_removed_from_word_geometry():
    from services.ocr_processor import OCRProcessor
    from PIL import Image
    from unittest.mock import Mock
    p=OCRProcessor();p.ocr_engine=Mock()
    # Crop is tall enough to avoid upsampling. Preprocessing adds 15px border.
    p.ocr_engine.ocr.return_value=[[[[[25,35],[125,35],[125,55],[25,55]],['sample',.99]]]]
    result=p.process_image(Image.new('RGB',(300,150),'white'),is_cropped_region=True)
    assert result.text_regions[0].bounding_box==Rectangle(10,20,100,20)


def test_context_reading_can_replace_overcropped_glyph_but_not_digit_conflict():
    from services.ocr_layout import unique_text_regions
    regions=[TextRegion('计划验收记录120',Rectangle(20,20,220,24),.95),
             TextRegion('己录',Rectangle(170,20,50,24),.9),
             TextRegion('100',Rectangle(20,100,70,24),.99),
             TextRegion('101',Rectangle(20,100,70,24),.99)]
    assert [r.text for r in unique_text_regions(regions)]==['计划验收记录120','100','101']


def test_distinct_crop_provenance_does_not_merge_adjacent_messages():
    regions=[TextRegion('第一条独立消息',Rectangle(20,20,200,24),.99,container_id='one'),
             TextRegion('第二条独立消息',Rectangle(20,70,200,24),.99,container_id='two')]
    assert len(MessageParser().parse(regions))==2


def test_candidate_merge_unifies_word_fragments_and_preserves_other_rows():
    from services.ocr_layout import merge_crop_candidates
    boxes=merge_crop_candidates([Rectangle(10,10,100,25),Rectangle(100,10,120,25),
                                Rectangle(10,100,100,25),Rectangle(500,10,100,25)])
    assert boxes==[Rectangle(10,10,210,25),Rectangle(500,10,100,25),Rectangle(10,100,100,25)]


def test_scaled_line_gap_preserves_large_font_multiline_body():
    regions=[TextRegion('第一行',Rectangle(20,20,200,36),.99,container_id='a'),
             TextRegion('第二行',Rectangle(20,76,200,36),.99,container_id='a')]
    result=MessageParser().parse(regions)
    assert len(result)==1 and result[0].content=='第一行\n第二行'


def test_desktop_ocr_disables_document_geometry_transforms(monkeypatch):
    import sys,types
    from unittest.mock import Mock
    import services.ocr_processor as module
    seen={}
    class V3:
        def __init__(self,lang=None,ocr_version=None,use_doc_orientation_classify=None,
                     use_doc_unwarping=None,use_textline_orientation=None,**kwargs):
            seen.update(orientation=use_doc_orientation_classify,unwarp=use_doc_unwarping,
                        textline=use_textline_orientation)
    monkeypatch.setitem(sys.modules,'paddle',types.SimpleNamespace(device=types.SimpleNamespace(set_device=Mock())))
    monkeypatch.setattr(module,'PaddleOCR',V3)
    p=module.OCRProcessor()
    assert p.initialize_engine()
    assert seen==dict(orientation=False,unwarp=False,textline=p.config.use_angle_cls)


def test_visible_bubbles_separate_close_messages_and_group_indented_lines():
    from PIL import Image,ImageDraw
    from services.ocr_layout import text_containers,bind_text_containers
    im=Image.new('RGB',(600,400),'#ededed');draw=ImageDraw.Draw(im)
    draw.rounded_rectangle((20,30,280,140),radius=8,fill='white')
    draw.rounded_rectangle((20,150,280,210),radius=8,fill='white')
    regions=[TextRegion('首行正文',Rectangle(40,50,130,26),.99),
             TextRegion('缩进下一行',Rectangle(100,100,150,26),.99),
             TextRegion('独立消息',Rectangle(40,166,150,26),.99)]
    bound=bind_text_containers(regions,text_containers(im))
    result=MessageParser().parse(bound)
    assert len(result)==2
    assert result[0].content=='首行正文\n缩进下一行'
    assert result[0].original_region==Rectangle(20,30,261,111)
    assert result[1].content=='独立消息'
