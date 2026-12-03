# WeChatMsgGrabber 微信聊天记录获取助手

当前版本：**3.1.0-beta.1，预发布测试版**。

[![Python Tests](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/workflows/tests.yml)

[下载测试版及校验文件](https://github.com/KcUt3Hk/WeChatMsgGrabber/releases/tag/v3.1.0-beta.1)。GitHub Actions 已开启；已发布的原始提交已在 macOS 和 Linux 上分别通过 **185 项离线回归**、隐私扫描及发布快照构建，详见 [该提交的 CI 记录](https://github.com/KcUt3Hk/WeChatMsgGrabber/actions/runs/47100184435)。CI 不操作真实微信，也不替代完整识别质量或长跑验收。

通过已登录的微信桌面窗口截图、滚动和本地 OCR，将可见聊天内容导出为结构化文件。支持 Tkinter 桌面界面及 CLI、跨帧消息跟踪、协作暂停和检查点恢复。

本版本已完成离线回归和有限帧数的实际微信测试。完整识别准确率、媒体分类和长时间稳定性仍待验收；历史版本的长跑描述不作为当前版本保证。变更和验证范围见 [发布说明](RELEASE_NOTES.md) 与 [开发记录](docs/development_log.md)。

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

```bash
python ui/simple_gui.py
```

打开目标微信会话，设置窗口标题或聊天区域，先检查预览范围，再开始扫描。扫描期间保持目标会话和窗口位置稳定。绿色气泡保护默认开启，预览与扫描沿用同一保护设置。

CLI 示例，仅扫描当前准备好的会话区域：

```bash
python cli/auto_wechat_scan.py --direction up --max-scrolls 6 \
  --max-scrolls-per-minute 20 --formats json,csv,txt,md --output output
```

- **暂停/继续**：当前批次写盘后确认暂停，继续使用同一进程。
- **停止**：等待当前批次收尾，保存检查点和最终导出。
- **重启恢复**：在界面选择已有检查点，或运行下方命令；需保持原会话、区域和最后视口。无法匹配时停止并保留数据。

```bash
python cli/auto_wechat_scan.py --resume output/.sessions/任务ID/checkpoint.json
```

`--dry-run` 不写消息、媒体、检查点或诊断日志。使用 `--privacy-mode full-local` 会明确关闭绿色气泡保护；颜色保护仅覆盖命中的可见气泡，不能代替用户检查采集范围。

## 导出与数据

- 最终 JSON 是数组，实时文件为 JSONL；CSV 与 JSON 共用核心字段，另支持 TXT 和 Markdown。
- `captured_at` 和兼容别名 `timestamp` 表示采集时间；`message_time` 表示可推断的界面消息时间，未知时为 null，同时记录来源和精度。
- 通过位置、顺序、锚点及独立截图位移关联同一消息。缺少证据时保留观测；不同时间或位置的合法同文消息分开保存。
- `.sessions/` 包含本地恢复数据。导出文件、媒体和日志可能包含聊天内容，应自行保管；发布快照不包含这些文件。

合并既有导出：

```bash
python cli/merge_exports.py --inputs output/batch-a.json output/batch-b.jsonl \
  --outdir output/merged --formats json,csv
```

默认不做全局内容合并。显式使用 `--aggressive-dedup` 可能移除合法重复消息。

## 开发与验证

```bash
python -m pip install -r requirements-test.txt
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests -m unit
python scripts/privacy_scan.py --fail-on-warning
```

离线测试不操作真实桌面，也不下载 OCR 模型。合成数据及评分说明见 [识别基准](benchmarks/p1_synthetic_v1/README.md)；使用标注文字的解析测试不等同于 OCR 准确率。完整开发依赖使用 `requirements-dev.txt`。

## 发布范围

```bash
python scripts/prepare_release.py
```

发布工具按明确清单生成 `dist/github-release/` 和可重复构建的源码 ZIP，保留 `.github` 工作流、合成测试与文档。真实截图、实测报告、个人配置、日志、缓存、旧备份及 Git 历史均不进入快照；仅允许校验和匹配且无额外元数据的合成基准 PNG。

个人词条应放在本地私有清单，通过 `--denylist-file` 传入扫描或打包工具，不能写进公开代码。扫描结果不回显敏感原文。详细流程见 [发布流程](docs/release_process.md)。

项目沿用现有许可状态，本版本未新增通用开源许可证。第三方依赖适用各自的许可证。
