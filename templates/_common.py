# -*- coding: utf-8 -*-
"""templates/_common —— 五类场景模板的公共层。

设计原则
--------
1. **模板只产出 PageSchema**，不直接调 components —— 渲染统一走
   ``build.py`` / ``core.render``，模板才能被统一入口消费。
2. **不重复实现 components**：模板只做「参数 → 坐标 + 元素」的装配。
3. **坐标全部整数 EMU**（``schemas.units.round_emu``），PowerPoint 严格模式
   拒绝非整数 EMU。
4. **配色走主题**（``THEME``），不散落硬编码 —— 换皮肤只改这一处。

⚠️ 老板视觉偏好（rules/ppt-delivery.md §9）
-------------------------------------------
蓝色系为主；**联通红 D91820 只做单点 accent**，不许做主色或主背景。
"""

from __future__ import annotations

from schemas import model as M
from schemas import units as U

# ===========================================================================
# 主题
# ===========================================================================
THEME = {
    # 主色（蓝）
    "primary":      "1A5B8C",
    "primary_dark": "143D6B",
    "primary_light": "B8DCE6",
    # accent（红，单点使用）
    "accent":       "D91820",
    "accent_light": "FFF2F2",
    # 中性
    "text":         "232323",
    "text_muted":   "5F5F5F",
    "bg":           "FFFFFF",
    "card_bg":      "FFFFFF",
    "line":         "D8D8D8",
}

# ===========================================================================
# 版式常量（英寸 → EMU）
# ===========================================================================
E = U.EMU_PER_INCH


def inch(v):
    """英寸 → 整数 EMU。"""
    return U.round_emu(v * E)


# 模板层直接可用的取整（避免到处写 _common.U.round_emu）
round_emu = U.round_emu


# 标准 16:9 画布 13.333 x 7.5 in
PAGE_W_IN = 13.333
PAGE_H_IN = 7.5
MARGIN_IN = 0.5            # 页边距
TITLE_TOP_IN = 0.30        # 标题条顶
TITLE_H_IN = 0.60          # 标题条高
BODY_TOP_IN = 1.15         # 正文起始（标题条下 + 间距）
BODY_BOTTOM_IN = 7.00      # 正文底线

TITLE_PT = 22
H2_PT = 14
BODY_PT = 11
SMALL_PT = 9


def body_box(schema=None):
    """正文可用区域 [x, y, w, h]（EMU）。

    Args:
        schema: 传入时用 ``add_title`` 记录的实际标题占位
            （有副标题会自动下移），否则用默认 ``BODY_TOP_IN``。

    Returns:
        [x, y, w, h] 整数 EMU
    """
    top_in = BODY_TOP_IN
    if schema is not None:
        top_in = getattr(schema, "_body_top_in", BODY_TOP_IN) or BODY_TOP_IN
    x = inch(MARGIN_IN)
    y = inch(top_in)
    w = inch(PAGE_W_IN - 2 * MARGIN_IN)
    h = inch(BODY_BOTTOM_IN - top_in)
    return [x, y, w, h]


def grid_cells(box, cols, rows, gap_in=0.2, pad_in=0.0):
    """把 box 切成 cols×rows 网格，返回每格 [x,y,w,h] 列表（行优先）。

    Args:
        box: [x, y, w, h] EMU
        cols / rows: 行列数
        gap_in: 单元格间距（英寸）
        pad_in: 容器内边距（英寸，四边同值）

    Returns:
        list[list[int]]，长度 cols*rows
    """
    x0, y0, w0, h0 = box
    gap = inch(gap_in)
    pad = inch(pad_in)
    inner_w = w0 - 2 * pad - gap * (cols - 1)
    inner_h = h0 - 2 * pad - gap * (rows - 1)
    cw = U.round_emu(inner_w / cols)
    ch = U.round_emu(inner_h / rows)
    cells = []
    for r in range(rows):
        for c in range(cols):
            cx = x0 + pad + c * (cw + gap)
            cy = y0 + pad + r * (ch + gap)
            cells.append([U.round_emu(cx), U.round_emu(cy), cw, ch])
    return cells


# ===========================================================================
# 通用构件
# ===========================================================================
def add_title(schema, text, subtitle=None, accent_bar=True):
    """加页面标题（标题条 + 可选副标题 + 可选 accent 短线）。

    副作用：把正文起始位置记到 ``schema._body_top_in``，
    ``body_box(schema)`` 会据此下移 —— 否则副标题会被正文压住
    （实测：副标题 y 1.02~1.34in，卡片从 1.15in 起，重叠 0.19in）。

    Returns:
        标题元素 id
    """
    x = inch(MARGIN_IN)
    y = inch(TITLE_TOP_IN)
    w = inch(PAGE_W_IN - 2 * MARGIN_IN)
    h = inch(TITLE_H_IN)

    tid = "title"
    schema.elements.append(M.make_element(
        tid, "text", [x, y, w, h],
        content=text, font_size_pt=TITLE_PT, bold=True,
        font_color=THEME["primary_dark"], align="left", name="Title"))

    bottom_in = TITLE_TOP_IN + TITLE_H_IN

    if accent_bar:
        # 单点 accent：标题下方一根短线（不是整条红底）
        bar_w = inch(0.9)
        bar_h = inch(0.05)
        schema.elements.append(M.make_element(
            "title_accent", "rect",
            [x, y + h + inch(0.02), bar_w, bar_h],
            fill=THEME["accent"], name="Title_Accent_Bar"))
        bottom_in += 0.07

    if subtitle:
        sub_top = bottom_in + 0.05
        sub_h = 0.32
        schema.elements.append(M.make_element(
            "subtitle", "text",
            [x, inch(sub_top), w, inch(sub_h)],
            content=subtitle, font_size_pt=SMALL_PT,
            font_color=THEME["text_muted"], align="left", name="Subtitle"))
        bottom_in = sub_top + sub_h

    # 正文起点 = 标题区底 + 间距（不小于默认 BODY_TOP_IN）
    schema._body_top_in = max(BODY_TOP_IN, bottom_in + 0.14)
    return tid


def add_card(schema, cid, box, title=None, body=None, icon_path=None,
             accent=False):
    """加一张卡片（底板 + 可选图标 + 标题 + 正文）。

    Args:
        schema: PageSchema
        cid: 卡片 id 前缀（生成 cid_bg / cid_icon / cid_title / cid_body）
        box: [x, y, w, h] EMU
        title / body: 文本
        icon_path: 图标图片路径
        accent: True 时边框用 accent 色

    Returns:
        dict —— {"bg","icon","title","body"} 各元素 id
    """
    x, y, w, h = box
    ids = {"bg": "%s_bg" % cid}
    line = THEME["accent"] if accent else THEME["line"]

    schema.elements.append(M.make_element(
        ids["bg"], "round_rect", list(box),
        fill=THEME["card_bg"], line=line, radius_emu=inch(0.10),
        name="Card_BG_%s" % cid))

    pad = inch(0.18)
    cur_y = y + pad
    inner_w = w - 2 * pad

    if icon_path:
        icon_sz = inch(0.42)
        ids["icon"] = "%s_icon" % cid
        schema.elements.append(M.make_element(
            ids["icon"], "picture",
            [x + pad, cur_y, icon_sz, icon_sz],
            image_path=icon_path, role="icon", name="Card_Icon_%s" % cid))
        cur_y += icon_sz + inch(0.10)

    if title:
        ids["title"] = "%s_title" % cid
        th = inch(0.30)
        schema.elements.append(M.make_element(
            ids["title"], "text",
            [x + pad, cur_y, inner_w, th],
            content=title, font_size_pt=H2_PT, bold=True,
            font_color=THEME["primary_dark"], align="left",
            name="Card_Title_%s" % cid))
        cur_y += th + inch(0.06)

    if body:
        ids["body"] = "%s_body" % cid
        bh = max(inch(0.24), (y + h - pad) - cur_y)
        schema.elements.append(M.make_element(
            ids["body"], "text",
            [x + pad, cur_y, inner_w, bh],
            content=body, font_size_pt=BODY_PT,
            font_color=THEME["text"], align="left",
            name="Card_Body_%s" % cid))
    return ids


def new_schema(page_id, src_size=(1920, 1080), canvas_mode="standard_16_9"):
    """建一个空 PageSchema（标准 16:9）。

    Args:
        page_id: 页面 id
        src_size: 源图尺寸（px），仅记录用
        canvas_mode: standard_16_9 / source_ratio / custom

    Returns:
        PageSchema
    """
    canvas = M.make_canvas(canvas_mode, src_size=src_size)
    return M.PageSchema(
        canvas=canvas,
        source=M.Source(width_px=src_size[0], height_px=src_size[1],
                        dpi=None, dpi_basis="not_applicable"),
        elements=[], relations=[], page_id=page_id)


__all__ = [
    "THEME", "E", "U", "inch", "round_emu", "grid_cells", "body_box",
    "add_title", "add_card", "new_schema",
    "PAGE_W_IN", "PAGE_H_IN", "MARGIN_IN",
    "TITLE_PT", "H2_PT", "BODY_PT", "SMALL_PT",
]
