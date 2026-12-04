from unittest.mock import Mock
import pytest
from PIL import Image
from models.data_models import Rectangle,TextRegion
from services.ocr_processor import OCRProcessor
from services.message_parser import MessageParser
from tests.test_scan_identity_integration import desktop_modules

pytestmark=pytest.mark.unit


def build(desktop_modules,monkeypatch,callback):
    _,advanced=desktop_modules
    s=advanced.AdvancedScrollController(enable_watchdog=False,on_state_captured=callback)
    s.privacy_mode='full-local';s.save_media=False
    s.capture_current_view=lambda:Image.new('RGB',(240,180),'white')
    s.set_override_chat_area(Rectangle(0,0,240,180))
    s.optimize_screenshot_quality=lambda im:im;s.pre.preprocess_for_ocr=lambda im:im
    s.ocr=OCRProcessor();s.ocr.ocr_engine=object()
    s.ocr.detect_and_process_regions=lambda im:[(TextRegion('固定合成内容',Rectangle(10,20,120,24),.99),None)]
    s.parser=MessageParser();s._locate_initial_position=lambda:True
    s.ensure_window_ready=lambda **kw:True;s._heartbeat_log=lambda i:None
    s._execute_progressive_scroll=Mock(return_value=True)
    s._check_stop_conditions=lambda *args:False;s._compare_content=lambda *args:False
    monkeypatch.setattr(advanced.time,'sleep',lambda _:None)
    monkeypatch.setattr(advanced.random,'random',lambda:1)
    return s


def test_streaming_captures_keep_bounded_state_and_full_statistics(desktop_modules,monkeypatch):
    received=[]
    scan=build(desktop_modules,monkeypatch,lambda state:received.append(state['scroll_count']))
    results=scan.progressive_scroll(max_scrolls=300,stop_at_edges=False)
    assert received==list(range(1,301))
    assert len(scan.scroll_history)==len(results)==32
    assert sum(s['screenshot'] is not None for s in results)==3
    assert scan.get_scroll_statistics()['total_scrolls']==300
    assert scan.get_scroll_statistics()['total_messages']==300
    assert scan.get_scroll_statistics()['history_count']==32
    assert all(r['scroll_count']>=269 for r in results)


def test_legacy_collectors_still_receive_all_frames_and_the_stopping_frame(desktop_modules,monkeypatch):
    scan=build(desktop_modules,monkeypatch,None)
    scan._check_stop_conditions=lambda state,*args:state['scroll_count']==45
    result=scan.progressive_scroll(max_scrolls=100)
    assert len(result)==45
    assert result[-1]['scroll_count']==45
    assert scan._execute_progressive_scroll.call_count==44
    assert len(scan.scroll_history)==32
    assert sum(s['screenshot'] is not None for s in result)==3
    scan.reset_scroll_state()
    assert not scan.scroll_history and not scan._image_history
    assert scan.get_scroll_statistics()=={}


def test_actual_capture_uses_unenhanced_pixels_for_bubble_geometry(desktop_modules,monkeypatch):
    from PIL import ImageDraw
    scan=build(desktop_modules,monkeypatch,None)
    source=Image.new('RGB',(600,400),'#ededed')
    ImageDraw.Draw(source).rounded_rectangle((20,30,280,140),radius=8,fill='white')
    scan.capture_current_view=lambda:source.copy()
    scan.set_override_chat_area(Rectangle(0,0,600,400))
    scan.optimize_screenshot_quality=lambda im:Image.new('RGB',im.size,'white')
    scan.ocr.detect_and_process_regions=lambda im:[
        (TextRegion('Amount',Rectangle(40,50,100,26),.99),None),
        (TextRegion('100',Rectangle(155,50,50,26),.99),None),
        (TextRegion('第二行',Rectangle(40,90,150,26),.99),None)]
    state=scan._capture_scroll_state(1)
    assert len(state['messages'])==1
    assert state['messages'][0].content=='Amount 100\n第二行'
    assert state['messages'][0].original_region==Rectangle(20,30,261,111)


def test_controller_and_canonical_session_do_not_double_append(desktop_modules,monkeypatch,tmp_path):
    import logging
    from services.scan_session import ScanSession
    main,advanced=desktop_modules
    session=ScanSession.create(tmp_path,{})
    def replay(self,**kwargs):
        self.capture_current_view=lambda:Image.new('RGB',(240,180),'white')
        self.optimize_screenshot_quality=lambda im:im
        self.pre.preprocess_for_ocr=lambda im:im
        for i in range(3):self._capture_scroll_state(i+1)
        return []
    monkeypatch.setattr(advanced.AdvancedScrollController,'progressive_scroll',replay)
    c=main.MainController.__new__(main.MainController)
    c.logger=logging.getLogger('canonical-memory-test');c.scroll=Mock()
    c.scroll.has_chat_area_override.return_value=True
    c.scroll.get_chat_area_bounds.return_value=Rectangle(0,0,240,180)
    c.ocr=OCRProcessor();c.ocr.ocr_engine=object()
    c.ocr.detect_and_process_regions=lambda im:[(TextRegion('合成内容',Rectangle(10,30,120,24),.99),None)]
    c.parser=MessageParser();c._fill_message_times=Mock()
    result=c.advanced_scan_chat_history(session=session,save_media=False,privacy_mode='full-local')
    assert result is session.messages
    assert len(result)==len(ScanSession(session.path).messages)==1
    assert session.state['frames']==3
