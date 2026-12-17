# -*- coding: utf-8 -*-
"""V4.0 vision 层 —— 图片 / 截图 → 结构化 PageSchema。

★ 这是 V4.0 之前**缺失的关键一环**（阶段0 失职未报：``vision/`` 曾长期为空）。

职责边界
--------
**负责**：原图 → 像素级候选元素（色块 / 线条 / 文字 / 照片区）→ PageSchema 草稿

**不负责**：
  - 语义判断（"这块是 Logo 还是插画""这行是标题还是注释"）→ 由 AI/人补进 Schema
  - 渲染（Schema → PPTX）→ 那是 ``core.render``
  - 校验 → 那是 ``schemas.validator``

模块划分
--------
| 模块 | 职责 |
|---|---|
| ``probe``    | 图像基础信息：尺寸、背景色、画布比例推断 |
| ``palette``  | k-means 取色 → 页面色板（**替代项目化色值白名单**） |
| ``detect``   | 色块 / 圆角矩形 / 圆 / 细线检测 |
| ``segment``  | 照片 / 插画 / Logo 区域检测 → 裁切原图作 picture |
| ``ocr``      | 文字块检测 + 文本 + 字号估算 + 前景色 |
| ``compose``  | 融合以上 → PageSchema 草稿 + 层级关系 |
| ``annotate`` | 标注预览图（供 AI/人核对自动结果） |

自动与人工的分工（重要）
------------------------
自动层能可靠给出的：**位置、尺寸、颜色、描边、圆角、文字内容**。
自动层给不出、必须补的：**元素语义、层级归属、图标含义、多色混排切分**。

因此本层产物一律称 **"草稿"（draft）**，用 ``confidence`` 与
``needs_human_confirm`` 标出不确定项，由 AI 或人补全后再进 ``build.py``。
"""

from __future__ import annotations

from .probe import probe_image, ProbeResult
from .palette import extract_palette, PaletteResult

__all__ = [
    "probe_image",
    "ProbeResult",
    "extract_palette",
    "PaletteResult",
]
