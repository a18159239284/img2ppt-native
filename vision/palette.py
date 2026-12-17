# -*- coding: utf-8 -*-
"""vision.palette —— 从原图取色，生成**页面级色板**。

★ 去项目化：替代旧链路里的"41 色白名单"
--------------------------------------------
白名单的病根是**把某个项目的配色硬编码成全局规则**——换个客户的图就全红。
正确做法是**从这张图自己取色**：图里出现什么颜色，页面色板就收录什么颜色。

本模块做 k-means 聚类，输出按面积占比排序的主色列表。用途：
1. ``detect`` 用它做颜色分割的种子色
2. 校验器的色值检查改为"是否落在本页色板 ± 容差内"，而非全局白名单
3. 人工核对时一眼看到"这张图到底用了哪几个颜色"

注意：k-means 给出的是**聚类中心**，不是精确像素值。
原生 PPT 里的色值应当取**该区域内出现最多的那个精确像素值**，
``dominant_exact_color`` 负责这一步。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


# 与背景色的 L1 距离小于此值 → 视为背景抗锯齿噪声，不入色板
BG_NOISE_DIST = 24


@dataclass
class PaletteColor:
    """色板中的一项。"""

    hex: str                 # 精确众数色（还原用这个）
    cluster_hex: str         # k-means 聚类中心（分割用这个）
    ratio: float             # 占全图面积比
    pixel_count: int
    is_background: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PaletteResult:
    """取色结果。"""

    colors: list = field(default_factory=list)      # list[PaletteColor]
    background_hex: str = None
    k: int = 0
    method: str = "kmeans"
    notes: list = field(default_factory=list)

    def hex_list(self, include_background=True) -> list:
        return [
            c.hex for c in self.colors
            if include_background or not c.is_background
        ]

    def to_dict(self) -> dict:
        return {
            "background_hex": self.background_hex,
            "k": self.k,
            "method": self.method,
            "colors": [c.to_dict() for c in self.colors],
            "notes": self.notes,
        }


def _bgr_to_hex(bgr) -> str:
    b, g, r = [int(round(float(v))) for v in bgr[:3]]
    return f"{r:02X}{g:02X}{b:02X}"


def _exact_dominant_hex(img: np.ndarray, mask: np.ndarray) -> str:
    """在 mask 区域内取**出现次数最多的精确像素色**。

    不用均值：均值会把抗锯齿边缘的过渡色混进去，导致 PPT 里的色值发灰。
    """
    pixels = img[mask > 0]
    if pixels.size == 0:
        return "FFFFFF"
    # 轻微量化吸收 JPEG 噪声（±2 内视为同色），但保持精度足够还原
    q = (pixels.astype(np.int32) // 4)
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    top = uniq[np.argmax(counts)]
    sel = keys == top
    # 在该量化桶内取真实像素均值（比桶代表值更贴近原色）
    return _bgr_to_hex(pixels[sel].mean(axis=0))


def extract_palette(
    img: np.ndarray,
    k: int = 10,
    background_hex: str = None,
    min_ratio: float = 0.0015,
    sample_step: int = 2,
) -> PaletteResult:
    """k-means 提取页面主色。

    Args:
        img: BGR 图像
        k: 聚类数（先按 10 试，图色多可调大）
        background_hex: 已知背景色（来自 probe），用于标记 is_background
        min_ratio: 面积占比低于此值的簇丢弃（抗噪）
        sample_step: 采样步长（2 = 每 4 个像素取 1，加速）

    Returns:
        PaletteResult
    """
    if img is None or img.size == 0:
        raise ValueError("extract_palette: 图像为空")

    h, w = img.shape[:2]
    data = img[::sample_step, ::sample_step].reshape(-1, 3)
    if data.shape[0] < k:
        k = max(1, data.shape[0])

    data_f = data.astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 1.0)
    # cv2.kmeans 的 KMEANS_PP_CENTERS 在少量样本上更稳
    _, labels, centers = cv2.kmeans(
        data_f, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
    )

    labels = labels.flatten()
    counts = np.bincount(labels, minlength=k).astype(np.int64)
    total = counts.sum()

    colors = []
    for i in range(k):
        ratio = counts[i] / float(total)
        if ratio < min_ratio:
            continue

        cluster_bgr = centers[i]
        # 用全图 mask 取精确众数色（不采样，避免采样偏差）
        lo = np.clip(cluster_bgr - 12, 0, 255).astype(np.uint8)
        hi = np.clip(cluster_bgr + 12, 0, 255).astype(np.uint8)
        mask = cv2.inRange(img, lo, hi)
        exact = _exact_dominant_hex(img, mask)

        # ★ 与背景色过近的簇 = 背景的抗锯齿噪声，不作为独立颜色
        #   实测 F6F6F6 与背景 FEFEFE 仅差 8，却因 ±12 容差被 detect 收成
        #   覆盖 77% 页面的假色块，进而把整页前景挖掉。
        is_bg_noise = False
        if background_hex is not None:
            bh = background_hex.lstrip("#")
            bg = np.array([int(bh[4:6], 16), int(bh[2:4], 16), int(bh[0:2], 16)],
                          dtype=np.int32)
            eh = exact.lstrip("#")
            ex = np.array([int(eh[4:6], 16), int(eh[2:4], 16), int(eh[0:2], 16)],
                          dtype=np.int32)
            is_bg_noise = int(np.abs(bg - ex).sum()) < BG_NOISE_DIST

        if is_bg_noise:
            continue

        colors.append(
            PaletteColor(
                hex=exact,
                cluster_hex=_bgr_to_hex(cluster_bgr),
                ratio=round(ratio, 6),
                pixel_count=int(counts[i] * (sample_step ** 2)),
                is_background=(
                    background_hex is not None and exact == background_hex
                ),
            )
        )

    colors.sort(key=lambda c: c.ratio, reverse=True)

    return PaletteResult(
        colors=colors,
        background_hex=background_hex,
        k=len(colors),
        method="kmeans",
        notes=[
            f"原始聚类数 {k}，保留 {len(colors)}（面积占比 ≥ {min_ratio}）",
            "hex = 区域内精确众数色（还原用）；cluster_hex = 聚类中心（分割用）",
        ],
    )
