# -*- coding: utf-8 -*-
"""vision.frames —— 描边框 / 闭合轮廓检测（边缘通道）。

★ 为什么必须有这一通道
----------------------
纯颜色分割（``vision.detect``）抓得住**实心色块**，抓不住 **1~2px 描边框**：

- 描边在 JPEG / 缩放截图里被抗锯齿成一圈颜色渐变的过渡像素
- 同一个框的四条边颜色并不一致（上边 CECECE、左边 D0D0D0、圆角处发虚）
- 颜色容差 ±12 匹配时边框**断成几截**，实测一个正文框被拆成 4 条独立线段

所以描边框必须走**边缘 + 闭合轮廓**：不关心边框是什么颜色，只关心
"这里有没有一圈闭合的矩形边界"。边框内部是什么颜色，交给后续取样。

与 ``detect`` 的关系
--------------------
两者并行跑，产物在 ``compose`` 里按 IoU 去重合并：
- ``detect`` 给：实心色块、纯色细线、圆
- ``frames`` 给：描边框（含内部填充色、线宽、圆角）

已知局限
--------
- 框内有大面积文字时，闭合轮廓可能被文字笔画打断 → 依赖闭运算连接
- 渐变 / 阴影边界会被当成框 → ``is_shadow_suspect`` 标记
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

from .detect import _hex_of_bgr, _iou, _radius_from_area, _dominant_hex


# ---------------------------------------------------------------------------
# 阈值
# ---------------------------------------------------------------------------
MIN_AREA_RATIO = 0.0012          # 框面积占全图低于此值 → 丢（框通常不小）
MIN_ASPECT = 1.15                # 太接近正方且很小的，多半是图标不是框
MAX_ASPECT = 40.0                # 过扁的条状，按线处理，不算框
APPROX_EPS_RATIO = 0.02          # 多边形近似容差（占周长比）
CANNY_LO = 30
CANNY_HI = 90
CLOSE_KERNEL_DIV = 220           # 闭运算核 = min(h,w)/此值


@dataclass
class DetectedFrame:
    """一个闭合框（描边框）。"""

    bbox_px: list
    fill_hex: str = None
    stroke_hex: str = None
    stroke_width_px: float = 1.0
    radius_px: float = 0.0
    area_px: int = 0
    is_rounded: bool = False
    is_shadow_suspect: bool = False
    confidence: float = 0.7
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _dominant_inside(img: np.ndarray, x: int, y: int, w: int, h: int,
                     border: float = 0.06) -> str:
    """取框内部（避开边框带）的众数色 —— 框的填充色。"""
    bx = max(1, int(w * border))
    by = max(1, int(h * border))
    inner = img[y + by:y + h - by, x + bx:x + w - bx]
    if inner.size == 0:
        return None
    return _dominant_hex(img[y + by:y + h - by, x + bx:x + w - bx],
                         np.full(inner.shape[:2], 255, dtype=np.uint8))


def _stroke_color(img: np.ndarray, x: int, y: int, w: int, h: int, band: int = 2) -> str:
    """取边框带的众数色 —— 框的描边色。"""
    b = max(1, min(band, w // 6, h // 6))
    pieces = [
        img[y:y + b, x:x + w],
        img[y + h - b:y + h, x:x + w],
        img[y:y + h, x:x + b],
        img[y:y + h, x + w - b:x + w],
    ]
    pixels = np.concatenate([p.reshape(-1, 3) for p in pieces if p.size], axis=0)
    if pixels.size == 0:
        return None
    q = pixels.astype(np.int32) // 4
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    sel = keys == uniq[np.argmax(counts)]
    return _hex_of_bgr(pixels[sel].mean(axis=0))


def _stroke_width(img: np.ndarray, x: int, y: int, w: int, h: int,
                  stroke_hex: str) -> float:
    """量线宽：从框左边界向右扫描，看多少像素接近描边色。"""
    if stroke_hex is None or w < 4:
        return 1.0
    sh = stroke_hex.lstrip("#")
    target = np.array([int(sh[4:6], 16), int(sh[2:4], 16), int(sh[0:2], 16)], dtype=np.int16)

    mid_y = y + h // 2
    row = img[mid_y, x:x + min(w // 2, 24)].astype(np.int16)
    if row.size == 0:
        return 1.0
    dist = np.abs(row - target).sum(axis=1)
    close = dist < 45
    width = 0
    for v in close:
        if v:
            width += 1
        else:
            break
    return float(max(1, width))


def detect_frames(img: np.ndarray, background_hex: str = None,
                  min_area_ratio: float = MIN_AREA_RATIO) -> list:
    """检测闭合描边框。

    Args:
        img: BGR 图像
        background_hex: 背景色（框内部与背景同色时降置信度）
        min_area_ratio: 最小面积占比

    Returns:
        list[DetectedFrame]，按面积从大到小
    """
    if img is None or img.size == 0:
        raise ValueError("detect_frames: 图像为空")

    h, w = img.shape[:2]
    page_area = float(h * w)
    min_area = page_area * min_area_ratio

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(blur, CANNY_LO, CANNY_HI)

    # 闭运算：把被文字打断的边框连起来
    k = max(2, int(round(min(h, w) / CLOSE_KERNEL_DIV)))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    frames = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        if area < min_area:
            continue

        aspect = max(cw, ch) / float(max(1, min(cw, ch)))
        if aspect > MAX_ASPECT:
            continue
        if aspect < MIN_ASPECT and area < page_area * 0.02:
            continue

        # 多边形近似：闭合框应当是四边形
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, APPROX_EPS_RATIO * peri, True)
        if len(approx) > 8:
            # 边太多说明不是矩形框（可能是插画轮廓）
            continue

        # 轮廓填充率：矩形框应当接近 1
        cnt_area = cv2.contourArea(cnt)
        fill_ratio = cnt_area / float(area) if area else 0.0
        if fill_ratio < 0.80:
            continue

        is_rounded = fill_ratio < 0.985
        radius = _radius_from_area(fill_ratio, cw, ch) if is_rounded else 0.0

        stroke_hex = _stroke_color(img, x, y, cw, ch)
        fill_hex = _dominant_inside(img, x, y, cw, ch)
        sw = _stroke_width(img, x, y, cw, ch, stroke_hex)

        # 框内部就是背景色 + 边框极细 → 可能是阴影或装饰线，降置信度
        shadow = (fill_hex is not None and background_hex is not None
                  and fill_hex.upper() == background_hex.upper() and sw <= 1.0)

        conf = 0.75
        if is_rounded:
            conf -= 0.05
        if shadow:
            conf -= 0.15

        frames.append(DetectedFrame(
            bbox_px=[int(x), int(y), int(cw), int(ch)],
            fill_hex=fill_hex,
            stroke_hex=stroke_hex,
            stroke_width_px=sw,
            radius_px=radius,
            area_px=int(area),
            is_rounded=is_rounded,
            is_shadow_suspect=shadow,
            confidence=round(conf, 3),
            notes=(
                [f"闭合四边轮廓（{len(approx)} 顶点），填充率 {fill_ratio:.3f}"]
                + ([f"圆角 r≈{radius:.0f}px"] if is_rounded else ["直角"])
                + ([f"内部即背景色，疑似阴影/装饰"] if shadow else [])
            ),
        ))

    frames = _dedup(frames)
    frames.sort(key=lambda f: f.area_px, reverse=True)
    return frames


def _dedup(frames: list) -> list:
    """去重：闭运算会让同一个框产生内外两层轮廓。"""
    ordered = sorted(frames, key=lambda f: f.area_px, reverse=True)
    kept = []
    for f in ordered:
        if any(_iou(f.bbox_px, k.bbox_px) >= 0.90 for k in kept):
            continue
        kept.append(f)
    return kept
