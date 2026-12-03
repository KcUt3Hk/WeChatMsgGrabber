"""Keep coordinate-based macOS captures scoped to the prepared WeChat app."""
import sys


def assert_wechat_bundle(bundle):
    if bundle not in {'com.tencent.xinWeChat', 'com.tencent.WeChat'}:
        raise RuntimeError('微信不在前台，已停止采集；请切回原聊天窗口后恢复任务。')


def require_frontmost_wechat():
    if sys.platform == 'darwin':
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        assert_wechat_bundle(app.bundleIdentifier() if app else None)
