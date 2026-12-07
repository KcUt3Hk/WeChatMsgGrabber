# 技术说明文档

## 1. 文本识别置信度 (Confidence Score) 说明

`confidence_score` 字段表示 OCR 识别结果的置信程度，取值范围为 0.0 到 1.0。`auto_wechat_scan.py` 与 GUI 默认通过 `exclude_fields=["confidence_score", "raw_ocr_text"]` 排除这两项，对外导出 17 个核心字段；如需保留，在 `config.json` 的 `output.exclude_fields` 显式设为 `[]`。

### 1.1 计算逻辑

本项目配置 **PaddleOCR (PP-OCRv4)** 进行文字识别；实际加载的识别主干架构待核实。置信度是模型分数，不等于消息正确率，不能直接当作逐条准确率。

1.  **单行置信度**：
    *   单行置信度来自 OCR 返回的文本区域分数；具体模型主干和分数计算细节待按实际加载权重核实。

2.  **消息级置信度**：
    *   一个聊天气泡（Message）可能包含多行文本（多个 OCR 区域）。
    *   单个气泡按其中各 OCR 行的置信度取算术平均；多个气泡合并成一条消息时，再对各子气泡的均值取算术平均，不按所有行数加权。

### 1.2 验证方法

本项目未校准 `confidence_score` 与实际消息正确率的对应关系，不应按固定分数段承诺准确性。可通过以下方式检查其参考价值：

*   **抽样复核**：随机抽取 100 条消息，人工标注是否正确，统计不同分数段的准确率（Accuracy）。
*   **阈值过滤**：如需观察过滤掉 `< 0.8` 后的可用性，先在 `config.json` 的 `output.exclude_fields` 设为 `[]` 以保留 `confidence_score`，再用人工标注结果对照。

---

## 2. 时间字段与来源

2026 年 12 月 3 日起，公开记录使用 schema_version 3。`captured_at` 表示实际采集时间，`timestamp` 为其兼容别名；`message_time` 表示可推断的显示时间边界，未知时为 null。旧版本把界面上下文写入 timestamp 的行为不再采用。

`display_time` 保留界面原文。`time_source` 的 9 个取值为 `display`、`inferred_year`、`relative_day`、`inferred_weekday`、`context_date`、`context`、`overlap_context`、`unresolved`、`unknown`。`time_inferred` 为 `False` 表示直接显示时间，`True` 表示依据日期或上下文推断，`None` 表示无法判断/没有可用时间。`time_precision` 区分 `minute`、`minute_boundary` 和 `unknown`。上下文边界不等于每条消息的精确发送时刻。

纯时钟没有日历日期时保持未知；无年份日期选择不晚于任务参考时刻的最近合法日期，并标记推断。确认重叠后可以向后继承已知时间，不反向填充更早的未知消息。任务保存参考时刻和显示时区，因此暂停或跨日恢复不会把“昨天”重新解释为恢复当天的昨天。

具体协议和验证结果见 [开发记录](development_log.md)，基准见 [P1 合成识别基准](../benchmarks/p1_synthetic_v1/README.md)。

---

## 3. OCR 文本修正扩展点

当前版本未启用固定术语替换词表，仅保留空扩展点 `_correct_text`（原样返回文本）。该扩展点在文本行聚合为气泡后、构造气泡内容时调用；当前不会修正 OCR 文字。
