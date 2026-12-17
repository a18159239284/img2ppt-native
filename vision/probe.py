# -*- coding: utf-8 -*-
"""vision.probe —— 图像基础信息探测。

回答三个问题：
1. 这张图多少像素？对应多大的 PPT 画布？
2. 背景是什么颜色？
3. 画布按什么比例建（16:9 / 4:3 / 自定义）？

DPI 口径
--------
截图 / 方案图**没有物理 DPI**。但 Schema 要求显式 DPI、禁止隐式默认，
所以这里用 **"画布映射密度"**：把图像宽度映射到目标画布宽度，
反推出一个等效 px-per-inch，用于 px→EMU 换算。

    px_per_inch = image_width_px / canvas_width_inch

这个值**不是**图片的物理 DPI，只是换算系数。``dpi_basis`` 记为
``"canvas_mapping"``，与"真实扫描件 DPI"（``"metadata"``）区分开。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


# 标准画布（EMU）—— 16:9 与 4:3
CANVAS_16_9 = (12192000, 6858000)      # 13.333in x 7.5in
CANVAS_4_3 = (9144000, 6858000)       # 10in x 7.5in
EMU_PER_INCH = 914400


@dataclass
class ProbeResult:
    """图像探测结果。"""

    path: str
    width_px: int
    height_px: int
    aspect: float
    background_hex: str
    background_is_uniform: bool
    canvas_mode: str                  # standard_16_9 / standard_4_3 / custom
    canvas_width_emu: int
    canvas_height_emu: int
    px_per_inch: float                # 等效换算密度（非物理 DPI）
    dpi_basis: str = "canvas_mapping"
    corner_colors: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    # ★ 2026-12-14 新增：全页众数色占比 + 渐变判定
    #   单一背景色假设在 ratio < GRADIENT_RATIO_MAX 时失效（实测渐变图只占 15.4%）
    background_dominant_ratio: float = 1.0
    background_is_gradient: bool = False

    def px_to_emu(self, px: float) -> int:
        """像素 → EMU（四舍五入，整数）。"""
        return int(round(px * EMU_PER_INCH / self.px_per_inch))

    def emu_to_px(self, emu: float) -> float:
        """EMU → 像素。"""
        return emu * self.px_per_inch / EMU_PER_INCH

    def to_dict(self) -> dict:
        d = asdict(self)
        d["canvas_width_inch"] = round(self.canvas_width_emu / EMU_PER_INCH, 4)
        d["canvas_height_inch"] = round(self.canvas_height_emu / EMU_PER_INCH, 4)
        return d


def _hex_of_bgr(bgr) -> str:
    """BGR 三元组 → 大写 HEX（不带 #）。"""
    b, g, r = [int(v) for v in bgr[:3]]
    return f"{r:02X}{g:02X}{b:02X}"


def _sample_border_color(img: np.ndarray, band: int = 4) -> tuple:
    """采样四条边带，返回（众数色, 是否均匀）。

    背景色判断用边缘而不是全图众数：全图众数会被大面积色块带偏。
    """
    h, w = img.shape[:2]
    b = max(1, min(band, h // 20, w // 20))

    strips = [
        img[:b, :, :].reshape(-1, 3),           # 上
        img[h - b:, :, :].reshape(-1, 3),       # 下
        img[:, :b, :].reshape(-1, 3),           # 左
        img[:, w - b:, :].reshape(-1, 3),       # 右
    ]
    pixels = np.concatenate(strips, axis=0)

    # 量化到 8 级再求众数，吸收 JPEG 噪声
    q = (pixels // 8).astype(np.int32)
    keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    top = uniq[np.argmax(counts)]
    ratio = counts.max() / counts.sum()

    sel = keys == top
    mean_bgr = pixels[sel].mean(axis=0)
    return mean_bgr, ratio > 0.80, float(ratio)


# 众数色占比低于此值 → 判为渐变/照片背景（纯色图实测 74.3%，渐变图 15.4%）
GRADIENT_RATIO_MAX = 0.30


def _page_dominant_ratio(img: np.ndarray) -> float:
    """全页众数色（量化到 16 级）的占比 —— 判断背景是否单一。

    ★ 判据来源（2026-12-14 实测）：
      - 纯色背景图（联通政企四挑战）：众数色 FEFEFE 占 **74.3%**
      - 渐变/照片背景图（新疆强军计划）：众数色只占 **15.4%**

    单一背景色假设在 ratio < 0.30 时失效 —— 色块检测会把渐变的每个色阶
    当成独立色块（实测误检出 220 个），theme.primary 也会取到背景噪声色。
    """
    q = (img.reshape(-1, 3) // 16).astype(np.int32)
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    _, counts = np.unique(keys, return_counts=True)
    return float(counts.max()) / float(keys.size)


def _corner_colors(img: np.ndarray, size: int = 6) -> list:
    """四角取样色（背景判断的佐证）。"""
    h, w = img.shape[:2]
    s = max(1, min(size, h // 10, w // 10))
    pts = {
        "tl": img[:s, :s],
        "tr": img[:s, w - s:],
        "bl": img[h - s:, :s],
        "br": img[h - s:, w - s:],
    }
    out = []
    for name, patch in pts.items():
        out.append({"corner": name, "hex": _hex_of_bgr(patch.reshape(-1, 3).mean(axis=0))})
    return out


def _decide_canvas(width_px: int, height_px: int) -> tuple:
    """决定画布模式。

    判定逻辑：算长宽比，容差 2% 内命中标准比例就用标准画布，
    否则按图片比例自建 custom 画布（高度对齐 6858000 EMU）。
    """
    aspect = width_px / float(height_px)

    r16_9 = CANVAS_16_9[0] / CANVAS_16_9[1]
    r4_3 = CANVAS_4_3[0] / CANVAS_4_3[1]

    if abs(aspect - r16_9) / r16_9 <= 0.02:
        return "standard_16_9", CANVAS_16_9[0], CANVAS_16_9[1]
    if abs(aspect - r4_3) / r4_3 <= 0.02:
        return "standard_4_3", CANVAS_4_3[0], CANVAS_4_3[1]

    # 自定义：固定高度 7.5in，宽按比例
    ch = CANVAS_16_9[1]
    cw = int(round(ch * aspect))
    return "custom", cw, ch


def _imread_safe(path: str):
    """读图，支持**中文 / 非 ASCII 路径**。

    ⚠️ ``cv2.imread`` 在 Windows 上用 ANSI 打开路径，含中文时直接返回 None。
    改用 ``np.fromfile``（按字节读）再 ``cv2.imdecode``，绕开路径编码问题。
    """
    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_UNCHANGED)


def _imwrite_safe(path: str, img: np.ndarray) -> bool:
    """写图，支持**中文 / 非 ASCII 路径**。

    ⚠️ 与 ``_imread_safe`` 同一个坑：``cv2.imwrite`` 在 Windows 上按 ANSI
      处理路径，含中文时**静默返回 False**，文件根本不落地。
      实测输出目录名带中文时，所有裁切图全部写失败，schema 里记的
      image_path 全部指向不存在的文件，渲染时整批 picture 报
      FileNotFoundError。

    用 ``cv2.imencode`` 编码成内存 buffer，再 ``tofile`` 按字节落盘。

    Returns:
        是否成功
    """
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        return False
    buf.tofile(path)
    return os.path.isfile(path)


def probe_image(path: str, canvas_mode: str = None) -> ProbeResult:
    """探测图像，返回画布与背景信息。

    Args:
        path: 图片路径（png / jpg / jpeg / bmp / webp）
        canvas_mode: 强制画布模式（standard_16_9 / standard_4_3 / custom），None = 自动

    Returns:
        ProbeResult

    Raises:
        FileNotFoundError: 路径不存在
        ValueError: 不是可读图片
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(f"图片不存在: {path}")

    # 读图带 alpha：PNG 透明底要合成到白底，否则透明区是纯黑
    img = _imread_safe(path)
    if img is None:
        raise ValueError(f"无法解码图片（格式不支持或文件损坏）: {path}")

    notes = []
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        notes.append("灰度图，已转 BGR")
    elif img.shape[2] == 4:
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        rgb = img[:, :, :3].astype(np.float32)
        img = (rgb * alpha + 255.0 * (1 - alpha)).astype(np.uint8)
        notes.append("含 alpha 通道，已按白底合成")

    h, w = img.shape[:2]
    aspect = w / float(h)

    bg_bgr, uniform, ratio = _sample_border_color(img)
    corners = _corner_colors(img)

    dom_ratio = _page_dominant_ratio(img)
    is_gradient = dom_ratio < GRADIENT_RATIO_MAX
    if is_gradient:
        notes.append(
            "检测到渐变/照片背景（众数色仅占 %.1f%%）—— "
            "色块检测需收紧，背景应整页贴图铺底" % (dom_ratio * 100))

    if canvas_mode in ("standard_16_9", "standard_4_3", "custom"):
        if canvas_mode == "standard_16_9":
            cw, ch = CANVAS_16_9
        elif canvas_mode == "standard_4_3":
            cw, ch = CANVAS_4_3
        else:
            ch = CANVAS_16_9[1]
            cw = int(round(ch * aspect))
        mode = canvas_mode
        notes.append(f"画布模式由调用方强制指定: {canvas_mode}")
    else:
        mode, cw, ch = _decide_canvas(w, h)

    px_per_inch = w / (cw / float(EMU_PER_INCH))

    return ProbeResult(
        path=os.path.abspath(path),
        width_px=int(w),
        height_px=int(h),
        aspect=round(aspect, 6),
        background_hex=_hex_of_bgr(bg_bgr),
        background_is_uniform=bool(uniform),
        background_dominant_ratio=round(dom_ratio, 4),
        background_is_gradient=bool(is_gradient),
        canvas_mode=mode,
        canvas_width_emu=int(cw),
        canvas_height_emu=int(ch),
        px_per_inch=round(px_per_inch, 4),
        dpi_basis="canvas_mapping",
        corner_colors=corners,
        notes=notes + [
            f"边缘众数占比 {ratio:.3f}",
            f"等效密度 {px_per_inch:.2f} px/inch（画布映射，非物理 DPI）",
        ],
    )
