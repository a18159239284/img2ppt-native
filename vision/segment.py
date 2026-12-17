# -*- coding: utf-8 -*-
"""vision.segment —— 照片 / 插画 / Logo 图形区域检测。

为什么需要
----------
色块（``detect``）和文字（``ocr``）之外，方案图里还有第三类内容：
**照片、插画、图标、Logo 图形**。它们无法用形状还原，1:1 复刻的唯一办法是
**从原图裁切出来当 picture 插回去**。

方法
----
排除法：整页 − 背景色 − 已识别色块 − 已识别文字 = 剩余图形区。

    剩余区域 → 闭运算连接 → 连通域 → 面积过滤 → 裁切原图存 PNG

与 ``brand.py`` 的关系
---------------------
``schemas/brand.py`` 处理的是"已知这是 Logo"的精细裁切（透明化、保比例）。
本模块是**盲检测**：先找出"这块像个图形"，再交给 compose 决定是 Logo 还是插画。

已知局限
--------
- 图形与色块重叠时，色块优先（图形被挖掉一块）
- 渐变背景会被整体当成图形
- 极小的图标（<40px）会被面积阈值丢掉
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

from .probe import _imwrite_safe


MIN_AREA_RATIO = 0.0006       # 图形面积占全图下限（连通域初筛）
MIN_AREA_PX = 400
MIN_SOLID_AREA_RATIO = 0.004  # ★ 成图面积下限：低于此值的是碎片，不是独立图形
MAX_ASPECT = 7.0              # ★ 长宽比上限：超过即视为残留线条，不是图形
CLOSE_KERNEL_DIV = 180        # ★ 闭运算核 = min(h,w)/此值（1080px 图 → 6px）
GAP_COLS_PX = 6               # ★ 全空列宽 ≥ 此值即把区域切开（4 会把 Logo 内部的笔画间隙误切）
PAD_PX = 2                    # 裁切四周留白

# ★ 只挖掉"大而可信"的色块。
#   原实现把所有 shape bbox 都挖掉，导致插画被自己的碎片（脸/手/衣服各自
#   被判成小色块）挖烂，剩余碎片低于面积阈值 —— 实测卡通人物整个漏检。
EXCAVATE_MIN_AREA_RATIO = 0.004     # 色块面积占全图下限（低于此不挖）
EXCAVATE_MIN_CONF = 0.80            # 色块置信度下限（低于此不挖）


@dataclass
class GraphicRegion:
    """一个图形区域（裁切后的 picture）。"""

    bbox_px: list
    image_path: str = None
    area_px: int = 0
    is_square: bool = False
    aspect: float = 1.0
    color_variety: int = 0          # 区域内颜色种类数（判断是否照片/插画）
    role_guess: str = "graphic"     # graphic / logo_candidate / illustration
    confidence: float = 0.7
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _safe_remove(path: str) -> None:
    """删文件，删不掉不抛。

    ★ split_boxes 可能给出重复或重叠的 bbox，导致同一 idx 被写两次、
      删两次 —— 第二次 ``os.remove`` 会抛 FileNotFoundError 让整条链挂掉
      （2026-12-14 端到端验证时实测踩到）。
    """
    try:
        os.remove(path)
    except OSError:
        pass


def _color_variety(img: np.ndarray, x: int, y: int, w: int, h: int) -> int:
    """区域内颜色种类数（量化到 16 级后计数）。"""
    sub = img[y:y + h, x:x + w]
    if sub.size == 0:
        return 0
    q = (sub.reshape(-1, 3).astype(np.int32) // 16)
    keys = q[:, 0] * 4096 + q[:, 1] * 64 + q[:, 2]
    return int(np.unique(keys).size)


def segment_graphics(
    img: np.ndarray,
    background_hex: str,
    shape_bboxes: list,
    text_bboxes: list,
    out_dir: str,
    page_tag: str = "p1",
    shape_confidences: list = None,
) -> list:
    """检测并裁切图形区域。

    Args:
        img: BGR 图像
        background_hex: 背景色
        shape_bboxes: 已识别色块的 bbox 列表（[[x,y,w,h], ...]）
        text_bboxes: 已识别文字的 bbox 列表
        out_dir: 裁切图输出目录
        page_tag: 文件名前缀
        shape_confidences: 与 shape_bboxes 对应的置信度（缺省视为 1.0）

    Returns:
        list[GraphicRegion]
    """
    if img is None or img.size == 0:
        raise ValueError("segment_graphics: 图像为空")

    h, w = img.shape[:2]
    page_area = float(h * w)
    min_area = max(MIN_AREA_PX, page_area * MIN_AREA_RATIO)

    # 1) 非背景 mask
    bgh = background_hex.lstrip("#")
    bg_bgr = np.array([int(bgh[4:6], 16), int(bgh[2:4], 16), int(bgh[0:2], 16)],
                      dtype=np.int16)
    dist = np.abs(img.astype(np.int16) - bg_bgr).sum(axis=2)
    fg = (dist > 24).astype(np.uint8) * 255

    # 2) 挖掉已识别的大色块与文字
    #    ★ 只挖大而可信的色块：小碎片（插画的部件）留给图形检测自己合并
    confs = shape_confidences or [1.0] * len(shape_bboxes)
    for bb, cf in zip(shape_bboxes, confs):
        x, y, bw, bh = [int(v) for v in bb]
        if (bw * bh) < page_area * EXCAVATE_MIN_AREA_RATIO:
            continue
        if cf < EXCAVATE_MIN_CONF:
            continue
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + bw), min(h, y + bh)
        if x1 > x0 and y1 > y0:
            fg[y0:y1, x0:x1] = 0

    for bb in text_bboxes:
        x, y, bw, bh = [int(v) for v in bb]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + bw), min(h, y + bh)
        if x1 > x0 and y1 > y0:
            fg[y0:y1, x0:x1] = 0

    # 3) 闭运算把同一图形的碎片连起来
    #    ★ 核必须小：核 12px 会把「Logo 图形」和紧邻的「品牌名文字」连成一片，
    #      整体 bbox 被拉宽 → 长宽比超限被丢弃（实测联通 Logo 因此漏检）。
    k = max(2, int(round(min(h, w) / CLOSE_KERNEL_DIV)))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    closed = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    # 3b) ★ 按空隙列切分：闭运算仍可能把紧邻但不相干的区域连起来。
    #     在轮廓 bbox 内找全空列（宽 ≥ GAP_COLS_PX），把 bbox 切开成多段，
    #     各自重新按前景像素求紧 bbox。
    split_boxes = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw * ch < min_area:
            continue
        col_has = (fg[y:y + ch, x:x + cw] > 0).any(axis=0)
        segs = []
        start = None
        gap = 0
        for i, v in enumerate(col_has):
            if v:
                if start is None:
                    start = i
                gap = 0
                last = i
            else:
                gap += 1
                if start is not None and gap >= GAP_COLS_PX:
                    segs.append((start, last))
                    start = None
        if start is not None:
            segs.append((start, last))

        if len(segs) <= 1:
            split_boxes.append((x, y, cw, ch))
            continue

        for (sx, ex) in segs:
            if ex - sx + 1 < 2:
                continue
            sub = fg[y:y + ch, x + sx:x + ex + 1]
            rows = np.nonzero(sub.any(axis=1))[0]
            if rows.size == 0:
                continue
            split_boxes.append((x + sx, y + int(rows[0]),
                                ex - sx + 1, int(rows[-1] - rows[0] + 1)))

    os.makedirs(out_dir, exist_ok=True)
    regions = []
    idx = 0

    for (x, y, cw, ch) in split_boxes:
        area = cw * ch
        if area < min_area:
            continue

        # 裁切时四周留白
        x0 = max(0, x - PAD_PX)
        y0 = max(0, y - PAD_PX)
        x1 = min(w, x + cw + PAD_PX)
        y1 = min(h, y + ch + PAD_PX)
        crop = img[y0:y1, x0:x1]
        if crop.size == 0:
            continue

        idx += 1
        fname = f"{page_tag}_graphic_{idx:02d}.png"
        fpath = os.path.join(out_dir, fname)
        _imwrite_safe(fpath, crop)

        aspect = cw / float(ch) if ch else 1.0
        # ★ 正方判定用 short/long ≥ 0.70（容差 30%），不用 15%：
        #   企业 Logo 图形常略扁或略高（实测联通 Logo 60x50，差 16.7%），
        #   15% 容差把它排除在"Logo 候选"之外，导致被面积下限误杀。
        is_square = (min(cw, ch) / float(max(cw, ch))) >= 0.70 if max(cw, ch) else False
        variety = _color_variety(img, x, y, cw, ch)
        # ★ is_logo_like 只看"接近正方"，不卡颜色种类。
        #   颜色种类这个判据在小区域上不可用：85x63 的 Logo 区域量化后
        #   有 134 种颜色（红结 + 白底 + 抗锯齿过渡），卡 16/48/120 全都漏检。
        #   而"细长残留"已由 MAX_ASPECT 过滤掉，剩下的面积小 + 接近正方
        #   区域本来就该保留为 picture（图标 / Logo / 小插画）。
        is_logo_like = is_square

        # ★ 丢弃"描边框残留"伪装成的图形：
        #   色块检测已经拿走主框后，框的抗锯齿边缘还剩一条细长残留，
        #   会被当成图形（实测 4 个正文框下方各有一条），并与文字 100% 重叠。
        #   判据：细长（aspect 超限）或面积占比过低。
        #   ⚠️ Logo 例外：企业 Logo 天然很小（实测联通 Logo 只占页面积 0.22%），
        #      不能用面积下限一刀切 —— 按"接近正方 + 颜色单调"识别后豁免。
        long_side = max(cw, ch)
        short_side = min(cw, ch)
        if short_side <= 0 or (long_side / float(short_side)) > MAX_ASPECT:
            _safe_remove(fpath)
            continue
        if area < page_area * MIN_SOLID_AREA_RATIO and not is_logo_like:
            _safe_remove(fpath)
            continue

        # 猜测角色：颜色单调 + 接近正方 + 面积小 → Logo 候选
        if variety <= 12 and is_square and area < page_area * 0.02:
            role = "logo_candidate"
        elif variety > 60:
            role = "illustration"
        else:
            role = "graphic"

        regions.append(GraphicRegion(
            bbox_px=[int(x0), int(y0), int(x1 - x0), int(y1 - y0)],
            image_path=os.path.abspath(fpath),
            area_px=int(area),
            is_square=bool(is_square),
            aspect=round(aspect, 4),
            color_variety=variety,
            role_guess=role,
            confidence=0.7 if role != "graphic" else 0.55,
            notes=[f"颜色种类 {variety}", f"猜测角色 {role}"],
        ))

    regions.sort(key=lambda r: r.area_px, reverse=True)
    return regions
