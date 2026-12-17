# -*- coding: utf-8 -*-
"""vision.ocr —— 文字块检测、文本识别、字号估算、颜色提取、多色混排切分。

引擎
----
``rapidocr-onnxruntime``（PP-OCR ONNX，本地推理，无外呼）。

    pip install rapidocr-onnxruntime --no-deps
    pip install pyclipper shapely

⚠️ 装包踩坑（2026-12-14 实测）：直接 ``pip install rapidocr-onnxruntime`` 会卡在
依赖解析回溯上（实测 14 分钟无结果）。用 ``--no-deps`` 先装本体，再单独补
``pyclipper`` / ``shapely`` —— 这两个才是它真正缺的（cv2 / numpy / onnxruntime
本工程已有）。

已知局限
--------
- 竖排文字不支持
- 艺术字 / 手写体识别率低
- 字号是**估算值**，误差 ±1~2pt，渲染后需与原图 diff 校正
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


_ENGINE = None
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
_ASCII_RE = re.compile(r"[\x20-\x7e]")

# 颜色提取阈值
FG_DIST_MIN = 90              # 与背景色的 L1 距离超过此值才算前景（排除抗锯齿过渡色）
MIXED_COLOR_DIST = 150        # 两个前景簇的颜色差超过此值才判多色混排
MIXED_FG_RATIO_MIN = 0.18      # 第二前景簇占**前景像素**比例下限


@dataclass
class TextRun:
    """一段同样式文字（多色混排时一行会拆成多个 run）。"""

    text: str
    color_hex: str = None
    x_px: float = 0.0
    w_px: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TextBlock:
    """一个文字块。"""

    text: str
    bbox_px: list                     # [x, y, w, h]
    conf: float = 1.0
    font_size_px: float = None
    font_size_basis: str = None
    # ★ 校准前的估算字号（2026-12-14 新增）
    #   vision.fontmatch.calibrate_sizes 会把 font_size_px 改成渲染比对的最优值
    #   （实测系统性低估 6~10%）。文字宽度 ∝ 字号，框宽必须同比例放大，
    #   否则字号变大而框不变 → 折行溢出（实测标题条 2/4 折成两行）。
    #   compose 用 orig_font_size_px 算宽度放大系数。
    orig_font_size_px: float = None
    color_hex: str = None
    bg_hex: str = None
    is_mixed_color: bool = False
    runs: list = field(default_factory=list)      # list[TextRun]
    bold_suspect: bool = False
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["runs"] = [r.to_dict() for r in self.runs]
        return d


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as e:
            raise ImportError(
                "OCR 引擎未安装。安装：\n"
                "  pip install rapidocr-onnxruntime --no-deps\n"
                "  pip install pyclipper shapely\n"
                f"原始错误: {e}"
            )
        _ENGINE = RapidOCR()
    return _ENGINE


def _hex_of_bgr(bgr) -> str:
    b, g, r = [int(round(float(v))) for v in bgr[:3]]
    return f"{r:02X}{g:02X}{b:02X}"


def _count_units(text: str) -> float:
    """文字宽度单位数：CJK 记 1.0，ASCII 记 0.55（西文平均字宽约一半）。"""
    cjk = len(_CJK_RE.findall(text))
    asc = len(_ASCII_RE.findall(text))
    return cjk + 0.55 * asc


def estimate_font_size(text: str, bbox_w: float, bbox_h: float) -> tuple:
    """估算字号（像素）。

    两个独立估计取中位：
      - **宽度法**：font ≈ bbox_w / 宽度单位数（中文等宽，最稳）
      - **高度法**：font ≈ bbox_h × k（OCR bbox 紧贴字面，k 随行数变化）

    Returns:
        (font_size_px, basis 说明)
    """
    units = _count_units(text)
    w_est = bbox_w / units if units > 0 else None

    # 高度法：单行中文 OCR bbox 高度 ≈ 字面高（略小于字号，因无升降部）
    h_est = bbox_h * 0.95

    if w_est is None:
        return round(h_est, 2), "height_only"

    # 宽度法受字间距 / 标点影响，高度法受上下延伸笔画影响，两者都不可靠时取中位
    if abs(w_est - h_est) / max(w_est, h_est) <= 0.25:
        size = (w_est + h_est) / 2.0
        basis = "width+height"
    else:
        # 差距大时信宽度法：中文等宽特性比 bbox 高度更稳
        size = w_est
        basis = "width_preferred"

    return round(size, 2), basis


def _dominant_hex(pixels: np.ndarray) -> str:
    """像素集合的精确众数色。"""
    if pixels.size == 0:
        return None
    q = pixels.astype(np.int32) // 4
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, cnt = np.unique(keys, return_counts=True)
    return _hex_of_bgr(pixels[keys == uniq[np.argmax(cnt)]].mean(axis=0))


def _foreground_colors(img: np.ndarray, x: int, y: int, w: int, h: int,
                       k: int = 2) -> list:
    """分出 bbox 内的背景色与文字核心色。

    ★ 方法：先定背景（众数），再在"离背景足够远"的像素里取众数当文字色。

    为什么不用 k-means 直接分簇
    ----------------------------
    抗锯齿让每个字的边缘都是"文字色↔背景色"的过渡色。k-means 会把
    **边缘过渡色单独成簇**，而它的占比往往比文字核心色还小，于是
    "占比最小的簇 = 文字色"的假设直接失效 —— 实测正文黑色被识别成
    浅灰 BDBEBE。

    改为按"与背景的距离"筛：边缘过渡色离背景近，被排除；核心笔画色
    离背景远，被保留，再取众数。

    Returns:
        dict: ``{"bg_hex", "bg_ratio", "bg_bgr", "fg": [(hex, ratio, bgr), ...]}``
        ``fg`` 按占比降序；``fg[0]`` 是文字主色。
    """
    sub = img[y:y + h, x:x + w]
    if sub.size == 0:
        return None

    px = sub.reshape(-1, 3)
    total = float(px.shape[0])

    # 背景 = 全 bbox 众数色
    q = px.astype(np.int32) // 4
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, cnt = np.unique(keys, return_counts=True)
    bg_pixels = px[keys == uniq[np.argmax(cnt)]]
    bg_bgr = bg_pixels.mean(axis=0)
    bg_ratio = float(cnt.max()) / total

    # 前景 = 与背景距离超过阈值的像素
    dist = np.abs(px.astype(np.int32) - bg_bgr.astype(np.int32)).sum(axis=1)
    fg = px[dist > FG_DIST_MIN]

    if fg.shape[0] == 0:
        return {
            "bg_hex": _hex_of_bgr(bg_bgr), "bg_ratio": 1.0, "bg_bgr": bg_bgr, "fg": [],
        }

    # 前景内部再分：只有明显分成两簇且颜色差异大，才判为多色混排
    fq = fg.astype(np.int32) // 8
    fkeys = fq[:, 0] * 65536 + fq[:, 1] * 256 + fq[:, 2]
    funiq, fcnt = np.unique(fkeys, return_counts=True)
    order = np.argsort(fcnt)[::-1]

    c1 = fg[fkeys == funiq[order[0]]].mean(axis=0)
    r1 = float(fcnt[order[0]]) / total
    fg_list = [(_hex_of_bgr(c1), r1, c1)]

    for idx in order[1:8]:
        cand = fg[fkeys == funiq[idx]]
        # ★ 用"占前景像素的比例"而不是"占 bbox 面积的比例"：
        #   文字笔画稀疏，占 bbox 面积天然很小（实测红色标题字只占 3%，
        #   低于 0.035 阈值被漏判），但占前景像素的 30%+。
        if cand.shape[0] < fg.shape[0] * MIXED_FG_RATIO_MIN:
            continue
        c2 = cand.mean(axis=0)
        if float(np.abs(c1 - c2).sum()) > MIXED_COLOR_DIST:
            fg_list.append((_hex_of_bgr(c2), float(fcnt[idx]) / total, c2))
            break

    return {
        "bg_hex": _hex_of_bgr(bg_bgr),
        "bg_ratio": bg_ratio,
        "bg_bgr": bg_bgr,
        "fg": fg_list,
    }


def _split_mixed_runs(img: np.ndarray, x: int, y: int, w: int, h: int,
                      text: str, fg: list, bg_bgr) -> list:
    """把一行多色文字按 x 坐标切成多个 run。

    做法：逐列判断更接近哪个前景色，把相邻同色列合并成段，
    再把文字按段的宽度比例分配。

    ⚠️ 这是**近似**：OCR 只给整行文本，不知道哪个字什么颜色。
      分配靠"段宽度占比 ≈ 字符数占比"。渲染后必须 diff 校正。
    """
    if len(fg) < 2 or not text:
        return []

    sub = img[y:y + h, x:x + w]
    if sub.size == 0:
        return []

    cands = [c[2] for c in fg[:2]]
    cand_hex = [c[0] for c in fg[:2]]

    col_label = []
    for cx in range(sub.shape[1]):
        col = sub[:, cx, :].astype(np.int16)
        d_bg = float(np.abs(col - bg_bgr.astype(np.int16)).sum(axis=1).mean())
        best, best_d = -1, 1e9
        for ci, target in enumerate(cands):
            d = float(np.abs(col - target.astype(np.int16)).sum(axis=1).mean())
            if d < best_d:
                best, best_d = ci, d
        # 比背景还像背景的列，标 -1
        col_label.append(best if best_d < d_bg else -1)

    segs = []
    cur, start = None, 0
    for i, lab in enumerate(col_label):
        if lab == -1:
            continue
        if cur is None:
            cur, start = lab, i
        elif lab != cur:
            if i - start >= 3:
                segs.append((cur, start, i))
            cur, start = lab, i
    if cur is not None and len(col_label) - start >= 3:
        segs.append((cur, start, len(col_label)))

    segs = [s for s in segs if (s[2] - s[1]) >= max(6, w * 0.04)]
    if len(segs) < 2:
        return []

    units = _count_units(text)
    total_w = sum(s[2] - s[1] for s in segs)
    if total_w <= 0 or units <= 0:
        return []

    runs = []
    consumed = 0
    for si, (lab, x0, x1) in enumerate(segs):
        frac = (x1 - x0) / float(total_w)
        if si == len(segs) - 1:
            take = len(text) - consumed
        else:
            take = int(round(units * frac))
        take = max(0, min(int(take), len(text) - consumed))
        seg_text = text[consumed:consumed + take]
        consumed += take
        if seg_text:
            runs.append(TextRun(
                text=seg_text,
                color_hex=cand_hex[lab],
                x_px=x + x0,
                w_px=x1 - x0,
            ))

    return runs


def run_ocr(img: np.ndarray, img_path: str = None, min_conf: float = 0.35) -> list:
    """识别文字块。

    Args:
        img: BGR 图像（用于取色与混排切分）
        img_path: 原图路径（RapidOCR 直接读文件；中文路径时由调用方先转写）
        min_conf: 置信度下限

    Returns:
        list[TextBlock]
    """
    engine = _get_engine()

    if img_path is not None:
        result, _ = engine(img_path)
    else:
        result, _ = engine(img)

    if not result:
        return []

    blocks = []
    for box, text, conf in result:
        text = (text or "").strip()
        if not text:
            continue
        try:
            conf_f = float(conf)
        except (TypeError, ValueError):
            conf_f = 0.5
        if conf_f < min_conf:
            continue

        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x, y = int(round(min(xs))), int(round(min(ys)))
        w, h = int(round(max(xs) - min(xs))), int(round(max(ys) - min(ys)))
        if w <= 0 or h <= 0:
            continue

        size_px, basis = estimate_font_size(text, w, h)

        cinfo = _foreground_colors(img, x, y, w, h)
        if cinfo is None:
            continue

        bg_hex = cinfo["bg_hex"]
        fg_list = cinfo["fg"]
        fg_hex = fg_list[0][0] if fg_list else None

        is_mixed = len(fg_list) >= 2
        runs = []
        if is_mixed:
            runs = _split_mixed_runs(
                img, x, y, w, h, text, fg_list, cinfo["bg_bgr"]
            )

        blocks.append(TextBlock(
            text=text,
            bbox_px=[x, y, w, h],
            conf=round(conf_f, 4),
            font_size_px=size_px,
            font_size_basis=basis,
            color_hex=fg_hex,
            bg_hex=bg_hex,
            is_mixed_color=is_mixed,
            runs=runs,
            bold_suspect=False,
            notes=(
                [f"多色混排，切成 {len(runs)} 段"] if is_mixed and runs
                else ["多色混排但切分失败，需人工补 rich_runs"] if is_mixed else []
            ),
        ))

    # 按阅读顺序排序：先上后下，同行先左后右
    blocks.sort(key=lambda b: (round(b.bbox_px[1] / 12.0), b.bbox_px[0]))
    return blocks
