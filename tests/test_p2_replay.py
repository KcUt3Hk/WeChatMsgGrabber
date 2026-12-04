"""Offline regression for the replay harness using production persistence."""
from unittest.mock import Mock
import pytest
from PIL import Image
from models.data_models import Rectangle, TextRegion
from services.ocr_processor import OCRProcessor
from tests.test_scan_identity_integration import desktop_modules

pytestmark = pytest.mark.unit


def test_replay_runs_capture_preprocessing_resume_control_and_all_exports(desktop_modules,tmp_path,monkeypatch):
    from scripts.p2_scan_benchmark import ReplayPipeline
    # Restore sys.modules after the dedicated headless harness has run.
    import sys
    for name in ('pyautogui','pygetwindow'):
        monkeypatch.setitem(sys.modules,name,sys.modules[name])
    engine = OCRProcessor()
    engine.ocr_engine = object()
    engine.detect_and_process_regions = Mock(return_value=[
        (TextRegion('OK',Rectangle(30,40,120,80),.45),None),
        (TextRegion('请发图片',Rectangle(30,240,160,90),.9),None)])
    pipe = ReplayPipeline(tmp_path,privacy='full-local',engine=engine)
    pipe.scene('synthetic-regression','down')
    pipe.session.state['reference_time']='2026-01-01T23:59:59+08:00'
    image = Image.new('RGB',(500,500),'white')
    state = pipe.capture(image)
    assert pipe.scan.parser.reference_time.isoformat()=='2026-01-01T23:59:59+08:00'
    assert [m.message_type.value for m in state['messages']] == ['text','text']
    assert len(pipe.session.messages) == 2
    pipe.capture(image)
    assert len(pipe.session.messages) == 2
    pipe.resume()
    pipe.pause_resume()
    assert pipe.verify_exports() == 2
    assert not list((tmp_path/'images').glob('*.png'))
    assert engine.detect_and_process_regions.call_count == 2


def test_full_benchmark_preserves_previous_image_for_motion_evidence(desktop_modules,tmp_path,monkeypatch):
    import hashlib
    import json
    from scripts import p2_scan_benchmark as benchmark
    import services.frame_motion as motion
    import sys
    for name in ('pyautogui','pygetwindow'):
        monkeypatch.setitem(sys.modules,name,sys.modules[name])
    dataset = tmp_path/'fixtures'
    dataset.mkdir()
    frames = []
    expected = [{'id':str(i),'box':[30,y,120,24],'content':text,'message_type':'text',
                 'sender':'对方','privacy_excluded':False}
                for i,(text,y) in enumerate([('合成锚点甲',40),('合成锚点乙',240)])]
    for i in range(2):
        image = Image.new('RGB',(500,500),'white')
        image.putpixel((0,0),(i,0,0))
        path = dataset/f'{i}.png'
        image.save(path)
        frames.append(dict(image=path.name,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           frame_id=str(i),scene_id='one-scene',direction='down',split='dev',
                           scenario='overlap_down',messages=expected))
    (dataset/'manifest.json').write_text(json.dumps({'frames':frames}))
    engine = OCRProcessor()
    engine.ocr_engine = object()
    engine.detect_and_process_regions = Mock(side_effect=lambda im: [
        (TextRegion(g['content'],Rectangle(*g['box']),.99),None) for g in expected])
    original = benchmark.ReplayPipeline
    monkeypatch.setattr(benchmark,'ReplayPipeline',lambda output,privacy: original(output,privacy,engine))
    verifier = Mock(return_value=None)
    monkeypatch.setattr(motion,'verified_vertical_shift',verifier)
    result = benchmark.run_benchmark(tmp_path/'output','dev','full-local',dataset)
    assert verifier.call_count == 2
    assert verifier.call_args_list[0].args[0] is None
    assert verifier.call_args_list[1].args[0] is not None
    assert result['export_verified'] is True
