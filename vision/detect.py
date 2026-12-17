# -*- coding: utf-8 -*-
"""vision.detect —— 色块 / 圆角矩形 / 圆 / 细线检测。

方法：颜色分割（以 palette 为种子色）→ 轮廓 → 外接矩形 → 形态判别。

为什么不用 Canny 边缘
---------------------
Canny 能找到描边框，但对**实心同色块**的边界不稳定（内部无梯度），
而且边缘会把文字笔画当成噪声。颜色分割直接对着"这块是什么颜色"下手，
与"PPT 里要放什么 fill / line"一一对应。

形态判别逻辑
------------
记 ``filled`` = 填洞后 mask 面积 / bbox 面积，``raw`` = 原始 mask 面积 / bbox 面积：

| 条件 | 判定 |
|---|---|
| 极细长 | ``line`` |
| bbox 近正方 且 filled ≈ π/4 | ``circle`` |
| filled ≥ 0.90 且 raw ≥ 0.55 | 实心 ``rect`` / ``round_rect``（raw 低是内部被文字挖洞） |
| filled ≥ 0.90 且 raw < 0.55 | 描边框（环形 mask）→ ``rect``/``round_rect`` + stroke |
| filled < 0.90 | 四角被切 → ``round_rect`` |

圆角 vs 直角：看 bbox 四角的小块是否属于 mask。四角都不在 → 圆角。

已知局限（必须让 AI/人知道）
----------------------------
- 渐变色块检测成一堆碎片 → 统一降级为 picture
- 半透明叠色（色块压在色块上）只能拿到合成后的颜色
- 阴影会被当成独立细长色块，``is_shadow_suspect`` 标记
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


# ---------------------------------------------------------------------------
# 阈值（集中在此，勿散落）
# ---------------------------------------------------------------------------
MIN_AREA_RATIO = 0.00035        # 面积占全图低于此值 → 噪点，丢
GRADIENT_MIN_AREA_RATIO = 0.006   # ★ 渐变背景下的最小面积占比（纯色图用 MIN_AREA_RATIO）
MIN_AREA_PX = 24                # 绝对最小面积
LINE_MAX_THICK_PX = 7           # 细线：厚度上限
LINE_MIN_ASPECT = 6.0           # 细线：长宽比下限
CIRCLE_FILLED = 0.785           # π/4
CIRCLE_TOL = 0.06
SQUARE_TOL = 0.12               # bbox 接近正方形的容差
SOLID_FILLED_MIN = 0.90         # 填洞后填充率下限（判定为矩形/圆角矩形）
STROKE_HOLE_RATIO_MIN = 0.45    # 最大孔洞占 bbox 面积比 ≥ 此值 → 描边框（环）
EDGE_BAND_PX = 4                # 边缘带宽度
EDGE_DENSITY_MIN = 0.30        # ★ 边缘带密度下限
EDGE_VS_INNER_RATIO = 3.0      # ★ 边缘带密度 ≥ 内部密度 × 此倍数 → 描边框
ROUND_CORNER_PROBE = 3          # 角部取样边长（px）
IOU_DEDUP = 0.88                # 去重 IoU 阈值
COLOR_TOL = 12                  # inRange 颜色容差


@dataclass
class DetectedShape:
    """一个检测到的几何体。"""

    kind: str                         # rect / round_rect / circle / line
    bbox_px: list                     # [x, y, w, h] 像素
    fill_hex: str = None
    stroke_hex: str = None
    stroke_width_px: float = 0.0
    radius_px: float = 0.0
    fill_ratio: float = 0.0           # filled
    raw_ratio: float = 0.0            # raw
    area_px: int = 0
    is_stroke_only: bool = False
    is_shadow_suspect: bool = False
    confidence: float = 1.0
    source_color: str = None
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _hex_of_bgr(bgr) -> str:
    b, g, r = [int(round(float(v))) for v in bgr[:3]]
    return f"{r:02X}{g:02X}{b:02X}"


def _hex_to_bgr(hex_str: str):
    h = hex_str.lstrip("#")
    return np.array([int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)], dtype=np.uint8)


def _dominant_hex(img: np.ndarray, mask: np.ndarray) -> str:
    pixels = img[mask > 0]
    if pixels.size == 0:
        return None
    q = pixels.astype(np.int32) // 4
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    sel = keys == uniq[np.argmax(counts)]
    return _hex_of_bgr(pixels[sel].mean(axis=0))


def _corner_in_mask(mask: np.ndarray, x: int, y: int, w: int, h: int, probe: int) -> int:
    """返回 bbox 四角中落在 mask 内的角数（0~4）。"""
    p = max(1, min(probe, w // 4, h // 4))
    corners = [
        (y, x), (y, x + w - p),
        (y + h - p, x), (y + h - p, x + w - p),
    ]
    hit = 0
    for cy, cx in corners:
        patch = mask[cy:cy + p, cx:cx + p]
        if patch.size and (patch > 0).mean() > 0.5:
            hit += 1
    return hit


def _largest_hole_ratio(filled: np.ndarray) -> float:
    """最大孔洞占 bbox 面积的比例。

    ★ 这是区分「实心块被文字挖洞」和「描边框」的关键判据。
      - 实心色块里的白字：一堆**小**连通域，最大孔洞占比很低
      - 描边框：内部是**一整块**空腔，最大孔洞占比接近整块内部

    原实现用 raw_ratio（原始填充率）判断，把"标题条里有白字"误判成描边框。
    """
    holes = (filled == 0).astype(np.uint8)
    if holes.sum() == 0:
        return 0.0
    n, _, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=8)
    if n <= 1:
        return 0.0
    # 跳过 label 0（背景），取最大孔洞
    largest = max(int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, n))
    return largest / float(filled.size)


def _edge_vs_inner_density(sub_mask: np.ndarray, band: int = 4) -> tuple:
    """边缘带密度 与 内部密度 的对比。

    ★ 识别描边框的**主判据**，替代三个失败方案：
      1. ``raw_ratio`` 阈值 —— 标题条里白字挖洞后 raw 天然低，被误判成描边
      2. Canny 边缘通道（``vision.frames``）—— 浅灰细线梯度不足，漏检严重
      3. 纯"边缘带像素占比" —— 同一颜色的 mask 里混着**文字抗锯齿像素**
         （散布在内部），把占比拉到 0.28，判不出来

    原理：比的是**密度**，不是总量。
      - 描边框：边缘带密度高（边框线占满带）、内部密度低（只有文字边缘的零星像素）
      - 实心色块：边缘带密度高、内部密度**也**高
      - 纯文字：两边都低

    Returns:
        (edge_density, inner_density)
    """
    h, w = sub_mask.shape[:2]
    if h < 3 or w < 3:
        return 1.0, 0.0
    b = max(1, min(band, h // 3, w // 3))

    m = (sub_mask > 0)
    inner_mask = np.zeros_like(m)
    inner_mask[b:h - b, b:w - b] = True

    edge = m & ~inner_mask
    inner = m & inner_mask

    edge_area = max(1, int((~inner_mask).sum()))
    inner_area = max(1, int(inner_mask.sum()))
    return float(edge.sum()) / edge_area, float(inner.sum()) / inner_area


def _radius_from_corner(mask: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    """沿 bbox 角部对角线量圆角半径（几何法）。

    圆角矩形左上角：圆心在 (r, r)，圆弧上离角点最近的点在对角线上，
    距离 d = r·(√2 − 1) ≈ 0.414r  →  r = d / (√2 − 1)

    ★ 替代面积法：面积法依赖外轮廓完整，边框被文字切断时
      外轮廓绕进内部，面积偏小 → 半径被严重高估（实测 r=79 而实际约 8px）。
      对角线法只看角部一小段弧，不受主体断裂影响。

    取左上 / 右上 / 左下 / 右下四角的中位数，抗单角抗锯齿误差。
    """
    limit = max(1, min(w, h) // 2)
    if limit < 2:
        return 0.0
    k = 2 ** 0.5 - 1.0

    samples = []
    for (cx, cy, dx, dy) in (
        (x, y, 1, 1),
        (x + w - 1, y, -1, 1),
        (x, y + h - 1, 1, -1),
        (x + w - 1, y + h - 1, -1, -1),
    ):
        d = 0
        for i in range(limit):
            px, py = cx + dx * i, cy + dy * i
            if py < 0 or py >= mask.shape[0] or px < 0 or px >= mask.shape[1]:
                break
            if mask[py, px] > 0:
                d = i
                break
        else:
            d = limit
        samples.append(d)

    samples.sort()
    median = samples[len(samples) // 2]
    r = median / k
    return float(min(r, min(w, h) / 2.0))


def _radius_from_area(fill_ratio: float, w: int, h: int) -> float:
    """由填充率反推圆角半径（面积法）。

    圆角矩形面积 = w·h − (4−π)·r²
        → r = sqrt( (1 − fill_ratio) · w·h / (4 − π) )

    ★ 比"沿顶边扫描"稳：顶边扫描在环形 mask / JPEG 边缘发虚时会给出离谱值
      （实测给出 r=176 而 bbox 高仅 59）。面积法天然受几何约束。
    """
    if fill_ratio >= 1.0:
        return 0.0
    loss = (1.0 - fill_ratio) * w * h
    r = (loss / (4.0 - np.pi)) ** 0.5
    # 物理上限：半径不能超过短边的一半
    return float(min(r, min(w, h) / 2.0))


def _estimate_stroke_width(mask: np.ndarray, x: int, y: int, w: int, h: int,
                           band: int = 4) -> float:
    """环形 mask 的线宽：边缘带内像素数 / 周长。

    ★ 只算边缘带：同一颜色的 mask 里常混着**文字抗锯齿像素**（散布在内部），
      全量计入会把线宽严重高估（实测 1~2px 的描边被算成 6.6px）。
    """
    if h < 3 or w < 3:
        return 1.0
    b = max(1, min(band, h // 3, w // 3))
    sub = mask[y:y + h, x:x + w] > 0
    inner = np.zeros_like(sub)
    inner[b:h - b, b:w - b] = True
    edge = sub & ~inner

    perimeter = 2.0 * (w + h)
    if perimeter <= 0:
        return 1.0
    return max(1.0, round(float(edge.sum()) / perimeter, 2))


def _interior_hex(img: np.ndarray, mask: np.ndarray, x: int, y: int, w: int, h: int,
                  inset: float = 0.18) -> str:
    """取 bbox 内部（避开边框）未被 mask 覆盖区域的众数色 —— 描边形状的填充色。"""
    ix = int(x + w * inset)
    iy = int(y + h * inset)
    iw = max(1, int(w * (1 - 2 * inset)))
    ih = max(1, int(h * (1 - 2 * inset)))
    inner = mask[iy:iy + ih, ix:ix + iw]
    img_inner = img[iy:iy + ih, ix:ix + iw]
    holes = inner == 0
    if holes.sum() == 0:
        return None
    pixels = img_inner[holes]
    q = pixels.astype(np.int32) // 4
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    sel = keys == uniq[np.argmax(counts)]
    return _hex_of_bgr(pixels[sel].mean(axis=0))


def _iou(a: list, b: list) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter == 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / float(union) if union > 0 else 0.0


def detect_shapes(
    img: np.ndarray,
    palette_colors: list,
    background_hex: str = None,
    min_area_ratio: float = MIN_AREA_RATIO,
    background_is_gradient: bool = False,
) -> list:
    """检测几何体。

    Args:
        img: BGR 图像
        palette_colors: [(hex, ratio), ...]，来自 ``vision.palette``
        background_hex: 背景色（背景色的 mask 跳过）
        min_area_ratio: 最小面积占比
        background_is_gradient: 背景是否为渐变/照片。**True 时收紧判据**：
            渐变的每个色阶都会被 inRange 收成独立色块（实测误检 220 个），
            所以只保留「面积够大 + 填充率高 + 形状规整」的块。

    Returns:
        list[DetectedShape]，按面积从大到小
    """
    if img is None or img.size == 0:
        raise ValueError("detect_shapes: 图像为空")

    h, w = img.shape[:2]
    page_area = float(h * w)
    min_area = max(MIN_AREA_PX, page_area * min_area_ratio)

    # ★ 渐变背景：面积下限放大，填充率下限提高
    #   渐变里的色阶簇面积小、填充率低（散点分布），收紧后能滤掉绝大部分误检
    if background_is_gradient:
        min_area = max(min_area, page_area * GRADIENT_MIN_AREA_RATIO)

    shapes = []

    for hex_color, _ratio in palette_colors:
        if background_hex and hex_color.upper() == background_hex.upper():
            continue

        bgr = _hex_to_bgr(hex_color)
        lo = np.clip(bgr.astype(np.int16) - COLOR_TOL, 0, 255).astype(np.uint8)
        hi = np.clip(bgr.astype(np.int16) + COLOR_TOL, 0, 255).astype(np.uint8)
        mask = cv2.inRange(img, lo, hi)

        # ⚠️ 不做形态学开运算：原实现用 2×2 核开运算，把 1~2px 的描边细线
        #    整条腐蚀掉（实测浅灰正文框全部丢失）。噪点改由下方面积阈值过滤。
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            area = cw * ch
            if area < min_area:
                continue

            sub = mask[y:y + ch, x:x + cw]
            raw_area = int((sub > 0).sum())
            raw_ratio = raw_area / float(area)

            # ★ 丢弃整页色块：它只能是"接近背景色的噪声被 inRange 收拢"，
            #   不是真几何体。
            #   实测 F6F6F6 与背景 FEFEFE 仅差 8，±12 容差把整页白底都收进 mask
            #   （raw_ratio=0.77），凸包 = 整页。这个假 shape 会把后续图形检测
            #   的整页前景全挖掉，导致插画/Logo 全部漏检。
            #   背景由 compose 单独生成 bg_001，不需要 detect 重复给。
            if cw >= w * 0.90 and ch >= h * 0.90:
                continue

            # ★ 凸包面积 = 天然"填洞后"的面积，且对"被文字切断"免疫。
            #   试过三个方案：
            #     floodFill 填洞 → 孔洞与外部连通时失效（标题条3 被算成 0.39）
            #     contourArea  → 边框被文字切断时外轮廓绕进内部（标题条3 变成 0.23）
            #     convexHull   → 只看外包络，文字挖洞不影响 ✓
            hull = cv2.convexHull(cnt)
            cnt_area = cv2.contourArea(hull)
            fill_ratio = cnt_area / float(area) if area else 0.0

            # 填洞（仅用于算孔洞分布，失败不影响主判据）
            filled = sub.copy()
            pad = cv2.copyMakeBorder(filled, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
            ff = np.zeros((pad.shape[0] + 2, pad.shape[1] + 2), dtype=np.uint8)
            inv = cv2.bitwise_not(pad)
            cv2.floodFill(inv, ff, (0, 0), 0)
            filled = cv2.bitwise_or(pad, inv)[1:-1, 1:-1]
            hole_ratio = _largest_hole_ratio(filled)

            # --- 细线 ---
            thick = min(cw, ch)
            long_side = max(cw, ch)
            if thick <= LINE_MAX_THICK_PX and (long_side / float(thick)) >= LINE_MIN_ASPECT:
                shapes.append(DetectedShape(
                    kind="line",
                    bbox_px=[int(x), int(y), int(cw), int(ch)],
                    fill_hex=None,
                    stroke_hex=hex_color,
                    stroke_width_px=float(thick),
                    fill_ratio=round(fill_ratio, 4),
                    raw_ratio=round(raw_ratio, 4),
                    area_px=int(area),
                    confidence=0.9,
                    source_color=hex_color,
                    notes=["细长条，判为线条"],
                ))
                continue

            is_square = abs(cw - ch) / float(max(cw, ch)) <= SQUARE_TOL
            corners_in = _corner_in_mask(mask, x, y, cw, ch, ROUND_CORNER_PROBE)

            # --- 圆 ---
            if is_square and abs(fill_ratio - CIRCLE_FILLED) <= CIRCLE_TOL and corners_in == 0:
                shapes.append(DetectedShape(
                    kind="circle",
                    bbox_px=[int(x), int(y), int(cw), int(ch)],
                    fill_hex=hex_color,
                    fill_ratio=round(fill_ratio, 4),
                    raw_ratio=round(raw_ratio, 4),
                    area_px=int(area),
                    confidence=0.85,
                    source_color=hex_color,
                    notes=["近正方 + 填充率≈π/4 + 四角无色"],
                ))
                continue

            # --- ★ 描边框（主判据：边缘带密度 远高于 内部密度） ---
            edge_d, inner_d = _edge_vs_inner_density(sub, EDGE_BAND_PX)
            if (edge_d >= EDGE_DENSITY_MIN
                    and edge_d >= inner_d * EDGE_VS_INNER_RATIO
                    and area >= min_area * 3):
                is_round = corners_in < 4
                radius = _radius_from_corner(mask, x, y, cw, ch) if is_round else 0.0
                sw = _estimate_stroke_width(mask, x, y, cw, ch)
                inner = _interior_hex(img, mask, x, y, cw, ch)
                shapes.append(DetectedShape(
                    kind="round_rect" if (is_round and radius >= 2) else "rect",
                    bbox_px=[int(x), int(y), int(cw), int(ch)],
                    fill_hex=inner,
                    stroke_hex=hex_color,
                    stroke_width_px=sw,
                    radius_px=radius,
                    fill_ratio=round(fill_ratio, 4),
                    raw_ratio=round(raw_ratio, 4),
                    area_px=int(area),
                    is_stroke_only=True,
                    confidence=0.85,
                    source_color=hex_color,
                    notes=[
                        f"边缘带密度 {edge_d:.2f} vs 内部 {inner_d:.3f}，判为描边框，线宽≈{sw}px"
                    ],
                ))
                continue

            # --- 矩形 / 圆角矩形 ---
            if fill_ratio >= SOLID_FILLED_MIN:
                # ★ 描边 vs 实心：看最大孔洞占比，不看 raw_ratio
                is_stroke_only = hole_ratio >= STROKE_HOLE_RATIO_MIN
                is_round = corners_in < 4
                radius = _radius_from_corner(mask, x, y, cw, ch) if is_round else 0.0
                kind = "round_rect" if (is_round and radius >= 2) else "rect"

                if is_stroke_only:
                    sw = _estimate_stroke_width(mask, x, y, cw, ch)
                    inner = _interior_hex(img, mask, x, y, cw, ch)
                    shapes.append(DetectedShape(
                        kind=kind,
                        bbox_px=[int(x), int(y), int(cw), int(ch)],
                        fill_hex=inner,
                        stroke_hex=hex_color,
                        stroke_width_px=sw,
                        radius_px=radius,
                        fill_ratio=round(fill_ratio, 4),
                        raw_ratio=round(raw_ratio, 4),
                        area_px=int(area),
                        is_stroke_only=True,
                        confidence=0.8,
                        source_color=hex_color,
                        notes=[f"最大孔洞占 {hole_ratio:.0%}，判为描边框，线宽≈{sw}px"],
                    ))
                else:
                    shapes.append(DetectedShape(
                        kind=kind,
                        bbox_px=[int(x), int(y), int(cw), int(ch)],
                        fill_hex=hex_color,
                        radius_px=radius,
                        fill_ratio=round(fill_ratio, 4),
                        raw_ratio=round(raw_ratio, 4),
                        area_px=int(area),
                        confidence=0.9 if not is_round else 0.85,
                        source_color=hex_color,
                        notes=(
                            ["实心色块"]
                            if not is_round
                            else [f"实心色块 + 圆角（面积法 r≈{radius:.0f}px）"]
                        ) + (
                            [f"内部有文字挖洞（最大孔洞 {hole_ratio:.0%}）"]
                            if hole_ratio > 0.03 else []
                        ),
                    ))
                continue

            # --- 非矩形：圆角很大，或不规则 ---
            radius = _radius_from_corner(mask, x, y, cw, ch)
            if radius >= 2 and fill_ratio >= 0.60:
                shapes.append(DetectedShape(
                    kind="round_rect",
                    bbox_px=[int(x), int(y), int(cw), int(ch)],
                    fill_hex=hex_color,
                    radius_px=radius,
                    fill_ratio=round(fill_ratio, 4),
                    raw_ratio=round(raw_ratio, 4),
                    area_px=int(area),
                    confidence=0.6,
                    source_color=hex_color,
                    notes=[f"填充率 {fill_ratio:.2f} 偏低，判为大圆角；可能是圆角矩形，也可能是椭圆/异形"],
                ))
            else:
                shapes.append(DetectedShape(
                    kind="rect",
                    bbox_px=[int(x), int(y), int(cw), int(ch)],
                    fill_hex=hex_color,
                    fill_ratio=round(fill_ratio, 4),
                    raw_ratio=round(raw_ratio, 4),
                    area_px=int(area),
                    confidence=0.35,
                    source_color=hex_color,
                    notes=[f"不规则区域（填充率 {fill_ratio:.2f}），建议改判 picture 或人工确认"],
                ))

    shapes = _dedup(shapes)
    shapes.sort(key=lambda s: s.area_px, reverse=True)
    return shapes


def _dedup(shapes: list) -> list:
    """去重：不同颜色 mask 常给出几乎相同的 bbox（描边色 + 内部色）。

    保留面积最大的那个；IoU 高但面积小的视为同一几何体的另一种颜色表现。
    """
    ordered = sorted(shapes, key=lambda s: s.area_px, reverse=True)
    kept = []
    for s in ordered:
        dup = False
        for k in kept:
            if _iou(s.bbox_px, k.bbox_px) >= IOU_DEDUP:
                # 描边框与实心块重叠时，合并：实心优先，描边信息补进去
                if k.is_stroke_only and not s.is_stroke_only:
                    k.stroke_hex = k.stroke_hex or s.stroke_hex
                    k.stroke_width_px = k.stroke_width_px or s.stroke_width_px
                elif s.is_stroke_only and not k.is_stroke_only:
                    k.stroke_hex = k.stroke_hex or s.stroke_hex
                    k.stroke_width_px = k.stroke_width_px or s.stroke_width_px
                dup = True
                break
        if not dup:
            kept.append(s)
    return kept
