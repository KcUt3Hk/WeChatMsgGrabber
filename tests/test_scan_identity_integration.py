"""Exercise scanner wiring with synthetic frames and inert desktop modules."""
import importlib
import logging
import sys
import types
from unittest.mock import Mock

import pytest
from PIL import Image

from models.config import AppConfig, OutputConfig
from models.data_models import Rectangle, TextRegion
from services.config_manager import ConfigManager
from services.message_parser import MessageParser, ParseOptions
from services.ocr_processor import OCRProcessor
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


@pytest.fixture
def desktop_modules(monkeypatch):
    # These imports must never query a real desktop in offline tests.
    monkeypatch.setitem(sys.modules, "pyautogui", types.ModuleType("pyautogui"))
    monkeypatch.setitem(sys.modules, "pygetwindow", types.ModuleType("pygetwindow"))
    advanced = importlib.import_module("services.advanced_scroll_controller")
    main = importlib.import_module("controllers.main_controller")
    return main, advanced


def test_app_config_uses_conservative_default():
    assert AppConfig().output.aggressive_dedup is False
    assert ConfigManager()._create_config_from_dict({}).output.aggressive_dedup is False
    assert ConfigManager()._create_config_from_dict({"output": {"aggressive_dedup": True}}).output.aggressive_dedup is True


def test_advanced_scan_assigns_identity_before_aggregation_and_export(desktop_modules, monkeypatch):
    main, advanced = desktop_modules
    p = OCRProcessor()
    p.ocr_engine = object()
    regions = [TextRegion(t, Rectangle(20, y, 120, 24), .99)
               for t, y in zip(["收到", "收到", "下一条"], [20, 120, 220])]
    p.detect_and_process_regions = Mock(return_value=[(r, None) for r in regions])
    image = Image.new("RGB", (500, 400), "white")

    def synthetic_scroll(self, **kwargs):
        self.capture_current_view = Mock(return_value=image)
        self.optimize_screenshot_quality = lambda im: im
        self.pre.preprocess_for_ocr = lambda im: im
        self._save_image_messages = Mock()
        self._capture_scroll_state(1)
        self._capture_scroll_state(2)
        return []

    monkeypatch.setattr(advanced.AdvancedScrollController, "progressive_scroll", synthetic_scroll)
    controller = main.MainController.__new__(main.MainController)
    controller.logger = logging.getLogger("synthetic-scan")
    controller.scroll = Mock()
    controller.scroll.has_chat_area_override.return_value = True
    controller.scroll.get_chat_area_bounds.return_value = Rectangle(0, 0, 500, 400)
    controller.ocr = p
    controller.parser = MessageParser(ParseOptions(left_right_split_x=400))
    controller._save_image_messages = Mock()
    controller._fill_message_times = Mock()
    batches = []
    result = controller.advanced_scan_chat_history(on_batch_parsed=lambda batch: batches.extend(batch))
    assert [m.content for m in result] == ["收到", "收到", "下一条"]
    assert len(batches) == 3
    assert len({m.stable_key() for m in result}) == 3


def test_controller_propagates_export_error(desktop_modules, monkeypatch, tmp_path):
    main, _ = desktop_modules
    controller = main.MainController.__new__(main.MainController)
    controller.logger = logging.getLogger("synthetic-save")
    monkeypatch.setattr(main.StorageManager, "save_messages", Mock(side_effect=OSError("synthetic disk failure")))
    with pytest.raises(OSError):
        controller.run_and_save(messages=[message()], output_override=OutputConfig(directory=str(tmp_path)))


def test_merge_respects_exported_conversation_identity():
    from cli.merge_exports import _stable_key
    from services.storage_manager import StorageManager
    a, b = message(mid="same", conversation_id="chat-a"), message(mid="same", conversation_id="chat-b")
    # Serialize without constructing a storage directory.
    s = StorageManager.__new__(StorageManager)
    s.config = OutputConfig()
    assert _stable_key(s._message_to_dict(a)) != _stable_key(s._message_to_dict(b))
    legacy = {"sender": "我", "content": "收到", "timestamp": "2026-01-01T10:00:00"}
    assert _stable_key(legacy) != _stable_key(dict(legacy))


def test_basic_scanner_uses_frame_identity(desktop_modules, monkeypatch, tmp_path):
    main, _ = desktop_modules
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main.time, "sleep", lambda _: None)
    image = Image.new("RGB", (500, 400), "white")
    regions = [TextRegion(t, Rectangle(20, y, 120, 24), .99)
               for t, y in zip(["收到", "收到", "下一条"], [20, 120, 220])]
    controller = main.MainController.__new__(main.MainController)
    controller.logger = logging.getLogger("synthetic-basic")
    controller.scroll = Mock()
    controller.scroll.capture_current_view.return_value = image
    controller.scroll.optimize_screenshot_quality.side_effect = lambda im: im
    controller.scroll._compare_screenshots.return_value = False
    controller.scroll.scroll_delay = 0
    controller.scroll.scroll_speed = 2
    controller.ocr = OCRProcessor()
    controller.ocr.ocr_engine = object()
    controller.ocr.detect_and_process_regions = Mock(return_value=[(r, None) for r in regions])
    controller.pre = Mock()
    controller.pre.preprocess_for_ocr.side_effect = lambda im: im
    controller.parser = MessageParser(ParseOptions(left_right_split_x=400))
    controller._save_image_messages = Mock()
    result = controller.scan_chat_history(max_batches=2, direction="down")
    assert [m.content for m in result] == ["收到", "收到", "下一条"]


def test_moving_jitter_reaches_stream_and_final_export_once(desktop_modules, monkeypatch, tmp_path):
    """Parser -> tracker -> aggregator -> export, including a legitimate repeated reply."""
    import csv
    from services.message_codec import read_records
    from services.storage_manager import StorageManager
    main, advanced = desktop_modules
    first = [TextRegion('收到', Rectangle(54, 201, 170, 28), .99),
             TextRegion('另一条锚点', Rectangle(242, 262, 101, 17), .99)]
    second = [TextRegion('收到', Rectangle(50, 40, 170, 28), .99),
              TextRegion('收到', Rectangle(57, 493, 168, 22), .99),
              TextRegion('另一条锚点', Rectangle(232, 554, 102, 17), .99)]
    p = OCRProcessor()
    p.ocr_engine = object()
    p.detect_and_process_regions = Mock(side_effect=[[(r, None) for r in rows]
                                                   for rows in [first, second, second]])
    image1, image2 = Image.new('RGB', (560, 900), 'white'), Image.new('RGB', (560, 900), 'gray')

    def synthetic_scroll(self, **kwargs):
        self.capture_current_view = Mock(side_effect=[image1, image2, image2])
        self.optimize_screenshot_quality = lambda im: im
        self.pre.preprocess_for_ocr = lambda im: im
        self._save_image_messages = Mock()
        for i in range(3):
            self._capture_scroll_state(i)
        assert self.counts['dedup_removed'] == 5
        return []

    monkeypatch.setattr(advanced.AdvancedScrollController, 'progressive_scroll', synthetic_scroll)
    controller = main.MainController.__new__(main.MainController)
    controller.logger = logging.getLogger('synthetic-jitter-scan')
    controller.scroll = Mock()
    controller.scroll.has_chat_area_override.return_value = True
    controller.scroll.get_chat_area_bounds.return_value = Rectangle(0, 0, 560, 900)
    controller.ocr, controller.parser = p, MessageParser(ParseOptions(left_right_split_x=400))
    controller._save_image_messages = Mock()
    storage = StorageManager(OutputConfig(directory=str(tmp_path)))
    stream = tmp_path / 'stream.jsonl'
    result = controller.advanced_scan_chat_history(
        on_batch_parsed=lambda batch: storage.append_messages_to_file(batch, stream, 'jsonl'))
    paths = storage.save_messages_multiple(result, 'final', ['json', 'csv', 'txt', 'md'])
    rows = read_records(paths[0])
    assert rows == read_records(stream)
    assert [r['content'] for r in rows] == ['收到', '另一条锚点', '收到']
    assert len({r['dedup_key'] for r in rows}) == 3
    with paths[1].open(newline='') as f:
        assert len(list(csv.DictReader(f))) == 3
    assert paths[2].read_text().count('收到') == 2
    assert paths[3].read_text().count('收到') == 2
