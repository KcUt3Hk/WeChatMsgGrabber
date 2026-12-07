# 首次模型下载与 OCR 冒烟

验证环境：macOS、Python 3.12、PaddleOCR 3.3.1、PaddlePaddle 3.0.0、PaddleX 3.3.6。使用项目的 `services/ocr_processor.py::OCRProcessor`，生成“微信测试 2026 订单 12345”图片。证据见本地忽略文件 `reports/beta2_release/first_run_model_20261205.md`。

## 从空隔离缓存复现

以下命令在项目根目录执行。`REPO` 必须是当前检出的**绝对路径**；脚本拒绝非指定隔离目录。先确认这两个路径不存在或为空，不要清理已有用户数据。模型下载约需 23 MB 的落盘空间，另留临时下载和运行空间。

```sh
REPO="$(pwd -P)"
mkdir -p /tmp/msg-first-run-20261205/paddlex /tmp/msg-first-run-20261205/home
find /tmp/msg-first-run-20261205/paddlex /tmp/msg-first-run-20261205/home -mindepth 1 -print
du -sk "$HOME/.paddlex" "$HOME/.cache/paddle"
export PADDLE_PDX_CACHE_HOME=/tmp/msg-first-run-20261205/paddlex
export HOME=/tmp/msg-first-run-20261205/home
/Users/pankkkk/Projects/_envs/main312/bin/python -u "$REPO/scripts/first_run_model_smoke.py" > /tmp/msg-first-run-20261205/huggingface.log 2>&1
echo "OCR exit=$?"
find "$PADDLE_PDX_CACHE_HOME/official_models" -type f -print
du -sk "$PADDLE_PDX_CACHE_HOME"
```

为验证 BOS，使用**另一套空目录**，保留相同隔离 HOME：

```sh
mkdir -p /tmp/msg-first-run-20261205/paddlex-bos
find /tmp/msg-first-run-20261205/paddlex-bos -mindepth 1 -print
export PADDLE_PDX_CACHE_HOME=/tmp/msg-first-run-20261205/paddlex-bos
export PADDLE_PDX_MODEL_SOURCE=bos
/Users/pankkkk/Projects/_envs/main312/bin/python -u "$REPO/scripts/first_run_model_smoke.py" > /tmp/msg-first-run-20261205/bos.log 2>&1
echo "OCR exit=$?"
```

`PADDLE_PDX_MODEL_SOURCE` 的默认值是 `huggingface`，但 PaddleX 只把可用性探测成功的源加入下载链；即使设为默认值，实际也可能走其他源。以运行日志中的 `Downloading Model from` 或 `Connecting to` 判定来源。2026-12-05 本机 Hugging Face TLS 连接失败；默认链路对每个模型先从 AIStudio 得到 404，再从 ModelScope 下载成功。显式 BOS 则从 `paddle-model-ecology.bj.bcebos.com` 直接成功。HTTP 首页 200 不代表模型仓库存在。

## 预期模型和时间

本次实际加载三个模型：`PP-LCNet_x1_0_textline_ori`、`PP-OCRv4_mobile_det`、`PP-OCRv4_mobile_rec`。ModelScope 缓存包含 22 个文件，合计 22,969,339 字节；BOS 解包后 11 个文件，合计 22,817,886 字节。权重和配置的精确清单见本地报告。默认链路初始化 39.701 秒，OCR 总计 40.297 秒；BOS 初始化 10.755 秒，总计 11.210 秒。首次运行可按约 10–60 秒估计，网络慢或重试会延长；这是本机观测，不是性能保证。识别输出为 `微信测试2026订单12345`，置信度 0.998493，退出码 0。

2026-12-06 对保留的两个隔离缓存补做逐文件 SHA-256 对比：上述三个模型各自的 `inference.json`、`inference.pdiparams`、`inference.yml` 共 9 对文件全部相同。两种来源的缓存总大小不同，来自额外的说明、演示和下载元数据文件；核心推理产物在本次下载中一致。对比明细见本地报告。此结论只适用于本次取得的文件，不保证未来上游更新后仍一致。

## 常见失败与处理

- **网络、TLS、代理**：用 `curl -I -L --max-time 12 https://huggingface.co` 和 BOS 主机检查连接；记录 HTTP 状态、错误和耗时。若默认链路失败，在新的空隔离缓存用 `PADDLE_PDX_MODEL_SOURCE=bos` 重试。检查当前终端的代理设置及企业网络策略，勿把首页 200 当作模型可下载证据。
- **模型源**：AIStudio 404 可能是仓库不存在，PaddleX 可能自动切换 ModelScope；从日志确认实际来源。BOS 的模型地址位于 `https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/`。
- **缓存权限**：确认隔离目录可写，并在导入 PaddleX 之前设置 `PADDLE_PDX_CACHE_HOME` 与 `HOME`。权限错误时换一个有写权限的全新隔离目录，更新辅助脚本的目录守卫后再运行；不要回退到用户真实缓存。
- **离线补丁**：默认 `OCRConfig.enable_paddlex_offline=False`。若调用方显式设为 `True`，`OCRProcessor.initialize_engine()` 会启用 `_enable_paddlex_offline()`，短路部分网络探测。首次下载验证应使用默认配置；或仅在独立验证进程设置 `WECHATMSGG_DISABLE_PADDLEX_PATCHES=1`。无需修改生产识别逻辑。
