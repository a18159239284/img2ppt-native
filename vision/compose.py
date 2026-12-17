# -*- coding: utf-8 -*-
"""vision.compose —— 把 detect / ocr / segment 的产物融合成 PageSchema 草稿。

这是 vision 层的出口：图片 → ``schemas.model.PageSchema``。

融合要解决的四件事
------------------
1. **单位换算**：像素 → EMU（整数），字号 px → pt
2. **层级归属**：文字被哪个色块包住 → ``parent_id``
3. **z 序**：背景 < 色块 < 文字 < 图形，不能靠元素顺序碰运气
4. **不确定性标注**：自动层给不准的地方，标 ``needs_human_confirm``

★ 产物是**草稿**，不是终稿
--------------------------
自动层可靠给出：位置、尺寸、颜色、描边、圆角、文字内容、字号。
自动层给不出：元素语义（这个圆角条是"标题条"还是"按钮"）、图标含义、
多色混排的精确切分、OCR 错字。

所以本模块对每个元素标注 ``confidence``，并输出 ``_gaps`` 清单，
明确告诉 AI/人"这些地方必须补"。
"""

from __future__ import annotations

import os

import numpy as np

from schemas.model import PageSchema, Element, Canvas, Source, Relation
from .probe import _imwrite_safe


# OCR 置信度低于此值 → 文字必须人工核对
OCR_CONFIRM_THRESHOLD = 0.90
# 形状置信度低于此值 → 形状必须人工核对
SHAPE_CONFIRM_THRESHOLD = 0.75
# ★ 与 schemas/thresholds.CONFIDENCE_THRESHOLD 同口径：
#   任何 confidence < 0.85 的元素都必须标 needs_human_confirm，
#   否则校验器判 ERROR（"禁止把不确定元素当确定"）。
CONFIRM_THRESHOLD = 0.85
# 文字色与父容器填充色的 L1 距离下限（低于此判为对比不足）
COLOR_CONTRAST_MIN = 120
# 低置信小 shape → 降级为 picture
DEMOTE_CONF_MAX = 0.65        # 置信度低于此值
DEMOTE_AREA_MAX = 0.0015      # 面积低于页面积此比例
# 图形与文字 bbox 重叠比例 ≥ 此值 → 判为文字笔画碎片，丢弃
GRAPHIC_ON_TEXT_MAX = 0.60
# theme.primary 选取：与背景的 L1 距离下限（低于此视为噪声色）
THEME_MIN_DIST = 60

# 文本框尺寸余量
# ★ 这两个系数是实测出来的，不是拍的：
#   - 行高：core.textmeasure 算的行高比"字号×1.32"大约 2.7%
#     （实测需要 238125 EMU，按 1.32 只给到 231762），取 1.45 留安全余量
#   - 宽度：8% 时仍有折行（实测 Logo 下的 "Chinaunicom" 被折成两行、
#     标题条 4 文字超出右端）。西文占比高的块字宽估算偏差更大，
#     取 15% 兜住。
LINE_HEIGHT_RATIO = 1.45
BOLD_WIDTH_FACTOR = 1.06      # ★ 粗体字宽补偿系数
TEXT_WIDTH_MARGIN = 0.15

# 文字与色块的包含判定：文字中心落在色块内
INSIDE_MARGIN_RATIO = 0.02


def _px_to_emu(px, px_per_inch: float) -> int:
    return int(round(px * 914400.0 / px_per_inch))


def _bbox_px_to_emu(bbox_px, px_per_inch: float) -> list:
    x, y, w, h = bbox_px
    return [
        _px_to_emu(x, px_per_inch),
        _px_to_emu(y, px_per_inch),
        max(1, _px_to_emu(w, px_per_inch)),
        max(1, _px_to_emu(h, px_per_inch)),
    ]


def _font_pt(size_px, px_per_inch: float):
    """字号 px → pt（72pt = 1 inch）。"""
    if not size_px:
        return None
    return round(size_px * 72.0 / px_per_inch, 1)


    need_h = size_px * LINE_HEIGHT_RATIO
    if need_h > h:
        grow = (need_h - h) / 2.0
        y = y - grow
        h = need_h

    return [x, y, w, h]


def _width_margin_for(bbox_px, page_width_px: int) -> float:
    """按"已占页宽比例"给宽度余量。

    窄块给足余量防折行，宽行几乎不给 —— 否则会伸到相邻元素上触发重叠。
    """
    w = bbox_px[2]
    if page_width_px <= 0:
        return TEXT_WIDTH_MARGIN
    ratio = w / float(page_width_px)
    if ratio < 0.50:
        return TEXT_WIDTH_MARGIN          # 15%
    if ratio < 0.80:
        return 0.08
    return 0.02


def _text_bbox_expanded(bbox_px, size_px, orig_size_px=None, page_width_px=None,
                        bold=False):
    """把 OCR 的紧贴 bbox 扩成能放下文字的文本框。

    ★ OCR bbox 紧贴字面（实测 26px 高），但 PPT 文本框需要容纳**行高**
      （≈ 字号 × 1.45）。直接用 OCR bbox 会让每个文字块都报"文本溢出"
      （实测 17 个文字块全部溢出）。

    ★ 宽度必须随字号校准等比放大（2026-12-14 修的 bug）：
      ``calibrate_sizes`` 把字号从 31px 校准到 34px（+9.7%），文字宽度
      同比例变宽，但 OCR bbox 宽度不变 → 字号变大而框不变 → 折行溢出
      （实测标题条 2/4 折成两行）。
      因此宽度 = OCR 宽 × (校准字号 / 估算字号) × (1 + 余量)。

    做法：高度以字号为准上下对称扩展（保持中心不动，文字相对原图不漂移），
    宽度按字号比例放大后留余量防换行。
    """
    x, y, w, h = bbox_px
    if not size_px:
        return [x, y, w, h]

    need_h = size_px * LINE_HEIGHT_RATIO
    if need_h > h:
        grow = (need_h - h) / 2.0
        y = y - grow
        h = need_h

    # 字号校准系数（未校准时为 1.0）
    scale = 1.0
    if orig_size_px and orig_size_px > 0 and size_px > 0:
        scale = size_px / float(orig_size_px)

    new_w = w * scale

    # ★ 粗体字宽更大（实测加粗后约 +5%）：字号校准 × 粗体 两个因素叠加，
    #   不补偿会把标题条里的序号挤出条外（实测「1、」跑到红条左侧）。
    #   ⚠️ 宽行不给补偿：标题第一行已占 89% 页宽，补偿后右端伸到右上角 Logo，
    #   触发重叠校验失败（实测 51.5% > 30% 阈值）。
    if bold:
        ratio_now = (w / float(page_width_px)) if page_width_px else 0.0
        if ratio_now < 0.80:
            new_w *= BOLD_WIDTH_FACTOR

    # ★ 宽度余量按"已占页宽比例"递减：
    #   - 窄块（<50% 页宽）给足 15%：实测 Logo 下的 "Chinaunicom" 在 8% 时折行
    #   - 宽行（>80% 页宽）只给 2%：标题第一行已占 89%，再扩 15% 就伸到
    #     右上角 Logo 和下一行文字上，触发重叠校验失败
    margin = _width_margin_for([x, y, new_w, h], page_width_px or 0)
    grow_w = new_w * margin / 2.0

    # ★ 余量只向右加，左端不动（2026-12-14 修的 bug）：
    #   文字是左对齐，文本框向左扩不会让文字更宽，只会让**文字整体左移**。
    #   实测标题条文字框左端比红条还左 19px，序号「1、」被挤出条外。
    return [x, y, new_w + grow_w * 2.0, h]


def _clamp_bbox_px(bbox_px, w_px: int, h_px: int) -> list:
    """把 bbox 夹到画布内（文本框扩展后可能越界）。"""
    x, y, w, h = bbox_px
    x = max(0.0, min(float(x), w_px - 1))
    y = max(0.0, min(float(y), h_px - 1))
    w = max(1.0, min(float(w), w_px - x))
    h = max(1.0, min(float(h), h_px - y))
    return [x, y, w, h]


def _merge_graphics(graphics: list, iou_min: float = 0.30, img=None,
                    out_dir: str = None, page_id: str = "p1") -> list:
    """合并互相重叠的图形碎片。

    同一个插画常被拆成几块（人物的头/身体/脚各自成连通域）。
    判据：两块 IoU ≥ 0.30 或一方包含另一方 → 合并成外接矩形。

    ★ 合并后**必须重新裁切原图**（2026-12-14 修的 bug）：
      合并前 base 的 image_path 只覆盖它自己那块，bbox 却是合并后的大框；
      更糟的是 base 的文件可能已被前面的过滤删掉 —— 渲染时报
      FileNotFoundError，图片元素整个丢失（实测人物与 Logo 都丢了）。
      重新裁切能同时解决"图不匹配"和"文件已删"两个问题。
    """
    if len(graphics) < 2:
        return graphics

    boxes = [list(g.bbox_px) for g in graphics]
    parent = list(range(len(boxes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            ax, ay, aw, ah = boxes[i]
            bx, by, bw, bh = boxes[j]
            ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
            iy = max(0, min(ay + ah, by + bh) - max(ay, by))
            inter = ix * iy
            if inter == 0:
                continue
            union_area = aw * ah + bw * bh - inter
            iou = inter / float(union_area) if union_area else 0.0
            contained = inter / float(min(aw * ah, bw * bh)) if min(aw * ah, bw * bh) else 0.0
            if iou >= iou_min or contained >= 0.60:
                union(i, j)

    groups = {}
    for i in range(len(boxes)):
        groups.setdefault(find(i), []).append(i)

    merged = []
    for idxs in groups.values():
        if len(idxs) == 1:
            merged.append(graphics[idxs[0]])
            continue
        xs = [boxes[i][0] for i in idxs]
        ys = [boxes[i][1] for i in idxs]
        x2 = [boxes[i][0] + boxes[i][2] for i in idxs]
        y2 = [boxes[i][1] + boxes[i][3] for i in idxs]
        new_box = [int(min(xs)), int(min(ys)),
                   int(max(x2) - min(xs)), int(max(y2) - min(ys))]

        base = graphics[idxs[0]]
        base.bbox_px = new_box
        base.area_px = int(new_box[2] * new_box[3])

        # ★ 重新裁切：保证图与 bbox 一致，且文件一定存在
        if img is not None and out_dir:
            import cv2
            x, y, w, h = new_box
            H, W = img.shape[:2]
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(W, x + w), min(H, y + h)
            crop = img[y0:y1, x0:x1]
            if crop.size:
                os.makedirs(out_dir, exist_ok=True)
                fpath = os.path.abspath(
                    os.path.join(out_dir, f"{page_id}_merged_{len(merged):02d}.png"))
                _imwrite_safe(fpath, crop)
                base.image_path = fpath

        base.notes = (base.notes or []) + [
            f"合并了 {len(idxs)} 个重叠碎片并重新裁切"
        ]
        merged.append(base)

    merged.sort(key=lambda g: g.area_px, reverse=True)
    return merged


def _drop_shape_fragments(shapes: list, graphics: list, inside_ratio: float = 0.70) -> list:
    """丢掉落在图形内部的色块碎片。

    插画的部件（人物的脸、手、衣服）会被 detect 各自判成小色块。
    它们已经在 graphic 里（会整体贴图），再单独渲染就是**重复绘制**，
    而且会被校验器判为 100% 重叠。

    判据：色块面积有 ≥70% 落在某个 graphic bbox 内 → 丢弃。
    """
    if not graphics:
        return shapes

    kept = []
    for s in shapes:
        sx, sy, sw, sh = s.bbox_px
        s_area = float(sw * sh)
        if s_area <= 0:
            continue
        inside = False
        for g in graphics:
            gx, gy, gw, gh = g.bbox_px
            ix = max(0, min(sx + sw, gx + gw) - max(sx, gx))
            iy = max(0, min(sy + sh, gy + gh) - max(sy, gy))
            if (ix * iy) / s_area >= inside_ratio:
                inside = True
                break
        if not inside:
            kept.append(s)

    return kept


def _fix_color_against_parent(img, t, parent_fill_hex: str):
    """文字颜色与父容器填充色对比不足时，在 parent 色之外重新取前景色。

    ★ 修的 bug：标题条 4 的白字被识别成红色 B30202，红底红字直接看不见。
      根因：OCR bbox 偏到色条边缘外，bbox 内背景众数取成了白色，
      于是"离背景最远的色"变成了红色 —— 恰好是父容器的填充色。

    做法：若文字色与父容器填充色太近（对比不足），把 parent fill 从
    候选里排除，在 bbox 内重新找与 parent fill 差异最大的众数色。
    """
    if img is None or not parent_fill_hex or not t.color_hex:
        return t.color_hex, None

    def _bgr(h):
        h = h.lstrip("#")
        return np.array([int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)],
                        dtype=np.int32)

    def _hex(bgr):
        b, g, r = [int(round(float(v))) for v in bgr[:3]]
        return f"{r:02X}{g:02X}{b:02X}"

    fg = _bgr(t.color_hex)
    pf = _bgr(parent_fill_hex)
    if float(np.abs(fg - pf).sum()) >= COLOR_CONTRAST_MIN:
        return t.color_hex, None

    x, y, w, h = t.bbox_px
    sub = img[y:y + h, x:x + w]
    if sub.size == 0:
        return t.color_hex, None

    px = sub.reshape(-1, 3).astype(np.int32)
    # 排除与 parent fill 相近的像素
    d = np.abs(px - pf).sum(axis=1)
    cand = px[d > COLOR_CONTRAST_MIN]
    if cand.shape[0] == 0:
        return t.color_hex, None

    q = cand // 8
    keys = q[:, 0] * 65536 + q[:, 1] * 256 + q[:, 2]
    uniq, cnt = np.unique(keys, return_counts=True)
    chosen = cand[keys == uniq[np.argmax(cnt)]].mean(axis=0)
    return _hex(chosen), f"原色 {t.color_hex} 与父容器 {parent_fill_hex} 对比不足，已改取 {_hex(chosen)}"


def _demote_small_low_conf_shapes(img, shapes: list, probe, out_dir: str,
                                  page_id: str = "p1") -> tuple:
    """把「低置信 + 小面积」的 shape 降级为 picture（裁切原图）。

    ★ 修的 bug：标题行前的小方块图标被 detect 判成 shape，渲染成一个纯黑方块
      压在文字上（实测原图是「立足集团公司」前的图标）。

    判据：confidence < DEMOTE_CONF_MAX 且 面积 < 页面积 DEMOTE_AREA_MAX。
      这类东西本就不是"规则几何体"——要么是图标，要么是插画碎片，
      用 shape 渲染必错，贴图才保真。

    Returns:
        (剩余 shapes, 降级产生的 GraphicRegion 列表)
    """
    from .segment import GraphicRegion

    if img is None:
        return shapes, []

    page_area = float(probe.width_px * probe.height_px)
    os.makedirs(out_dir, exist_ok=True)

    kept, demoted = [], []
    idx = 0
    for s in shapes:
        x, y, w, h = s.bbox_px
        area = w * h
        if not (s.confidence < DEMOTE_CONF_MAX and area < page_area * DEMOTE_AREA_MAX):
            kept.append(s)
            continue

        x0, y0 = max(0, x - 2), max(0, y - 2)
        x1, y1 = min(probe.width_px, x + w + 2), min(probe.height_px, y + h + 2)
        crop = img[y0:y1, x0:x1]
        if crop.size == 0:
            kept.append(s)
            continue

        idx += 1
        fpath = os.path.abspath(os.path.join(out_dir, f"{page_id}_demoted_{idx:02d}.png"))
        import cv2
        _imwrite_safe(fpath, crop)

        demoted.append(GraphicRegion(
            bbox_px=[int(x0), int(y0), int(x1 - x0), int(y1 - y0)],
            image_path=fpath,
            area_px=int(area),
            is_square=(min(w, h) / float(max(w, h))) >= 0.70 if max(w, h) else False,
            aspect=round(w / float(h), 4) if h else 1.0,
            color_variety=0,
            role_guess="icon",
            confidence=0.75,
            notes=[f"低置信小 shape（conf={s.confidence}）自动降级为贴图"],
        ))

    return kept, demoted


def _contains(outer_px, inner_px, margin_ratio=INSIDE_MARGIN_RATIO) -> bool:
    """inner 的中心点是否落在 outer 内。"""
    ox, oy, ow, oh = outer_px
    ix, iy, iw, ih = inner_px
    cx = ix + iw / 2.0
    cy = iy + ih / 2.0
    mx = ow * margin_ratio
    my = oh * margin_ratio
    return (ox - mx <= cx <= ox + ow + mx) and (oy - my <= cy <= oy + oh + my)


def _iou_area(outer_px, inner_px) -> float:
    """inner 占 outer 的面积比（判断是否是"容器包文字"）。"""
    ox, oy, ow, oh = outer_px
    ix, iy, iw, ih = inner_px
    inter_w = max(0, min(ox + ow, ix + iw) - max(ox, ix))
    inter_h = max(0, min(oy + oh, iy + ih) - max(oy, iy))
    inter = inter_w * inter_h
    if inter == 0 or ow * oh == 0:
        return 0.0
    return inter / float(ow * oh)


def _merge_same_line_texts(texts: list) -> list:
    """合并被 OCR 拆开的同行文字块。

    判据：两块的垂直中心差 < 字高的一半，且水平紧邻（间距 < 1.5 倍字高）。
    实测「1、」+「省级数智战略带来全新承接压力」被拆成两块，须合并。
    """
    if len(texts) < 2:
        return texts

    merged = []
    used = set()

    for i, a in enumerate(texts):
        if i in used:
            continue
        cur = a
        for j in range(i + 1, len(texts)):
            if j in used:
                continue
            b = texts[j]
            ah = a.bbox_px[3]
            bh = b.bbox_px[3]
            size = max(ah, bh)
            if size <= 0:
                continue

            # 垂直中心差
            acy = a.bbox_px[1] + ah / 2.0
            bcy = b.bbox_px[1] + bh / 2.0
            if abs(acy - bcy) > size * 0.5:
                continue

            # 水平间距
            a_right = a.bbox_px[0] + a.bbox_px[2]
            b_left = b.bbox_px[0]
            gap = b_left - a_right
            if gap < -size or gap > size * 1.5:
                continue

            # 合并（保持 a 在左）
            if b.bbox_px[0] < a.bbox_px[0]:
                cur, b = b, cur
            new_x = min(cur.bbox_px[0], b.bbox_px[0])
            new_y = min(cur.bbox_px[1], b.bbox_px[1])
            new_right = max(cur.bbox_px[0] + cur.bbox_px[2], b.bbox_px[0] + b.bbox_px[2])
            new_bottom = max(cur.bbox_px[1] + cur.bbox_px[3], b.bbox_px[1] + b.bbox_px[3])

            # ★ 字号取"字符数多的那块"，不取 max。
            #   原实现取 max → 序号「1、」字号（38.7px）拉高整行到 19.4pt，
            #   渲染时整行溢出标题条（实测标题条 1 文字折成两行）。
            #   ⚠️ 必须在合并 text 之前比较长度，合并后 cur.text 已变长。
            cur_len_before = len(cur.text)
            take_b_size = len(b.text) > cur_len_before and b.font_size_px

            cur.bbox_px = [new_x, new_y, new_right - new_x, new_bottom - new_y]
            cur.text = cur.text + b.text
            cur.conf = min(cur.conf, b.conf)
            cur.is_mixed_color = cur.is_mixed_color or b.is_mixed_color
            cur.runs = (cur.runs or []) + (b.runs or [])

            if take_b_size:
                cur.font_size_px = b.font_size_px
                cur.font_size_basis = b.font_size_basis
            cur.notes = (cur.notes or []) + ["同行合并：" + b.text[:12]]
            used.add(j)

        merged.append(cur)

    return merged


def compose_schema(
    probe,
    shapes: list,
    texts: list,
    graphics: list,
    page_id: str = "page_1",
    merge_text_lines: bool = True,
    img=None,
    out_dir: str = None,
    font_match=None,
    palette=None,
    background_elem=None,
) -> tuple:
    """融合成 PageSchema 草稿。

    Args:
        probe: ``vision.probe.ProbeResult``
        shapes: ``list[DetectedShape]``
        texts: ``list[TextBlock]``
        graphics: ``list[GraphicRegion]``
        page_id: 页面 id
        merge_text_lines: 是否合并被拆开的同行文字

    Returns:
        (PageSchema, gaps) —— gaps 是必须人工/AI 补的清单
    """
    ppi = probe.px_per_inch
    gaps = []
    if out_dir is None:
        out_dir = os.path.join(os.path.dirname(probe.path), "_compose")

    if merge_text_lines:
        texts = _merge_same_line_texts(texts)

    # ★ 低置信小 shape 先降级为贴图（它们本就是图标/插画碎片）
    if img is not None:
        shapes, demoted = _demote_small_low_conf_shapes(
            img, shapes, probe, os.path.join(out_dir, "graphics"), page_id
        )
        if demoted:
            # ★ 压在文字上的降级贴图直接丢弃：
            #   实测标题行中间、标题条 2 末尾各有一块碎片贴图，
            #   它们是文字笔画被误判成 shape，贴回原图反而成了"脏点"。
            #   ⚠️ 必须用**扩展后的**文字 bbox 判重叠：
            #   OCR 原始 bbox 紧贴字面，比文本框实际范围小，
            #   会把重叠率从 95.7% 低估成 37.8%，导致漏判（实测踩过）。
            text_boxes = [
                _text_bbox_expanded(t.bbox_px, t.font_size_px, t.orig_font_size_px,
                                   probe.width_px)
                for t in texts
            ]
            clean = []
            for g in demoted:
                gx, gy, gw, gh = g.bbox_px
                g_area = float(gw * gh)
                hit = False
                for (tx, ty, tw, th) in text_boxes:
                    ix = max(0, min(gx + gw, tx + tw) - max(gx, tx))
                    iy = max(0, min(gy + gh, ty + th) - max(gy, ty))
                    if g_area > 0 and (ix * iy) / g_area >= 0.50:
                        hit = True
                        break
                if not hit:
                    clean.append(g)
                else:
                    try:
                        os.remove(g.image_path)
                    except OSError:
                        pass

            dropped_n = len(demoted) - len(clean)
            graphics = list(graphics) + clean
            gaps.append({
                "element": "*",
                "kind": "shape_demoted_to_picture",
                "detail": f"降级 {len(demoted)} 个低置信小 shape 为贴图，"
                          f"其中 {dropped_n} 个因压在文字上被丢弃",
                "ask": "确认剩余贴图确实是图标/插画，而非文字笔画碎片",
            })

    # ★ 去碎片：先合并重叠图形，再丢掉落在图形内部的色块碎片
    #   顺序不能反 —— 先合并才知道图形最终范围，再据此判断谁是碎片
    graphics = _merge_graphics(
        graphics, img=img, out_dir=(os.path.join(out_dir, "graphics") if out_dir else None),
        page_id=page_id,
    )

    # ★ 丢弃"压在文字上"的图形碎片（对 segment 与 demoted 一视同仁）
    #   实测标题条 2 末尾有一块碎片贴图，是文字笔画被误判成图形。
    #   判据：图形与任一文字 bbox 重叠 ≥ 60% → 不是独立元素。
    #   Logo 不会被误杀：联通 Logo 图形 [1681,33,85,63] 与文字
    #   [1765,42,111,29] 重叠仅 0.5%（图形在文字左侧，不重叠）。
    text_boxes_all = [
        _text_bbox_expanded(t.bbox_px, t.font_size_px, t.orig_font_size_px,
                                   probe.width_px)
                for t in texts
    ]
    surviving = []
    dropped_on_text = 0
    for g in graphics:
        gx, gy, gw, gh = g.bbox_px
        g_area = float(gw * gh)
        on_text = False
        if g_area > 0:
            for (tx, ty, tw, th) in text_boxes_all:
                ix = max(0, min(gx + gw, tx + tw) - max(gx, tx))
                iy = max(0, min(gy + gh, ty + th) - max(gy, ty))
                if (ix * iy) / g_area >= GRAPHIC_ON_TEXT_MAX:
                    on_text = True
                    break
        if on_text:
            dropped_on_text += 1
            try:
                if g.image_path:
                    os.remove(g.image_path)
            except OSError:
                pass
        else:
            surviving.append(g)
    graphics = surviving
    if dropped_on_text:
        gaps.append({
            "element": "*",
            "kind": "graphic_on_text_dropped",
            "detail": f"丢弃 {dropped_on_text} 个压在文字上的图形碎片",
            "ask": "确认这些确实是文字笔画碎片，而非独立图标",
        })

    before = len(shapes)
    shapes = _drop_shape_fragments(shapes, graphics)
    dropped = before - len(shapes)
    if dropped:
        gaps.append({
            "element": "*",
            "kind": "shape_fragments_dropped",
            "detail": f"丢弃 {dropped} 个落在图形内部的色块碎片",
            "ask": "确认这些碎片确实属于插画/Logo，而非独立元素",
        })

    elements = []
    relations = []
    z = 0

    # ---- 0) 背景 ----
    z += 1
    elements.append(Element(
        id="bg_001",
        type="rect",
        bbox_emu=[0, 0, probe.canvas_width_emu, probe.canvas_height_emu],
        z_index=z,
        fill=probe.background_hex,
        confidence=1.0,
        name="Background",
    ))

    # ★ 渐变背景：整页贴图铺底（z_index=1，在 bg_001 兜底色之上、色块之下）
    #   ⚠️ z 序踩过坑：贴图 z=0 会被 bg_001 的纯色 rect 盖住，
    #   渲染出来整页纯蓝（2026-12-14 实测）。bg_001 是兜底，贴图要压过它。
    #   纯色背景不需要贴图（bg_001 的 rect 填充就够）。
    if background_elem:
        z += 1
        elements.append(Element(
            id=background_elem["id"],
            type="picture",
            bbox_emu=background_elem["bbox_emu"],
            z_index=z,
            image_path=background_elem["image_path"],
            role="background",
            confidence=background_elem.get("confidence", 0.9),
            needs_human_confirm=False,
            name=background_elem.get("name", "Background_Image"),
        ))

    # ---- 1) 色块（按面积从大到小，大块在下）----
    shape_ids = []
    for i, s in enumerate(shapes, start=1):
        eid = f"{s.kind}_{i:03d}"
        shape_ids.append((eid, s.bbox_px))
        z += 1

        elem = Element(
            id=eid,
            type=s.kind,
            bbox_emu=_bbox_px_to_emu(s.bbox_px, ppi),
            z_index=z,
            fill=s.fill_hex,
            line=s.stroke_hex,
            line_width_pt=(round(s.stroke_width_px * 72.0 / ppi, 2)
                           if s.stroke_width_px else None),
            radius_emu=(_px_to_emu(s.radius_px, ppi) if s.radius_px else None),
            confidence=s.confidence,
            needs_human_confirm=(s.confidence < CONFIRM_THRESHOLD),
            name=None,
        )
        elements.append(elem)

        if s.confidence < SHAPE_CONFIRM_THRESHOLD:
            gaps.append({
                "element": eid,
                "kind": "shape_low_confidence",
                "detail": f"{s.kind} bbox={s.bbox_px} conf={s.confidence}",
                "notes": s.notes,
                "ask": "确认形状类型/填充/描边，或改判 picture",
            })

    shape_fill_by_id = {e.id: e.fill for e in elements if e.type in ("rect", "round_rect")}

    # ---- 2) 图形（picture）----
    graphic_ids = []
    for i, g in enumerate(graphics, start=1):
        eid = f"picture_{i:03d}"
        graphic_ids.append((eid, g.bbox_px))
        z += 1

        elements.append(Element(
            id=eid,
            type="picture",
            bbox_emu=_bbox_px_to_emu(g.bbox_px, ppi),
            z_index=z,
            image_path=g.image_path,
            role=g.role_guess,
            confidence=g.confidence,
            needs_human_confirm=(g.confidence < CONFIRM_THRESHOLD
                               or g.role_guess == "logo_candidate"),
            name=f"Graphic_{i}",
        ))

        if g.role_guess == "logo_candidate":
            gaps.append({
                "element": eid,
                "kind": "logo_candidate",
                "detail": f"bbox={g.bbox_px} 颜色种类={g.color_variety}",
                "ask": "确认是否企业 Logo；若是，走 brand.py 精细裁切+透明化",
            })

    # ---- 3) 文字（最上层）----
    text_ids = []
    for i, t in enumerate(texts, start=1):
        eid = f"text_{i:03d}"
        text_ids.append((eid, t.bbox_px))
        z += 1

        font_pt = _font_pt(t.font_size_px, ppi)
        text_bbox = _clamp_bbox_px(
            _text_bbox_expanded(t.bbox_px, t.font_size_px, t.orig_font_size_px,
                                   probe.width_px,
                                   bold=bool(font_match and font_match.bold)),
            probe.width_px, probe.height_px,
        )

        # 找包含它的最小色块作 parent
        parent = None
        best_area = None
        for sid, sbb in shape_ids:
            if not _contains(sbb, t.bbox_px):
                continue
            a = sbb[2] * sbb[3]
            if best_area is None or a < best_area:
                best_area = a
                parent = sid

        font_color = t.color_hex
        if parent and parent in shape_fill_by_id:
            font_color, fix_note = _fix_color_against_parent(
                img, t, shape_fill_by_id[parent]
            )
            if fix_note:
                t.notes = (t.notes or []) + [fix_note]

        rich_runs = None
        if t.is_mixed_color and t.runs:
            rich_runs = [{
                "text": r.text,
                "color": r.color_hex,
                "size": font_pt,
            } for r in t.runs]

        elem = Element(
            id=eid,
            type="text",
            bbox_emu=_bbox_px_to_emu(text_bbox, ppi),
            z_index=z,
            parent_id=parent,
            content=t.text,
            font_size_pt=font_pt,
            font_color=font_color,
            # ★ 字体与粗细来自 vision.fontmatch 渲染比对（全局统一）
            #   实测 G10 是 Microsoft YaHei **Bold**，硬编码常规体导致
            #   文字区像素差异 48%。识别不出时留 None，render 走默认字体。
            font_name=(font_match.font_name if font_match else None),
            bold=(bool(font_match.bold) if font_match else None),
            align="left",
            vertical_anchor="middle",
            # ★ 必须显式给 0：core.render 对未设 margin 的文本框用默认 0.04in
            #   左右边距，会吃掉窄框宽度导致折行 —— 实测页码「10」被折成两行。
            margin_emu={"left": 0, "right": 0, "top": 0, "bottom": 0},
            confidence=t.conf,
            needs_human_confirm=(t.conf < CONFIRM_THRESHOLD),
            rich_runs=rich_runs,
            name=None,
        )
        elements.append(elem)

        if t.conf < OCR_CONFIRM_THRESHOLD:
            gaps.append({
                "element": eid,
                "kind": "ocr_low_confidence",
                "detail": f"conf={t.conf} text={t.text[:40]}",
                "ask": "OCR 置信度低，逐字核对原文（中文易错字）",
            })
        if t.is_mixed_color and not t.runs:
            gaps.append({
                "element": eid,
                "kind": "mixed_color_unsplit",
                "detail": f"text={t.text[:40]}",
                "ask": "多色混排未切分成功，手工补 rich_runs",
            })

    # ---- 4) 关系 ----
    for eid, bb in text_ids:
        for sid, sbb in shape_ids:
            if _contains(sbb, bb):
                relations.append(Relation(type="contains", from_id=sid, to_id=eid))
                break

    # ★ theme：从页面色板推主色（V4.1 去项目化的关键）
    #   verify_pptx.py 的 L2/L3 靠 theme 判定"允许色"与"主题色块"，
    #   不再依赖写死的联通红白白名单。
    #   取色规则：面积最大且**不是背景色**的那个 = primary；
    #   按亮度推 primary_dark / primary_light。
    theme = None
    if palette is not None and palette.colors:
        def _bgr(h):
            h = h.lstrip("#")
            return np.array([int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)],
                            dtype=np.int32)

        bg_bgr = _bgr(probe.background_hex)
        non_bg = [c for c in palette.colors if not c.is_background]

        # ★ primary 取「离背景最远且占比够大」的颜色，**不是面积最大的**。
        #   实测按面积取会拿到 F6F6F6 —— 它与背景 FEFEFE 只差 8，
        #   是抗锯齿噪声色，不是主色。真正的主色 AE0101 面积排第二。
        #   判据：与背景的 L1 距离 × 面积占比（惩罚太小的色）。
        scored = []
        for c in non_bg:
            dist = float(np.abs(_bgr(c.hex) - bg_bgr).sum())
            if dist < THEME_MIN_DIST:
                continue
            scored.append((dist * (c.ratio ** 0.5), c))
        scored.sort(key=lambda t: -t[0])

        if scored:
            primary = scored[0][1].hex
        elif non_bg:
            primary = non_bg[0].hex
        else:
            primary = None

        if primary:
            # 深一档 / 浅一档：同色相压暗或提亮
            ph = primary.lstrip("#")
            pr, pg, pb = int(ph[0:2], 16), int(ph[2:4], 16), int(ph[4:6], 16)
            dark = "%02X%02X%02X" % (int(pr * 0.7), int(pg * 0.7), int(pb * 0.7))
            light = "%02X%02X%02X" % (
                int(pr + (255 - pr) * 0.85),
                int(pg + (255 - pg) * 0.85),
                int(pb + (255 - pb) * 0.85),
            )
            theme = {
                "primary": primary,
                "primary_dark": dark,
                "primary_light": light,
                "background": probe.background_hex,
                "font_body": (font_match.font_name if font_match else None),
                "palette": [c.hex for c in palette.colors],
            }

    schema = PageSchema(
        canvas=Canvas(
            width_emu=probe.canvas_width_emu,
            height_emu=probe.canvas_height_emu,
            mode=probe.canvas_mode,
        ),
        source=Source(
            width_px=probe.width_px,
            height_px=probe.height_px,
            dpi=None,
            dpi_basis="not_applicable",
            path=probe.path,
        ),
        elements=elements,
        relations=relations,
        theme=theme,
        page_id=page_id,
    )

    gaps.insert(0, {
        "element": "*",
        "kind": "ocr_typo_risk",
        "detail": f"共 {len(texts)} 个文字块",
        "ask": "OCR 对低分辨率截图有错字率（如「优势」识别成「新劳」），"
               "必须对照原图逐块核对文字内容",
    })

    if font_match and font_match.font_name:
        gaps.insert(0, {
            "element": "*",
            "kind": "font_matched",
            "detail": f"{font_match.font_name}"
                      f"{' Bold' if font_match.bold else ''}"
                      f" · 得分 {font_match.score}"
                      f" · 用 {font_match.blocks_used} 块投票",
            "ask": "字体为渲染比对自动识别；若原图用了候选列表外的字体，"
                   "需人工指定 font_name",
            "scores": font_match.scores,
        })

    return schema, gaps


def save_draft(schema: PageSchema, gaps: list, out_dir: str, page_id: str = "page_1") -> dict:
    """落盘草稿：schema.json + gaps.json。

    Returns:
        {"schema": path, "gaps": path}
    """
    os.makedirs(out_dir, exist_ok=True)
    schema_path = os.path.join(out_dir, f"{page_id}.schema.json")
    gaps_path = os.path.join(out_dir, f"{page_id}.gaps.json")

    schema.save(schema_path)

    import json
    with open(gaps_path, "w", encoding="utf-8") as f:
        json.dump(gaps, f, ensure_ascii=False, indent=2)

    return {"schema": os.path.abspath(schema_path), "gaps": os.path.abspath(gaps_path)}
