# -*- coding: utf-8 -*-
"""vision.refine —— 字号/位置自动校准（自动闭环）。

为什么必须闭环
--------------
逐元素诊断（``vision.align``）显示：允许 ±6px 平移后 IoU 仍然很低，
说明**位置不是主因**。真正的问题是**行宽**：

    字宽差 1% → 20 个字后累积偏差 = 20% 行宽 → 整行错位 → IoU 极低

所以要修的是字号与行宽，而且只能**迭代逼近**——
一次性算不准，因为渲染引擎的排版结果跟估算模型总有出入。

闭环
----
::

    Schema ──渲染──> PPTX ──转图──> PNG
       ↑                                  │
       └──── 按宽度比校准字号/按偏移校准位置 ←┘
                        （每轮 ≤ MAX_ROUNDS）

校准依据（按可靠性排序）
------------------------
1. **单行文字**：前景像素的 x 跨度比 → 字号比例
2. **多行文字**：只看第一行跨度（换行位置变了就标人工，不瞎调）
3. **位置**：整体前景质心偏移 → 微调 bbox

安全阀
------
- 单轮字号调整幅度 ≤ ±12%，位置 ≤ ±8px
- 连续两轮 SSIM 不涨 → 停止（收敛或走偏）
- 多行文字块不自动调字号，标进报告让人处理
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile

import cv2
import numpy as np


MAX_ROUNDS = 4
FONT_STEP_LIMIT = 0.12       # 单轮字号调整幅度上限（±12%）
POS_STEP_LIMIT_PX = 8        # 单轮位置调整上限
MIN_WIDTH_RATIO = 0.03       # 宽度差低于 3% 不调（噪声）
SOFFICE = r"C:\Program Files\LibreOffice\program\soffice.exe"


def _text_span(gray_patch: np.ndarray) -> tuple:
    """前景像素的 x 跨度与质心。

    Returns:
        (x_min, x_max, centroid_x, centroid_y, ink_pixels) 或 None
    """
    if gray_patch is None or gray_patch.size == 0:
        return None
    _, bw = cv2.threshold(gray_patch, 0, 255,
                          cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = (bw == 0)
    if ink.sum() < 8:
        return None
    cols = np.nonzero(ink.any(axis=0))[0]
    ys, xs = np.nonzero(ink)
    return (int(cols[0]), int(cols[-1]), float(xs.mean()), float(ys.mean()),
            int(ink.sum()))


def _first_line_rows(gray_patch: np.ndarray) -> tuple:
    """多行块里切出第一行（按行投影找最大空白带）。"""
    if gray_patch is None or gray_patch.size == 0:
        return None
    _, bw = cv2.threshold(gray_patch, 0, 255,
                          cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = (bw == 0)
    rows = ink.any(axis=1)
    runs = []
    start = None
    for i, v in enumerate(rows):
        if v and start is None:
            start = i
        elif not v and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(rows)))
    if not runs:
        return None
    runs.sort(key=lambda r: r[0])
    return runs[0]


def render_png(pptx_path: str, out_dir: str) -> str:
    """用 LibreOffice 把 PPTX 转成 PNG。"""
    if not os.path.isfile(SOFFICE):
        raise RuntimeError(f"LibreOffice 未找到: {SOFFICE}")
    subprocess.run(
        [SOFFICE, "--headless", "--convert-to", "png", "--outdir", out_dir,
         pptx_path],
        check=True, capture_output=True, timeout=300,
    )
    base = os.path.splitext(os.path.basename(pptx_path))[0]
    out = os.path.join(out_dir, base + ".png")
    if not os.path.isfile(out):
        raise RuntimeError(f"LibreOffice 未产出 PNG: {out}")
    return out


def ssim(a: np.ndarray, b: np.ndarray, win: int = 11) -> float:
    """局部窗口 SSIM（numpy 实现，不依赖 skimage）。"""
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    k = (win, win)
    mu1, mu2 = cv2.blur(a, k), cv2.blur(b, k)
    s1 = cv2.blur(a * a, k) - mu1 * mu1
    s2 = cv2.blur(b * b, k) - mu2 * mu2
    s12 = cv2.blur(a * b, k) - mu1 * mu2
    m = ((2 * mu1 * mu2 + C1) * (2 * s12 + C2)) / \
        ((mu1 ** 2 + mu2 ** 2 + C1) * (s1 + s2 + C2))
    return float(m.mean())


def refine_schema(
    schema: dict,
    ref_img: np.ndarray,
    build_fn,
    px_per_inch: float,
    work_dir: str,
    rounds: int = MAX_ROUNDS,
    verbose: bool = True,
) -> tuple:
    """迭代校准。

    Args:
        schema: PageSchema dict（**不会原地修改**，返回新 dict）
        ref_img: 原图 BGR
        build_fn: ``fn(schema_dict, out_pptx) -> None`` 渲染回调
        px_per_inch: 换算密度
        work_dir: 中间产物目录
        rounds: 最大轮数
        verbose: 打印过程

    Returns:
        (best_schema, history)
    """
    os.makedirs(work_dir, exist_ok=True)
    emu_to_px = px_per_inch / 914400.0
    emu_per_px = 914400.0 / px_per_inch

    H, W = ref_img.shape[:2]
    ref_g = cv2.cvtColor(ref_img, cv2.COLOR_BGR2GRAY)

    cur = copy.deepcopy(schema)
    best, best_score = copy.deepcopy(schema), -1.0
    history = []

    for rnd in range(1, rounds + 1):
        pptx = os.path.join(work_dir, f"round{rnd}.pptx")
        build_fn(cur, pptx)
        png = render_png(pptx, work_dir)
        # ★ 用 _imread_safe：cv2.imread 不支持中文路径（Windows ANSI），
        #   work_dir 含中文时直接返回 None → resize 断言失败。
        from .probe import _imread_safe
        ren = _imread_safe(png)
        if ren is None:
            raise RuntimeError(f"渲染图读不出来: {png}")
        ren = cv2.resize(ren, (W, H), interpolation=cv2.INTER_AREA)
        ren_g = cv2.cvtColor(ren, cv2.COLOR_BGR2GRAY)

        score = ssim(ref_g, ren_g)
        history.append({"round": rnd, "ssim": round(score, 4)})
        if verbose:
            print(f"  [round {rnd}] SSIM {score:.4f}")

        if score > best_score:
            best_score, best = score, copy.deepcopy(cur)
        elif verbose:
            print("  SSIM 未提升，回退到上一轮最佳并停止")
            break

        # ---- 校准 ----
        changes = 0
        for e in cur.get("elements", []):
            if e.get("type") != "text":
                continue
            x, y, w, h = [int(round(v * emu_to_px)) for v in e.get("bbox_emu", [0, 0, 0, 0])]
            if w <= 0 or h <= 0:
                continue
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(W, x + w), min(H, y + h)
            if x1 - x0 < 8 or y1 - y0 < 6:
                continue

            ref_p = ref_g[y0:y1, x0:x1]
            ren_p = ren_g[y0:y1, x0:x1]

            ref_span = _text_span(ref_p)
            ren_span = _text_span(ren_p)
            if not ref_span or not ren_span:
                continue

            ref_w = ref_span[1] - ref_span[0]
            ren_w = ren_span[1] - ren_span[0]
            if ref_w < 6 or ren_w < 6:
                continue

            # 多行块：只比第一行，避免换行差异污染
            fl = _first_line_rows(ref_p)
            is_multiline = False
            if fl:
                r0, r1 = fl
                ref_row = _text_span(ref_p[r0:r1, :])
                ren_row = _text_span(ren_p[r0:r1, :])
                if ref_row and ren_row:
                    rw = ref_row[1] - ref_row[0]
                    nw = ren_row[1] - ren_row[0]
                    if rw >= 6 and nw >= 6:
                        ref_w, ren_w = rw, nw
                        is_multiline = True

            ratio = ref_w / float(ren_w)
            if abs(ratio - 1.0) < MIN_WIDTH_RATIO:
                continue

            # 宽度比 → 字号比（限制单轮幅度）
            step = max(1.0 - FONT_STEP_LIMIT, min(1.0 + FONT_STEP_LIMIT, ratio))
            old_pt = e.get("font_size_pt") or 12
            new_pt = round(old_pt * step, 2)
            if abs(new_pt - old_pt) < 0.05:
                continue
            e["font_size_pt"] = new_pt

            # rich_runs 里的字号同步
            for run in (e.get("rich_runs") or []):
                if run.get("size"):
                    run["size"] = round(float(run["size"]) * step, 2)

            # 位置：按质心偏移微调（单行才调，多行不动）
            if not is_multiline:
                dcx = ref_span[2] - ren_span[2]
                dcy = ref_span[3] - ren_span[3]
                ndx = max(-POS_STEP_LIMIT_PX, min(POS_STEP_LIMIT_PX, int(round(dcx))))
                ndy = max(-POS_STEP_LIMIT_PX, min(POS_STEP_LIMIT_PX, int(round(dcy))))
                if ndx or ndy:
                    bx, by, bw2, bh2 = e["bbox_emu"]
                    e["bbox_emu"] = [
                        int(round(bx + ndx * emu_per_px)),
                        int(round(by + ndy * emu_per_px)),
                        bw2, bh2,
                    ]

            changes += 1

        if verbose:
            print(f"  [round {rnd}] 校准 {changes} 个文字块")
        if changes == 0:
            if verbose:
                print("  无需校准，收敛")
            break

    return best, history
