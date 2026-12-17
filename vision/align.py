# -*- coding: utf-8 -*-
"""vision.align —— 逐元素对齐诊断与自动微调（自动闭环的核心）。

为什么需要
----------
整体 SSIM / 差异率无法回答"到底该改什么"。
一个文字块差 3px 和一个框差 3px，在全局指标里都是"差异"，
但修法完全不同。所以必须**逐元素诊断**：

    每个元素单独比对 → 允许平移搜索 → 判断是"位置偏"还是"本身不对"

判断标准
--------
对每个文字块，算「原图块」与「渲染块」在 ±SHIFT 范围内的最佳 IoU：

| 最佳 IoU | 最佳偏移 | 结论 | 动作 |
|---|---|---|---|
| 高 (≥0.6) | ≠ 0 | 位置偏了 | 按偏移量改 bbox |
| 高 (≥0.6) | = 0 | 对齐良好 | 不动 |
| 低 (<0.6)  | 任意 | 字形/字号不对 | 调字号或标人工 |

框类元素（色块/描边）用同样的办法判边界偏移。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


SHIFT_RANGE = 6           # 平移搜索范围（px）
GOOD_IOU = 0.60           # 最佳 IoU ≥ 此值视为"形状对得上"
MAX_ADJUST_PX = 8         # 单轮最大调整量（防止跑飞）


@dataclass
class ElementDiag:
    """单个元素的诊断结果。"""

    element_id: str
    etype: str
    bbox_px: list
    iou_at_zero: float = 0.0      # 不平移时的 IoU
    best_iou: float = 0.0         # 最佳平移后的 IoU
    best_dx: int = 0
    best_dy: int = 0
    verdict: str = "unknown"      # aligned / shifted / mismatched / not_rendered
    suggested_bbox_px: list = None
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _binarize(gray: np.ndarray, invert: bool = False) -> np.ndarray:
    if gray is None or gray.size == 0:
        return None
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    m = (bw == 0).astype(np.uint8)
    return (1 - m) if invert else m


def _best_shift(a: np.ndarray, b: np.ndarray, rng: int = SHIFT_RANGE) -> tuple:
    """返回 (best_iou, dx, dy, iou_at_zero)。"""
    if a is None or b is None or a.size == 0 or b.size == 0:
        return 0.0, 0, 0, 0.0

    h = max(a.shape[0], b.shape[0]) + rng * 2
    w = max(a.shape[1], b.shape[1]) + rng * 2
    pa = np.zeros((h, w), np.uint8)
    pb = np.zeros((h, w), np.uint8)
    pa[rng:rng + a.shape[0], rng:rng + a.shape[1]] = a
    pb[rng:rng + b.shape[0], rng:rng + b.shape[1]] = b

    def iou_of(moved):
        inter = np.logical_and(pa, moved).sum()
        union = np.logical_or(pa, moved).sum()
        return inter / float(union) if union else 0.0

    zero = iou_of(pb)
    best, bdx, bdy = zero, 0, 0
    for dy in range(-rng, rng + 1):
        for dx in range(-rng, rng + 1):
            moved = np.roll(np.roll(pb, dy, axis=0), dx, axis=1)
            v = iou_of(moved)
            if v > best:
                best, bdx, bdy = v, dx, dy
    return best, bdx, bdy, zero


def diagnose_elements(
    ref_img: np.ndarray,
    ren_img: np.ndarray,
    schema: dict,
    px_per_inch: float,
) -> list:
    """逐元素诊断。

    Args:
        ref_img: 原图 BGR
        ren_img: 渲染图 BGR（已 resize 到原图尺寸）
        schema: PageSchema dict
        px_per_inch: 换算密度

    Returns:
        list[ElementDiag]
    """
    ref_g = cv2.cvtColor(ref_img, cv2.COLOR_BGR2GRAY)
    ren_g = cv2.cvtColor(ren_img, cv2.COLOR_BGR2GRAY)
    H, W = ref_g.shape[:2]
    emu_to_px = px_per_inch / 914400.0

    diags = []
    for e in schema.get("elements", []):
        eid = e.get("id")
        etype = e.get("type")
        x, y, w, h = [int(round(v * emu_to_px)) for v in e.get("bbox_emu", [0, 0, 0, 0])]
        if w <= 0 or h <= 0:
            continue

        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(W, x + w), min(H, y + h)
        if x1 <= x0 or y1 <= y0:
            continue

        ref_patch = ref_g[y0:y1, x0:x1]
        ren_patch = ren_g[y0:y1, x0:x1]

        # 文字与形状的二值化方向相反：
        #   文字块：文字像素为 1；形状块：形状像素为 1
        if etype == "text":
            a = _binarize(ref_patch)
            b = _binarize(ren_patch)
        elif etype in ("rect", "round_rect", "circle", "line"):
            # 形状：用"与背景的差异"当掩码，比 Otsu 稳
            a = (np.abs(ref_patch.astype(np.int16)
                        - int(np.median(ref_patch))) > 20).astype(np.uint8)
            b = (np.abs(ren_patch.astype(np.int16)
                        - int(np.median(ren_patch))) > 20).astype(np.uint8)
        else:
            continue

        best, dx, dy, zero = _best_shift(a, b)

        if best >= GOOD_IOU:
            verdict = "aligned" if (dx == 0 and dy == 0) else "shifted"
        else:
            verdict = "mismatched"

        suggested = None
        if verdict == "shifted":
            # 渲染块相对原图偏了 (dx, dy) → 元素要反向移动
            ndx = max(-MAX_ADJUST_PX, min(MAX_ADJUST_PX, -dx))
            ndy = max(-MAX_ADJUST_PX, min(MAX_ADJUST_PX, -dy))
            suggested = [x + ndx, y + ndy, w, h]

        diags.append(ElementDiag(
            element_id=eid,
            etype=etype,
            bbox_px=[x, y, w, h],
            iou_at_zero=round(zero, 4),
            best_iou=round(best, 4),
            best_dx=int(dx),
            best_dy=int(dy),
            verdict=verdict,
            suggested_bbox_px=suggested,
            notes=(
                [f"需偏移 ({ndx:+d},{ndy:+d}) px"] if suggested else []
            ),
        ))

    return diags


def apply_adjustments(schema: dict, diags: list, px_per_inch: float,
                      max_rounds_safe: bool = True) -> tuple:
    """按诊断结果微调 Schema 的 bbox。

    Args:
        schema: PageSchema dict（**原地修改**）
        diags: ``diagnose_elements`` 的结果
        px_per_inch: 换算密度
        max_rounds_safe: 单轮调整量封顶（防跑飞）

    Returns:
        (修改后的 schema, 调整条目数)
    """
    emu_per_px = 914400.0 / px_per_inch
    by_id = {e.get("id"): e for e in schema.get("elements", [])}

    n = 0
    for d in diags:
        if d.verdict != "shifted" or not d.suggested_bbox_px:
            continue
        e = by_id.get(d.element_id)
        if not e:
            continue
        nx, ny, nw, nh = d.suggested_bbox_px
        e["bbox_emu"] = [
            int(round(nx * emu_per_px)),
            int(round(ny * emu_per_px)),
            int(round(nw * emu_per_px)),
            int(round(nh * emu_per_px)),
        ]
        n += 1

    return schema, n


def summarize(diags: list) -> dict:
    """诊断汇总。"""
    total = len(diags)
    if total == 0:
        return {"total": 0}

    by_verdict = {}
    for d in diags:
        by_verdict[d.verdict] = by_verdict.get(d.verdict, 0) + 1

    shifted = [d for d in diags if d.verdict == "shifted"]
    avg_iou = sum(d.best_iou for d in diags) / total

    return {
        "total": total,
        "aligned": by_verdict.get("aligned", 0),
        "shifted": by_verdict.get("shifted", 0),
        "mismatched": by_verdict.get("mismatched", 0),
        "avg_best_iou": round(avg_iou, 4),
        "avg_shift": (
            [round(sum(d.best_dx for d in shifted) / len(shifted), 2),
             round(sum(d.best_dy for d in shifted) / len(shifted), 2)]
            if shifted else [0, 0]
        ),
        "worst": sorted(
            (d.to_dict() for d in diags if d.verdict == "mismatched"),
            key=lambda d: d["best_iou"]
        )[:5],
    }
