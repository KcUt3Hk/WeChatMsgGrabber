"""
Storage manager for exporting parsed messages to files.
Supports JSON, CSV, and TXT formats with optional deduplication.
"""
import json
import csv
import logging
import hashlib
import os
import shutil
import tempfile
from uuid import uuid4
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from models.data_models import Message, MessageType
from models.config import OutputConfig
from services.message_codec import message_record, csv_record, CORE_FIELDS, read_records, repair_jsonl_tail
from services.atomic_io import atomic_text_writer, export_lock, sync_directory
from services.journal_messages import JournalMessages, MessageView
import re


class StorageManager:
    """
    Handles persistence of Message objects to disk.
    """

    def __init__(self, output_config: Optional[OutputConfig] = None):
        self.logger = logging.getLogger(__name__)
        self.config = output_config or OutputConfig()
        self._ensure_output_dir()
        # Persistent deduplication index across saves
        self._dedup_index_path = Path(self.config.directory) / ".dedup_index.json"

    def _ensure_output_dir(self) -> None:
        """Create output directory if it does not exist."""
        try:
            out_dir = Path(self.config.directory)
            out_dir.mkdir(parents=True, exist_ok=True)
            self.logger.debug(f"Output directory ready: {out_dir}")
        except Exception as e:
            self.logger.error(f"Failed to create output directory: {e}")
            raise

    def _generate_filename(self, prefix: str, ext: str) -> Path:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{prefix}_{ts}_{uuid4().hex}.{ext}"
        if Path(prefix).name != prefix or prefix in {"", ".", ".."}:
            raise ValueError("filename_prefix must be a simple filename")
        return Path(self.config.directory) / filename

    def _message_to_dict(self, msg: Message) -> dict:
        """Serialize Message to a JSON-friendly dict.

        函数级注释：
        - 基础字段保持与现有测试兼容（id/sender/content/message_type/timestamp/confidence_score/raw_ocr_text）；
        - 当存在结构化扩展（share_card/quote_meta）时，序列化为嵌套字典，便于下游消费；
        - 支持通过 OutputConfig.exclude_fields 排除顶层字段（包含 share_card/quote_meta 顶层键）。
        """
        base = message_record(msg)
        # 根据 OutputConfig.exclude_fields 进行字段排除（CSV/JSON 共用）
        try:
            exclude = set((self.config and getattr(self.config, 'exclude_fields', []) ) or [])
        except Exception:
            exclude = set()
        for k in list(base.keys()):
            if k in exclude:
                base.pop(k, None)
        return base

    def _deduplicate(self, messages: List[Message]) -> List[Message]:
        """Deduplicate scoped identities; content-only cleanup is explicitly opt-in."""
        seen = set()
        unique: List[Message] = []
        aggressive = bool(getattr(self.config, 'aggressive_dedup', False))

        # 次级键：基于发送方 + 内容（去空白、统一小写），用于更强去重
        def secondary_key(msg: Message) -> tuple:
            return (msg.conversation_id, (msg.sender or "").strip().lower(),
                    (msg.content or "").strip().lower())

        seen_secondary = set()
        for m in messages:
            key = self._get_message_key(m)
            sec = secondary_key(m)
            if key in seen:
                continue
            if aggressive and sec in seen_secondary:
                # 激进模式：内容级重复直接跳过
                continue
            seen.add(key)
            if aggressive:
                seen_secondary.add(sec)
            unique.append(m)
        return unique

    @staticmethod
    def _get_message_key(m: Message) -> str:
        # Use centralized key generation from Message
        return m.stable_key()

    def _load_dedup_index(self) -> set:
        """Read v2 keys; preserve legacy indices without treating UUIDs as v2 IDs."""
        if not self._dedup_index_path.exists():
            return set()
        raw = self._dedup_index_path.read_text(encoding="utf-8")
        data = json.loads(raw)  # Corrupt or unsupported state must not silently reset.
        if isinstance(data, list):
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
            backup = self._dedup_index_path.with_name(f".dedup_index.v1-{digest}.json")
            if not backup.exists():
                with atomic_text_writer(backup) as f:
                    f.write(raw)
            self.logger.warning("Preserved legacy dedup index as %s; starting v2 keys", backup.name)
            return set()
        if (not isinstance(data, dict) or data.get("version") != 2
                or not isinstance(data.get("keys"), list)
                or not all(isinstance(k, str) for k in data["keys"])):
            raise ValueError("Unsupported or malformed dedup index")
        return set(data["keys"])

    def _save_dedup_index(self, index: set) -> None:
        with atomic_text_writer(self._dedup_index_path) as f:
            json.dump({"version": 2, "keys": sorted(index)}, f, ensure_ascii=False)

    def clear_dedup_index(self) -> None:
        with export_lock(Path(self.config.directory)):
            self._recover_exports()
            self._dedup_index_path.unlink(missing_ok=True)
            sync_directory(Path(self.config.directory))

    def _write_messages(self, messages: List[Message], fmt: str, filename_prefix: str, *, path: Optional[Path] = None) -> Path:
        """Write messages to a single file in the given format.

        参数:
        - messages: 已完成去重与索引过滤后的消息列表
        - fmt: 输出格式（json/csv/txt/md）
        - filename_prefix: 文件名前缀

        返回: 写入文件的路径
        """
        fmt = (fmt or "json").lower()
        if fmt not in {"json", "csv", "txt", "md"}:
            raise ValueError(f"Unsupported output format: {fmt}")

        if fmt == "json":
            path = path or self._generate_filename(filename_prefix, "json")
            with atomic_text_writer(path) as f:
                f.write("[\n")
                for i, m in enumerate(messages):
                    json_str = json.dumps(self._message_to_dict(m), ensure_ascii=False, indent=2)
                    indented_json = "\n".join("  " + line for line in json_str.split("\n"))
                    f.write(indented_json)
                    if i < len(messages) - 1:
                        f.write(",\n")
                    else:
                        f.write("\n")
                f.write("]\n")
            self.logger.info(f"Saved {len(messages)} messages to {path}")
            return path

        if fmt == "csv":
            path = path or self._generate_filename(filename_prefix, "csv")
            # 动态移除被排除的字段
            default_fields = CORE_FIELDS
            try:
                exclude = set((self.config and getattr(self.config, 'exclude_fields', []) ) or [])
            except Exception:
                exclude = set()
            fieldnames = [f for f in default_fields if f not in exclude]
            with atomic_text_writer(path, newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                for m in messages:
                    writer.writerow(csv_record(self._message_to_dict(m)))
            self.logger.info(f"Saved {len(messages)} messages to {path}")
            return path

        if fmt == "txt":
            path = path or self._generate_filename(filename_prefix, "txt")
            with atomic_text_writer(path) as f:
                for m in messages:
                    f.write(self._format_txt_message(m) + "\n")
            self.logger.info(f"Saved {len(messages)} messages to {path}")
            return path

        # markdown format
        path = path or self._generate_filename(filename_prefix, "md")
        with atomic_text_writer(path) as f:
            f.write(f"# WeChat Chat Export\n\n")
            for m in messages:
                f.write(self._format_markdown_message(m) + "\n")
        self.logger.info(f"Saved {len(messages)} messages to {path}")
        return path

    def _apply_output_filters(self, messages: List[Message]) -> List[Message]:
        """在输出前应用存储层过滤规则并返回新列表。

        函数级注释：
        - 默认排除系统消息（MessageType.SYSTEM 或 sender 为“系统”），减少时间分隔/系统提示对分析的干扰；
        - 若启用 OutputConfig.exclude_time_only，则进一步过滤“纯时间/日期/星期”分隔消息；
        - 过滤发生在去重与跨批索引之前，避免被过滤的消息污染去重索引。
        """
        if not messages:
            return []

        out: List[Message] = list(messages)

        try:
            if bool(getattr(self.config, 'exclude_system_messages', True)):
                out = [
                    m for m in out
                    if not (
                        (m.message_type == MessageType.SYSTEM)
                        or ((m.sender or "").strip() == "系统")
                    )
                ]
        except Exception:
            pass

        try:
            if bool(getattr(self.config, 'exclude_time_only', False)):
                out = [m for m in out if not self._is_time_only_content(m.content)]
        except Exception:
            pass

        return out

    def _iter_output_messages(self, source, *, skip_empty=False, aggressive=False):
        seen, secondary = set(), set()
        for message in source:
            if (self.config.exclude_system_messages and
                    (message.message_type == MessageType.SYSTEM or (message.sender or '').strip() == '系统')):
                continue
            if self.config.exclude_time_only and self._is_time_only_content(message.content):
                continue
            if skip_empty and not message.content.strip():
                continue
            if aggressive:
                key = message.stable_key()
                content_key = (message.conversation_id, (message.sender or '').strip().lower(),
                               (message.content or '').strip().lower())
                if key in seen or content_key in secondary:
                    continue
                seen.add(key)
                secondary.add(content_key)
            yield message

    def output_view(self, messages, *, skip_empty=False, aggressive=False):
        """Lazy repeatable view; one-shot inputs go directly to save_messages_multiple."""
        return MessageView(messages, lambda source: self._iter_output_messages(
            source, skip_empty=skip_empty, aggressive=aggressive))

    def _export_signature(self, messages, filename_prefix, formats):
        # Preserve the v1 signature byte format so prepared old exports remain
        # retryable after upgrading, without allocating keys/records/JSON copies.
        digest = hashlib.sha256()
        def put(value):
            digest.update(value.encode('utf-8'))
        def encoded(value):
            return json.dumps(value, sort_keys=True, ensure_ascii=False)
        put('[' + encoded(filename_prefix) + ', ' + encoded(formats) + ', ' + encoded(asdict(self.config)) + ', [')
        for i, message in enumerate(messages):
            put((', ' if i else '') + encoded(message.stable_key()))
        put('], [')
        for i, message in enumerate(messages):
            put((', ' if i else '') + encoded(self._message_to_dict(message)))
        put(']]')
        return digest.hexdigest()

    @staticmethod
    def _file_digest(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _complete_export(self, staging: Path) -> list[Path]:
        """Roll a prepared transaction forward, including after partial publication."""
        manifest = json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("version") != 1:
            raise ValueError("Unsupported export manifest")
        root = Path(self.config.directory)
        paths = []
        for entry in manifest["files"]:
            if any(Path(entry[k]).name != entry[k] for k in ("staged", "target")):
                raise ValueError("Invalid path in export manifest")
            source, target = staging / entry["staged"], root / entry["target"]
            if target.exists():
                if self._file_digest(target) != entry["sha256"]:
                    raise FileExistsError(f"Export target differs from prepared data: {target.name}")
            else:
                if self._file_digest(source) != entry["sha256"]:
                    raise ValueError("Prepared export checksum mismatch")
                # Publish atomically without overwriting an existing file.
                os.link(source, target)
            paths.append(target)
        sync_directory(root)
        # Commit index only after every required format is durable.
        if manifest["deduplicate"]:
            self._save_dedup_index(self._load_dedup_index() | set(manifest["keys"]))
        shutil.rmtree(staging)
        sync_directory(root)
        return paths

    def _recover_exports(self) -> dict:
        recovered = {}
        root = Path(self.config.directory)
        for staging in sorted(root.glob(".export-*")):
            if (not re.fullmatch(r"\.export-[0-9a-f]{32}", staging.name)
                    or not staging.is_dir() or staging.is_symlink()):
                continue
            manifest = staging / "manifest.json"
            if not manifest.exists():
                # No manifest means staging never finished, so nothing was published.
                shutil.rmtree(staging)
                continue
            data = json.loads(manifest.read_text(encoding="utf-8"))
            recovered[data["signature"]] = self._complete_export(staging)
        return recovered

    def save_messages(self, messages: List[Message], filename_prefix: str = "extraction") -> Path:
        return self.save_messages_multiple(messages, filename_prefix, [self.config.format or "json"])[0]

    def save_messages_multiple(self, messages: List[Message], filename_prefix: str, formats: List[str]) -> List[Path]:
        """Stage all formats, publish complete files, then commit the dedup index.

        A durable manifest supports retry after publication/index failures. A second
        writer is rejected while the output directory is locked. Failed staging
        changes neither visible exports nor the index.
        """
        formats = list(dict.fromkeys((f or "").lower() for f in
                                    (formats or [self.config.format or "json"])))
        if not formats or any(f not in {"json", "csv", "txt", "md"} for f in formats):
            raise ValueError("Unsupported output formats")
        self._generate_filename(filename_prefix, formats[0])  # Validate prefix before staging.
        root = Path(self.config.directory)
        with export_lock(root), tempfile.TemporaryDirectory(prefix='.export-input-', dir=root) as temporary:
            # Freeze even one-shot or mutable inputs once; every format consumes
            # exactly this same filtered source and never a growing in-memory list.
            source = Path(temporary) / 'messages.jsonl'
            count = 0
            with source.open('wb') as stream:
                os.chmod(source, 0o600)
                for message in self._iter_output_messages(messages):
                    stream.write((json.dumps(message_record(message, internal=True), ensure_ascii=False) + '\n').encode('utf-8'))
                    count += 1
            messages = JournalMessages(source, source.stat().st_size, count)
            signature = self._export_signature(messages, filename_prefix, formats)
            recovered = self._recover_exports()
            if signature in recovered:
                return recovered[signature]
            if self.config.enable_deduplication:
                index = self._load_dedup_index()
                def without_existing(source_messages):
                    seen, secondary = set(), set()
                    for message in source_messages:
                        key = message.stable_key()
                        content_key = (message.conversation_id, (message.sender or '').strip().lower(),
                                       (message.content or '').strip().lower())
                        if key in seen or (self.config.aggressive_dedup and content_key in secondary):
                            continue
                        seen.add(key)
                        if self.config.aggressive_dedup:
                            secondary.add(content_key)
                        if key not in index:
                            yield message
                messages = MessageView(messages, without_existing)
            staging = root / f".export-{uuid4().hex}"
            staging.mkdir(mode=0o700)
            try:
                files = []
                for fmt in formats:
                    target = self._generate_filename(filename_prefix, fmt)
                    stage_path = staging / fmt
                    self._write_messages(messages, fmt, filename_prefix, path=stage_path)
                    files.append({"staged": fmt, "target": target.name,
                                  "sha256": self._file_digest(stage_path)})
                manifest = {"version": 1, "signature": signature, "files": files,
                            "deduplicate": bool(self.config.enable_deduplication),
                            "keys": [m.stable_key() for m in messages] if self.config.enable_deduplication else []}
                with atomic_text_writer(staging / "manifest.json") as f:
                    json.dump(manifest, f, ensure_ascii=False)
                sync_directory(root)
            except BaseException:
                # A manifest may have committed before a directory-sync error.
                # Retain prepared transactions so recovery can complete them.
                if not (staging / "manifest.json").exists():
                    shutil.rmtree(staging)
                raise
            return self._complete_export(staging)

    def append_messages_to_file(self, messages, file_path, fmt):
        """JSONL streams use .jsonl; a .json path always contains an array."""
        file_path = Path(file_path)
        messages = self._apply_output_filters(messages)
        if not messages:
            return
        file_path.parent.mkdir(parents=True, exist_ok=True)
        fmt = fmt.lower()
        with export_lock(file_path.parent):
            if fmt in {'jsonl', 'json'} and file_path.suffix == '.jsonl':
                rows = [self._message_to_dict(m) for m in messages]
                with file_path.open('ab+') as f:
                    if repair_jsonl_tail(f):
                        self.logger.warning('Removing interrupted JSONL tail from %s', file_path.name)
                    f.seek(0, 2)
                    f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows).encode('utf-8'))
                    f.flush()
                    os.fsync(f.fileno())
                sync_directory(file_path.parent)
                return
            if fmt == 'json':
                rows = read_records(file_path) if file_path.exists() else []
                with atomic_text_writer(file_path) as f:
                    json.dump(rows + [self._message_to_dict(m) for m in messages], f, ensure_ascii=False)
                return
            if fmt == 'csv':
                fields = [k for k in CORE_FIELDS if k not in self.config.exclude_fields]
                if file_path.exists() and file_path.stat().st_size:
                    with file_path.open(newline='', encoding='utf-8') as f:
                        if next(csv.reader(f)) != fields:
                            raise ValueError('CSV schema differs; start a new output file')
                header = not file_path.exists() or file_path.stat().st_size == 0
                with file_path.open('a', encoding='utf-8', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=fields)
                    if header:
                        writer.writeheader()
                    for m in messages:
                        writer.writerow(csv_record(self._message_to_dict(m)))
                    f.flush()
                    os.fsync(f.fileno())
                return
            if fmt not in {'txt', 'md'}:
                raise ValueError(f'Unsupported append format: {fmt}')
            with file_path.open('a', encoding='utf-8') as f:
                for m in messages:
                    f.write((self._format_txt_message(m) if fmt == 'txt' else self._format_markdown_message(m)) + '\n')
                f.flush()
                os.fsync(f.fileno())

    def _is_time_only_content(self, text: str) -> bool:
        """Detect if content is a pure time/date marker (e.g., chat separators).

        函数级注释：
        - 识别常见的微信时间分隔格式，如“10月21日23:47”、“18:15”、“星期四”、“昨天 23:47”等；
        - 仅当整段文本完全匹配这些模式时才判定为“纯时间”，避免误伤包含实际内容的消息。
        - 支持通过 OutputConfig.time_only_patterns 注入用户自定义正则，扩展匹配范围；
          当提供自定义模式时，会在内置模式之后追加匹配。
        """
        if not text:
            return False
        s = str(text).strip()
        if not s:
            return False
        patterns = [
            # 日期（可选年份，可选时间）示例：2024年10月21日、10月21日 23:47、2024年10月21日23:47
            r"^(?:\d{4}年)?\s*\d{1,2}月\s*\d{1,2}日\s*(?:\d{1,2}:\d{2}(?::\d{2})?)?\s*$",
            # 纯时间（24小时制）示例：18:15、08:05:12
            r"^\d{1,2}:\d{2}(?::\d{2})?$",
            # 星期（中文）示例：星期四、星期天
            r"^星期[一二三四五六日天]$",
            # 星期（中文简写）示例：周一、周日
            r"^周[一二三四五六日天]$",
            # 相对日期 + 时间 示例：昨天 23:47、今天 08:30、前天 12:00
            r"^(?:昨天|今天|前天)\s*\d{1,2}:\d{2}(?::\d{2})?$",
            # 仅相对日期（部分客户端可能出现）示例：昨天、今天、前天
            r"^(?:昨天|今天|前天)$",
            # 上下午时间（中文）示例：下午 3:05、上午9:15、中午 12:00、凌晨 1:20、晚间 7:30、傍晚 6:45
            r"^(?:上午|下午|中午|凌晨|傍晚|晚间)\s*\d{1,2}:\d{2}(?::\d{2})?$",
            # AM/PM 英文示例：AM 10:05、PM 3:25
            r"^(?:AM|PM)\s*\d{1,2}:\d{2}(?::\d{2})?$",
        ]
        # 追加用户自定义模式（若提供）
        try:
            extra = (getattr(self.config, 'time_only_patterns', None) or [])
            for pat in extra:
                if isinstance(pat, str) and pat:
                    patterns.append(pat)
        except Exception:
            pass
        for pat in patterns:
            if re.match(pat, s):
                return True
        # 仅由数字、冒号、空格与中文日期单位构成的文本（无其它字母/汉字）
        if re.match(r"^[0-9\s:年/月日.-]+$", s):
            # 必须包含至少一个日期单位或时间冒号
            if any(ch in s for ch in ["年", "月", "日", ":"]):
                return True
        return False

    def _format_markdown_message(self, m: Message) -> str:
        """Format a single message into Markdown.

        函数级注释：
        - 普通消息：以列表项形式展示 "- [timestamp] **sender** (type): content"；
        - 分享消息（MessageType.SHARE）：在主行之后追加缩进的细节（平台/标题/正文/来源/UP主/播放量/链接）；
        - 引用气泡：在主行之前以 Markdown 引用块（>）展示原始昵称与引用正文，保留“我/对方”标签。
        """
        # STICKER/IMAGE：当内容为空时，给出明确备注，避免被误认为丢失
        if m.message_type == MessageType.STICKER and not (m.content and str(m.content).strip()):
            display_content = "表情包未识别出文字"
        elif m.message_type == MessageType.IMAGE and not (m.content and str(m.content).strip()):
            display_content = "图片未识别出文字"
        else:
            display_content = m.content
        
        time_str = "未知消息时间"
        if m.message_time:
            time_str = m.message_time.isoformat()
            
        header = f"- [{time_str}] **{m.sender}** ({m.message_type.value}): {display_content}"
        header += f" (采集: {m.timestamp.isoformat()}; 来源: {m.time_source}; 精度: {m.time_precision})"
        lines = [header]

        # 引用气泡（优先在主行之前给出上下文）
        try:
            if getattr(m, "quote_meta", None):
                qm = m.quote_meta
                # 使用 Markdown 引用块
                lines.insert(0, f"> 引用（{qm.original_sender_label}）：{qm.original_nickname}")
                if qm.quoted_text:
                    lines.insert(1, f"> {qm.quoted_text}")
        except Exception:
            pass

        # 分享卡片详情（追加在主行之后）
        try:
            if m.message_type == MessageType.SHARE and getattr(m, "share_card", None):
                sc = m.share_card
                detail: list[str] = []
                if sc.platform:
                    detail.append(f"  - 平台：{sc.platform}")
                if sc.title:
                    detail.append(f"  - 标题：{sc.title}")
                if sc.body:
                    # 将正文每行以额外缩进呈现，避免过长换行
                    for ln in str(sc.body).splitlines():
                        if ln.strip():
                            detail.append(f"  - 正文：{ln.strip()}")
                if sc.source:
                    detail.append(f"  - 来源：{sc.source}")
                if sc.up_name:
                    detail.append(f"  - UP主：{sc.up_name}")
                if sc.play_count is not None:
                    detail.append(f"  - 播放量：{sc.play_count}")
                if sc.canonical_url:
                    detail.append(f"  - 链接：{sc.canonical_url}")
                lines.extend(detail)
        except Exception:
            pass

        return "\n".join(lines)

    def _format_txt_message(self, m: Message) -> str:
        """Format a single message into human-readable TXT line(s).

        函数级注释：
        - 普通消息：单行输出 "[timestamp] sender (type): content"；
        - 分享消息：追加若干行细节（平台/标题/正文/来源/UP主/播放量/链接）；
        - 引用气泡：在主行之前追加前缀为 "引用> " 的上下文两行。
        """
        # STICKER/IMAGE：当内容为空时，给出明确备注，避免被误认为丢失
        if m.message_type == MessageType.STICKER and not (m.content and str(m.content).strip()):
            display_content = "表情包未识别出文字"
        elif m.message_type == MessageType.IMAGE and not (m.content and str(m.content).strip()):
            display_content = "图片未识别出文字"
        else:
            display_content = m.content
        
        time_str = "未知消息时间"
        if m.message_time:
            time_str = f"{m.message_time.isoformat()}"
            
        header = f"[{time_str}] {m.sender} ({m.message_type.value}): {display_content}"
        header += f" (采集: {m.timestamp.isoformat()}; 来源: {m.time_source}; 精度: {m.time_precision})"
        lines = [header]

        # 引用气泡
        try:
            if getattr(m, "quote_meta", None):
                qm = m.quote_meta
                lines.insert(0, f"引用> {qm.original_sender_label}：{qm.original_nickname}")
                if qm.quoted_text:
                    lines.insert(1, f"引用> {qm.quoted_text}")
        except Exception:
            pass

        # 分享卡片
        try:
            if m.message_type == MessageType.SHARE and getattr(m, "share_card", None):
                sc = m.share_card
                detail: list[str] = []
                if sc.platform:
                    detail.append(f"平台：{sc.platform}")
                if sc.title:
                    detail.append(f"标题：{sc.title}")
                if sc.body:
                    for ln in str(sc.body).splitlines():
                        if ln.strip():
                            detail.append(f"正文：{ln.strip()}")
                if sc.source:
                    detail.append(f"来源：{sc.source}")
                if sc.up_name:
                    detail.append(f"UP主：{sc.up_name}")
                if sc.play_count is not None:
                    detail.append(f"播放量：{sc.play_count}")
                if sc.canonical_url:
                    detail.append(f"链接：{sc.canonical_url}")
                lines.extend(detail)
        except Exception:
            pass

        return "\n".join(lines)
