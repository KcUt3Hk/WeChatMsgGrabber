"""Conservative parsing of visible WeChat time separators."""
import re
from datetime import datetime, timedelta

PERIOD = r'(?:(凌晨|早上|上午|中午|下午|晚上)\s*)?'
CLOCK = PERIOD + r'(\d{1,2})[:：](\d{2})'


def parse_visible_time(text, reference, date_context=None):
    """Return (time or None, source). Bare clocks need a known calendar date."""
    text = text.strip()
    match = re.fullmatch(r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日\s*' + CLOCK, text)
    try:
        if match:
            year, month, day, period, hour, minute = match.groups()
            years = [int(year)] if year else range(reference.year, reference.year - 5, -1)
            for candidate in years:
                try:
                    result = _build(reference, candidate, int(month), int(day), period, hour, minute)
                except ValueError:
                    continue
                if year or result <= reference:
                    return result, 'display' if year else 'inferred_year'
            return None, 'unresolved'
        match = re.fullmatch(r'(今天|昨天|前天)\s*' + CLOCK, text)
        if match:
            day, period, hour, minute = match.groups()
            date = reference - timedelta(days={'今天': 0, '昨天': 1, '前天': 2}[day])
            return _build(date, date.year, date.month, date.day, period, hour, minute), 'relative_day'
        match = re.fullmatch(r'(?:星期|周)([一二三四五六日天])\s*' + CLOCK, text)
        if match:
            weekday, period, hour, minute = match.groups()
            target = '一二三四五六日'.index('日' if weekday == '天' else weekday)
            date = reference - timedelta(days=(reference.weekday() - target) % 7)
            result = _build(date, date.year, date.month, date.day, period, hour, minute)
            if result > reference:
                result -= timedelta(days=7)
            return result, 'inferred_weekday'
        match = re.fullmatch(CLOCK, text)
        if match and date_context is not None:
            result = _build(date_context, date_context.year, date_context.month, date_context.day,
                            *match.groups())
            if result < date_context:
                result += timedelta(days=1)
            return (result, 'context_date') if result <= reference else (None, 'unresolved')
    except (ValueError, OverflowError):
        pass
    return None, 'unresolved'


def _build(reference, year, month, day, period, hour, minute):
    h, m = int(hour), int(minute)
    if not 0 <= h <= 23 or not 0 <= m <= 59:
        raise ValueError('Invalid time')
    if period and h > 12:
        raise ValueError('Invalid 12-hour time')
    if period in {'下午', '晚上'} and h < 12:
        h += 12
    elif period in {'凌晨', '上午', '早上'} and h == 12:
        h = 0
    elif period == '中午' and h < 11:
        h += 12
    return datetime(year, month, day, h, m, tzinfo=reference.tzinfo)


def assign_frame_times(messages, reference, captured_at):
    anchor = None
    display = None
    for msg in messages:
        msg.timestamp = captured_at
        if msg.message_type.value == 'system':
            value, source = parse_visible_time(msg.content, reference, anchor)
            # Any unparseable time separator clears context, instead of borrowing a prior time.
            anchor, display = value, msg.content
            msg.message_time = value
            msg.display_time = display
            msg.time_source = source
            msg.time_precision = 'minute' if value else 'unknown'
            msg.time_inferred = source != 'display' if value is not None else None
        else:
            msg.message_time = anchor
            msg.display_time = display
            msg.time_source = 'context' if anchor else 'unknown'
            msg.time_precision = 'minute_boundary' if anchor else 'unknown'
            msg.time_inferred = True if anchor is not None else None
