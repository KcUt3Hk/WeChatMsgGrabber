"""
高级滚动控制器 - 实现微信聊天界面的自动化操作流程
支持渐进式滑动、惯性效果、位置监控和智能终止条件检测
"""
import time
import random
import logging
import os
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from services.atomic_io import atomic_image_save
from services.native_scroll import scroll_pixels
from typing import Optional, Tuple, List, Dict, Any
import pyautogui
from PIL import Image
import numpy as np

from models.data_models import WindowInfo, Rectangle, MessageType, Message
from services.auto_scroll_controller import AutoScrollController
from services.image_preprocessor import ImagePreprocessor
from services.ocr_processor import OCRProcessor
from services.image_validator import ImageValidator
from services.image_deduplicator import ImageDeduplicator
from services.config_manager import ConfigManager
from services.message_tracker import FrameMessageTracker
from services.ocr_layout import layout_on_source


class AdvancedScrollController(AutoScrollController):
    """高级滚动控制器，支持渐进式滑动、惯性效果和智能终止检测"""
    
    def __init__(self, 
                 scroll_speed: int = 2, 
                 scroll_delay: float = 1.0,
                 scroll_distance_range: Tuple[int, int] = (200, 300),
                 scroll_interval_range: Tuple[float, float] = (0.3, 0.5),
                 inertial_effect: bool = True,
                 enable_watchdog: Optional[bool] = None,
                 watchdog_interval: float = 5.0,
                 on_state_captured: Optional[Any] = None):
        """
        初始化高级滚动控制器
        
        Args:
            scroll_speed: 基础滚动速度 (1-10)
            scroll_delay: 滚动延迟时间
            scroll_distance_range: 每次滑动距离范围 (像素)
            scroll_interval_range: 滑动间隔时间范围 (秒)
            inertial_effect: 是否启用滑动惯性效果
            enable_watchdog: 是否启用看门狗线程（默认通过环境变量控制）
            watchdog_interval: 看门狗心跳检查间隔（秒）
            on_state_captured: 状态捕获回调函数，签名 func(state: dict)
        """
        # 传递看门狗配置到父类，父类将基于环境变量或参数决定是否开启
        super().__init__(scroll_speed, scroll_delay, enable_macos_fallback=None, enable_watchdog=enable_watchdog, watchdog_interval=watchdog_interval)
        self.scroll_distance_range = scroll_distance_range
        self.scroll_interval_range = scroll_interval_range
        self.inertial_effect = inertial_effect
        self.on_state_captured = on_state_captured
        self.logger = logging.getLogger(__name__)
        
        # 初始化图像预处理器
        self.pre = ImagePreprocessor()
        
        # 初始化图片去重器 (汉明距离阈值 5，按位相同比例约 92.2%)
        self.deduplicator = ImageDeduplicator(threshold=5)
        
        # 初始化 OCR 和解析器（延迟加载，避免多实例开销）
        # 函数级注释：
        # - OCRProcessor 初始化开销极大（加载模型），必须在类级别单例维护；
        # - 之前在 _capture_scroll_state 中重复初始化导致每次滚动耗时激增（15s+）；
        # - 现改为成员变量，并在 progressive_scroll 启动时按需初始化。
        self.ocr = None
        self.parser = None
        self.message_tracker = FrameMessageTracker()
        self._motion_image = None
        self.session = None
        self.capture_guard = None
        self._validated_resume_capture = False
        self.save_media = True
        self.privacy_mode = 'protect-self'
        self._protected_regions = []
        self.counts = {'detected_messages': 0, 'dedup_removed': 0, 'empty_ocr_frames': 0,
                       'privacy_regions': 0, 'privacy_filtered_regions': 0, 'verified_motion_frames': 0}
        
        # 滚动状态跟踪
        self.history_capacity = 32
        self.scroll_history = deque(maxlen=self.history_capacity)
        self._image_history = deque()
        self._captured_frames = 0
        self._observed_messages = 0
        self.current_position: Optional[Tuple[int, int]] = None
        self.start_time: Optional[float] = None
        
        # 配置pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.1

    def progressive_scroll(self, 
                         direction: str = "up", 
                         max_scrolls: int = 50,
                         target_content: Optional[str] = None,
                         stop_at_edges: bool = True,
                         max_duration: Optional[float] = None,
                         retain_full_history: Optional[bool] = None) -> List[Dict[str, Any]]:
        """
        执行渐进式滚动操作
        
        Args:
            direction: 滚动方向 ("up" 或 "down")
            max_scrolls: 最大滚动次数
            target_content: 目标内容关键词，检测到则停止
            stop_at_edges: 是否在到达边缘时停止
            max_duration: 最大运行时长（秒），达到后触发超时告警并停止
            retain_full_history: 是否保留完整返回历史；默认回调模式只保留最近32帧
            
        Returns:
            滚动过程中捕获的消息和状态信息列表
        """
        # Streaming callers consume every frame in their callback. Retain only
        # a bounded diagnostic tail. Legacy collectors without a callback keep
        # the complete returned message history unless explicitly overridden.
        if retain_full_history is None:
            retain_full_history = self.on_state_captured is None
        results = [] if retain_full_history else deque(maxlen=self.history_capacity)
        self.scroll_history = deque(maxlen=self.history_capacity)
        self._image_history.clear()
        self._captured_frames = self._observed_messages = 0
        self.end_time = None
        self._motion_image = None
        self._validated_resume_capture = False
        if self.session and self.session.state.get('tracker'):
            self.message_tracker = FrameMessageTracker.restore(self.session.state['tracker'])
            self.counts.update(self.session.state.get('counts', {}))
        else:
            self.message_tracker = FrameMessageTracker(direction)
        self.start_time = time.time()
        # 如启用看门狗则启动后台心跳线程
        if not self.session:
            self.start_watchdog()
        
        # 确保 OCR 引擎就绪
        try:
            from services.ocr_processor import OCRProcessor
            from services.message_parser import MessageParser
            
            if self.ocr is None:
                self.logger.debug("DEBUG: Instantiating OCRProcessor")
                self.ocr = OCRProcessor()
            if not self.ocr.is_engine_ready():
                self.logger.info("正在初始化 OCR 引擎...")
                self.logger.debug("DEBUG: Calling self.ocr.initialize_engine()")
                self.ocr.initialize_engine()
                self.logger.debug("DEBUG: self.ocr.initialize_engine() returned")
                
            if self.parser is None:
                self.logger.debug("DEBUG: Instantiating MessageParser")
                self.parser = MessageParser()
        except Exception as e:
            self.logger.error(f"OCR引擎初始化失败: {e}", exc_info=True)
            if self.session:
                raise
            return list(results)

        # 定位初始位置
        self.logger.debug("DEBUG: Calling _locate_initial_position()")
        if not self._locate_initial_position():
            self.logger.error("无法定位初始滚动位置")
            if self.session:
                raise RuntimeError("无法定位初始聊天区域")
            return list(results)
        self.logger.debug(f"DEBUG: Initial position located: {self.current_position}")
        
        if self.session:
            self.session.validate_view(self._current_view())
            self._validated_resume_capture = self.session.state.get('view') is not None
            if not self.session.boundary(self._current_view):
                return list(results)
        scroll_count = self.session.state['frames'] if self.session else 0
        consecutive_no_change = 0
        
        while scroll_count < max_scrolls:
            scroll_count += 1
            # 心跳日志与资源监控
            self._heartbeat_log(scroll_count)
            # 可选的超时检测
            if max_duration is not None and (time.time() - self.start_time) > max_duration:
                self.logger.warning(f"达到最大运行时长 {max_duration}s，停止滚动")
                break
            # 滚动前确保窗口就绪
            self.ensure_window_ready(retries=1, delay=0.2)
            
            # 记录当前状态
            current_state = self._capture_scroll_state(scroll_count)
            results.append(current_state)
            
            if self.session and not self.session.boundary(self._current_view):
                break

            # 检查终止条件（依据方向进行边缘判断）
            # 函数级注释：
            # - 当 direction="up" 时，边缘检测使用 is_at_top；
            # - 当 direction="down" 时，边缘检测使用 is_at_bottom；
            # - 这样在 CLI 从顶部开始向下扫描的场景下，不会因为“已在顶部”而误触发终止。
            # - 修改：前2次滚动不进行边缘检测，防止因初始位置检测误判（如“微小滚动未造成视觉变化”）导致过早终止。
            should_check_edge = stop_at_edges and (scroll_count > 2)
            if self._check_stop_conditions(current_state, target_content, should_check_edge, direction):
                self.logger.info(f"满足终止条件，停止滚动 (第{scroll_count}次滚动)")
                break
            
            # 执行渐进式滚动
            scroll_success = self._execute_progressive_scroll(direction, scroll_count)
            if not scroll_success:
                self.logger.warning(f"第{scroll_count}次滚动失败，尝试窗口重试并再次滚动")
                # 尝试窗口重试
                if self.ensure_window_ready(retries=2, delay=0.3):
                    # 再次尝试一次滚动
                    if not self._execute_progressive_scroll(direction, scroll_count):
                        self.logger.warning(f"第{scroll_count}次滚动二次尝试失败")
                        break
                else:
                    break
            
            # 添加随机延迟
            delay = random.uniform(*self.scroll_interval_range)
            time.sleep(delay)

            # 偶发微暂停：模拟人为停顿，降低固定节律风险
            try:
                if random.random() < 0.12:  # 约每8-9次触发一次
                    extra_pause = random.uniform(1.2, 2.6)
                    self.logger.debug(f"微暂停 {extra_pause:.2f}s 以降低节律")
                    time.sleep(extra_pause)
            except Exception:
                pass
            
            
            # 检查内容变化
            if len(self.scroll_history) >= 2:
                last_state = self.scroll_history[-2]
                if self._compare_content(last_state["screenshot"], current_state["screenshot"]):
                    consecutive_no_change += 1
                    if consecutive_no_change >= 3:
                        self.logger.info("连续3次滚动内容无变化，停止滚动")
                        break
                else:
                    consecutive_no_change = 0

            # 内存管理：仅保留最近若干次滚动的截图，释放历史截图以避免长时间滚动出现内存压力
            # 函数级注释：
            # - 该策略避免在 max_scrolls 较大（例如 1000+）时占用过多内存；
            # - 保留最近 3 次以保障内容比较（last vs current），并兼容后续扩展；
            # - 同时清理截图缓存，减少驻留内存对象。
            self._prune_history_images(keep_last=3)
            self.clear_screenshot_cache()
        
        # 停止看门狗
        self.stop_watchdog()
        self.end_time = time.time()
        return list(results)

    def set_spm_range(self, spm_min: int, spm_max: int) -> None:
        """设置滚动速率的每分钟区间（min,max），委托给基础控制器。"""
        try:
            super().set_spm_range(spm_min, spm_max)
        except Exception:
            pass

    def _save_image_messages(self, messages: List[Any], screenshot: Image.Image) -> None:
        """
        保存图片类型的消息内容
        
        函数级注释：
        - 遍历解析出的消息，识别 Image 类型消息；
        - 基于消息的 rect 属性从完整截图中裁剪出图片区域；
        - 过滤过小尺寸（如 50x50 以下）以排除误识别或纯色块；
        - 保存图片到 output/images 并更新消息 content 为文件路径。
        """
        if not screenshot or not messages:
            return

        cfg_mgr = ConfigManager()
        try:
            cfg = cfg_mgr.get_config()
            base_out_dir = (cfg.output.directory if cfg and cfg.output else None) or "./output"
        except Exception:
            base_out_dir = "./output"

        base_out_dir = getattr(self, "_images_output_dir", None) or base_out_dir
        images_dir = os.path.join(os.path.abspath(base_out_dir), "images")
        os.makedirs(images_dir, exist_ok=True)

        for msg in messages:
            # 检查消息类型 (MessageType.IMAGE)
            # 修复：Message 对象属性为 message_type 而非 type
            msg_type = getattr(msg, 'message_type', getattr(msg, 'type', None))
            
            if msg_type in (MessageType.IMAGE, MessageType.STICKER) or (
                msg_type == MessageType.UNKNOWN and not (getattr(msg, "content", "") or "").strip()
            ):
                # 修复：Message 对象属性为 original_region 而非 rect
                region = getattr(msg, 'original_region', getattr(msg, 'rect', None))
                
                if region:
                    try:
                        # 获取图片区域坐标
                        x, y = int(region.x), int(region.y)
                        w, h = int(region.width), int(region.height)
                        
                        # 增加调试日志
                        self.logger.info(f"Processing image msg {msg.id}: region=({x}, {y}, {w}, {h}), screenshot_size={screenshot.size}")

                        # 检查坐标有效性
                        img_w, img_h = screenshot.size
                        
                        # 边界检查
                        if x < 0 or y < 0 or x + w > img_w or y + h > img_h:
                             self.logger.warning(f"Coordinates out of bounds for msg {msg.id}: {x},{y},{w},{h} vs {screenshot.size}")
                             x = max(0, x)
                             y = max(0, y)
                             w = min(w, img_w - x)
                             h = min(h, img_h - y)
                        
                        # 过滤无效或过小的区域（修复 50x50 纯白图片问题）
                        if w > 50 and h > 50:
                            # 裁剪图片
                            cropped = screenshot.crop((x, y, x + w, y + h))

                            # [NEW] 内容校验：排除纯色块或无效内容
                            if not ImageValidator.is_valid_image_content(cropped):
                                self.logger.warning(f"Rejected image msg {getattr(msg, 'id', 'unknown')}: Content validation failed (likely chat bubble/UI screenshot).")
                                msg.content = "[Invalid Image - Likely Text Bubble]"
                                try:
                                    msg.message_type = MessageType.UNKNOWN
                                except Exception:
                                    pass
                                continue
                            
                            # [NEW] 图片去重：基于内容相似度过滤重复图片
                            if self.deduplicator.is_duplicate(cropped):
                                self.logger.info(f"Skipped duplicate image msg {getattr(msg, 'id', 'unknown')}")
                                # 标记为重复，不保存文件，但保留消息记录（或者标记为重复内容）
                                msg.content = "[Duplicate Image]"
                                # 也可以选择保留上一张图片的路径，这里简单标记
                                continue

                            # 生成文件名 (优先使用 msg.id 以支持去重)
                            if hasattr(msg, 'id') and msg.id:
                                filename = f"{msg.id}.png"
                            else:
                                filename = f"{uuid.uuid4().hex}.png"
                            
                            filepath = os.path.join(images_dir, filename)
                            
                            # 保存图片
                            atomic_image_save(cropped, Path(filepath))
                            
                            # 注册到去重器
                            self.deduplicator.add_image(cropped, filepath)
                            
                            # 更新消息内容为图片路径
                            msg.content = filepath
                            try:
                                if getattr(msg, "message_type", None) == MessageType.UNKNOWN:
                                    msg.message_type = MessageType.IMAGE
                            except Exception:
                                pass
                            self.logger.info(f"Saved image for msg {msg.id} to {filepath}")
                        else:
                            self.logger.info(f"Skipped small image msg {msg.id}: {w}x{h}")
                            
                    except Exception as e:
                        if self.session:
                            raise
                        self.logger.error(f"保存图片消息失败: {e}")

    def _locate_initial_position(self) -> bool:
        """定位初始滚动位置"""
        try:
            # 获取聊天区域边界
            chat_area = self.get_chat_area_bounds()
            if not chat_area:
                return False
            
            # 计算初始滚动位置（聊天区域中心）
            self.current_position = (
                chat_area.x + chat_area.width // 2,
                chat_area.y + chat_area.height // 2
            )
            
            self.logger.info(f"初始滚动位置: {self.current_position}")
            return True
            
        except Exception as e:
            self.logger.error(f"定位初始位置失败: {e}")
            return False

    def _capture_checked_view(self):
        if self.capture_guard:
            self.capture_guard()
        return self.capture_current_view()

    def _prepare_screenshot(self, image):
        if self.privacy_mode not in {'protect-self', 'full-local'}:
            raise ValueError('Unknown privacy mode; refusing unprotected capture')
        if image is None:
            return None
        regions = self.pre.privacy_regions(image) if self.privacy_mode == 'protect-self' else []
        self.counts['privacy_regions'] += len(regions)
        size = image.size
        if self.privacy_mode == 'protect-self':
            image = self.pre.apply_privacy_protection(image)
        image = self._maybe_downscale_image(image, max_width=1400)
        sx, sy = image.width / size[0], image.height / size[1]
        self._protected_regions = [Rectangle(int(r.x * sx), int(r.y * sy),
                                            int(r.width * sx), int(r.height * sy)) for r in regions]
        return image

    def _view_for_image(self, image, regions=(), expected=None):
        from dataclasses import asdict
        from services.view_fingerprint import masked_signature, media_signature
        bounds = self.get_chat_area_bounds()
        view = {'fingerprint': self.ocr._get_image_hash(image),
                'bounds': asdict(bounds) if bounds else None,
                'title': self.current_window.title if self.current_window else None}
        if expected and expected.get('stable_media'):
            signature = expected['stable_media']
            if signature.get('version') != 1 or signature.get('size') != list(image.size):
                raise RuntimeError('Invalid saved viewport signature')
            stable = masked_signature(image, signature['boxes'])
        else:
            stable = media_signature(image, regions) if regions else None
        if stable:
            view['stable_media'] = stable
        return view

    def _current_view(self):
        # Do not increment privacy counters for validation-only screenshots.
        count = self.counts['privacy_regions']
        image = self._prepare_screenshot(self._capture_checked_view())
        self.counts['privacy_regions'] = count
        if image is None:
            raise RuntimeError('Cannot validate the chat viewport')
        expected = self.session.state.get('view') if self.session else None
        return self._view_for_image(image, expected=expected)

    def _capture_scroll_state(self, scroll_count: int) -> Dict[str, Any]:
        """捕获当前滚动状态"""
        # 捕获截图
        raw_screenshot = self._capture_checked_view()
        
        if self.session and raw_screenshot is None:
            raise RuntimeError('Screenshot failed; checkpoint not advanced')
        captured_at = datetime.now().astimezone()
        raw_screenshot = self._prepare_screenshot(raw_screenshot)

        state = {
            "scroll_count": scroll_count,
            "timestamp": time.time(),
            "position": self.current_position,
            # 为降低内存占用，对截图进行可选降采样（保持足够的 OCR 与比较质量）
            # 函数级注释：
            # - 原始截图可能为高分辨率，长时间运行会导致内存压力；
            # - 通过 _maybe_downscale_image 限制最大宽度来降低内存；
            # - 若 capture 失败则保持 None，后续流程具备容错。
            "screenshot": raw_screenshot,
            "window_info": self.current_window,
            "scroll_speed": self.scroll_speed,
            "scroll_delay": self.scroll_delay
        }
        
        text_regions = []
        stationary = False
        expected = confirmed_view = None
        # 提取当前可视内容
        if state["screenshot"]:
            try:
                # 使用预初始化的 OCR 实例
                # 函数级注释：
                # - 复用 self.ocr 避免重复加载模型（节省 2-5s/次）；
                # - 若 OCR 未就绪（异常情况），尝试临时初始化作为兜底。
                if self.ocr is None or not self.ocr.is_engine_ready():
                     from services.ocr_processor import OCRProcessor
                     if self.ocr is None:
                         self.ocr = OCRProcessor()
                     self.ocr.initialize_engine()
                
                if self.parser is None:
                    from services.message_parser import MessageParser
                    self.parser = MessageParser()
                
                # 预处理图像
                optimized = self.optimize_screenshot_quality(state["screenshot"])
                preprocessed = self.pre.preprocess_for_ocr(optimized)
                
                # 提取文本区域 (优先使用区域检测，与 MainController 保持一致)
                text_regions = []
                try:
                    region_results = self.ocr.detect_and_process_regions(preprocessed)
                    text_regions = [tr for tr, _ in region_results]
                except Exception as e:
                    self.logger.warning(f"区域检测失败，回退到整图 OCR: {e}")
                
                if not text_regions:
                    self.logger.debug("区域检测未发现文本，尝试整图 OCR")
                    text_regions = self.ocr.extract_text_regions(preprocessed)

                text_regions = layout_on_source(text_regions,state["screenshot"])
                ocr_region_count = len(text_regions)
                if self._protected_regions:
                    def overlaps(region):
                        r = region.bounding_box
                        return any(r.x < b.x + b.width and r.x + r.width > b.x
                                   and r.y < b.y + b.height and r.y + r.height > b.y
                                   for b in self._protected_regions)
                    text_regions = [r for r in text_regions if not overlaps(r)]
                messages = self.parser.parse(text_regions, captured_at=captured_at, frame_width=state["screenshot"].width)
                from services.frame_motion import verified_vertical_shift
                fingerprint = self.ocr._get_image_hash(state['screenshot'])
                pixel_shift = None
                if fingerprint != self.message_tracker.fingerprint:
                    pixel_shift = verified_vertical_shift(
                        self._motion_image, state['screenshot'], self.message_tracker.direction)
                from services.view_fingerprint import region_pixel_fingerprints, views_match
                expected = self.session.state.get('view') if self.session else None
                confirmed_view = self._view_for_image(state['screenshot'], expected=expected) if expected else None
                stationary = bool(self._validated_resume_capture and expected
                                  and views_match(expected, confirmed_view))
                fresh = self.message_tracker.assign(
                    messages, fingerprint, frame_size=state['screenshot'].size, pixel_shift=pixel_shift,
                    stationary=stationary,
                    region_fingerprints=region_pixel_fingerprints(state['screenshot'], messages),
                )
                self._validated_resume_capture = False
                self._motion_image = state['screenshot']
                self.counts['verified_motion_frames'] += int(pixel_shift is not None)
                self.counts['detected_messages'] += len(messages)
                self.counts['dedup_removed'] += len(messages) - len(fresh)
                self.counts['empty_ocr_frames'] += int(ocr_region_count == 0)
                self.counts['privacy_filtered_regions'] += ocr_region_count - len(text_regions)
                
                # 保存图片消息
                # 函数级注释：
                # - 解析完成后立即调用 _save_image_messages；
                # - 确保消息对象中的图片路径被更新为本地文件路径；
                # - 同时利用当前内存中的 screenshot 进行裁剪，避免后续需要重新加载。
                if self.save_media:
                    self._save_image_messages(fresh, state["screenshot"])
                
                state["messages"] = messages
                state["message_count"] = len(messages)
                state["content_summary"] = self._summarize_content(messages)
                
            except Exception as e:
                if self.session:
                    raise
                self.logger.warning(f"内容提取失败: {e}")
                state["messages"] = []
                state["message_count"] = 0
                state["content_summary"] = ""
        
        state['view'] = self._view_for_image(state['screenshot'], text_regions) if state['screenshot'] else None
        if state['screenshot'] is not None and stationary and expected.get('stable_media'):
            state['view'] = confirmed_view
        state['tracker'] = self.message_tracker.snapshot()
        state['counts'] = dict(self.counts)
        # 触发回调（如果存在）
        if self.on_state_captured:
            try:
                self.on_state_captured(state)
            except Exception as e:
                if self.session:
                    raise
                self.logger.warning(f"状态捕获回调执行失败: {e}")

        self.scroll_history.append(state)
        self._image_history.append(state)
        self._captured_frames += 1
        self._observed_messages += state.get('message_count',0)
        self._prune_history_images(keep_last=3)
        return state

    def _execute_progressive_scroll(self, direction: str, scroll_count: int) -> bool:
        """执行渐进式滚动"""
        if self.capture_guard:
            self.capture_guard()
        try:
            # 计算滚动距离（渐进式调整）
            base_distance = random.randint(*self.scroll_distance_range)
            
            # 根据滚动次数调整距离（避免固定模式）
            if scroll_count % 5 == 0:
                # 每5次滚动进行一次较大距离滚动
                scroll_distance = base_distance * 1.5
            else:
                scroll_distance = base_distance
            
            # 添加惯性效果
            if self.inertial_effect:
                scroll_distance = self._apply_inertial_effect(scroll_distance, direction)
            
            # 执行滚动
            bounds = self.get_chat_area_bounds()
            limit = max(1, int(bounds.height * .25)) if bounds else 200
            scroll_amount = max(1, min(limit, int(scroll_distance * self.scroll_speed / 2)))
            # 执行前进行节流
            self.throttle_if_needed()
            # 若窗口失效则进行快速重试
            if not self._override_chat_area and (not self.current_window or not self.is_window_valid()):
                self.ensure_window_ready(retries=1, delay=0.2)
            
            if self.capture_guard:
                self.capture_guard()
            signed_amount = scroll_amount if direction.lower() == 'up' else -scroll_amount
            scroll_pixels(signed_amount, self.current_position[0], self.current_position[1],
                          pyautogui, guard=self.capture_guard)

            self.logger.debug(f"第{scroll_count}次滚动: {direction} {scroll_amount}像素")
            
            # 更新位置估计（模拟真实滑动效果）
            self._update_position_estimate(direction, scroll_distance)
            
            return True
            
        except Exception as e:
            self.logger.error(f"滚动执行失败: {e}")
            return False

    def _heartbeat_log(self, scroll_count: int) -> None:
        """
        输出心跳日志，包括滚动计数与可选资源占用（CPU/内存）信息。

        函数级注释：
        - 使用 psutil（若可用）获取系统 CPU 使用率与当前进程内存占用；
        - 若不可用则仅输出基础心跳信息；
        - 该方法在 progressive_scroll 循环中调用，用于长时运行可观测性增强。
        """
        cpu_info = "N/A"
        mem_info = "N/A"
        try:
            import psutil  # 类型: 忽略依赖，若不存在则走 except
            cpu_info = f"{psutil.cpu_percent(interval=None)}%"
            process = psutil.Process()
            mem = process.memory_info()
            mem_info = f"RSS={mem.rss/1024/1024:.1f}MB VMS={mem.vms/1024/1024:.1f}MB"
        except Exception:
            pass
        self.logger.debug(f"心跳: 第{scroll_count}次滚动 | CPU={cpu_info} | MEM={mem_info}")

    def _prune_history_images(self, keep_last: int = 2) -> None:
        """Release only newly expired images; never walk the full scan history."""
        keep_last = max(1, keep_last)
        while len(self._image_history) > keep_last:
            self._image_history.popleft()['screenshot'] = None

    def _maybe_downscale_image(self, image: Optional[Image.Image], max_width: int = 1200) -> Optional[Image.Image]:
        """在不显著影响 OCR 的情况下，对截图进行可选降采样以减小内存占用。

        函数级注释：
        - 若 image 为 None 或宽度不超过 max_width，则原样返回；
        - 使用按比例缩放保持纵横比，避免引入几何失真；
        - 缩放后的图像仍可用于内容比较与 OCR 预处理。"""
        try:
            if image is None:
                return None
            w, h = image.size
            if w <= max_width:
                return image
            scale = max(0.1, float(max_width) / float(w))
            new_w = int(w * scale)
            new_h = max(1, int(h * scale))
            return image.resize((new_w, new_h))
        except Exception:
            # 若缩放失败，返回原始图像以保证流程不中断
            return image

    def _apply_inertial_effect(self, base_distance: int, direction: str) -> int:
        """应用滑动惯性效果"""
        if len(self.scroll_history) < 2:
            return base_distance
        
        # 计算最近几次滚动的平均速度
        recent_distances = []
        for i in range(min(3, len(self.scroll_history))):
            state = self.scroll_history[-(i+1)]
            # 这里可以基于实际滚动效果调整
            recent_distances.append(base_distance)
        
        avg_distance = sum(recent_distances) / len(recent_distances)
        
        # 添加随机波动模拟惯性
        inertia_factor = random.uniform(0.8, 1.2)
        adjusted_distance = int(avg_distance * inertia_factor)
        
        return max(self.scroll_distance_range[0], 
                  min(adjusted_distance, self.scroll_distance_range[1] * 2))

    def _update_position_estimate(self, direction: str, distance: int):
        """更新位置估计（模拟真实滑动后的位置变化）"""
        if not self.current_position:
            return
        
        # 简单的位置估计模型
        x, y = self.current_position
        
        if direction.lower() == "up":
            # 向上滚动，位置向下移动
            y += distance // 2
        else:
            # 向下滚动，位置向上移动
            y -= distance // 2
        
        # 确保位置在聊天区域内
        chat_area = self.get_chat_area_bounds()
        if chat_area:
            y = max(chat_area.y + 50, min(y, chat_area.y + chat_area.height - 50))
            x = max(chat_area.x + 50, min(x, chat_area.x + chat_area.width - 50))
        
        self.current_position = (x, y)

    def _check_stop_conditions(self, 
                             current_state: Dict[str, Any], 
                             target_content: Optional[str],
                             stop_at_edges: bool,
                             direction: str = "up") -> bool:
        """
        检查终止条件。

        函数级注释：
        - 如果提供了 target_content，则在当前摘要包含该内容时终止；
        - 当 stop_at_edges 为 True 时，根据滚动方向进行边缘检测：
          * direction="up" 使用 is_at_top()
          * direction="down" 使用 is_at_bottom()
        - 另外检测用户通过将鼠标移动到屏幕角落的方式进行的 FAILSAFE 中断。
        """
        # 检查目标内容
        if target_content and current_state.get("content_summary"):
            if target_content.lower() in current_state["content_summary"].lower():
                self.logger.info(f"检测到目标内容: {target_content}")
                return True
        
        # 检查是否到达边缘
        if stop_at_edges and self._is_at_edge(direction):
            self.logger.info("检测到到达聊天记录边缘")
            return True
        
        # 检查用户中断（通过pyautogui的FAILSAFE机制）
        try:
            # 检查鼠标是否移动到屏幕角落（用户中断）
            mouse_x, mouse_y = pyautogui.position()
            screen_width, screen_height = pyautogui.size()
            
            if (mouse_x <= 10 and mouse_y <= 10) or \
               (mouse_x >= screen_width - 10 and mouse_y <= 10) or \
               (mouse_x <= 10 and mouse_y >= screen_height - 10) or \
               (mouse_x >= screen_width - 10 and mouse_y >= screen_height - 10):
                self.logger.info("检测到用户中断（鼠标移动到屏幕角落）")
                return True
                
        except:
            pass
        
        return False

    def _is_at_edge(self, direction: str) -> bool:
        """
        检查是否到达聊天记录边缘（随滚动方向）。

        函数级注释：
        - 对于向上滚动，边缘即顶部，使用 is_at_top() 判断；
        - 对于向下滚动，边缘即底部，使用 is_at_bottom() 判断；
        - 对于未知方向，返回 False，不进行边缘终止。
        """
        try:
            dirn = (direction or "").lower()
            if dirn == "up":
                return self.is_at_top()
            elif dirn == "down":
                return self.is_at_bottom()
            else:
                return False
        except Exception as e:
            self.logger.debug(f"边缘检测异常（direction={direction}）：{e}")
            return False

    def _compare_content(self, img1: Image.Image, img2: Image.Image) -> bool:
        """比较两个截图的内容相似度"""
        try:
            return self._compare_screenshots(img1, img2, threshold=0.98)
        except:
            return False

    def _summarize_content(self, messages: List[Any]) -> str:
        """汇总消息内容"""
        if not messages:
            return ""
        
        # 提取前几条消息的内容
        content_lines = []
        for msg in messages[:5]:  # 只取前5条消息
            if hasattr(msg, 'content'):
                content_lines.append(str(msg.content))
            elif isinstance(msg, dict) and 'content' in msg:
                content_lines.append(str(msg['content']))
        
        return " ".join(content_lines)

    def get_scroll_statistics(self) -> Dict[str, Any]:
        """获取滚动统计信息"""
        if not self._captured_frames:
            return {}

        total_messages = self._observed_messages
        end_ts = time.time()
        start_ts = self.start_time or end_ts
        total_time = max(0.0, end_ts - start_ts)
        per_minute = (self._captured_frames / (total_time / 60.0)) if total_time > 0 else 0.0
        
        return {
            "start_time": start_ts,
            "end_time": end_ts,
            "total_scrolls": self._captured_frames,
            "total_messages": total_messages,
            "total_time": total_time,
            "avg_messages_per_scroll": total_messages / self._captured_frames if self._captured_frames else 0,
            "scrolls_per_minute": per_minute,
            "history_count": len(self.scroll_history),
            "retained_images": len(self._image_history),
            "scroll_speed": self.scroll_speed,
            "scroll_delay": self.scroll_delay
        }

    def reset_scroll_state(self):
        """重置滚动状态"""
        self.scroll_history = deque(maxlen=self.history_capacity)
        self._image_history.clear()
        self._captured_frames = self._observed_messages = 0
        self.end_time = None
        self.current_position = None
        self.start_time = None
