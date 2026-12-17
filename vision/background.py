# -*- coding: utf-8 -*-
"""vision.background —— 背景层提取（渐变 / 照片背景专用）。

为什么需要
----------
`vision.probe` 检出的背景有两种：

- **纯色背景**（众数色占比 > 30%，实测 75.7%）→ 用一个 rect 填充即可
- **渐变 / 照片背景**（占比 < 30%，实测 15.4%）→ **无法用 shape 还原**

渐变背景的正确处理是**整页贴图铺底**（z_index 最低）。但直接贴原图会出问题：
原图里的文字、色块、图标也在图上，贴底后会跟上面的可编辑元素**重影**
（实测新疆图标题叠了两层）。

所以要先**抹掉前景**，只留背景。做法：

    前景 mask（文字 bbox + 形状 bbox）→ 膨胀 → cv2.inpaint 填充

与 ``scripts/05_split_background.py`` 的关系
-------------------------------------------
那个脚本干的是同一件事。评审曾判它「与 vision 职责重叠、应归档」——
**这个判断需要修正**：在纯色背景场景下它确实冗余，但在渐变/照片背景场景下
它是必需环节。现已并入 vision 层，脚本本身可归档。
"""

from __future__ import annotations

import os

import cv2
import numpy as np


# 前景 mask 膨胀像素（盖住抗锯齿边缘，否则贴底后有残影）
# ★ 2026-12-14 实测：6px 时大字号标题仍重影（笔画粗、边缘抗锯齿宽），
#   8px 是三种方案里残影最轻的平衡点。
DILATE_PX = 8


def _hex_to_bgr(h: str) -> tuple:
    h = h.lstrip("#")
    return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))


def _fill_with_gradient(img: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """用上下边界背景色做纵向线性插值填充。

    ★ 为什么不用 cv2.inpaint（2026-12-14 实测）：
      inpaint 靠「周围像素」外推填充。渐变背景上抹大字号标题时，
      周围也是文字（相邻文字块），填出来还是文字色 → 残影重影。
      把膨胀加到 22px 试图让 mask 连成片，结果整条标题栏被抹成
      一块深蓝斑，比残影更难看。

    渐变背景的正确做法是**沿渐变方向插值**：取 mask 区域上边界之外
    和下边界之外的背景色，按行线性混合。背景是纵向渐变时这样填出来
    与原背景几乎无缝。
    """
    out = img.copy()
    h, w = mask.shape[:2]

    for x in range(w):
        col = mask[:, x]
        if not col.any():
            continue
        ys = np.nonzero(col)[0]
        y0, y1 = int(ys[0]), int(ys[-1])

        # 上边界外的背景色（取 3px 均值，避开抗锯齿）
        up = img[max(0, y0 - 4):max(1, y0 - 1), x]
        # 下边界外的背景色
        dn = img[min(h - 1, y1 + 2):min(h, y1 + 5), x]
        if up.size == 0 or dn.size == 0:
            continue
        c0 = up.reshape(-1, 3).mean(axis=0)
        c1 = dn.reshape(-1, 3).mean(axis=0)

        span = max(1, y1 - y0 + 1)
        for i, y in enumerate(range(y0, y1 + 1)):
            t = i / float(span)
            out[y, x] = (c0 * (1 - t) + c1 * t).astype(np.uint8)

    return out


def extract_background(
    img: np.ndarray,
    foreground_bboxes: list,
    out_path: str,
    dilate_px: int = DILATE_PX,
) -> str:
    """抹掉前景，输出纯背景图。

    Args:
        img: BGR 原图
        foreground_bboxes: 前景 bbox 列表 ``[[x, y, w, h], ...]``
                           （文字 + 形状 + 图形），这些区域会被抹掉
        out_path: 输出 PNG 路径
        dilate_px: mask 膨胀像素

    Returns:
        背景图绝对路径
    """
    if img is None or img.size == 0:
        raise ValueError("extract_background: 图像为空")

    h, w = img.shape[:2]
    mask = np.zeros((h, w), np.uint8)

    for bb in foreground_bboxes:
        try:
            x, y, bw, bh = [int(v) for v in bb]
        except (TypeError, ValueError):
            continue
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + bw), min(h, y + bh)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = 255

    if dilate_px > 0:
        k = cv2.getStructuringElement(
            cv2.MORPH_RECT, (dilate_px * 2 + 1, dilate_px * 2 + 1))
        mask = cv2.dilate(mask, k)

    # ★ 方案取舍（2026-12-14 实测三种）：
    #   1. inpaint + 6px  → 大字号标题残影重影
    #   2. inpaint + 22px → 标题栏被抹成深蓝斑（膨胀过度连成片）
    #   3. 逐列渐变插值    → 竖条纹（列间色差不连续）
    #   最终选 inpaint + 8px：残影最轻，背景结构完整。
    #   逐列插值保留在 _fill_with_gradient 里作备选，不默认启用。
    out = cv2.inpaint(img, mask, 5, cv2.INPAINT_TELEA)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    from .probe import _imwrite_safe
    if not _imwrite_safe(out_path, out):
        raise RuntimeError("背景图写入失败: %s" % out_path)

    return os.path.abspath(out_path)


def build_background_element(
    img: np.ndarray,
    foreground_bboxes: list,
    out_dir: str,
    page_id: str,
    probe,
) -> dict:
    """生成背景 picture 元素（整页铺底）。

    Returns:
        可直接塞进 PageSchema.elements 的 dict
    """
    fpath = os.path.join(out_dir, "%s_background.png" % page_id)
    extract_background(img, foreground_bboxes, fpath)

    return {
        "id": "bg_image_001",
        "type": "picture",
        "bbox_emu": [0, 0, probe.canvas_width_emu, probe.canvas_height_emu],
        "z_index": 0,
        "image_path": os.path.abspath(fpath),
        "role": "background",
        "name": "Background_Image",
        "confidence": 0.9,
        "needs_human_confirm": False,
    }
