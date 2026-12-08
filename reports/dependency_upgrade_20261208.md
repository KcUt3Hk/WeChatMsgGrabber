# MG-D1 Pillow / pytest 升级验证（2026-12-08）

## 结论

在独立的 Python 3.12 venv 中，Pillow 13.0.0 与 pytest 9.2.0 通过 395 项测试、图像处理冒烟及本地缓存模型的真实 OCR 冒烟。同步升级 `requirements-common.txt`、`requirements-test.txt` 和 `constraints-py312.txt`。`pytest-cov` 7.0.0 与 pytest 9.2.0 的依赖约束兼容，实际插件测试也通过，无需升级。

## 环境与依赖

```sh
/Users/pankkkk/Projects/_envs/main312/bin/python -m venv --system-site-packages /tmp/mg-dep-upgrade-20261208
/tmp/mg-dep-upgrade-20261208/bin/pip install --no-deps Pillow==13.0.0 pytest==9.2.0
/tmp/mg-dep-upgrade-20261208/bin/pip check
```

首次 `pip check` 报 pytest 缺少 `iniconfig`、`packaging`、`pluggy`、`pygments`；这些包在源 Python 环境中不存在。随后仅在隔离 venv 安装测试与应用依赖：

```sh
/tmp/mg-dep-upgrade-20261208/bin/pip install 'pluggy>=1.5,<2' 'iniconfig>=1.0.1' 'packaging>=22' 'pygments>=2.7.2'
/tmp/mg-dep-upgrade-20261208/bin/pip install numpy==1.26.4 opencv-contrib-python==4.10.0.84 PyYAML==6.0.2 requests==2.34.2 pytest-cov==7.0.0
/tmp/mg-dep-upgrade-20261208/bin/python -c 'import PIL, pytest; print("Pillow", PIL.__version__); print("pytest", pytest.__version__)'
/tmp/mg-dep-upgrade-20261208/bin/pip check
```

版本输出为 `Pillow 13.0.0`、`pytest 9.2.0`；`pip check` 输出 `No broken requirements found.`。初次全量测试收集阶段有 19 个错误，原因是隔离 venv 缺少 NumPy、OpenCV、PyYAML，安装后全部消失。

## 全量测试

```sh
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /tmp/mg-dep-upgrade-20261208/bin/python -m pytest tests -q
```

升级依赖文件前：`395 passed in 25.36s`。升级依赖文件后复核结果见下方。

## 图像路径冒烟

```sh
/tmp/mg-dep-upgrade-20261208/bin/python -c 'from PIL import Image; from pathlib import Path; from services.image_deduplicator import ImageDeduplicator; from services.image_preprocessor import ImagePreprocessor; p=Path("reports/beta2_release/ocr_sample.png"); im=Image.open(p).convert("RGB"); resized=im.resize((240,80)); cropped=resized.crop((10,10,230,70)); cropped.thumbnail((120,40)); out=Path("/tmp/mg-dep-upgrade-20261208-smoke.png"); cropped.save(out,"PNG"); check=Image.open(out); check.load(); d=ImageDeduplicator(); first=d.is_duplicate(im.copy()); d.add_image(im); second=d.is_duplicate(im.copy()); pre=ImagePreprocessor(); enhanced=pre.enhance_image_quality(im); denoised=pre.reduce_noise(enhanced,"gaussian"); assert first is False and second is True and denoised.size==im.size and check.format=="PNG"; print(f"Pillow image: source={im.size}, output={check.size}, PNG={out}; dedup={first}/{second}; preprocess={denoised.size}")'
```

输出：`Pillow image: source=(900, 200), output=(120, 33), PNG=/tmp/mg-dep-upgrade-20261208-smoke.png; dedup=False/True; preprocess=(900, 200)`。覆盖打开、resize、crop、thumbnail、PNG 保存与重读、同图副本判重、增强与降噪。

## 真实 OCR 冒烟

仅在隔离 venv 中安装项目锁定的 Paddle 组件，并将已有的三个模型目录复制到 `/tmp`。Paddle 安装时解析到 NumPy 2.5.5 / pandas 3.1.2；为匹配仓库约束，重新固定 NumPy 1.26.4 / pandas 2.2.2，`pip check` 再次通过。未修改共享环境或用户模型缓存。

```sh
/tmp/mg-dep-upgrade-20261208/bin/pip install 'paddlepaddle==3.0.0' 'paddleocr==3.3.1' 'paddlex[ocr-core]==3.3.6' 'Pillow==13.0.0'
/tmp/mg-dep-upgrade-20261208/bin/pip install numpy==1.26.4 pandas==2.2.2
mkdir -p /tmp/mg-dep-upgrade-20261208-paddlex/official_models
cp -R "$HOME/.paddlex/official_models/PP-OCRv4_mobile_det" "$HOME/.paddlex/official_models/PP-OCRv4_mobile_rec" "$HOME/.paddlex/official_models/PP-LCNet_x1_0_textline_ori" /tmp/mg-dep-upgrade-20261208-paddlex/official_models/
PADDLE_PDX_CACHE_HOME=/tmp/mg-dep-upgrade-20261208-paddlex HF_HUB_OFFLINE=1 MODELSCOPE_OFFLINE=1 /tmp/mg-dep-upgrade-20261208/bin/python -c 'import socket,time; from PIL import Image; from services.ocr_processor import OCRProcessor; socket.socket.connect=lambda self,address: (_ for _ in ()).throw(RuntimeError("network disabled for OCR smoke")); p=OCRProcessor(); t=time.monotonic(); ok=p.initialize_engine(); print("OCR initialized",ok,"seconds",round(time.monotonic()-t,3),flush=True); assert ok; r=p.process_image(Image.open("reports/beta2_release/ocr_sample.png").convert("RGB"),preprocess=False); print("OCR result",repr(r.text),"confidence",r.confidence,"seconds_total",round(time.monotonic()-t,3)); p.cleanup()'
```

PaddleX 明确显示三个模型均从 `/tmp` 的已有文件加载。输出：`OCR initialized True seconds 25.186`；`OCR result '微信测试2026订单12345' confidence 0.9984933733940125 seconds_total 25.656`。进程内拦截网络连接，未触发下载。

## 改动后复核

```sh
/tmp/mg-dep-upgrade-20261208/bin/pip check
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /tmp/mg-dep-upgrade-20261208/bin/python -m pytest tests -q
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 /tmp/mg-dep-upgrade-20261208/bin/python -m pytest -p pytest_cov tests/test_ocr_cache.py -q --cov=services.ocr_processor --cov-report=term
```

结果：`No broken requirements found.`；全量 `395 passed in 4.01s`；覆盖率插件 `8 passed in 2.58s`，实际生成 `services/ocr_processor.py` 的覆盖率报告（23%）。曾尝试单独运行 `tests/test_capture_guard.py` 检验覆盖率插件：插件成功加载，但该单文件的 1 项测试因隔离环境未安装可选桌面包 `pygetwindow` 而失败；全量测试按项目既有导入顺序 395 项通过。后续改用不依赖桌面的 OCR 缓存测试验证插件，8 项通过。该单文件环境差异不影响 Pillow / pytest 升级结论。
