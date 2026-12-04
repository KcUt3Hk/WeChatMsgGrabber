"""Versioned records shared by exports, streaming, checkpoints and benchmarks."""
import json
import logging
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from models.data_models import Message, MessageType, Rectangle, ShareCard, QuoteMeta

CORE_FIELDS = ['schema_version', 'id', 'dedup_key', 'conversation_id', 'dedup_id',
               'sender', 'content', 'message_type', 'timestamp', 'captured_at',
               'message_time', 'display_time', 'time_source', 'time_precision',
               'time_inferred', 'share_card', 'quote_meta', 'confidence_score', 'raw_ocr_text']


def message_record(msg, internal=False):
    record = asdict(msg)
    record['id'] = msg.id or msg.observation_id
    record['message_type'] = msg.message_type.value
    record['timestamp'] = record['captured_at'] = msg.timestamp.isoformat()
    record['message_time'] = msg.message_time.isoformat() if msg.message_time else None
    record['schema_version'] = 3
    record['dedup_key'] = msg.stable_key()
    if internal:
        return record
    return {key: record.get(key) for key in CORE_FIELDS}


def message_from_record(record):
    data = {key: record[key] for key in Message.__dataclass_fields__ if key in record}
    captured = record.get('captured_at') or record.get('timestamp') or datetime.now().astimezone()
    data['timestamp'] = captured if isinstance(captured, datetime) else datetime.fromisoformat(captured)
    time = record.get('message_time')
    data['message_time'] = time if isinstance(time, datetime) else datetime.fromisoformat(time) if time else None
    data['message_type'] = MessageType(record.get('message_type', 'unknown'))
    data.setdefault('id', '')
    data.setdefault('sender', '未知')
    data.setdefault('content', '')
    data.setdefault('confidence_score', 0.0)
    data.setdefault('raw_ocr_text', '')
    for key, cls in [('original_region', Rectangle), ('share_card', ShareCard), ('quote_meta', QuoteMeta)]:
        if isinstance(data.get(key), dict):
            data[key] = cls(**data[key])
    return Message(**data)


def csv_record(record):
    return {k: json.dumps(v, ensure_ascii=False, separators=(',', ':'))
            if isinstance(v, (dict, list, bool)) else ('' if v is None else v)
            for k, v in record.items()}


def csv_fields(records, excluded=()):
    keys = set().union(*(r.keys() for r in records)) if records else set(CORE_FIELDS)
    return [k for k in CORE_FIELDS if k in keys and k not in excluded] + sorted(keys - set(CORE_FIELDS) - set(excluded))


def read_records(path, *, tolerate_tail=True):
    path = Path(path)
    text = path.read_bytes()
    if not text.strip():
        return []
    if text.lstrip().startswith(b'['):
        data = json.loads(text)
        if not all(isinstance(r, dict) for r in data):
            raise ValueError('JSON export must be an array of objects')
        return data
    # Also accept legacy JSON Lines files accidentally named .json.
    lines = text.splitlines(keepends=True)
    rows = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError('JSONL row must be an object')
            rows.append(row)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if tolerate_tail and index == len(lines) - 1 and not line.endswith(b'\n'):
                logging.getLogger(__name__).warning('Ignoring interrupted JSONL tail in %s', path.name)
                break
            raise ValueError(f'Corrupt JSONL row {index + 1} in {path.name}') from None
    return rows


def iter_json_array(path, *, chunk_size=65536):
    """Strict incremental reader for exported arrays; memory follows one row."""
    if chunk_size < 1:
        raise ValueError('Positive JSON read chunk required')
    decoder = json.JSONDecoder()
    with Path(path).open(encoding='utf-8') as stream:
        buffer, position, eof = '', 0, False
        def next_character():
            nonlocal buffer, position, eof
            while True:
                while position < len(buffer) and buffer[position].isspace():
                    position += 1
                if position < len(buffer):
                    return buffer[position]
                if eof:
                    return None
                buffer = stream.read(chunk_size)
                position = 0
                eof = not buffer
        if next_character() != '[':
            raise ValueError('JSON export must be an array')
        position += 1
        empty = next_character() == ']'
        if empty:
            position += 1
        while not empty:
            if next_character() in {None, ']'}:
                raise ValueError('Missing JSON array record')
            buffer, position = buffer[position:], 0
            while True:
                try:
                    row, position = decoder.raw_decode(buffer)
                    break
                except json.JSONDecodeError:
                    if eof:
                        raise ValueError('Corrupt JSON array record') from None
                    more = stream.read(chunk_size)
                    eof = not more
                    buffer += more
            if not isinstance(row, dict):
                raise ValueError('JSON export records must be objects')
            yield row
            separator = next_character()
            if separator == ']':
                position += 1
                break
            if separator != ',':
                raise ValueError('Missing JSON array separator')
            position += 1
        if next_character() is not None:
            raise ValueError('Trailing JSON export data')


def repair_jsonl_tail(stream):
    """Prepare append without rereading an ever-growing complete journal."""
    size = stream.seek(0, 2)
    if not size:
        return False
    stream.seek(-1, 2)
    if stream.read(1) == b'\n':
        return False
    cursor, start = size, 0
    while cursor:
        previous = max(0, cursor - 4096)
        stream.seek(previous)
        chunk = stream.read(cursor - previous)
        at = chunk.rfind(b'\n')
        if at >= 0:
            start = previous + at + 1
            break
        cursor = previous
    stream.seek(start)
    tail = stream.read(size - start)
    try:
        row = json.loads(tail)
    except (ValueError, UnicodeDecodeError):
        stream.truncate(start)
        return True
    if not isinstance(row, dict):
        raise ValueError('JSONL tail must be an object')
    stream.seek(0, 2)
    stream.write(b'\n')
    return False
