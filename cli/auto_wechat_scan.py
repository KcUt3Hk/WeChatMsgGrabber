#!/usr/bin/env python3
"""
一键自动化微信聊天窗口 OCR 扫描脚本

功能概述：
- 自动定位并激活微信窗口（支持标题覆盖与聊天区域坐标覆盖）。
- 模拟真实用户滚动（自然距离与时间间隔、速率限制、方向可选）。
- 对聊天区域进行 OCR 识别，适配多分辨率、不同字体大小与颜色。
- 将识别结果格式化输出（含时间戳、发送者、文本与表情字符），保存为结构化文件。

使用场景：直接在终端运行，适合快速抓取当前会话的聊天内容并导出。
"""

import argparse
import sys
import os
import logging

# 将项目根目录加入 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.config_manager import ConfigManager
from services.logging_manager import LoggingManager
from controllers.main_controller import MainController
from ui.progress import ProgressReporter
from models.config import OutputConfig, OCRConfig


def setup_logging(app_cfg):
    """配置日志输出

    函数级注释：
    - 使用项目中的 LoggingManager 按 AppConfig.logging 设置统一日志格式（控制台 + 文件）。
    - 避免重复添加处理器导致日志重复输出。
    """
    LoggingManager().setup(app_cfg)


def compute_natural_scroll_params(window_height: int, direction: str):
    """根据窗口高度与方向估算自然滚动参数范围

    函数级注释：
    - 通过窗口高度简单估计每次滚动距离与间隔范围，使滚动更贴近真实用户行为；
    - 对于较高窗口，增加滚动距离并适度降低停顿；较低窗口则相反；
    - 返回 (distance_range, interval_range) 元组，供高级扫描函数使用。
    """
    # 基于窗口高度的简易估算（像素和秒）
    if window_height is None or window_height <= 0:
        return (180, 260), (0.25, 0.45)

    base = max(600, min(window_height, 1400))  # 截断到合理范围
    # 距离范围：窗口高度的 18%-26%
    d_min = int(base * 0.18)
    d_max = int(base * 0.26)
    # 时间间隔范围：0.25-0.45 秒，较高窗口略微降低停顿（更顺畅）
    i_min = 0.22 if base > 1000 else 0.27
    i_max = 0.38 if base > 1000 else 0.48
    # 方向对距离影响（向下滚动时适度减少距离以提升信息密度）
    if direction == "down":
        d_min = int(d_min * 0.85)
        d_max = int(d_max * 0.85)
    return (d_min, d_max), (i_min, i_max)


def parse_cli_args():
    """解析命令行参数

    函数级注释：
    - 提供窗口定位、滚动控制、OCR 语言与输出格式等常用选项；
    - 保持参数命名与项目其它 CLI 一致以减少学习成本。
    """
    parser = argparse.ArgumentParser(description="一键自动化微信聊天 OCR 扫描")
    parser.add_argument('--direction', choices=['up', 'down'], default='up', help='滚动方向')
    parser.add_argument('--max-scrolls', type=int, default=60, help='最大滚动次数')
    parser.add_argument('--max-scrolls-per-minute', type=int, default=40, help='每分钟滚动上限')
    parser.add_argument('--spm-range', help='每分钟滚动数量区间，格式: min,max（优先生效）')
    parser.add_argument('--full-fetch', action='store_true', help='尽可能一次性抓取全部聊天内容（大幅提高滚动上限并在到达边缘时停止）')
    parser.add_argument('--go-top-first', action='store_true', help='扫描前先滚动到聊天记录顶部（配合 direction=down 可自顶向下全量覆盖）')
    parser.add_argument('--scroll-delay', type=float, help='滚动延迟秒数（留空自动估算）')
    parser.add_argument('--window-title', dest='title_override', help='窗口标题覆盖（用于窗口定位失败时）')
    parser.add_argument('--chat-area', help='聊天区域坐标覆盖，格式 x,y,width,height')
    parser.add_argument('--ocr-lang', help='OCR 语言（默认取配置文件，例如 ch）')
    parser.add_argument('--formats', help='导出格式，逗号分隔，例如 json,csv,txt,md')
    parser.add_argument('--output', help='输出目录（覆盖配置文件目录）')
    parser.add_argument('--filename-prefix', default='auto_wechat_scan', help='输出文件名前缀')
    parser.add_argument('--dry-run', action='store_true', help='不写消息、媒体、检查点或诊断日志；仅在控制台输出统计')
    parser.add_argument('--skip-empty', action='store_true', help='当结果为空时跳过保存')
    parser.add_argument('--verbose', action='store_true', help='详细日志模式')
    parser.add_argument('--resume', help='从 checkpoint.json 恢复；不同时接受其他扫描参数')
    parser.add_argument('--timezone', default='Asia/Shanghai', help='微信界面显示时间的时区')
    parser.add_argument('--task-id', help='桌面前端使用的任务 ID')
    parser.add_argument('--privacy-mode', choices=['protect-self', 'full-local'], default='protect-self',
                        help='默认保护绿色气泡；full-local 明确选择完整本地提取')
    return parser.parse_args()


def log_task_summary(logger, messages, stats, session, started_at):
    from datetime import datetime
    started = datetime.fromisoformat(session.state['reference_time']) if session else started_at
    ended = datetime.now().astimezone(started.tzinfo if started else None)
    elapsed = max(0, int((ended-started).total_seconds())) if started else None
    dates = sorted({m.message_time.date() for m in messages if m.message_time is not None})
    streak = longest_streak = 1 if dates else 0
    longest_gap = 0
    for before, after in zip(dates, dates[1:]):
        gap = (after-before).days
        streak = streak+1 if gap == 1 else 1
        longest_streak = max(longest_streak, streak)
        longest_gap = max(longest_gap, gap-1)
    logger.info('=== 任务总结 ===')
    logger.info('开始时间：%s；结束时间：%s；耗时：%s秒', started or '本次 dry-run', ended, elapsed)
    logger.info('本段滚动计数：%s；每分钟滚动：%.1f', stats.get('total_scrolls', 0), stats.get('scrolls_per_minute', 0.0))
    logger.info('累计消息：%d；我的消息：%d；对方消息：%d', len(messages),
                sum(m.sender == '我' for m in messages), sum(m.sender == '对方' for m in messages))
    logger.info('可推断消息日期跨度：%s天；最长连续：%d天；最长间隔：%d天',
                (dates[-1]-dates[0]).days+1 if dates else '未知', longest_streak, longest_gap)
    logger.info('分阶段计数：%s', session.state['counts'] if session else 'dry-run，无文件写入')


def main():
    from contextlib import nullcontext
    from dataclasses import asdict
    from pathlib import Path
    import signal
    from services.scan_session import ScanSession
    from services.storage_manager import StorageManager
    from services.message_codec import message_record
    from services.atomic_io import atomic_text_writer

    args = parse_cli_args()
    app_cfg = ConfigManager().get_config()
    resuming = bool(args.resume)
    if resuming:
        if any(t.startswith('--') and t not in {'--resume', '--verbose'} for t in sys.argv[1:]):
            raise ValueError('--resume 使用检查点内保存的参数，请勿同时传入其他扫描参数')
        session = ScanSession(args.resume)
        from argparse import Namespace
        args = Namespace(**session.state['options'])
        out_cfg = OutputConfig(**args.output_config)
        ocr_cfg = OCRConfig(**args.ocr_config)
    else:
        if args.max_scrolls < 1 or args.max_scrolls_per_minute < 1:
            raise ValueError('滚动次数与速率必须为正数')
        if args.chat_area:
            area = tuple(map(int, args.chat_area.split(',')))
            if len(area) != 4 or min(area[2:]) <= 0:
                raise ValueError('chat-area 必须为有效的 x,y,width,height')
        if args.spm_range:
            rate = tuple(map(int, args.spm_range.split(',')))
            if len(rate) != 2 or rate[0] <= 0 or rate[1] < rate[0]:
                raise ValueError('spm-range 必须为有效正数区间')
        if args.scroll_delay is not None and args.scroll_delay <= 0:
            raise ValueError('scroll-delay 必须为正数')
        formats = [f.strip().lower() for f in args.formats.split(',')] if args.formats else (app_cfg.output.formats or [app_cfg.output.format])
        if not formats or any(f not in {'json', 'csv', 'txt', 'md'} for f in formats):
            raise ValueError('支持的最终格式为 json,csv,txt,md')
        if Path(args.filename_prefix).name != args.filename_prefix or args.filename_prefix in {'', '.', '..'}:
            raise ValueError('无效的文件名前缀')
        out_cfg = OutputConfig(**asdict(app_cfg.output))
        out_cfg.directory = str(Path(args.output or out_cfg.directory).resolve())
        out_cfg.formats, out_cfg.format = list(dict.fromkeys(formats)), formats[0]
        ocr_cfg = OCRConfig(**asdict(app_cfg.ocr))
        if args.ocr_lang:
            ocr_cfg.language = args.ocr_lang
        args.output_config, args.ocr_config = asdict(out_cfg), asdict(ocr_cfg)
        if args.full_fetch:
            args.max_scrolls = max(2000, args.max_scrolls)
        from zoneinfo import ZoneInfo
        ZoneInfo(args.timezone)
        session = None if args.dry_run else ScanSession.create(out_cfg.directory, vars(args), args.task_id)
    from datetime import datetime
    from zoneinfo import ZoneInfo
    started_at = datetime.now(ZoneInfo(args.timezone))
    if args.dry_run:
        logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    else:
        setup_logging(app_cfg)
    logger = logging.getLogger(__name__)
    logger.info('采集范围：%s', '保护绿色气泡（不参与完整提取）' if args.privacy_mode == 'protect-self' else '完整本地提取')
    if session:
        logger.info('任务恢复数据：%s', session.path)
    with session.lock() if session else nullcontext():
        if resuming and session.state['status'] == 'completed':
            raise ValueError('任务已完成；请使用合并工具读取已有 JSONL，不重复启动扫描')
        controller = MainController()
        from services.capture_guard import require_frontmost_wechat
        controller.capture_guard = lambda: require_frontmost_wechat(controller.scroll.get_chat_area_bounds())
        controller.ocr.config = ocr_cfg
        if args.title_override:
            controller.scroll.set_title_override(args.title_override)
        if args.chat_area:
            area = tuple(map(int, args.chat_area.split(',')))
            if len(area) != 4 or min(area[2:]) <= 0:
                raise ValueError('chat-area 必须为有效的 x,y,width,height')
            controller.scroll.set_override_chat_area(area)
        if session:
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: setattr(session, 'stop_requested', True))
        controller.scroll.ensure_window_ready(retries=3, delay=.4)
        if args.go_top_first and not resuming:
            controller.scroll_to_top()
        distance, interval = compute_natural_scroll_params(controller.scroll.get_window_height() or 900, args.direction)
        if args.scroll_delay is not None:
            interval = (max(.05, args.scroll_delay), max(interval[1], args.scroll_delay + .1))
        spm_range = tuple(map(int, args.spm_range.split(','))) if args.spm_range else None
        storage = None if args.dry_run else StorageManager(out_cfg)
        stream = Path(out_cfg.directory) / f'{args.filename_prefix}_{session.state["task_id"]}.jsonl' if session else None
        if session:
            # Rebuild a filtered stream from the authoritative committed journal.
            # This removes interrupted tails and any unacknowledged append on restart.
            with atomic_text_writer(stream) as f:
                for m in storage._apply_output_filters(session.messages):
                    if not args.skip_empty or m.content.strip():
                        import json
                        f.write(json.dumps(storage._message_to_dict(m), ensure_ascii=False) + '\n')
        def on_batch(batch):
            if storage:
                filtered = [m for m in batch if m.content.strip()] if args.skip_empty else batch
                storage.append_messages_to_file(filtered, stream, 'jsonl')
        try:
            messages = controller.advanced_scan_chat_history(
                max_scrolls=args.max_scrolls, direction=args.direction, stop_at_edges=True,
                scroll_distance_range=distance, scroll_interval_range=interval,
                max_scrolls_per_minute=args.max_scrolls_per_minute, spm_range=spm_range,
                on_batch_parsed=on_batch, output_dir=out_cfg.directory,
                session=session, save_media=not args.dry_run, privacy_mode=args.privacy_mode)
            if storage:
                filtered = [m for m in messages if m.content.strip()] if args.skip_empty else messages
                rows = storage._apply_output_filters(filtered)
                if rows or not args.skip_empty:
                    if out_cfg.aggressive_dedup:
                        rows = storage._deduplicate(rows)
                    # A resumed task exports a complete snapshot, not only rows absent
                    # from a previous stopped-task export in the directory index.
                    final_cfg = OutputConfig(**asdict(out_cfg))
                    final_cfg.enable_deduplication = False
                    paths = StorageManager(final_cfg).save_messages_multiple(rows, args.filename_prefix, out_cfg.formats)
                    for path in paths:
                        logger.info('最终导出：%s', path)
                with atomic_text_writer(stream) as f:
                    import json
                    for m in rows:
                        f.write(json.dumps(storage._message_to_dict(m), ensure_ascii=False) + '\n')
                session.state['counts'].update(output_filtered=len(messages) - len(rows), written_messages=len(rows))
                session.finish('stopped' if session.stop_requested else 'completed')
            log_task_summary(logger, messages, controller.get_last_scroll_stats() or {}, session, started_at)
        except BaseException:
            if session and session.state['status'] != 'needs_position':
                session.finish('failed')
            raise


if __name__ == '__main__':
    main()
