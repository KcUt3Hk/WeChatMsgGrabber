"""
Core data models for WeChatMsgGrabber.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import List, Optional
import uuid
import re
import hashlib
import json


class MessageType(Enum):
    """Enumeration of supported message types."""
    TEXT = "text"
    IMAGE = "image"
    STICKER = "sticker"  # 新增：表情包/贴纸消息类型（可能包含文字叠加）
    VOICE = "voice"
    SYSTEM = "system"
    SHARE = "share"
    UNKNOWN = "unknown"


@dataclass
class Rectangle:
    """Represents a rectangular region with position and dimensions."""
    x: int
    y: int
    width: int
    height: int


@dataclass
class SenderInfo:
    """Information about message sender."""
    name: str
    avatar_region: Optional[Rectangle]
    is_self: bool


@dataclass
class Message:
    """Core message data structure."""
    id: str
    sender: str
    content: str
    message_type: MessageType
    timestamp: datetime
    confidence_score: float
    raw_ocr_text: str
    # 消息发生时间（从界面时间戳推断），格式建议 ISO 8601
    message_time: Optional[datetime] = None
    # 结构化扩展：分享卡片与引用元信息（可选）
    # - share_card: 若消息为“分享”类型（小红书/哔哩哔哩等），提供结构化字段以便统一渲染与导出；
    # - quote_meta: 若消息包含“引用气泡”，保留原始昵称与身份标签，并提取纯文本内容以供 UI 渲染。
    share_card: Optional["ShareCard"] = None
    quote_meta: Optional["QuoteMeta"] = None
    # 原始区域信息（用于图片/视频消息的后续处理，如截图保存或点击交互）
    original_region: Optional["Rectangle"] = None
    conversation_id: str = ""
    # Assigned only after adjacent-frame alignment, never inferred from content alone.
    dedup_id: Optional[str] = None
    observation_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    display_time: Optional[str] = None
    time_source: str = "unknown"
    time_precision: str = "unknown"
    time_inferred: Optional[bool] = None

    def stable_key(self) -> str:
        """Versioned, conversation-scoped identity, independent of inferred time.

        Random parser UUIDs identify observations. FrameMessageTracker links only
        verified overlaps via dedup_id; uncertain repeats keep separate identities.
        """
        identity = self.dedup_id or self.id or self.observation_id
        value = json.dumps([self.conversation_id, identity], ensure_ascii=False)
        return "v2:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass
class ShareCard:
    """Structured share card information.

    函数级注释：
    - 用于统一“分享”类内容（如小红书、哔哩哔哩），方便 UI 按规范化样式渲染；
    - 不同平台字段可能不同，未命中字段保持为 None；
    - canonical_url 便于后续跳转或导出。
    """
    platform: str  # 平台标识："小红书" / "哔哩哔哩" / "bilibili" / 其他
    title: str
    body: Optional[str] = None
    source: Optional[str] = None
    up_name: Optional[str] = None
    play_count: Optional[int] = None
    canonical_url: Optional[str] = None


@dataclass
class QuoteMeta:
    """Metadata for a quoted message bubble within a message.

    函数级注释：
    - original_nickname：被引用消息的昵称（进行简单转义处理以避免渲染异常）；
    - original_sender_label：统一标注为“我”或“对方”，便于 UI 左上角小字展示；
    - quoted_text：引用气泡内的纯文本（剔除昵称、时间戳等元信息）。
    """
    original_nickname: str
    original_sender_label: str  # "我" / "对方" / "未知"
    quoted_text: str


@dataclass
class OCRResult:
    """Result from OCR processing."""
    text: str
    confidence: float
    bounding_boxes: List[Rectangle]
    processing_time: float
    text_regions: List["TextRegion"] = field(default_factory=list)


@dataclass
class WindowInfo:
    """Information about application window."""
    handle: int
    position: Rectangle
    is_active: bool
    title: str


@dataclass
class TextRegion:
    """Represents a text region detected in image."""
    text: str
    bounding_box: Rectangle
    confidence: float
    type: str = "text"  # "text" or "image"
    container_id: Optional[str] = None  # Local region provenance, not a message identity
    container_box: Optional[Rectangle] = None  # Independently detected visible bubble
