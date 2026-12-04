"""Keep coordinate-based macOS captures scoped to the prepared WeChat app."""
import io
import logging
import sys


def _box(window):
    b = window.get('kCGWindowBounds', {})
    return tuple(float(b.get(k, 0)) for k in ('X', 'Y', 'Width', 'Height'))


def _contains(window, area):
    x, y, width, height = _box(window)
    return (area.width > 0 and area.height > 0 and x <= area.x and y <= area.y
            and area.x + area.width <= x + width and area.y + area.height <= y + height)


def select_visible_wechat(windows, bundle_for_pid, area=None, *, allow_background=False,
                          is_occluding=None):
    """Validate a fresh front-to-back window stack, without cached focus state."""
    visible = [w for w in windows if w.get('kCGWindowIsOnscreen', True)
               and w.get('kCGWindowAlpha', 1) > 0 and min(_box(w)[2:]) > 1]
    front = next((w for w in visible if w.get('kCGWindowLayer') == 0
                  and (not allow_background or bundle_for_pid(w.get('kCGWindowOwnerPID'))
                       in {'com.tencent.xinWeChat', 'com.tencent.WeChat'})
                  and (not allow_background or area is None or _contains(w, area))), None)
    if front is None:
        raise RuntimeError('没有可见的微信窗口，已停止采集。')
    assert_wechat_bundle(bundle_for_pid(front.get('kCGWindowOwnerPID')))
    if area is not None:
        ax, ay, aw, ah = area.x, area.y, area.width, area.height
        if not _contains(front, area):
            raise RuntimeError('采集区域超出当前微信窗口，请重新选择聊天区域。')
        for other in ([] if allow_background else visible[:visible.index(front)]):
            ox, oy, ow, oh = _box(other)
            intersects = ox < ax + aw and ax < ox + ow and oy < ay + ah and ay < oy + oh
            if intersects and (is_occluding is None or is_occluding(other, area)):
                raise RuntimeError('聊天区域被其他窗口遮挡，已停止采集。')
    return front


def assert_wechat_bundle(bundle):
    if bundle not in {'com.tencent.xinWeChat', 'com.tencent.WeChat'}:
        raise RuntimeError('微信不在前台，已停止采集；请切回原聊天窗口后恢复任务。')


def _decode_native_image(native):
    import objc
    from AppKit import NSBitmapImageRep, NSBitmapImageFileTypePNG
    from PIL import Image
    with objc.autorelease_pool():
        rep = NSBitmapImageRep.alloc().initWithCGImage_(native)
        data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
        if data is None:
            raise RuntimeError('无法解码窗口截图，已停止采集。')
        return Image.open(io.BytesIO(bytes(data))).copy()


def _window_occludes_area(window, area):
    """Only proven fully transparent overlap is safe; uncertainty blocks."""
    import math
    import Quartz
    def result(blocks, detail):
        logging.getLogger(__name__).debug('window=%s blocks=%s detail=%s',
                                         window.get('kCGWindowNumber'), blocks, detail)
        return blocks
    try:
        native = Quartz.CGWindowListCreateImage(
            Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow,
            window['kCGWindowNumber'], Quartz.kCGWindowImageBoundsIgnoreFraming)
        if native is None:
            return result(True, 'capture_unavailable')
        x, y, width, height = _box(window)
        sx = Quartz.CGImageGetWidth(native) / width
        sy = Quartz.CGImageGetHeight(native) / height
        left = math.floor((max(x, area.x) - x) * sx)
        top = math.floor((max(y, area.y) - y) * sy)
        right = math.ceil((min(x + width, area.x + area.width) - x) * sx)
        bottom = math.ceil((min(y + height, area.y + area.height) - y) * sy)
        if right <= left or bottom <= top:
            return result(True, 'invalid_intersection')
        crop = Quartz.CGImageCreateWithImageInRect(
            native, Quartz.CGRectMake(left, top, right - left, bottom - top))
        if crop is None:
            return result(True, 'crop_unavailable')
        image = _decode_native_image(crop)
        if 'A' not in image.getbands():
            return result(True, 'alpha_unavailable')
        maximum = image.getchannel('A').getextrema()[1]
        return result(maximum != 0, 'alpha_max=' + str(maximum))
    except Exception as exc:
        return result(True, type(exc).__name__)


def require_frontmost_wechat(area=None, *, allow_background=False):
    if sys.platform == 'darwin':
        from AppKit import NSRunningApplication
        import Quartz
        if dict(Quartz.CGSessionCopyCurrentDictionary() or {}).get('CGSSessionScreenIsLocked', False):
            raise RuntimeError('屏幕已锁定，已停止采集。')
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID)

        def bundle(pid):
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            return app.bundleIdentifier() if app else None

        return select_visible_wechat(windows or [], bundle, area,
                                     allow_background=allow_background,
                                     is_occluding=_window_occludes_area)


def capture_wechat_region(area, *, allow_background=False):
    """Capture only the validated window; never fall back to the desktop."""
    import Quartz
    from PIL import Image
    def check():
        # A GUI preview may capture an onscreen background window without input.
        # Scanning and scrolling always keep the strict foreground policy.
        if allow_background:
            return require_frontmost_wechat(area, allow_background=True)
        return require_frontmost_wechat(area)

    before = check()
    window_id = before['kCGWindowNumber']
    native = Quartz.CGWindowListCreateImage(
        Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, window_id,
        Quartz.kCGWindowImageBoundsIgnoreFraming)
    if native is None:
        raise RuntimeError('无法安全截取微信窗口，已停止采集；请检查屏幕录制权限。')
    after = check()
    if (after['kCGWindowNumber'], after['kCGWindowOwnerPID'], _box(after)) != (
            window_id, before['kCGWindowOwnerPID'], _box(before)):
        raise RuntimeError('截图期间微信窗口发生变化，已丢弃此帧。')
    image = _decode_native_image(native).convert('RGB')
    x, y, width, height = _box(before)
    sx, sy = image.width / width, image.height / height
    if not (.9 <= sx <= 4 and .9 <= sy <= 4 and abs(sx - sy) < .05):
        raise RuntimeError('微信窗口截图比例异常，已丢弃此帧。')
    crop = image.crop((round((area.x - x) * sx), round((area.y - y) * sy),
                       round((area.x + area.width - x) * sx),
                       round((area.y + area.height - y) * sy)))
    return crop.resize((int(area.width), int(area.height)), Image.Resampling.LANCZOS)
