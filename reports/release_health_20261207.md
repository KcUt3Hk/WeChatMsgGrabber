# MessageGrabber 发布体检 · 2026-12-07

**建议暂缓发版。** macOS arm64 的两套干净安装与源码 ZIP 全量测试均通过。当前锁定的运行依赖 Pillow 和测试依赖 pytest 命中已知安全公告，优先验证两项升级。下一次对外分发建议使用 **3.1.0-beta.3**。

## 安装与全量回归

基线为本地 main 的 `a43dde0`。从 Git 归档取源码，两次用 Python 3.12.16 创建全新 venv，均关闭系统 site-packages。安装使用空 HOME、`pip install --no-cache-dir` 和仓库 requirements，清除 PYTHONPATH、PYTHONHOME。最终测试从两份新解压的同一源码 ZIP 启动，PATH 指向各自环境，关闭用户 site-packages 和 pytest 插件自动加载，执行 `python -m pytest tests`，不筛 marker。系统为 macOS 26.6.2 arm64。

| 安装入口 | pip check | 最终 ZIP 全量回归 |
|---|---|---|
| requirements-test.txt（CI 精简环境） | 通过 | 395 通过，0 跳过，4.95 秒 |
| requirements-dev.txt（完整桌面和测试依赖） | 通过 | 395 通过，0 跳过，4.58 秒 |

基线精简环境为 391 通过、4 失败。四个扫描 CLI 在解析帮助前导入桌面控制器，缺少 PyGetWindow 时退出。已将导入移到参数解析之后或扫描器实例化时，保留已有帮助断言及扫描行为测试。最终两套环境各只有一个 OpenCV 发行包。以上结果覆盖仓库自动化测试，真机微信及真实模型 OCR 另行验收。

## 依赖审计

完整环境中 81 项约束全部按指定版本安装，另有 venv 自带 pip 26.2.2 和 ModelScope 引入的 setuptools 84.2.1。后者没有固定版本，未来重新解析可能不同。建议下次刷新约束时纳入并验证。以下用 `pip list --outdated --format=json` 比较当前 macOS/Python 环境可见的稳定版本；候选版本仍需与整个依赖组合验证。

| 分类 | 依赖 | 当前 | 可用新版 |
|---|---|---|---|
| 直接 | numpy | 1.26.4 | 2.5.5 |
| 直接 | opencv-contrib-python | 4.10.0.84 | 5.1.0.95 |
| 直接 | paddleocr | 3.3.1 | 3.8.0 |
| 直接 | paddlepaddle | 3.0.0 | 3.3.1 |
| 直接 | paddlex | 3.3.6 | 3.8.0 |
| 直接 | pandas | 2.2.2 | 3.1.2 |
| 直接 | pillow | 12.1.1 | 13.0.0 |
| 直接 | pyobjc-core | 12.0 | 13.1 |
| 直接 | pyobjc-framework-Cocoa | 12.0 | 13.1 |
| 直接 | pyobjc-framework-Quartz | 12.0 | 13.1 |
| 直接 | pytest | 7.4.3 | 9.2.0 |
| 直接 | pytest-cov | 7.0.0 | 7.1.0 |
| 直接 | PyYAML | 6.0.2 | 6.0.4 |
| 传递 | cryptography | 51.0.0 | 51.0.1 |
| 传递 | filelock | 4.3.2 | 4.3.3 |
| 传递 | httpcore2 | 2.17.0 | 2.18.1 |
| 传递 | httpx2 | 2.17.0 | 2.18.1 |
| 传递 | huggingface_hub | 2.5.0 | 2.6.0 |
| 传递 | idna | 3.20 | 3.21 |
| 传递 | modelscope-hub | 0.7.2 | 0.7.3 |
| 传递 | opt-einsum | 3.3.0 | 3.4.0 |
| 安装工具 | pip | 26.2.2 | 26.3 |
| 传递 | wcwidth | 0.9.5 | 0.9.6 |

共 22 项项目约束有新版，另有 pip。NumPy、OpenCV、Paddle 与 PyObjC 涉及原生接口，宜分组验证，避免一次更新后难以定位识别或截图回归。

### 未使用及重复声明

核对了 16 项直接声明、Python 导入、插件调用、macOS 分支及已安装包的 Requires-Dist。无可直接卸载的已确认闲置运行包。

- **pandas** 未发现项目直接导入。PaddleX 声明 `pandas>=1.3`，约束已固定 2.2.2。因此它是可合并的顶层声明；即使移除 requirements.txt 中的直列，传递依赖仍会安装。
- **pytest-cov** 服务于 `run_tests.py --cov`，精简 CI 未启用该插件。**psutil** 用于进度遥测和容量基准。**PyGetWindow/PyAutoGUI** 用于窗口与滚动，**objc/AppKit/Quartz** 用于 macOS 原生捕获。
- 图像与配置用到 numpy、cv2、PIL、yaml；OCR 链路用到 Paddle、PaddleOCR 及 PaddleX 的 OCR extra。pytest 运行回归。另见 `services/ocr_processor.py` 的 requests 直接导入，目前依赖传递安装及 constraints 锁定；下次整理桌面依赖时宜显式声明。

### 已知漏洞

以包名和精确版本向 OSV 分批核查全部 83 个发行包，读取命中公告及 aliases 并合并有共同编号的记录。无分页余项。该范围是 PyPI 发行包公告，未独立扫描 wheel 内嵌的原生库。查询方法见 [OSV 批量查询说明](https://google.github.io/osv.dev/post-v1-querybatch/)。

| 固定版本 | 公告记录 / 去重组数 | 范围和处置 |
|---|---|---|
| Pillow 12.1.1 | 98 / 61 | 运行依赖，含高危和严重公告，涉及多个图像编解码路径。优先验证 13.0.0 的截图裁剪、媒体保护、PNG 校验与 OCR。各条公告对本应用的实际可达性尚未逐项验证。 |
| pytest 7.4.3 | 2 / 1 | 测试依赖，临时目录处理问题 CVE-2025-71176；修复起点 9.0.3。可验证当前稳定候选 9.2.0 及覆盖率插件。 |

对 Pillow 13.0.0、pytest 9.2.0 单独查询，OSV 当日均无匹配。两项均跨主版本，本次保留原依赖；候选组合尚未做兼容性验证。完整编号见文末。

## 版本与打包

标签 `v3.1.0-beta.2` 指向 `79ae9e2`，体检前 HEAD 已多出 20 个提交（含合并）。VERSION、README 当前版本、发行说明和已发布标签均为 beta.2。GUI 和 ZIP 文件名从 VERSION 读取。已在 CHANGELOG 增加「未发布」，记录合并导出的格式校验、帮助和打包修复。继续使用原标签会让同一版本名对应不同文件。计划发版时再统一更新 VERSION、README、CHANGELOG 和 RELEASE_NOTES。

根目录 RELEASE_MANIFEST.json 来自 beta.2，记录 334 个文件。按原始 HEAD 构建得到 339 个；其中缺少新文档调用的两个复现脚本。本次只将 `scripts/first_run_model_smoke.py` 和 `benchmarks/dedup_capacity_probe.py` 加入发布范围。两套依赖下重新构建各得 341 个清单条目，ZIP 另含生成的 manifest；隐私扫描通过，两份 ZIP 逐字节相同。树 SHA256 为 `e05e39bec4e99b24aa4dfa7891e992f8d0b457e0953b87090a9b79313c1b0fd3`，试包 SHA256 为 `7ea951efdc5b26c0b16a40b54f099760c28babb62c1b6d7b9cd1d7d06892af17`。以上是保留 beta.2 版本字段的本地体检样本，正式候选包须在定版后重建。

## 发版前剩余工作

1. 在独立候选环境更新 Pillow 和 pytest、刷新约束，重复漏洞核查、两组全量测试、GUI/真实模型 OCR 合成图冒烟。首次下载脚本目前依赖指定的隔离路径和本机字体 `Alibaba-PuHuiTi-Regular.ttf`，跨机器复验前需准备字体或改为可指定输入。
2. 定版 beta.3，同步用户可见版本与发行说明，用候选代码完成原生微信受限验收，并在发行说明里注明验证范围。
3. 按 release_process 重建并人工核对清单、ZIP 和 SHA256SUMS.txt。获发版授权后核对远端 SHA、macOS/Linux CI，再核对上传附件下载后的校验值。本轮只操作本机。

本次本机原始证据保存在忽略目录 `tmp/x4.nfuo3G/`，含 install.log、offline-install.log、offline-test.log、zip-dev.log、zip-offline.log、verified-package.log、installed.json、outdated.json、osv.json 和 details.json。

## 漏洞编号清单

每行按 OSV 别名关系合并，链接指向一条原始记录。修复版本取自匹配包公告的 affected ranges。

| 包 | 公告 | CVE | 列出的修复版本 |
|---|---|---|---|
| pillow | [GHSA-22hg-r758-rrw9](https://osv.dev/vulnerability/GHSA-22hg-r758-rrw9) | CVE-2026-112390 | 13.0.0 |
| pillow | [GHSA-24rc-8hj2-v98c](https://osv.dev/vulnerability/GHSA-24rc-8hj2-v98c) | CVE-2026-96638 | 13.0.0 |
| pillow | [GHSA-254f-3936-288h](https://osv.dev/vulnerability/GHSA-254f-3936-288h) | CVE-2026-112391 | 13.0.0 |
| pillow | [GHSA-27h8-gf7j-v5hc](https://osv.dev/vulnerability/GHSA-27h8-gf7j-v5hc), [PYSEC-2026-4326](https://osv.dev/vulnerability/PYSEC-2026-4326) | CVE-2026-112392 | 13.0.0 |
| pillow | [GHSA-332p-7hrc-92wf](https://osv.dev/vulnerability/GHSA-332p-7hrc-92wf) | CVE-2026-112393 | 13.0.0 |
| pillow | [GHSA-3j72-p6qg-6xp7](https://osv.dev/vulnerability/GHSA-3j72-p6qg-6xp7), [PYSEC-2026-4341](https://osv.dev/vulnerability/PYSEC-2026-4341) | CVE-2026-96642 | 13.0.0 |
| pillow | [GHSA-4558-3h8r-v8xp](https://osv.dev/vulnerability/GHSA-4558-3h8r-v8xp), [PYSEC-2026-4327](https://osv.dev/vulnerability/PYSEC-2026-4327) | CVE-2026-112394 | 13.0.0 |
| pillow | [GHSA-45hq-cxwh-f6vc](https://osv.dev/vulnerability/GHSA-45hq-cxwh-f6vc), [PYSEC-2026-2255](https://osv.dev/vulnerability/PYSEC-2026-2255) | CVE-2026-55379 | 12.3.0 |
| pillow | [GHSA-462x-pgg6-55fp](https://osv.dev/vulnerability/GHSA-462x-pgg6-55fp) | CVE-2026-112395 | 13.0.0 |
| pillow | [GHSA-4rm8-3hmm-39fg](https://osv.dev/vulnerability/GHSA-4rm8-3hmm-39fg), [PYSEC-2026-4340](https://osv.dev/vulnerability/PYSEC-2026-4340) | CVE-2026-96641 | 13.0.0 |
| pillow | [GHSA-4rr5-89j8-mwwm](https://osv.dev/vulnerability/GHSA-4rr5-89j8-mwwm), [PYSEC-2026-4328](https://osv.dev/vulnerability/PYSEC-2026-4328) | CVE-2026-112396 | 13.0.0 |
| pillow | [GHSA-4x4j-2g7c-83w6](https://osv.dev/vulnerability/GHSA-4x4j-2g7c-83w6), [PYSEC-2026-2257](https://osv.dev/vulnerability/PYSEC-2026-2257) | CVE-2026-55798 | 12.3.0 |
| pillow | [GHSA-58r4-6rv3-gfh8](https://osv.dev/vulnerability/GHSA-58r4-6rv3-gfh8), [PYSEC-2026-4329](https://osv.dev/vulnerability/PYSEC-2026-4329) | CVE-2026-112397 | 13.0.0 |
| pillow | [GHSA-5x8w-8jj5-q52h](https://osv.dev/vulnerability/GHSA-5x8w-8jj5-q52h), [PYSEC-2026-4330](https://osv.dev/vulnerability/PYSEC-2026-4330) | CVE-2026-112398 | 13.0.0 |
| pillow | [GHSA-5x94-69rx-g8h2](https://osv.dev/vulnerability/GHSA-5x94-69rx-g8h2), [PYSEC-2026-2254](https://osv.dev/vulnerability/PYSEC-2026-2254) | CVE-2026-54060 | 12.3.0 |
| pillow | [GHSA-5xm2-6676-qcp9](https://osv.dev/vulnerability/GHSA-5xm2-6676-qcp9) | CVE-2026-112399 | 13.0.0 |
| pillow | [GHSA-5xmw-vc9v-4wf2](https://osv.dev/vulnerability/GHSA-5xmw-vc9v-4wf2), [PYSEC-2026-2251](https://osv.dev/vulnerability/PYSEC-2026-2251) | CVE-2026-42309 | 12.2.0 |
| pillow | [GHSA-62p4-gmf7-7g93](https://osv.dev/vulnerability/GHSA-62p4-gmf7-7g93), [PYSEC-2026-3493](https://osv.dev/vulnerability/PYSEC-2026-3493) | CVE-2026-54058 | 12.3.0 |
| pillow | [GHSA-654x-cwwv-5j9c](https://osv.dev/vulnerability/GHSA-654x-cwwv-5j9c), [PYSEC-2026-4336](https://osv.dev/vulnerability/PYSEC-2026-4336) | CVE-2026-114501 | 13.0.0 |
| pillow | [GHSA-65qm-jvmh-6pqg](https://osv.dev/vulnerability/GHSA-65qm-jvmh-6pqg) | CVE-2026-112400 | 13.0.0 |
| pillow | [GHSA-6r8x-57c9-28j4](https://osv.dev/vulnerability/GHSA-6r8x-57c9-28j4), [PYSEC-2026-3451](https://osv.dev/vulnerability/PYSEC-2026-3451) | CVE-2026-59199 | 12.3.0 |
| pytest | [GHSA-6w46-j5rx-g56g](https://osv.dev/vulnerability/GHSA-6w46-j5rx-g56g), [PYSEC-2026-1845](https://osv.dev/vulnerability/PYSEC-2026-1845) | CVE-2025-71176 | 9.0.3 |
| pillow | [GHSA-74r2-7ff9-mjj2](https://osv.dev/vulnerability/GHSA-74r2-7ff9-mjj2) | CVE-2026-112401 | 13.0.0 |
| pillow | [GHSA-78g4-xqwv-q3g8](https://osv.dev/vulnerability/GHSA-78g4-xqwv-q3g8) | — | 13.0.0 |
| pillow | [GHSA-7mwm-ghpf-9vrm](https://osv.dev/vulnerability/GHSA-7mwm-ghpf-9vrm), [PYSEC-2026-4331](https://osv.dev/vulnerability/PYSEC-2026-4331) | CVE-2026-112402 | 13.0.0 |
| pillow | [GHSA-8g5g-8vmr-9782](https://osv.dev/vulnerability/GHSA-8g5g-8vmr-9782), [PYSEC-2026-4332](https://osv.dev/vulnerability/PYSEC-2026-4332) | CVE-2026-112403 | 13.0.0 |
| pillow | [GHSA-8v84-f9pq-wr9x](https://osv.dev/vulnerability/GHSA-8v84-f9pq-wr9x), [PYSEC-2026-2253](https://osv.dev/vulnerability/PYSEC-2026-2253) | CVE-2026-54059 | 12.3.0 |
| pillow | [GHSA-9hw9-ch79-4vh6](https://osv.dev/vulnerability/GHSA-9hw9-ch79-4vh6), [PYSEC-2026-3453](https://osv.dev/vulnerability/PYSEC-2026-3453) | CVE-2026-59205 | 12.3.0 |
| pillow | [GHSA-9v9v-9qvf-h2hj](https://osv.dev/vulnerability/GHSA-9v9v-9qvf-h2hj), [PYSEC-2026-4343](https://osv.dev/vulnerability/PYSEC-2026-4343) | CVE-2026-96644 | 13.0.0 |
| pillow | [GHSA-c6hw-5grf-ff96](https://osv.dev/vulnerability/GHSA-c6hw-5grf-ff96) | CVE-2026-112404 | 13.0.0 |
| pillow | [GHSA-cp9v-662q-vvx9](https://osv.dev/vulnerability/GHSA-cp9v-662q-vvx9), [PYSEC-2026-4333](https://osv.dev/vulnerability/PYSEC-2026-4333) | CVE-2026-112405 | 13.0.0 |
| pillow | [GHSA-f2g6-542v-9j58](https://osv.dev/vulnerability/GHSA-f2g6-542v-9j58) | CVE-2026-112406 | 13.0.0 |
| pillow | [GHSA-fc9g-5qg7-mf45](https://osv.dev/vulnerability/GHSA-fc9g-5qg7-mf45) | CVE-2026-112891 | 13.0.0 |
| pillow | [GHSA-fj7v-r99m-22gq](https://osv.dev/vulnerability/GHSA-fj7v-r99m-22gq), [PYSEC-2026-3494](https://osv.dev/vulnerability/PYSEC-2026-3494) | CVE-2026-59198 | 12.3.0 |
| pillow | [GHSA-g4qv-2jxx-769h](https://osv.dev/vulnerability/GHSA-g4qv-2jxx-769h), [PYSEC-2026-4342](https://osv.dev/vulnerability/PYSEC-2026-4342) | CVE-2026-96643 | 13.0.0 |
| pillow | [GHSA-g7cr-3p24-7wf7](https://osv.dev/vulnerability/GHSA-g7cr-3p24-7wf7) | CVE-2026-96778 | 13.0.0 |
| pillow | [GHSA-g842-9rc4-69pw](https://osv.dev/vulnerability/GHSA-g842-9rc4-69pw), [PYSEC-2026-4338](https://osv.dev/vulnerability/PYSEC-2026-4338) | CVE-2026-96637 | 13.0.0 |
| pillow | [GHSA-gg2r-wvfm-q9rx](https://osv.dev/vulnerability/GHSA-gg2r-wvfm-q9rx) | CVE-2026-112892 | 13.0.0 |
| pillow | [GHSA-j4m9-6w36-pw47](https://osv.dev/vulnerability/GHSA-j4m9-6w36-pw47) | CVE-2026-112893 | 13.0.0 |
| pillow | [GHSA-jg86-v3jv-hrpm](https://osv.dev/vulnerability/GHSA-jg86-v3jv-hrpm) | CVE-2026-112894 | 13.0.0 |
| pillow | [GHSA-jjj6-mw9f-p565](https://osv.dev/vulnerability/GHSA-jjj6-mw9f-p565), [PYSEC-2026-3495](https://osv.dev/vulnerability/PYSEC-2026-3495) | CVE-2026-59200 | 12.3.0 |
| pillow | [GHSA-mrfp-p49p-3hf2](https://osv.dev/vulnerability/GHSA-mrfp-p49p-3hf2) | CVE-2026-96640 | 13.0.0 |
| pillow | [GHSA-p4wg-p73j-c528](https://osv.dev/vulnerability/GHSA-p4wg-p73j-c528) | CVE-2026-112895 | 13.0.0 |
| pillow | [GHSA-p8hx-v2p6-rp84](https://osv.dev/vulnerability/GHSA-p8hx-v2p6-rp84), [PYSEC-2026-4337](https://osv.dev/vulnerability/PYSEC-2026-4337) | CVE-2026-96636 | 13.0.0 |
| pillow | [GHSA-pchr-8j38-3x4p](https://osv.dev/vulnerability/GHSA-pchr-8j38-3x4p), [PYSEC-2026-4334](https://osv.dev/vulnerability/PYSEC-2026-4334) | CVE-2026-112896 | 13.0.0 |
| pillow | [GHSA-pg7v-jwj7-p798](https://osv.dev/vulnerability/GHSA-pg7v-jwj7-p798), [PYSEC-2026-3452](https://osv.dev/vulnerability/PYSEC-2026-3452) | CVE-2026-59203 | 12.3.0 |
| pillow | [GHSA-phj9-mv4w-65pm](https://osv.dev/vulnerability/GHSA-phj9-mv4w-65pm), [PYSEC-2026-2256](https://osv.dev/vulnerability/PYSEC-2026-2256) | CVE-2026-55380 | 12.3.0 |
| pillow | [GHSA-pwv6-vv43-88gr](https://osv.dev/vulnerability/GHSA-pwv6-vv43-88gr), [PYSEC-2026-2252](https://osv.dev/vulnerability/PYSEC-2026-2252) | CVE-2026-42311 | 12.2.0 |
| pillow | [GHSA-q45j-58j2-45rg](https://osv.dev/vulnerability/GHSA-q45j-58j2-45rg) | CVE-2026-112897 | 13.0.0 |
| pillow | [GHSA-r73j-pqj5-w3x7](https://osv.dev/vulnerability/GHSA-r73j-pqj5-w3x7), [PYSEC-2026-2874](https://osv.dev/vulnerability/PYSEC-2026-2874) | CVE-2026-42310 | 12.2.0 |
| pillow | [GHSA-rfgq-q3w2-pmv2](https://osv.dev/vulnerability/GHSA-rfgq-q3w2-pmv2) | CVE-2026-112898 | 13.0.0 |
| pillow | [GHSA-v9pv-5gc8-w2m6](https://osv.dev/vulnerability/GHSA-v9pv-5gc8-w2m6), [PYSEC-2026-4339](https://osv.dev/vulnerability/PYSEC-2026-4339) | CVE-2026-96639 | 13.0.0 |
| pillow | [GHSA-vjc4-5qp5-m44j](https://osv.dev/vulnerability/GHSA-vjc4-5qp5-m44j), [PYSEC-2026-3496](https://osv.dev/vulnerability/PYSEC-2026-3496) | CVE-2026-59204 | 12.3.0 |
| pillow | [GHSA-vx6w-vv9f-6gvg](https://osv.dev/vulnerability/GHSA-vx6w-vv9f-6gvg) | CVE-2026-112899 | 13.0.0 |
| pillow | [GHSA-w889-685w-c8fh](https://osv.dev/vulnerability/GHSA-w889-685w-c8fh) | CVE-2026-112900 | 13.0.0 |
| pillow | [GHSA-whj4-6x5x-4v2j](https://osv.dev/vulnerability/GHSA-whj4-6x5x-4v2j), [PYSEC-2026-2250](https://osv.dev/vulnerability/PYSEC-2026-2250) | CVE-2026-40192 | 12.2.0 |
| pillow | [GHSA-wjx4-4jcj-g98j](https://osv.dev/vulnerability/GHSA-wjx4-4jcj-g98j), [PYSEC-2026-165](https://osv.dev/vulnerability/PYSEC-2026-165) | CVE-2026-42308 | 12.2.0 |
| pillow | [GHSA-wqgw-9xfh-qf2g](https://osv.dev/vulnerability/GHSA-wqgw-9xfh-qf2g) | CVE-2026-128066 | 13.0.0 |
| pillow | [GHSA-xcvg-w56q-r89m](https://osv.dev/vulnerability/GHSA-xcvg-w56q-r89m) | CVE-2026-128067 | 13.0.0 |
| pillow | [GHSA-xgh8-jp6q-p5x8](https://osv.dev/vulnerability/GHSA-xgh8-jp6q-p5x8), [PYSEC-2026-4335](https://osv.dev/vulnerability/PYSEC-2026-4335) | CVE-2026-112901 | 13.0.0 |
| pillow | [GHSA-xj96-63gp-2gmr](https://osv.dev/vulnerability/GHSA-xj96-63gp-2gmr), [PYSEC-2026-3454](https://osv.dev/vulnerability/PYSEC-2026-3454) | CVE-2026-59197 | 12.3.0 |
| pillow | [GHSA-xvh5-g6gv-559v](https://osv.dev/vulnerability/GHSA-xvh5-g6gv-559v), [PYSEC-2026-4363](https://osv.dev/vulnerability/PYSEC-2026-4363) | CVE-2026-112902 | 13.0.0 |
