# MG-T3 独立只读复核报告（T1/T2 修复闭环核查）

- **复核基准 commit**：`f4062d2dda4f7982774fc52f1223f0d89b757e77`（`main` / `CyberPankk/mg-t3-review`）
  - 包含 T1 合并 `a4d4a47`（原始提交 `4d2d228`）、T2 合并 `07ccf92`（原始提交 `867e042`），以及后续历史报告注记提交 `f4062d2`（`docs: keep historical test report and add correction note`）。
- **复核日期**：2026-12-07
- **对照审计报告**：`reports/beta2_release/doc_audit_20261205.md`（4 major + 6 minor）
- **仓库状态**：只读复核，`git status --short` 为空，未修改任何仓库文件、未 commit、未 push。

---

## 一、审计条目逐项复核（4 Major + 6 Minor）

| 审计条目 | 状态(closed/open/unverified) | 证据(file:line 或命令输出) | 备注 |
| --- | --- | --- | --- |
| **Major 1**：OCR 文本修正词表与调用时机不实（原 `docs/technical_reference.md:64-73`） | `closed` | `docs/technical_reference.md:39-41` 改为“OCR 文本修正扩展点”，明确未启用固定词表、`_correct_text` 原样返回且在文本行聚合为气泡后调用。代码核对：`services/message_parser.py:127-159,384,593-596`（`_correct_text` 直接 `return text`，调用在行聚合为 `bubbles` 之后）。全仓 grep `廊家的\|区快链\|比特比\|以太妨` 0 命中。 | 第 384 行单气泡路径还有一次空调用，不影响“不会修正 OCR 文字”的结论。 |
| **Major 2**：`user_guide_v2.md` 版本过期未标历史、图片命名与去重原理错误（原 `docs/user_guide_v2.md:1,29-30`） | `closed` | `docs/user_guide_v2.md:1-3` 顶部标明历史 v1.1.0 说明并引导至 `../README.md`；`docs/user_guide_v2.md:31-32` 区分高级滚动扫描 `{消息ID}.png` 与基础提取 `{消息ID}_{时间戳}.png`，并注明消息 ID 解析时新建、去重依赖跨帧跟踪与进程内 dHash；同步于 `docs/test_report_20251225.md:7,86` 加历史声明与 2026-12-07 核对注记。代码核对：`VERSION:1`（`3.1.0-beta.2`）、`services/advanced_scroll_controller.py:342-353`、`controllers/main_controller.py:496-502`、`services/message_parser.py:262,427`。正文 `_20251225` 0 命中。 | 历史文档与当前实现边界清晰。 |
| **Major 3**：未说明默认导出排除 `confidence_score` 与 `raw_ocr_text`（原 `docs/technical_reference.md:5,48`、`README.md:65`） | `closed` | `README.md:67`、`docs/technical_reference.md:5,23` 均明确 `auto_wechat_scan.py` 与 GUI 默认 `exclude_fields=["confidence_score", "raw_ocr_text"]`（导出 17 个核心字段），需保留则在 `config.json` 的 `output.exclude_fields` 显式设为 `[]`。代码核对：`services/message_codec.py:10-13`（`CORE_FIELDS` 共 19 字段）、`models/config.py:101,156`、`services/config_manager.py:162`（`o.get('exclude_fields', ...) or []` 确认 `[]` 可覆盖默认值）、`cli/auto_wechat_scan.py:131,159`、`ui/simple_gui.py:353-386`。 | 与代码实际行为一致。 |
| **Major 4**：`cli/run_advanced_scan.py --help` 因未转义 `%` 崩溃，及推荐 CLI 入口标注（原 `cli/run_advanced_scan.py:77`） | `closed` | `cli/run_advanced_scan.py:77` 已转义为 `单位：%%）`；新增 `tests/test_cli_help.py:1-34` 覆盖发布清单全部 5 个 `cli/*.py`；`README.md:45` 明确推荐 `cli/auto_wechat_scan.py` 与 `cli/merge_exports.py`，其余标旧版入口。实测 `/Users/pankkkk/Projects/_envs/main312/bin/python cli/run_advanced_scan.py --help` 退出码 `0`，正常渲染 `单位：%）`。 | `pytest tests/test_cli_help.py -v` 5/5 通过。 |
| **Minor 1**：`time_source` 9 个枚举值与 `time_inferred` 语义缺失（原 `docs/technical_reference.md:56`） | `closed` | `docs/technical_reference.md:31` 补齐全部 9 值（`display`、`inferred_year`、`relative_day`、`inferred_weekday`、`context_date`、`context`、`overlap_context`、`unresolved`、`unknown`）与 `time_inferred`（`False`/`True`/`None`）语义。代码核对：`services/message_times.py:23-48,77-85`、`services/message_tracker.py:264,275`、`models/data_models.py:67-69`。 | 全仓 grep 确认无其他取值。 |
| **Minor 2**：校验文件 `SHA256SUMS` 流程闭环与远端 Release 附件核对（原 `README.md:7`、`docs/release_process.md:8-10`） | `unverified` | `docs/release_process.md:10-11` 已补充 `shasum -a 256` 生成/核验/上传 `SHA256SUMS` 步骤，并与 `scripts/prepare_release.py:29-34`（仅打印 ZIP 摘要、不自动生成或上传）完全一致；但 `README.md:7` 仍写“下载测试版及校验文件”，本地离线只读环境无法访问并核验远端 GitHub Release `v3.1.0-beta.2` 页面是否已实际上传 `SHA256SUMS`。 | 本地发布流程文档已闭环；仅远端 Release 附件不可离线核实，按约束标 `unverified`。 |
| **Minor 3**：`confidence_score` 多气泡合并算法、CRNN 断言与准确率免责位置（原 `docs/technical_reference.md:9-23`） | `closed` | `docs/technical_reference.md:9-23` 删除 CRNN 断言及未经校准的经验分档表，注明实际识别主干待核实、将“不等于消息正确率”前移至 1.1 开头，并准确说明多气泡合并按各子气泡均值再取算术平均。代码核对：`services/ocr_processor.py:303`、`services/message_parser.py:166,215-370`。全仓 grep `CRNN` 0 命中。 | 无超证据断言。 |
| **Minor 4**：dHash 相似度 95% 误述与跨进程作用域（原 `docs/user_guide_v2.md:10-12`） | `closed` | `docs/user_guide_v2.md:13-14` 更正为 64 位 dHash、汉明距离 `<= 5`（按位相同比例约 92.2%）、重复写 `[Duplicate Image]`、仅进程内存不跨检查点；`docs/test_report_20251225.md:86` 对历史 95% 原文追加核对注记。代码核对：`services/image_deduplicator.py:17-86`、`services/advanced_scroll_controller.py:68,342-347`、`controllers/main_controller.py:496-499`。 | 文档层闭环；两处代码内部注释仍留“95%”，见下方新问题 minor #3。 |
| **Minor 5**：暂停 30 分钟超时、CLI/GUI 日志路径区分、`--resume` 限制（原 `README.md:50,52,53-57`） | `closed` | `README.md:52,54,55` 补齐暂停满 30 分钟自动停止、GUI 输出目录 vs CLI `./logs/extractor.log`、`--resume` 仅搭 `--verbose`/空格传参/禁 `--resume=路径`/已完成任务拒绝恢复。代码核对：`services/scan_session.py:144`、`ui/simple_gui.py:400-402,1211`、`models/config.py:116`、`cli/auto_wechat_scan.py:134,174-184`。 | 逐项一致。 |
| **Minor 6**：`merge_exports.py` 默认目录与格式、CLI/GUI 帮助与注释修正（原 `README.md:47,74-75` 等） | `closed` | `README.md:81` 说明省略 `--outdir` 默认写 `./outputs/merged_full` 且 `--formats` 仅支持 `json,csv,md`（不含 `txt`）；`cli/merge_exports.py:342-344` 补 `.jsonl` 与“仅支持 json,csv,md”；`cli/run_extraction.py:92` 修正 `WeChatMsgGrabber`；`ui/simple_gui.py:56` 移除不存在的 `scripts/capture_rect_preview.py`。代码核对：`cli/merge_exports.py:211-216,381-395`。 | `output/` 与 `outputs/` 统一属原审计“后续迭代”范围，文档已如实披露差异；其余小瑕疵见 minor #4。 |

---

## 二、发布清单内 CLI `--help` 退出码表

核对 `RELEASE_MANIFEST.json` 与磁盘 `cli/*.py` 列表完全一致（共 5 个脚本，无差集）。执行解释器：`/Users/pankkkk/Projects/_envs/main312/bin/python`。

| CLI 脚本 | 退出码 | 关键输出核验 |
| --- | --- | --- |
| `cli/auto_wechat_scan.py` | `0` | 正常输出 `usage: auto_wechat_scan.py ...`，无 stderr |
| `cli/full_timeline_scan.py` | `0` | 正常输出 `usage: full_timeline_scan.py ...`，无 stderr |
| `cli/merge_exports.py` | `0` | `--inputs` 含 `.json、.jsonl`，`--formats` 注明“仅支持 json,csv,md”，无 stderr |
| `cli/run_advanced_scan.py` | `0` | `--cpu-threshold` 正常渲染 `单位：%）`，无异常，无 stderr |
| `cli/run_extraction.py` | `0` | `description` 为 `WeChatMsgGrabber`（拼写已修正），无 stderr |

附加只读回归验证：
- `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /Users/pankkkk/Projects/_envs/main312/bin/python -m pytest -p no:cacheprovider tests/test_cli_help.py -v`：**5 passed in 1.28s**
- `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /Users/pankkkk/Projects/_envs/main312/bin/python -m pytest -p no:cacheprovider tests -m unit -q`：**390 passed in 4.91s**
- `/Users/pankkkk/Projects/_envs/main312/bin/python scripts/privacy_scan.py --fail-on-warning`：退出码 `0`（`隐私扫描通过：未发现高危敏感信息。`）

---

## 三、文档断链检查与旧错误表述核查

1. **相对 Markdown 链接检查**：扫描全仓 25 个 `.md` 文件、共 54 处相对路径链接，**0 断链**（全部指向存在文件）。
2. **旧错误表述核查**：
   - `廊家的` / `区快链` / `比特比` / `以太妨` / `CRNN` / `capture_rect_preview` / `_20251225`（文件名后缀示例）：文档与代码均 **0 命中**。
   - `OCR 文本修正`：仅存 `docs/technical_reference.md:39` 标题 `## 3. OCR 文本修正扩展点`，正文明确为空扩展点且不修正文字。
   - `95%`：当前面向用户文档已清除；历史报告 `docs/test_report_20251225.md:83` 保留原文并在第 7 行与第 86 行显式标注 2026-12-07 核对更正；其余文档命中为定向覆盖率/指标目标；代码内部注释有两处残留见下方 minor #3。
   - `WeChatMsgGraber`：CLI 帮助文本已修正，仅内部模块 docstring 残留见下方 minor #3。

---

## 四、新发现的问题（按级别）

- **blocker**：无
- **major**：无
- **minor**：
  1. **`README.md:97` 单测数量漂移（T1 引入）**：T1 新增 5 项 `tests/test_cli_help.py` 用例后，当前 `tests -m unit` 实际收集并通过 **390** 项，而 `README.md:97` 仍写“本地与审查后的源码快照各通过 385 项离线回归”（第 99 行绑定历史 `beta2_validation_20261205.json` 保留 385 合理，但第 97 行未区分历史 beta.2 快照与当前 `main`）。
  2. **`RELEASE_MANIFEST.json` 滞后且 `tests/test_cli_help.py` 依赖静态清单**：根目录 `RELEASE_MANIFEST.json` 仍停留在 `79ae9e2`（未含 `tests/test_cli_help.py` 且已改文件哈希与 HEAD 不一致，待下次发版 `prepare_release.py` 刷新）；此外 `tests/test_cli_help.py:13-18` 读取静态 `RELEASE_MANIFEST.json` 而非 `scripts/release_manifest.py:source_files(ROOT)`，开发期新增 `cli/*.py` 刷新清单前会被漏测。
  3. **代码内部注释残留“约 95% 相似度”与旧拼写 `WeChatMsgGraber`**：`services/image_deduplicator.py:23`（`approx 95% similarity for 64-bit hash`）与 `services/advanced_scroll_controller.py:67`（`阈值5，约95%相似度`）未同步改为约 92.2%；`services/__init__.py:1`、`services/ocr_processor.py:2`、`controllers/__init__.py:1`、`models/__init__.py:1`、`models/data_models.py:2` 仍拼写为 `WeChatMsgGraber`。
  4. **`cli/merge_exports.py` 细微帮助与未知格式行为**：`cli/merge_exports.py:341` `description` 仍仅写 `across JSON files`（未提 JSONL），且 `cli/merge_exports.py:379-395` 对不支持的格式（如 `--formats txt`）静默跳过不报错。

---

## 结论摘要

1. 在基准 `f4062d2` 上，4 项 major **4/4 closed**，6 项 minor **5/6 closed、1/6 unverified**（Minor 2 本地文档流程已闭环，仅远端 GitHub Release `v3.1.0-beta.2` 的 `SHA256SUMS` 附件离线不可核验）。
2. 发布清单内 5 个 `cli/*.py` 的 `--help` 退出码全为 `0`，全量离线单测 `390 passed`，隐私扫描通过，全仓 25 份文档共 54 条相对链接 **0 断链**。
3. 未发现新 `blocker` 或 `major` 问题，仅 4 项 `minor`（`README.md:97` 单测数漂移、静态 `RELEASE_MANIFEST.json` 滞后/引用、代码内部注释残留 95% 与 `WeChatMsgGraber`、`merge_exports.py` 未知格式静默跳过）可于下次发版前顺手清理。

---

## 五、远端 Release 补充核验（2026-12-07，DSH）

通过 GitHub Releases API 核对 `v3.1.0-beta.2`（`prerelease=true`，target `79ae9e2`），实测附件：

- `WeChatMsgGrabber-3.1.0-beta.2-source.zip`，size 6,508,212，digest `sha256:5d9cdafeccafd725f5eb03256c5158d7465b77c812de92072ad7c0f0643410de`
- `SHA256SUMS.txt`，size 107，digest `sha256:0db460b20297b0c17ab558f8f1f6761465e56253badee88cb00f9720ca4aa6da`

ZIP 摘要与发布说明中的 `5d9cdafe…3410de` 及 2026-12-05 本地核对值一致；Release 页面同时链接 `v3.1.0-beta.1`。因此 Minor 2 的远端附件部分由 `unverified` 更新为 **closed**（校验文件名实际为 `SHA256SUMS.txt`，`docs/release_process.md` 已据此对齐）。
