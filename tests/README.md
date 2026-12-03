# 离线回归测试

本套测试选择性恢复历史消息解析与过滤测试，并覆盖 P0 的 OCR 缓存、消息身份和事务式导出。所有截图和消息均为合成内容。它不等同于历史测试全量恢复，也不代表真实 OCR 或桌面操作已验收。

## 运行

```bash
python3 -m pip install -r requirements-test.txt
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest tests -m unit
```

使用 Python 3.12。测试通过替身引擎和惰性的桌面模块验证调用链，不下载 OCR 模型，不截图、不移动鼠标或滚动真实微信。

## 覆盖范围

| 文件 | 验证内容 |
| --- | --- |
| `test_message_parser.py` | 恢复的纯消息解析测试 |
| `test_message_filters.py` | 恢复的纯消息过滤测试 |
| `test_p0_regressions.py` | 检查阶段已复现的缓存、误删、失败重试及覆盖问题 |
| `test_ocr_cache.py` | 精确图像、有效配置、引擎和区域缓存隔离 |
| `test_message_tracker.py` | 上下滚动重叠、重复气泡、歧义、缺失坐标和会话隔离 |
| `test_scan_identity_integration.py` | 基础/高级扫描接入、配置、合并和保存错误传播 |
| `test_storage_recovery.py` | 多格式提交、错误注入、异常退出恢复、迁移、锁与冲突 |

事务式导出测试需要支持 `flock` 和硬链接的 macOS/Linux 本地文件系统。CI 配置在这两个系统运行；真实微信和模型验收另行执行。

## P1 回归

新增格式与时间往返、坏尾行、跨年及跨帧推断、会话字节提交、暂停确认、恢复视口校验、GUI 工作进程状态、dry-run 和基准完整性测试。P1 交付时共 102 项离线测试；真实模型基准另由 `scripts/recognition_benchmark.py run --mode ocr` 运行，CI 不下载模型。

真实微信首轮验收增加了脱离真实内容的颜色参数测试、前台应用校验及 macOS 滚动单位测试，当时共 116 项。真实聊天截图与内容仅存于被忽略的私有报告目录，不加入回归样本。

## 框抖动与跨帧重复回归

后续修复增加 55 项，增至 171 项。`test_message_tracker.py` 覆盖数值派生的框漂移、非连续锚点、歧义、裁切、两帧漏识别和检查点恢复；`test_message_parser.py` 检查合并消息、分享与时间分隔均保留源框；`test_frame_motion.py` 验证独立截图位移及空白、重复纹理、错误方向等拒绝路径。扫描与导出集成测试确认重叠消息只写入一次、合法同文消息仍分开保留。

`test_native_acceptance_review.py` 还验证了验收脚本的判定：键无重复不能证明语义去重；同文记录只有在同一帧内具有分离的有效框时，才有证据视为不同位置的独立记录。原生脚本保存私有逐帧观测，最终结论及限制见开发记录。本轮最终 6 帧实际验收通过，不代表全会话 OCR 准确率或长跑验收完成。

## 发布工程回归

发布整理新增 14 项回归，当前共 185 项。验证明确文件清单、排除真实数据和 Git 历史、保留工作流、重复构建一致、危险目录拒绝、符号链接拒绝、构建后篡改拒绝、图像摘要及元数据检查，以及隐私报告不回显敏感原文。依赖通过 requirements-common.txt 和 constraints-py312.txt 对齐，macOS 隔离环境已完成安装与全量离线回归。
