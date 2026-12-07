import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from models.config import AppConfig
from services.message_tracker import FrameMessageTracker
from services.scan_session import ScanSession
from tests.test_p0_regressions import message
from tests.test_scan_identity_integration import desktop_modules

pytestmark = pytest.mark.unit


def cli_environment(monkeypatch, desktop_modules, tmp_path):
    cli = importlib.import_module('cli.auto_wechat_scan')
    cfg = AppConfig(output_directory=str(tmp_path))
    monkeypatch.setattr(cli.ConfigManager, 'get_config', lambda _: cfg)
    monkeypatch.setattr(cli, 'setup_logging', Mock())
    controller = Mock()
    controller.scroll.get_window_height.return_value = 900
    controller.get_last_scroll_stats.return_value = {}
    monkeypatch.setattr(desktop_modules[0], 'MainController', lambda: controller)
    return cli, controller


def test_dry_run_does_not_create_message_media_checkpoint_or_log(monkeypatch, desktop_modules, tmp_path):
    cli, controller = cli_environment(monkeypatch, desktop_modules, tmp_path)
    controller.advanced_scan_chat_history.return_value = [message()]
    monkeypatch.setattr(sys, 'argv', ['scan', '--dry-run', '--output', str(tmp_path)])
    cli.main()
    assert list(tmp_path.iterdir()) == []
    assert controller.advanced_scan_chat_history.call_args.kwargs['save_media'] is False
    cli.setup_logging.assert_not_called()


def test_resume_final_snapshot_contains_all_committed_messages(monkeypatch, desktop_modules, tmp_path):
    cli, controller = cli_environment(monkeypatch, desktop_modules, tmp_path)
    phase = []
    def scan(**kwargs):
        session = kwargs['session']
        tracker = FrameMessageTracker.restore(session.state['tracker']) if session.state['tracker'] else FrameMessageTracker()
        rows = [message('first' if not phase else 'second')]
        tracker.assign(rows, 'same-view')
        session.commit(rows, tracker.snapshot(), {'fingerprint': 'same-view'}, {})
        session.stop_requested = not phase
        phase.append(1)
        return session.messages
    controller.advanced_scan_chat_history.side_effect = scan
    monkeypatch.setattr(sys, 'argv', ['scan', '--output', str(tmp_path), '--formats', 'json,csv'])
    cli.main()
    checkpoint = next(tmp_path.glob('.sessions/*/checkpoint.json'))
    assert ScanSession(checkpoint).state['status'] == 'stopped'
    monkeypatch.setattr(sys, 'argv', ['scan', '--resume', str(checkpoint)])
    cli.main()
    assert ScanSession(checkpoint).state['status'] == 'completed'
    latest = max(tmp_path.glob('auto_wechat_scan_*.json'), key=lambda p: p.stat().st_mtime_ns)
    assert [r['content'] for r in json.loads(latest.read_text())] == ['first', 'second']
    stream = next(tmp_path.glob('auto_wechat_scan_*.jsonl'))
    assert len(stream.read_text().splitlines()) == 2


def test_resume_rejects_different_parameters(monkeypatch, desktop_modules, tmp_path):
    cli, _ = cli_environment(monkeypatch, desktop_modules, tmp_path)
    monkeypatch.setattr(sys, 'argv', ['scan', '--resume', 'anything', '--direction', 'down'])
    with pytest.raises(ValueError, match='resume'):
        cli.main()


@pytest.fixture
def gui(monkeypatch, tmp_path):
    tk = types.ModuleType('tkinter')
    tk.Tk = tk.Toplevel = object
    tk.TclError = Exception
    tk.ttk = types.SimpleNamespace(Treeview=object)
    tk.filedialog, tk.messagebox = Mock(), Mock()
    monkeypatch.setitem(sys.modules, 'tkinter', tk)
    module = importlib.import_module('ui.simple_gui')
    instance = module.SimpleWechatGUI.__new__(module.SimpleWechatGUI)
    instance.scan_proc = Mock()
    instance.scan_proc.poll.return_value = None
    instance.root = Mock()
    instance.btn_start, instance.btn_stop, instance.btn_pause = Mock(), Mock(), Mock()
    instance.var_status, instance._append_log = Mock(), Mock()
    instance.paused, instance.pending_action = False, None
    instance.task_path = ScanSession.create(tmp_path, {}).path
    return instance


def test_pause_click_keeps_process_and_waits_for_ack(gui):
    gui.on_pause_resume()
    assert gui.pending_action == 'pause' and not gui.paused
    gui.on_pause_resume()  # Double click is ignored while awaiting acknowledgement.
    gui.scan_proc.terminate.assert_not_called()
    gui.scan_proc.kill.assert_not_called()
    state = json.loads(gui.task_path.read_text())
    state['status'] = 'paused'
    gui.task_path.write_text(json.dumps(state))
    gui._poll_task_status()
    assert gui.paused and gui.pending_action is None
    gui.on_pause_resume()
    assert gui.pending_action == 'resume'


def test_start_cannot_spawn_second_worker_and_stop_does_not_kill(gui):
    gui.on_start_scan()
    gui.on_stop_scan()
    assert gui.pending_action == 'stop'
    gui.scan_proc.terminate.assert_not_called()
    gui.scan_proc.kill.assert_not_called()


def test_window_close_waits_for_worker_to_flush(gui):
    gui._save_config_file = Mock()
    gui._on_close_window()
    gui.root.withdraw.assert_called_once()
    gui.root.destroy.assert_not_called()


def test_macos_preview_uses_window_capture_without_desktop_fallback(gui, monkeypatch):
    from services import capture_guard
    from models.data_models import Rectangle
    capture = Mock(side_effect=RuntimeError('not visible'))
    monkeypatch.setattr(capture_guard, 'capture_wechat_region', capture)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    with pytest.raises(RuntimeError, match='not visible'):
        gui._capture_region_for_preview(20, 40, 80, 60)
    capture.assert_called_once_with(Rectangle(20, 40, 80, 60), allow_background=True)


@pytest.mark.parametrize('image_scale', [1, 2])
def test_window_roi_uses_its_own_capture_scale(gui, monkeypatch, image_scale):
    from PIL import Image
    from models.data_models import Rectangle
    from ui.simple_gui import SimpleWechatGUI

    bounds = Rectangle(100, 100, 600, 500)
    controller = Mock()
    controller.locate_wechat_window.return_value = types.SimpleNamespace(position=bounds)
    monkeypatch.setitem(sys.modules, 'services.auto_scroll_controller',
                        types.SimpleNamespace(AutoScrollController=Mock(return_value=controller)))
    gui._normalize_rect_to_logical = Mock(return_value=bounds)
    gui._get_capture_scale_factors = Mock(return_value=(2, 2))
    gui._get_logical_screen_size = Mock(return_value=(2000, 1200))
    gui._capture_region_for_preview = Mock(return_value=Image.new(
        'RGB', (600 * image_scale, 500 * image_scale), 'white'))
    gui.preprocessor = types.SimpleNamespace(detect_chat_area_smart=Mock(return_value=Rectangle(
        80 * image_scale, 60 * image_scale, 400 * image_scale, 300 * image_scale)))
    gui._refine_chat_roi_excluding_headers = lambda image, roi: roi

    assert SimpleWechatGUI._smart_detect_chat_area_from_wechat_window(gui) == (180, 160, 400, 300)
    gui._get_capture_scale_factors.assert_not_called()
