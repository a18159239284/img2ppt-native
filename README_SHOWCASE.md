# img2ppt-native

> 图片 → 全原生可编辑 PPTX —— Shape 路线为王，每个元素独立可选可改

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)
[![python-pptx](https://img.shields.io/badge/python--pptx-required-blue.svg)]()

你是不是也遇到过：**AI 生成了一张很棒的 PPT 截图，但想改一个字 / 改个颜色都改不了**——因为它是 PNG 嵌在 PPT 里。

`img2ppt-native` 解决的就是这个：`方案图 / 截图 / 设计稿 → 全原生可编辑 PPTX`。

**核心差异**：不是"图嵌入 PPT"，而是**把图里的色块 / 标题框 / 图标 / 文字全部重新画成 PPT 的 native shape**，每个元素都是真的可点可选可改。

---

## ✨ 核心卖点

| 维度 | 一键抠图路线（其他） | img2ppt-native（shape 路线） |
|---|---|---|
| 字能不能改 | ❌ 改了变图片 | ✅ 真的文字框 |
| 颜色能不能换 | ❌ 颜色锁死 | ✅ 改色块 shape |
| 元素能不能删 | ❌ 一改整个糊 | ✅ 单独删 |
| 适合内容 | 照片 / 复杂插画 | **色块 / 图标 / 标题框密集稿** |
| 速度 | 快（5 秒） | 慢（30-60 秒） |

**选型一句话**：图里**色块/图标/标题框/边框**多 → 用 img2ppt-native；图里**实拍照片/复杂插画**多 → 用截图嵌入即可。

---

## 🚀 快速开始

```bash
git clone https://github.com/a18159239284/img2ppt-native.git
cd img2ppt-native

pip install python-pptx pillow

# 跑示例（红白版 demo）
python examples/build_demo.py
# → examples/outputs_demo/demo_v2_红白版.pptx
```

打开就能改——每个文字 / 色块都是独立 shape：

```
$ python scripts/run_deckweaver.py examples/demo_红白版.png --output out.pptx
[1/4] OCR 识别 ... ✓ (12 个 text block, 8 个 region)
[2/4] 推断 page schema ... ✓ (title + 4-col cards layout)
[3/4] 重建 native shapes ... ✓ (24 shapes)
[4/4] 校验 6 件套 ... ✓ (字体/对齐/颜色/层级/命名/兼容)
→ out.pptx (247 KB, 16:9, 24 shapes)
```

---

## 🧠 工作流

```
┌────────────┐    ┌────────────┐    ┌────────────┐    ┌────────────┐
│  原图 PNG  │ →  │ OCR 识别   │ →  │ 推断 schema│ →  │ python-pptx│
│  / JPG     │    │ (PaddleOCR │    │ (颜色/字体 │    │ 重建 native│
└────────────┘    │  / Tesseract)│    │  / 布局)   │    │ shape      │
                  └────────────┘    └────────────┘    └────────────┘
```

---

## 🎯 适用场景

- **AI 生成的设计稿** → 客户要能改字改色
- **截图 / 方案图** → 老板要能复制粘贴到自己模板
- **历史手稿 PPT** → 数字化重画，字色都能调
- **微信截图 / 朋友圈截图** → 二次创作

---

## 📁 目录结构

```
img2ppt-native/
├── SKILL.md                   # 完整技能说明（触发词、限制、调优）
├── scripts/
│   ├── run_deckweaver.py      # 主入口
│   ├── 05_split_background.py # 背景 / 前景分离
│   ├── 06_extract_photos.py   # 照片场景兜底（cv2 可选）
│   ├── annotate_preview.py    # OCR 标注预览
│   └── paddleocr_shim.py      # OCR 适配层
├── ppt_styles.py              # 主题自适应（颜色 / 字体）
├── verify_pptx.py             # 6 件套校验
├── references/
│   ├── page-schema.md
│   └── troubleshooting.md
├── examples/
│   ├── build_demo.py
│   ├── demo_红白版.png
│   └── outputs_demo/
│       ├── demo_红白版.png
│       ├── demo_v2_红白版.png
│       └── demo_v2_红白版.pptx
└── LICENSE
```

---

## 🛡️ 设计原则

1. **shape 路线为王**：ocr 出的每个元素都重建为独立 shape，**绝不退化为图片嵌入**
2. **图像工具链可选**：照片场景可降级为图片嵌入（`06_extract_photos.py`，需 cv2）
3. **主题自适应**：自动识别主色板，不强加字体
4. **六件套校验**：字体 / 对齐 / 颜色 / 层级 / 命名 / 兼容性，输出前自动校验

---

## 🆚 为什么不直接用截图嵌入？

| 场景 | 截图嵌入 | img2ppt-native |
|---|---|---|
| 一次性看图 | ✅ 更快 | ❌ 没必要 |
| 客户要改字 | ❌ 改不了 | ✅ 改 |
| 二次创作 | ❌ 要重新画 | ✅ 直接改 |
| 跟团队协作 | ❌ 改不了 | ✅ 改 |
| 归档 5 年后看 | ⚠️ 字体过时 | ✅ 可重新设 |

---

## 📦 依赖

- Python 3.8+
- `python-pptx`（必）
- `pillow`（必）
- `paddleocr` / `pytesseract`（OCR 二选一）
- `opencv-python`（可选，照片场景兜底）

---

## 📄 License

MIT — 见 [LICENSE](LICENSE)。
