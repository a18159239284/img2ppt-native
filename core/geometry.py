# -*- coding: utf-8 -*-
"""V4.0 几何计算（core 层）。

★ 依据：路线图阶段3「元素重叠检测（拦案例 C 的 0.29in 遮挡）」

职责
----
- 两 bbox 交集 / 并集 / 重叠率
- 元素越界判定
- 文本实际占位区（结合 core.textmeasure）

⚠️ 边界
-------
只算几何，**不判定**。判定规则在 qa（verify_pptx）。
重叠率阈值来自 ``schemas.thresholds``（PENDING · 待老板拍板）。
"""

from __future__ import annotations

from schemas import thresholds as _th


# ===========================================================================
# 基础矩形运算（bbox = [x, y, w, h]，整数 EMU）
# ===========================================================================
def intersection(a, b):
    """两 bbox 交集面积（EMU²）。无交集返回 0。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy


def union_area(a, b):
    """两 bbox 并集面积（EMU²）。"""
    return area(a) + area(b) - intersection(a, b)


def area(b):
    """bbox 面积（EMU²）。"""
    return b[2] * b[3]


def overlap_ratio(a, b, denominator=None):
    """重叠率。

    Args:
        a, b: bbox
        denominator: 分母口径，None 时用 ``thresholds.OVERLAP_DENOMINATOR``
            - ``min_area``：面积较小者（语义「小元素被压了多少」）
            - ``union``：并集（IoU 口径）
            - ``first`` / ``second``：a 或 b 的面积

    Returns:
        float —— 0.0 ~ 1.0
    """
    inter = intersection(a, b)
    if inter <= 0:
        return 0.0
    mode = denominator or _th.OVERLAP_DENOMINATOR
    if mode == "min_area":
        denom = min(area(a), area(b))
    elif mode == "union":
        denom = union_area(a, b)
    elif mode == "first":
        denom = area(a)
    elif mode == "second":
        denom = area(b)
    else:
        denom = min(area(a), area(b))
    if denom <= 0:
        return 0.0
    return inter / denom


def overlap_emu_inch(a, b):
    """重叠区域的宽高（英寸），用于报告可读性。

    Returns:
        (w_inch, h_inch) 或 (0, 0)
    """
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix / 914400.0, iy / 914400.0


def is_overlapping(a, b, threshold=None, denominator=None):
    """是否超阈值重叠。

    Args:
        threshold: 重叠率阈值，None 时用 ``thresholds.OVERLAP_RATIO_THRESHOLD``

    Returns:
        bool
    """
    th = threshold if threshold is not None else _th.OVERLAP_RATIO_THRESHOLD
    return overlap_ratio(a, b, denominator) >= th


# ===========================================================================
# 越界
# ===========================================================================
def out_of_canvas(bbox, canvas_w, canvas_h):
    """bbox 是否越出画布。

    Returns:
        None（未越界） 或 list[str]（越界方向列表）
    """
    x, y, w, h = bbox
    out = []
    if x < 0:
        out.append("left(%d)" % x)
    if y < 0:
        out.append("top(%d)" % y)
    if x + w > canvas_w:
        out.append("right(+%d)" % (x + w - canvas_w))
    if y + h > canvas_h:
        out.append("bottom(+%d)" % (y + h - canvas_h))
    return out or None


# ===========================================================================
# 文本占位区
# ===========================================================================
def text_content_box(bbox, margin_l=0, margin_r=0, margin_t=0, margin_b=0):
    """文本框的内容区（扣掉四边内边距）。

    Returns:
        [x, y, w, h] 或 None（内容区非正）
    """
    x, y, w, h = bbox
    nw = w - margin_l - margin_r
    nh = h - margin_t - margin_b
    if nw <= 0 or nh <= 0:
        return None
    return [x + margin_l, y + margin_t, nw, nh]


__all__ = [
    "intersection", "union_area", "area", "overlap_ratio",
    "overlap_emu_inch", "is_overlapping",
    "out_of_canvas", "text_content_box",
]
