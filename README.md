# WeChatMsgGrabber 微信聊天记录获取助手

当前版本：**3.1.0-beta.3，预发布测试版**。

[![Python Tests](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/workflows/tests.yml)

[下载测试版及校验文件](https://github.com/KcUt3Hk/WeChatMsgGrabber/releases/tag/v3.1.0-beta.3)。

通过已登录的微信桌面窗口截图、滚动和本地 OCR，将可见聊天内容导出为结构化文件。支持 Tkinter 桌面界面及 CLI、跨帧消息跟踪、协作暂停和检查点恢复。

**平台风险提示：**微信安全中心 2026 年 12 月的[外挂治理公告转载](https://www.thepaper.cn/newsDetail_forward_34621446)将自动化操控微信及批量管理聊天记录列为治理范围。本工具自动滚动和批量导出聊天记录，存在被认定为外挂及账号受限的风险；不建议继续使用自动扫描。微信是否认定本工具违规，以平台实际规则和处置为准。

断网只能阻止断网期间的网络传输，无法证明微信不会在本地记录信息并于之后上传；也没有证据表明关闭软件后等待 3–7 天或更久能降低风险。不要把离线运行视为规避平台规则或账号风险的方法。已有本地聊天内容能否离线显示取决于微信状态及内容是否已缓存；首次 OCR 还可能需要下载模型。本项目不保证断网扫描可用或安全。请保护聊天内容和其他参与者的隐私。

当前为预发布测试版。OCR 可能漏字、错字或重复识别，图片、贴图和分享卡片分类也可能有误，导出后请检查重要内容。变更见 [发布说明](RELEASE_NOTES.md)。

## 安装

当前桌面运行验证范围为 **macOS arm64、Python 3.12、CPU 推理**。其他平台和 Python 版本尚未完成桌面验收。Python 需提供 Tkinter；离线逻辑测试在 macOS/Linux 上运行。

建议在新虚拟环境中安装，避免多个 OpenCV 发行包相互覆盖：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -c "import tkinter, cv2; print(cv2.__version__)"
```

运行与测试依赖分开，并通过 `constraints-py312.txt` 固定隔离环境解析出的依赖版本。使用 PaddleOCR 3.3.1、PaddlePaddle 3.0.0、PaddleX 3.3.6，以及单一的 OpenCV contrib 4.10.0.84。该约束文件不包含下载摘要，验证范围为 macOS arm64 和 Python 3.12；首次 OCR 使用可能需要从模型提供方下载权重，发布包不包含模型或缓存。

在 macOS“隐私与安全性”中，为实际运行的终端或 Python 解释器开启屏幕录制和辅助功能权限。

## 使用

也提供 GUI 配置入口；GUI 原生扫描兼容性仍在验证，初次使用建议先通过下方 CLI 小批试扫。

```bash
python ui/simple_gui.py
```

打开目标微信会话，设置窗口标题或聊天区域，先检查预览范围，再开始扫描。扫描期间保持目标会话在当前桌面前台、窗口位置稳定。macOS 预览与扫描使用微信窗口独立截图；扫描会检查实际可见窗口和区域边界，切换应用、遮挡或区域失效时停止。绿色气泡保护默认开启，预览与扫描沿用同一保护设置。

预览允许微信与其他工具并排可见；开始扫描后需将输入焦点切回微信。仅看到微信窗口，不代表它已获得前台焦点。

CLI 示例，仅扫描当前准备好的会话区域：

当前推荐的 CLI 入口为 `cli/auto_wechat_scan.py`（扫描）与 `cli/merge_exports.py`（合并）；`cli/run_advanced_scan.py` 等其他扫描脚本属于旧版入口。

```bash
python cli/auto_wechat_scan.py --direction up --max-scrolls 6 \
  --max-scrolls-per-minute 20 --formats json,csv,txt,md --output output
```

- **暂停/继续**：当前批次写盘后确认暂停，继续使用同一进程；暂停满 30 分钟会自动停止并收尾。有充分的稳定文本和画面证据时，允许动态贴图继续播放；视口或文字变化、证据不足时仍停止恢复。
- **停止**：等待当前批次收尾，保存检查点和最终导出。
- **日志**：GUI 界面保留最近 2000 行，完整扫描日志写入 GUI 输出目录；直接运行扫描 CLI 时，文件日志位于 `./logs/extractor.log`，不在 `--output` 目录。
- **重启恢复**：在界面选择已有检查点，或运行下方命令；需保持原会话、区域和最后视口。CLI 的 `--resume` 只能搭配 `--verbose`，路径须以空格传入，不能写作 `--resume=路径`；已完成任务拒绝恢复。无法匹配时停止并保留数据。

```bash
python cli/auto_wechat_scan.py --resume output/.sessions/任务ID/checkpoint.json
```

`--dry-run` 不写消息、媒体、检查点或诊断日志。使用 `--privacy-mode full-local` 会明确关闭绿色气泡保护。默认保护在图片边框、内部颜色及形状证据充分时保留绿色图案；纯绿色卡片、裁切区域等不确定情况仍可能被遮挡，采集前请检查预览。

## 导出与数据

- 普通短回复、Unicode 表情和讨论图片的文字按文本保留；媒体分类依赖明确占位符或视觉区域证据。
- 多行正文按行保留；明确引用另存来源与原文，证据不足时保留可见内容。
- 最终 JSON 是数组，实时文件为 JSONL；CSV 与 JSON 共用核心字段，另支持 TXT 和 Markdown。`auto_wechat_scan.py` 与 GUI 默认 `exclude_fields=["confidence_score", "raw_ocr_text"]`，导出 17 个核心字段；如需保留这两项，在 `config.json` 的 `output.exclude_fields` 显式设为 `[]`。
- `captured_at` 和兼容别名 `timestamp` 表示采集时间；`message_time` 表示可推断的界面消息时间，未知时为 null，同时记录来源和精度。
- 通过位置、顺序、锚点及独立截图位移关联同一消息。恢复后结合相同位置的源像素保留消息身份，减少动画引起的跨进程重复。缺少证据时保留观测；不同时间或位置的合法同文消息分开保存。
- 会话从已提交日志逐条读取历史，用可重建的 SQLite 缓存查询消息身份；恢复与完整导出按流处理，减少消息累积引起的内存增长。SQLite 仅为派生缓存，权威恢复数据仍是日志与检查点。
- `.sessions/` 包含本地恢复数据。导出文件、媒体和日志可能包含聊天内容，应自行保管。

合并既有导出：

```bash
python cli/merge_exports.py --inputs output/batch-a.json output/batch-b.jsonl \
  --outdir output/merged --formats json,csv
```

默认不做全局内容合并。显式使用 `--aggressive-dedup` 可能移除合法重复消息。
上例显式指定输出到 `output/merged`；若省略 `--outdir`，合并器默认写入 `./outputs/merged_full`（复数 `outputs/`），与扫描默认的 `./output`（单数 `output/`）不同。合并器的 `--formats` 仅支持 `json,csv,md`，若含未知格式（如 `txt`），命令以退出码 2 结束，不写入任何合并文件。

## 开发与验证

```bash
python -m pip install -r requirements-test.txt
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests -m unit
python scripts/privacy_scan.py --fail-on-warning
```

离线测试不操作真实桌面，也不下载 OCR 模型。合成数据见 [P1 基准](benchmarks/p1_synthetic_v1/README.md)，完整生产识别路径的最新指标见 [独立合成基准 v2](benchmarks/quality_v2/README.md)，历史结果见 [P2 基准](benchmarks/p2_capture_v1/README.md)，两小时回放方法见 [验证协议](docs/p2_recognition_protocol.md)；使用标注文字的解析测试不等同于 OCR 准确率。完整开发依赖使用 `requirements-dev.txt`。

beta.2 的识别与存储链路在 macOS arm64 上完成 [十小时真实 OCR 合成回放](benchmarks/quality_v2/memory_10h_20261204.json)：实际 36014.935 秒、22366 帧、46592 条持久化记录，暂停/继续、同进程检查点重读及多格式核对各 519 次通过。末小时 RSS 中位数 663.66 MiB，预热后首小时为 889.16 MiB；全程采样峰值 1229.38 MiB，未超过预热峰值。数据、源码及预先固定的内存条件全部通过，方法见 [长期内存协议](docs/long_run_memory_protocol.md)。该结果只适用于本机负载，不代表所有场景都有固定内存上界。

另以 30000 条合成消息隔离测量恢复及四格式导出，采样峰值 RSS 从 572.73 MiB 降至 34.80 MiB，四份导出逐字节相同；此项不加载 OCR，也不衡量扫描速度。显式转换历史为列表、切片或启用激进/跨文件内容去重仍有额外内存开销。

beta.3 本地回归通过 399 项；beta.2 审查快照通过 385 项离线回归；2026-12-07 的 M3 本地回归通过 395 项（新增 5 项发布 CLI 帮助测试和 5 项合并导出参数测试），[macOS/Linux CI](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/workflows/tests.yml?query=branch%3Amain) 按提交运行。已知 72 帧保护模式回归保持 222 条匹配、媒体 12 / 12、文本误判媒体 0，正文字符错误率 10.44%；它不是新的盲测，也不代表真实聊天准确率。

[beta.2 验证](benchmarks/quality_v2/beta2_validation_20261205.json) 在新 Python 3.12 环境完成运行/测试依赖安装、依赖一致性检查、单一 OpenCV 检查、385 项离线回归、隐藏 GUI 启动及合成图片真实 OCR 冒烟。OCR 使用已有本地权重，首次模型下载仍需独立准备。

当前代码另完成四帧生产 CLI 受限原生流程：两次已验证移动、暂停/继续、不同进程恢复和多格式核对通过；22 次观测持久化为 15 条记录，默认过滤 5 条时间项后导出 10 条，关联移除 2 次移动帧重复和 5 次同视口重复，一组同屏合法同文记录分别保留。该有限样本不代表整段聊天准确率；移动后 OCR 文字变化仍可能作为新观测保留。合成十小时回放不覆盖原生窗口或 GUI，GUI 原生截图兼容性、真实标注质量和其他平台仍需独立验证。

开发和打包流程见 [发布流程](docs/release_process.md)。

本项目未提供开源许可证；如需复制、修改或分发本项目源码，请先联系项目权利人确认授权。第三方依赖和 OCR 模型适用各自的许可证及使用条件，详见 [NOTICE](NOTICE)。
