"""Synthetic window stacks and bitmaps; no desktop or private chat fixtures."""
import io
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from models.data_models import Rectangle
from services import capture_guard as guard

pytestmark = pytest.mark.unit
AREA = Rectangle(20, 40, 80, 60)


def window(pid=1, number=10, layer=0, box=(0, 0, 200, 150), **extras):
    return dict(kCGWindowOwnerPID=pid, kCGWindowNumber=number, kCGWindowLayer=layer,
                kCGWindowBounds=dict(zip(('X', 'Y', 'Width', 'Height'), box)), **extras)


def bundle(pid):
    return 'com.tencent.xinWeChat' if pid == 1 else 'other.app'


def test_live_stack_rejects_other_app_even_if_workspace_focus_is_cached():
    with pytest.raises(RuntimeError, match='微信不在前台'):
        guard.select_visible_wechat([window(2), window()], bundle, AREA)


@pytest.mark.parametrize('stack', [[], [window(kCGWindowIsOnscreen=False)],
                                  [window(kCGWindowAlpha=0)]])
def test_invisible_wechat_is_not_accepted(stack):
    with pytest.raises(RuntimeError):
        guard.select_visible_wechat(stack, bundle, AREA)


def test_visible_wechat_and_nonoverlapping_menu_are_accepted():
    stack = [window(2, layer=25, box=(0, 0, 200, 20)), window()]
    assert guard.select_visible_wechat(stack, bundle, AREA)['kCGWindowNumber'] == 10


def test_preview_can_select_background_wechat_but_not_other_apps():
    stack = [window(2, number=22), window()]
    assert guard.select_visible_wechat(stack, bundle, AREA, allow_background=True)['kCGWindowNumber'] == 10
    with pytest.raises(RuntimeError):
        guard.select_visible_wechat([window(2)], bundle, AREA, allow_background=True)


def test_preview_ignores_wechat_tooltip_outside_requested_area():
    stack = [window(2, number=22), window(number=11, box=(0, 0, 30, 20)), window()]
    assert guard.select_visible_wechat(stack, bundle, AREA, allow_background=True)['kCGWindowNumber'] == 10
    with pytest.raises(RuntimeError):
        guard.select_visible_wechat(stack, bundle, AREA)


def test_overlay_covering_roi_is_rejected():
    with pytest.raises(RuntimeError, match='遮挡'):
        guard.select_visible_wechat([window(2, layer=25, box=(30, 45, 40, 20)), window()], bundle, AREA)


@pytest.mark.parametrize('opaque', [True, False])
def test_overlapping_window_requires_proven_transparency(opaque):
    stack = [window(2, layer=20), window()]
    if opaque:
        with pytest.raises(RuntimeError, match='遮挡'):
            guard.select_visible_wechat(stack, bundle, AREA, is_occluding=lambda *_: True)
    else:
        assert guard.select_visible_wechat(stack, bundle, AREA,
                                           is_occluding=lambda *_: False)['kCGWindowNumber'] == 10


@pytest.mark.parametrize('mode,alpha,blocks', [('RGBA', 0, False), ('RGBA', 1, True),
                                             ('RGBA', 255, True), ('RGB', 0, True)])
def test_native_occlusion_alpha_is_conservative(monkeypatch, mode, alpha, blocks):
    q = Mock(CGImageGetWidth=Mock(return_value=400), CGImageGetHeight=Mock(return_value=300))
    monkeypatch.setitem(sys.modules, 'Quartz', q)
    image = Image.new(mode, (160, 120), (0, 0, 0, alpha) if mode == 'RGBA' else (0, 0, 0))
    monkeypatch.setattr(guard, '_decode_native_image', lambda _: image)
    assert guard._window_occludes_area(window(), AREA) is blocks
    q.CGRectMake.assert_called_once_with(40, 80, 160, 120)


@pytest.mark.parametrize('failure', ['no_image', 'no_crop', 'decode_error'])
def test_unverifiable_overlay_blocks(monkeypatch, failure):
    q = Mock(CGImageGetWidth=Mock(return_value=400), CGImageGetHeight=Mock(return_value=300))
    if failure == 'no_image':
        q.CGWindowListCreateImage.return_value = None
    elif failure == 'no_crop':
        q.CGImageCreateWithImageInRect.return_value = None
    monkeypatch.setitem(sys.modules, 'Quartz', q)
    monkeypatch.setattr(guard, '_decode_native_image', Mock(side_effect=RuntimeError('unreadable')))
    assert guard._window_occludes_area(window(), AREA) is True


@pytest.mark.parametrize('area', [Rectangle(190, 40, 80, 60), Rectangle(-1, 40, 80, 60),
                                 Rectangle(20, 40, 0, 60)])
def test_stale_or_invalid_roi_is_rejected(area):
    with pytest.raises(RuntimeError, match='超出'):
        guard.select_visible_wechat([window()], bundle, area)


def setup_capture(monkeypatch, after=None, available=True):
    source = Image.new('RGB', (400, 300), 'red')
    for x in range(40, 200):
        for y in range(80, 200):
            source.putpixel((x, y), (0, 255, 0))
    buffer = io.BytesIO()
    source.save(buffer, format='PNG')
    rep = Mock()
    rep.representationUsingType_properties_.return_value = buffer.getvalue()
    appkit = Mock(NSBitmapImageFileTypePNG=4)
    appkit.NSBitmapImageRep.alloc.return_value.initWithCGImage_.return_value = rep
    quartz = SimpleNamespace(CGRectNull='null', kCGWindowListOptionIncludingWindow=8,
                             kCGWindowImageBoundsIgnoreFraming=1,
                             CGWindowListCreateImage=Mock(return_value=object() if available else None))
    monkeypatch.setitem(sys.modules, 'Quartz', quartz)
    monkeypatch.setitem(sys.modules, 'AppKit', appkit)
    monkeypatch.setitem(sys.modules, 'objc', SimpleNamespace(autorelease_pool=nullcontext))
    check = Mock(side_effect=[window(), after or window()])
    monkeypatch.setattr(guard, 'require_frontmost_wechat', check)
    return quartz, check


def test_capture_targets_single_window_and_maps_retina_crop(monkeypatch):
    quartz, check = setup_capture(monkeypatch)
    image = guard.capture_wechat_region(AREA)
    quartz.CGWindowListCreateImage.assert_called_once_with('null', 8, 10, 1)
    assert image.size == (80, 60)
    assert image.getpixel((40, 30)) == (0, 255, 0)
    assert check.call_count == 2


def test_capture_discards_window_change(monkeypatch):
    setup_capture(monkeypatch, after=window(number=11))
    with pytest.raises(RuntimeError, match='发生变化'):
        guard.capture_wechat_region(AREA)


def test_capture_has_no_desktop_fallback_when_window_capture_unavailable(monkeypatch):
    quartz, _ = setup_capture(monkeypatch, available=False)
    with pytest.raises(RuntimeError, match='安全截取'):
        guard.capture_wechat_region(AREA)
    assert quartz.CGWindowListCreateImage.call_count == 1


def test_production_capture_uses_guarded_provider(monkeypatch):
    from services.auto_scroll_controller import AutoScrollController
    monkeypatch.setattr(sys, 'platform', 'darwin')
    capture = Mock(return_value=Image.new('RGB', (80, 60)))
    monkeypatch.setattr(guard, 'capture_wechat_region', capture)
    controller = AutoScrollController(enable_watchdog=False)
    controller.set_override_chat_area((20, 40, 80, 60))
    assert controller.capture_current_view() is controller.last_screenshot
    capture.assert_called_once_with(AREA)


def test_focus_change_after_pointer_move_prevents_scroll_event(monkeypatch):
    from services.native_scroll import scroll_pixels
    native = Mock(kCGScrollEventUnitPixel=0, kCGHIDEventTap=0)
    monkeypatch.setitem(sys.modules, 'Quartz', native)
    check = Mock(side_effect=[None, RuntimeError('focus changed')])
    with pytest.raises(RuntimeError, match='focus changed'):
        scroll_pixels(100, 60, 80, Mock(), platform='darwin', guard=check)
    native.CGEventPost.assert_not_called()


def test_locked_screen_rejects_before_window_enumeration(monkeypatch):
    native = Mock(CGSessionCopyCurrentDictionary=Mock(return_value={'CGSSessionScreenIsLocked': True}))
    monkeypatch.setitem(sys.modules, 'Quartz', native)
    monkeypatch.setitem(sys.modules, 'AppKit', Mock())
    monkeypatch.setattr(sys, 'platform', 'darwin')
    with pytest.raises(RuntimeError, match='锁定'):
        guard.require_frontmost_wechat(AREA)
    native.CGWindowListCopyWindowInfo.assert_not_called()
