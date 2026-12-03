"""Synthetic regression cases from the December 3 reliability review."""
import json
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw, ImageFont

from models.config import OutputConfig
from models.data_models import Message, MessageType
from services.ocr_processor import OCRProcessor
from services.storage_manager import StorageManager

pytestmark = pytest.mark.unit


def message(content="收到", *, mid=None, minutes=0, **kwargs):
    return Message(mid or str(uuid4()), "合成发送方", content, MessageType.TEXT,
                   datetime(2026, 1, 1, 10) + timedelta(minutes=minutes), .99, content,
                   **kwargs)


def amount_image(amount):
    im = Image.new("RGB", (1200, 800), "white")
    ImageDraw.Draw(im).text((100, 100), f"Amount {amount}", fill="black",
                           font=ImageFont.load_default())
    return im


def test_cache_distinguishes_single_digit_changes():
    p = OCRProcessor()
    assert p._get_image_hash(amount_image(100)) != p._get_image_hash(amount_image(101))


def test_repeated_messages_at_different_times_are_preserved(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    path = s.save_messages([message(), message(minutes=60)])
    assert len(json.loads(path.read_text())) == 2


def test_repeated_messages_at_same_display_time_are_preserved(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    path = s.save_messages([message(), message()])
    assert len(json.loads(path.read_text())) == 2


def test_failed_write_does_not_consume_index(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path)))
    m = message()
    with patch.object(s, "_write_messages", side_effect=OSError("synthetic disk failure")):
        with pytest.raises(OSError):
            s.save_messages([m])
    path = StorageManager(s.config).save_messages([m])
    assert [row["id"] for row in json.loads(path.read_text())] == [m.id]


def test_same_second_exports_never_overwrite(tmp_path):
    s = StorageManager(OutputConfig(directory=str(tmp_path), enable_deduplication=False))
    with patch("services.storage_manager.datetime") as dt:
        dt.now.return_value = datetime(2026, 1, 1, 10)
        a = s.save_messages([message("第一批")])
        b = s.save_messages([message("第二批")])
    assert a != b
    assert json.loads(a.read_text())[0]["content"] == "第一批"
    assert json.loads(b.read_text())[0]["content"] == "第二批"


@pytest.mark.parametrize("fmt", ["json", "csv", "txt", "md"])
def test_exports_keep_explicit_identity_and_filter_only_duplicates(tmp_path, fmt):
    s = StorageManager(OutputConfig(directory=str(tmp_path), format=fmt))
    m = message(mid="synthetic-message-1")
    out = s.save_messages([m, m, message("第二条", mid="synthetic-message-2")])
    text = out.read_text()
    assert text.count("收到") == 1
    assert "第二条" in text
