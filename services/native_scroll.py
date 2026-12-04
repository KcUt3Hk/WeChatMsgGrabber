"""Send pixel-based scroll events instead of treating pixel counts as wheel lines."""
import sys


def scroll_pixels(amount, x, y, backend, platform=None, guard=None):
    if guard:
        guard()
    if (platform or sys.platform) == 'darwin':
        import Quartz
        backend.moveTo(x, y, duration=.1)
        if guard:
            guard()
        event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, int(amount))
        if event is None:
            raise RuntimeError('Could not create native pixel scroll event')
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
    else:
        if guard:
            guard()
        # Wheel APIs outside macOS expose lines; use a conservative approximation.
        lines = max(1, round(abs(amount) / 40)) * (1 if amount >= 0 else -1)
        backend.scroll(lines, x=x, y=y)
