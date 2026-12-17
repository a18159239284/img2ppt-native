# image-to-editable-ppt · references / troubleshooting

沉淀本 skill 踩过的所有坑。按「症状 → 根因 → 修复」组织。

## 1. 环境安装坑

### 1.1 paddlepaddle 在国内装不上（下载卡死）
- **症状**：`pip install paddleocr` 卡在下载 paddlepaddle（~200MB），10 分钟不动，最后超时
- **根因**：paddlepaddle wheel 太大，国内网络慢（实测 63 kB/s）
- **修复**：**不装 paddlepaddle**。写 `shim/paddleocr/__init__.py` 用 `rapidocr-onnxruntime` 包装成 `paddleocr.PaddleOCR` API
  - rapidocr-onnxruntime：纯 ONNX 推理（onnxruntime 已有），模型小、Windows 友好
  - shim 只实现 DeckWeaver 用到的接口：`PaddleOCR(lang=..., device=...).predict(path)` → 返回 `[_PredictResult]`，`r0.json["res"]` 含 `rec_boxes/rec_polys/rec_texts/rec_scores/text_word/text_word_boxes`
  - **关键**：rapidocr 返回 `[box_points, text, confidence]` 三元组，conf 是**字符串**要先 `float()`

### 1.2 Python subprocess 不继承 sys.path
- **症状**：`shim/run_deckweaver.py` 里 `sys.path.insert` 了 shim，但跑起来仍报 `paddleocr not installed`
- **根因**：DeckWeaver 的 `convert.py` 用 `subprocess.run` 调 `prepare_ocr.py` 子进程，**子进程不继承父进程的 sys.path**
- **修复**：用环境变量 `PYTHONPATH=shim_dir` 注入（subprocess 会继承），不能只用 `sys.path`

### 1.3 DeckWeaver 的 3-engine cross-verify 依赖 easyocr
- **症状**：`ModuleNotFoundError: No module named 'easyocr'`
- **根因**：DeckWeaver 默认对置信度 < 0.95 的文字做 3 引擎交叉验证（paddle + easyocr + 另一个），easyocr 依赖 PyTorch，国内也不好装
- **修复**：跑的时候加 `--skip-cross-verify`（跳过 3 引擎，直接信任 paddle/shim OCR）

### 1.4 DeckWeaver 的 GPU 检测 import paddle
- **症状**：无（有 try/except 兜底）
- **根因**：`shared/gpu.py` 的 `paddle_device()` 尝试 `import paddle` 检测 CUDA
- **修复**：不需要修，`except Exception: return "cpu"` 兜底。但为保险 wrapper 里设 `DECKWEAVER_DEVICE=cpu`

## 2. container 吸收问题（重要！老板踩坑）

### 2.1 症状
老板在 PowerPoint 里**选中照片时，照片和边框一起被选中**（应该照片独立）。

### 2.2 根因
DeckWeaver 的 `is_container_like()`（`dw2/scripts/page/inventory/role_classify.py:58`）判定逻辑：
- 区域四边"边缘像率"：top/bottom/left/right 的 FG 占比 ≥ 24% 且至少 3 条边命中、max ≥ 45% → 视为容器
- OR 填充密度 ≥ 45%（非白像素占比）

当**整页/大块区域**满足条件时 → 被识别为 `role: container`、`source: cleaned` → **作为一张整图放进 PPT 最底层**，内部照片/图标/装饰全部被吸收，不再拆。

### 2.3 证据
`output/dw_run4/inventory/page_01.inventory.json`：
```json
{ "id": "v011", "bbox": [0,0,1916,648], "source": "cleaned", "role": "container" }
```
4 张示例画面照片（x≈800-1200）没有任何独立元素。

### 2.4 判定差异（重要）
| 图 | container 数量 | 表现 |
|---|---|---|
| sample1（客户拜访拍摄建议） | 1（v011 整张表格区） | 照片全被吸收 |
| sample2（联通政企方案） | 0 | 3 个大圆角卡片独立（outline）、25 个图标独立（line_subicon）|

**DeckWeaver 对"密集独立卡片"识别好，对"大面积表格/照片"识别差**。同样是大背景图：sample1 装照片、sample2 装 logo+装饰。

### 2.5 修复方案（A 升级版 · post-process 拆分）
1. 检测 PPTX 里覆盖 >50% 页面的 PICTURE（大背景图）
2. 在大图内检测"非背景子区域"（照片/图标/装饰）
3. 从 **source 原图** 对应区域裁出独立 PNG（原图质量高）
4. 用 **inpaint**（cv2.inpaint）把大图对应区域抹成背景色
5. 在 PPTX 里把裁出的 PNG 作为独立 PICTURE 叠上去（可单独选中/替换/移动）

脚本：`scripts/05_split_background.py`（见 SKILL.md 用法 D）

## 3. OCR 相关坑

### 3.1 中文识别率低
- **症状**：复杂版面中文乱码/漏字
- **修复**：rapidocr 默认 ch+en。人工复核：打开 `ocr/page_01.ocr_review.annotated.png` → 改 `ocr_review.json` 的 `corrected_text` → 重跑
  ```bash
  python scripts/ocr/ocr_review_apply.py --work-dir <run_dir>
  python scripts/build_deck.py --source-dir <src> --work-dir <run_dir>
  ```

### 3.2 OCR 把图标读成文字
- **根因**：图标内嵌的符号（如 ￥、①②）被 OCR 当文字
- **修复**：DeckWeaver 的 `should_preserve_visual()` 自动处理部分；其余在 OCR review 里标记 `preserve_visual: true`

## 4. LibreOffice 相关

### 4.1 转 PNG 报 "Could not find platform independent libraries <prefix>"
- **根因**：Windows 上 LibreOffice 的 Python 环境变量问题
- **修复**：**警告无害，PNG 正常生成**。忽略即可

### 4.2 不转 PNG 直接交付
- 老板场景可以不预览，直接给 PPTX。要预览时用 soffice 转 PNG

## 5. 网络坑

### 5.1 GitHub 直连失败（老板没翻墙）
- **症状**：`git clone https://github.com/GuopengLin/Image2PPT.git` → `Recv failure: Connection was reset`
- **修复**：用 gh-proxy 镜像 `git clone https://gh-proxy.com/https://github.com/GuopengLin/Image2PPT.git`
- 注意：cnpmjs.org 镜像已失效（DNS 解析不了），直接用 gh-proxy

### 5.2 pip 下载慢
- **症状**：paddlepaddle 下载 63 kB/s 卡死
- **修复**：优先选小包（rapidocr 替代 paddleocr）；必要时换清华/阿里 pip 镜像

## 6. 搜索外部 skill 的方法论（老板纠正过）
**搜技能必须先 WebSearch（覆盖 GitHub / SkillsMP / 博客），后本地 Glob/Grep**。
- 本地 Glob/Grep 只检查"已装"技能，漏掉所有未装的开源 skill
- 常去索引：skillsmp.com、lobehub.com/zh/skills、tool.lu/skill、cnblogs.com
- 触发场景：任何带 CamelCase / 括号别名 / v1-vN 版本号 / 像"AI 评审员代号"的技能名
