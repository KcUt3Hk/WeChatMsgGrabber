import json
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from models.data_models import Rectangle, TextRegion
from services.message_parser import MessageParser, ParseOptions
from services.ocr_processor import OCRProcessor
from services.scan_session import ScanSession, ResumeMismatch
from tests.test_scan_identity_integration import desktop_modules

pytestmark = pytest.mark.unit


def scanner(desktop_modules, session, image):
    _, advanced = desktop_modules
    scan = advanced.AdvancedScrollController(enable_watchdog=False)
    scan.session, scan.save_media = session, False
    scan.privacy_mode = 'full-local'
    scan.set_override_chat_area(Rectangle(0, 0, 500, 400))
    scan.capture_current_view = Mock(return_value=image)
    scan.ensure_window_ready = Mock(return_value=True)
    scan.optimize_screenshot_quality = lambda im: im
    scan.pre.preprocess_for_ocr = lambda im: im
    scan._heartbeat_log = Mock()
    scan._save_image_messages = Mock()
    scan._execute_progressive_scroll = Mock(return_value=True)
    scan.ocr = OCRProcessor()
    scan.ocr.ocr_engine = object()
    scan.ocr.detect_and_process_regions = Mock(return_value=[(TextRegion('合成内容', Rectangle(20, 50, 120, 24), .99), None)])
    scan.parser = MessageParser(ParseOptions(left_right_split_x=300))
    def commit(state):
        seen = {m.stable_key() for m in session.messages}
        fresh = [m for m in state.get('messages', []) if m.stable_key() not in seen]
        session.commit(fresh, state['tracker'], state['view'], state['counts'])
        session.stop_requested = True
    scan.on_state_captured = commit
    return scan


def test_actual_scanner_restarts_at_saved_view_without_duplicate_or_extra_scroll(desktop_modules, tmp_path):
    image = Image.new('RGB', (500, 400), 'white')
    first = ScanSession.create(tmp_path, {})
    scan = scanner(desktop_modules, first, image)
    scan.progressive_scroll(max_scrolls=2)
    assert len(ScanSession(first.path).messages) == 1
    scan._execute_progressive_scroll.assert_not_called()
    scan._save_image_messages.assert_not_called()
    resumed = ScanSession(first.path)
    second = scanner(desktop_modules, resumed, image)
    second.progressive_scroll(max_scrolls=3)
    assert len(ScanSession(first.path).messages) == 1
    second._execute_progressive_scroll.assert_not_called()


def test_view_mismatch_is_checked_before_ocr_or_scroll(desktop_modules, tmp_path):
    first = ScanSession.create(tmp_path, {})
    scanner(desktop_modules, first, Image.new('RGB', (500, 400), 'white')).progressive_scroll(max_scrolls=2)
    saved = first.journal.read_bytes()
    scan = scanner(desktop_modules, ScanSession(first.path), Image.new('RGB', (500, 400), 'black'))
    with pytest.raises(ResumeMismatch):
        scan.progressive_scroll(max_scrolls=3)
    scan.ocr.detect_and_process_regions.assert_not_called()
    scan._execute_progressive_scroll.assert_not_called()
    assert first.journal.read_bytes() == saved


def test_privacy_default_excludes_protected_text_and_failure_never_uses_raw(desktop_modules, tmp_path):
    image = Image.new('RGB', (500, 400), 'white')
    ImageDraw.Draw(image).rectangle((10, 40, 200, 90), fill=(200, 245, 200))
    scan = scanner(desktop_modules, None, image)
    scan.privacy_mode = 'protect-self'
    scan.on_state_captured = None
    state = scan._capture_scroll_state(1)
    assert state['messages'] == []
    assert scan.counts['empty_ocr_frames'] == 0
    assert scan.counts['privacy_filtered_regions'] == 1
    scan.pre.apply_privacy_protection = Mock(side_effect=OSError('synthetic privacy failure'))
    with pytest.raises(OSError):
        scan._capture_scroll_state(2)
    scan.privacy_mode = 'typo'
    with pytest.raises(ValueError):
        scan._prepare_screenshot(image)


def test_failed_batch_commit_never_advances_to_scroll(desktop_modules, tmp_path):
    session = ScanSession.create(tmp_path, {})
    scan = scanner(desktop_modules, session, Image.new('RGB', (500, 400), 'white'))
    scan.on_state_captured = Mock(side_effect=OSError('synthetic disk full'))
    with pytest.raises(OSError):
        scan.progressive_scroll(max_scrolls=2)
    scan._execute_progressive_scroll.assert_not_called()
    assert ScanSession(session.path).messages == []


def test_actual_capture_links_single_anchor_with_independent_pixel_motion(desktop_modules):
    from tests.test_frame_motion import synthetic_page
    page = synthetic_page()
    before, after = page.crop((0, 300, 560, 1176)), page.crop((0, 50, 560, 926))
    scan = scanner(desktop_modules, None, before)
    scan.on_state_captured = None
    scan.capture_current_view = Mock(side_effect=[before, after])
    scan.ocr.detect_and_process_regions = Mock(side_effect=[
        [(TextRegion('合成独立短句', Rectangle(20, 100, 120, 24), .99), None)],
        [(TextRegion('合成独立短句', Rectangle(20, 50, 120, 24), .99), None),
         (TextRegion('合成独立短句', Rectangle(20, 350, 120, 24), .99), None)],
    ])
    first, second = scan._capture_scroll_state(1), scan._capture_scroll_state(2)
    assert second['messages'][1].stable_key() == first['messages'][0].stable_key()
    assert second['messages'][0].stable_key() != first['messages'][0].stable_key()
    assert scan.counts['verified_motion_frames'] == scan.counts['dedup_removed'] == 1
