import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from models.config import OutputConfig
from models.data_models import Rectangle, TextRegion, ShareCard, QuoteMeta
from services.message_codec import read_records, message_record, message_from_record
from services.message_parser import MessageParser, ParseOptions
from services.message_times import parse_visible_time
from services.message_tracker import FrameMessageTracker
from services.storage_manager import StorageManager
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def test_json_jsonl_csv_share_fields_and_nested_values(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path), exclude_fields=[]))
    m = message(share_card=ShareCard('合成平台', '标题', body='两行\n内容'),
                quote_meta=QuoteMeta('合成昵称', '对方', '引用原文'),
                display_time='昨天 10:00', message_time=datetime(2026, 1, 1, 10),
                time_source='context', time_precision='minute_boundary')
    paths = s.save_messages_multiple([m], 'batch', ['json', 'csv'])
    stream = tmp_path / 'live.jsonl'
    s.append_messages_to_file([m], stream, 'jsonl')
    a, b = read_records(paths[0])[0], read_records(stream)[0]
    assert a == b
    with paths[1].open(newline='') as f:
        row = next(csv.DictReader(f))
    assert set(row) == set(a)
    assert json.loads(row['share_card']) == a['share_card']
    assert json.loads(row['quote_meta']) == a['quote_meta']
    assert row['message_time'] == a['message_time']
    assert row['captured_at'] == row['timestamp']
    assert message_from_record(a).stable_key() == m.stable_key()


def test_json_append_stays_an_array_and_legacy_jsonl_can_merge(tmp_path):
    from cli.merge_exports import load_messages_from_file, discover_input_files
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    path = tmp_path / 'append.json'
    s.append_messages_to_file([message('first')], path, 'json')
    s.append_messages_to_file([message('second')], path, 'json')
    assert len(json.loads(path.read_text())) == 2
    legacy = tmp_path / 'legacy.json'
    legacy.write_text(json.dumps(message_record(message())) + '\n')
    assert len(load_messages_from_file(str(legacy))) == 1
    stream = tmp_path / 'live.jsonl'
    stream.write_text(legacy.read_text())
    assert str(stream) in discover_input_files([str(tmp_path)])


@pytest.mark.parametrize('tail', [b'{"broken":', b'{"content":"\xe4\xb8'])
def test_interrupted_jsonl_tail_warns_and_append_repairs(tmp_path, caplog, tail):
    path = tmp_path / 'live.jsonl'
    row = json.dumps(message_record(message())).encode() + b'\n'
    path.write_bytes(row + tail)
    assert len(read_records(path)) == 1
    assert 'interrupted' in caplog.text
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    s.append_messages_to_file([message('new')], path, 'jsonl')
    assert len(read_records(path)) == 2


def test_jsonl_interior_corruption_and_incomplete_array_are_errors(tmp_path):
    path = tmp_path / 'broken.jsonl'
    path.write_text('{}\nbroken\n{}\n')
    with pytest.raises(ValueError):
        read_records(path)
    path.write_text('[{}')
    with pytest.raises(ValueError):
        read_records(path)


def test_unknown_time_is_explicit_in_all_formats(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    paths = s.save_messages_multiple([message()], 'unknown', ['json', 'csv', 'txt', 'md'])
    row = read_records(paths[0])[0]
    assert row['message_time'] is None
    assert row['time_source'] == 'unknown'
    assert row['time_inferred'] is None
    assert '未知消息时间' in paths[2].read_text()
    assert '未知消息时间' in paths[3].read_text()


@pytest.mark.parametrize('text,expected,source', [
    ('12月31日 23:00', '2025-12-31T23:00:00', 'inferred_year'),
    ('2024年2月29日 下午1:20', '2024-02-29T13:20:00', 'display'),
    ('昨天 上午12:00', '2025-12-31T00:00:00', 'relative_day'),
    ('今天 10:00', '2026-01-01T10:00:00', 'relative_day'),
    ('周四 13:00', '2025-12-25T13:00:00', 'inferred_weekday'),
    ('星期四 09:00', '2026-01-01T09:00:00', 'inferred_weekday'),
    ('10:00', None, 'unresolved'), ('昨天 99:99', None, 'unresolved'),
    ('2月30日 10:00', None, 'unresolved'), ('garbage', None, 'unresolved'),
])
def test_visible_time_is_bounded_and_does_not_invent_unknown_dates(text, expected, source):
    value, actual = parse_visible_time(text, datetime(2026, 1, 1, 12))
    assert (value.isoformat() if value else None) == expected
    assert actual == source


def test_parser_sets_capture_time_and_visual_context_without_backward_fill():
    parser = MessageParser(ParseOptions(left_right_split_x=400))
    parser.reference_time = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    captured = datetime(2026, 1, 1, 13, tzinfo=timezone.utc)
    regions = [TextRegion(t, Rectangle(20, y, 150, 24), .99) for t, y in
               [('较早消息', 20), ('昨天 10:00', 120), ('时间之后', 220)]]
    messages = parser.parse(regions, captured_at=captured)
    assert messages[0].message_time is None
    assert all(m.timestamp == captured for m in messages)
    assert messages[-1].message_time == datetime(2025, 12, 31, 10, tzinfo=timezone.utc)
    assert messages[-1].time_precision == 'minute_boundary'


def test_overlap_carries_time_forward_without_filling_older_prefix():
    tracker = FrameMessageTracker('down')
    first = [message(t, original_region=Rectangle(20, y, 100, 24),
                     message_time=datetime(2025, 12, 31, 10), display_time='昨天 10:00')
             for t, y in [('a', 20), ('b', 120), ('c', 220)]]
    tracker.assign(first, 'one')
    second = [message(t, original_region=Rectangle(20, y, 100, 24))
              for t, y in [('b', 20), ('c', 120), ('new', 220)]]
    assert len(tracker.assign(second, 'two')) == 1
    assert second[-1].message_time == first[-1].message_time
    restored = FrameMessageTracker.restore(tracker.snapshot())
    assert restored.previous[-1].message_time == second[-1].message_time


def test_clock_rollover_and_timezone_are_explicit():
    from zoneinfo import ZoneInfo
    reference = datetime(2026, 1, 1, 12, tzinfo=ZoneInfo('Asia/Shanghai'))
    context = datetime(2025, 12, 31, 23, 59, tzinfo=ZoneInfo('Asia/Shanghai'))
    value, source = parse_visible_time('00:02', reference, context)
    assert value.isoformat() == '2026-01-01T00:02:00+08:00'
    assert source == 'context_date'


def test_jsonl_append_keeps_valid_unterminated_row(tmp_path):
    path = tmp_path / 'live.jsonl'
    path.write_text(json.dumps(message_record(message('old')), ensure_ascii=False))
    StorageManager(OutputConfig(directory=str(tmp_path))).append_messages_to_file([message('new')], path, 'jsonl')
    assert [r['content'] for r in read_records(path)] == ['old', 'new']


def test_jsonl_wrong_record_type_is_not_silently_truncated(tmp_path):
    path = tmp_path / 'live.jsonl'
    path.write_text('[1, 2]')
    with pytest.raises(ValueError):
        StorageManager(OutputConfig(directory=str(tmp_path))).append_messages_to_file([message()], path, 'jsonl')
    assert path.read_text() == '[1, 2]'
