# 2026-12-05 首次模型下载与隔离 OCR 冒烟

## 结论

从两个空的隔离 PaddleX 缓存分别完成默认链路和 BOS 链路的真实模型下载，均由项目 `OCRProcessor` 完成 OCR，识别结果与样片“微信测试 2026 订单 12345”一致。未修改生产识别逻辑，未 push。默认链路的实际文件来源是 ModelScope；Hugging Face 不可用，AIStudio 对三个模型均返回 404。BOS 可直接使用。

## 隔离与环境

- 工作树起点 `79ae9e2`；解释器 `/Users/pankkkk/Projects/_envs/main312/bin/python`；PaddleOCR 3.3.1、PaddlePaddle 3.0.0、PaddleX 3.3.6。
- 初始 `find /tmp/msg-first-run-20261205/paddlex -mindepth 1 -print` 与同目录 `home` 无输出，`du -sk` 都是 0。BOS 的 `/tmp/msg-first-run-20261205/paddlex-bos` 运行前也为空。
- 默认链路设置 `PADDLE_PDX_CACHE_HOME=/tmp/msg-first-run-20261205/paddlex`，BOS 改用 `/tmp/msg-first-run-20261205/paddlex-bos`；两个进程均设置 `HOME=/tmp/msg-first-run-20261205/home`。脚本中的守卫拒绝其他路径。
- 用户真实缓存前后：`~/.paddlex` 均为 251456 KiB，`~/.cache/paddle` 均为 0 KiB。按 `路径 大小 修改时间` 生成的文件清单 SHA-256 前后分别保持 `064378be374352a3cce3e58ff1620dbb753b30a5c2c73ad5acd1f38bd0fe0674` 和 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。隔离 HOME 后约 212 KiB，主要是字体等运行缓存。
- 完整 stdout/stderr 保存为本地 `huggingface.log`、`bos.log`；样片 `ocr_sample.png`。日志中的临时下载目录位于 macOS 系统 `/var/folders/.../T/`，最终模型保存在上述隔离 PaddleX 目录。

## 网络与下载过程

运行时未设置 `PADDLE_PDX_MODEL_SOURCE` 的默认值为 `huggingface`，但本机对 `https://huggingface.co` 的 `curl -I -L --max-time 12` 在 3.93 秒报 `LibreSSL SSL_connect: SSL_ERROR_SYSCALL`，HTTP 码 000。相同检查：AIStudio 200/0.641 秒，ModelScope 200/0.897 秒，BOS 200/0.170 秒。上述探测仅证明首页连通性，模型仓库是否可用以下载日志为准；终端未显示 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 环境变量，不能排除系统或网络层代理。

| 链路 | 请求模型 | 尝试、失败点与最终来源 | 结果 |
| --- | --- | --- | --- |
| 默认 | `PP-LCNet_x1_0_textline_ori` | Hugging Face 可用性探测未进入下载；AIStudio 404 `repo not found`；切换 ModelScope `PaddlePaddle/PP-LCNet_x1_0_textline_ori` | 成功，6 个下载内容文件 |
| 默认 | `PP-OCRv4_mobile_det` | 同上；ModelScope `PaddlePaddle/PP-OCRv4_mobile_det` | 成功，5 个下载内容文件 |
| 默认 | `PP-OCRv4_mobile_rec` | 同上；ModelScope `PaddlePaddle/PP-OCRv4_mobile_rec` | 成功，5 个下载内容文件 |
| BOS | 上述三个模型 | 各自连接 `https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/<模型名>_infer.tar` | 三个 tar 下载及解包成功 |

默认链路每个模型各发生 1 次源切换（AIStudio → ModelScope），总计 3 次；ModelScope 文件下载未见失败重试。BOS 未见源切换或失败重试。默认链路初始化 39.701 秒，含模型下载、初始化和字体缓存构建；OCR 完成总耗时 40.297 秒。BOS 初始化 10.755 秒，OCR 完成总耗时 11.210 秒。日志不含精确逐文件耗时或 BOS tar 的传输字节数，下表为落盘文件大小，不把它们冒充网络传输量。

### 2026-12-06 后续验收：两来源核心文件对比

对上一轮保留的两个隔离缓存进行只读检查。对三个模型各自的 `inference.json`、`inference.pdiparams`、`inference.yml` 计算 SHA-256；9 对文件大小及摘要均相同。此检查没有重新下载、清理缓存或运行 OCR。

| 模型 | 文件 | 字节 | SHA-256（两个来源一致） |
| --- | --- | ---: | --- |
| PP-LCNet_x1_0_textline_ori | inference.json | 104399 | `b81929eeaff8e52db0fafb49c9fbfc5bc0572f81641fe0179cc52096323fb4d4` |
| PP-LCNet_x1_0_textline_ori | inference.pdiparams | 6743918 | `0de2bcf996cf553e2b848dd7b1769dafffc6917b1ccdf55c1d8efe7909fbf743` |
| PP-LCNet_x1_0_textline_ori | inference.yml | 735 | `8d5120d0e1a30a9df7ed46aa9119da3796ed066777089d1c1d705f132d5e90f9` |
| PP-OCRv4_mobile_det | inference.json | 229777 | `05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c` |
| PP-OCRv4_mobile_det | inference.pdiparams | 4692937 | `54a85087b4d31fa3ea4e4aba100169a1ec3e3274cd3352b9068b3cfccbca7829` |
| PP-OCRv4_mobile_det | inference.yml | 903 | `4f5bd0def48e20194d87d4c184a3ae3007a1299de7fed0ef763d3e7e873e77f6` |
| PP-OCRv4_mobile_rec | inference.json | 217718 | `30f78ace76b2cce756abba97eb17f4c79e776d88ad68dd44a787a3db84b407a7` |
| PP-OCRv4_mobile_rec | inference.pdiparams | 10766823 | `948b8d2ca6ad4bd7b64c0ee3fb838a06db87d4cf57137173ce409c995df21012` |
| PP-OCRv4_mobile_rec | inference.yml | 53543 | `1207e8ba3d3dad6b99115f5ffc0d87ed77366d7a4b4b3f1709c005d` |

复核可在两个保留缓存的 `official_models/<模型名>/` 下，对上述文件分别运行 `shasum -a 256`。此结果证明本次 BOS 与 ModelScope 下载的核心推理产物逐字节一致，不证明未来上游版本不变，也不判定识别网络的完整架构。

## OCR 验证

| 链路 | 图片文字 | OCR 文本 | 置信度 | 进程退出码 |
| --- | --- | --- | ---: | ---: |
| 默认 | 微信测试 2026 订单 12345 | 微信测试2026订单12345 | 0.9984933733940125 | 0 |
| BOS | 微信测试 2026 订单 12345 | 微信测试2026订单12345 | 0.9984933733940125 | 0 |

调用 `OCRProcessor.initialize_engine()` 后 `process_image(image, preprocess=False)`。传给 PaddleOCR 的参数含 `lang=ch`、`ocr_version=PP-OCRv4`、`use_textline_orientation=True`。因此实际请求包含文本行方向模型以及检测、识别模型。`OCRConfig.enable_paddlex_offline` 默认是 `False`；此次没有触发离线猴子补丁。

## 复现命令

```sh
REPO=/Users/pankkkk/orca/workspaces/wechatmsgg/w1-first-run-model
mkdir -p /tmp/msg-first-run-20261205/paddlex /tmp/msg-first-run-20261205/home
find /tmp/msg-first-run-20261205/paddlex /tmp/msg-first-run-20261205/home -mindepth 1 -print
env HOME=/tmp/msg-first-run-20261205/home PADDLE_PDX_CACHE_HOME=/tmp/msg-first-run-20261205/paddlex /Users/pankkkk/Projects/_envs/main312/bin/python -u "$REPO/scripts/first_run_model_smoke.py" > /tmp/msg-first-run-20261205/huggingface.log 2>&1
echo $?
mkdir -p /tmp/msg-first-run-20261205/paddlex-bos
find /tmp/msg-first-run-20261205/paddlex-bos -mindepth 1 -print
env HOME=/tmp/msg-first-run-20261205/home PADDLE_PDX_CACHE_HOME=/tmp/msg-first-run-20261205/paddlex-bos PADDLE_PDX_MODEL_SOURCE=bos /Users/pankkkk/Projects/_envs/main312/bin/python -u "$REPO/scripts/first_run_model_smoke.py" > /tmp/msg-first-run-20261205/bos.log 2>&1
echo $?
```

这些命令仅在空目录上可重现首次下载；重复运行会命中隔离缓存。要再测冷启动，改用新的空隔离目录并同步更新脚本目录守卫，不清理真实缓存。

## 隔离缓存文件树和大小

下表由本次两个隔离目录的 `find`/`stat` 生成，单位为字节。ModelScope 总计 22 个文件、22,969,339 字节（`du -sk` 为 23,240 KiB）；BOS 总计 11 个文件、22,817,886 字节（`du -sk` 为 22,312 KiB）。

<!-- manifest follows -->

| 来源 | 缓存相对路径 | 字节 |
| --- | --- | ---: |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/.msc` | 438 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/.mv` | 36 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/README.md` | 3,554 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/config.json` | 2,487 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/configuration.json` | 71 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/inference.json` | 104,399 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/inference.pdiparams` | 6,743,918 |
| paddlex | `official_models/PP-LCNet_x1_0_textline_ori/inference.yml` | 735 |
| paddlex | `official_models/PP-OCRv4_mobile_det/.msc` | 366 |
| paddlex | `official_models/PP-OCRv4_mobile_det/.mv` | 36 |
| paddlex | `official_models/PP-OCRv4_mobile_det/README.md` | 12,441 |
| paddlex | `official_models/PP-OCRv4_mobile_det/config.json` | 2,871 |
| paddlex | `official_models/PP-OCRv4_mobile_det/inference.json` | 229,777 |
| paddlex | `official_models/PP-OCRv4_mobile_det/inference.pdiparams` | 4,692,937 |
| paddlex | `official_models/PP-OCRv4_mobile_det/inference.yml` | 903 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/.msc` | 366 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/.mv` | 36 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/README.md` | 7,793 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/config.json` | 128,091 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/inference.json` | 217,718 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/inference.pdiparams` | 10,766,823 |
| paddlex | `official_models/PP-OCRv4_mobile_rec/inference.yml` | 53,543 |
| paddlex-bos | `official_models/PP-LCNet_x1_0_textline_ori/img_textline180_demo_res.jpg` | 6,897 |
| paddlex-bos | `official_models/PP-LCNet_x1_0_textline_ori/img_textline180_demo_res.json` | 236 |
| paddlex-bos | `official_models/PP-LCNet_x1_0_textline_ori/inference.json` | 104,399 |
| paddlex-bos | `official_models/PP-LCNet_x1_0_textline_ori/inference.pdiparams` | 6,743,918 |
| paddlex-bos | `official_models/PP-LCNet_x1_0_textline_ori/inference.yml` | 735 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_det/inference.json` | 229,777 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_det/inference.pdiparams` | 4,692,937 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_det/inference.yml` | 903 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_rec/inference.json` | 217,718 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_rec/inference.pdiparams` | 10,766,823 |
| paddlex-bos | `official_models/PP-OCRv4_mobile_rec/inference.yml` | 53,543 |
