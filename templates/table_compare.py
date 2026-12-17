# -*- coding: utf-8 -*-
"""templates/table_compare —— 场景模板 ④：表格对照页。

形态
----
标题 + 原生表格（可带配图 / 说明条）。
对标 G03「镜头类型对照表」。

⚠️ 表格纪律（rules/ppt-delivery.md）
------------------------------------
**必须用原生表格**（``type="table"`` → ``render_native_table``），
禁止用 Pillow 截图贴表格 —— 截图表格不可编辑、不可改字改色。

用法
----
::

    from templates import table_compare as tpl
    schema = tpl.build(
        title="镜头类型对照",
        headers=["类型", "适用场景", "拍摄要点"],
        rows=[
            ["全景", "建立空间关系", "固定机位，3 秒以上"],
            ["特写", "突出细节", "浅景深，对焦主体"],
        ],
        col_widths=[2.0, 3.0, 4.0],   # 英寸，缺省等宽
    )
"""

from __future__ import annotations

from schemas import model as M
from . import _common as C


def build(title, headers, rows, subtitle=None, page_id="table_compare",
          src_size=(1920, 1080), col_widths=None, row_heights=None,
          note=None, style=None, header_row_in=0.50, body_row_in=0.42):
    """生成表格对照页 Schema。

    Args:
        title: 标题
        headers: 表头文本列表
        rows: 数据行（list[list[str]]）
        subtitle: 副标题
        page_id: 页面 id
        src_size: 源图尺寸
        col_widths: 列宽（英寸），长度须等于列数；None = 等宽
        row_heights: 行高（英寸），长度须等于行数（含表头）；
            None = 按 ``header_row_in`` / ``body_row_in`` 算
        note: 表格下方说明文字（可选）
        style: 表格样式 dict（透传组件，如 ``{"primary_dark": "1A5B8C"}``）
        header_row_in: 表头行高（英寸），仅 row_heights=None 时生效
        body_row_in: 数据行高（英寸），仅 row_heights=None 时生效

    Returns:
        PageSchema

    Raises:
        ValueError: headers 为空 / rows 列数与表头不一致 / col_widths 长度不符
    """
    if not headers:
        raise ValueError("headers 不能为空")
    ncol = len(headers)
    for i, r in enumerate(rows or []):
        if len(r) != ncol:
            raise ValueError(
                "rows[%d] 列数 %d 与表头列数 %d 不一致" % (i, len(r), ncol))
    if col_widths is not None and len(col_widths) != ncol:
        raise ValueError("col_widths 长度 %d 与列数 %d 不一致"
                         % (len(col_widths), ncol))

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    box = C.body_box(s)
    x0, y0, w0, h0 = box
    note_h = C.inch(0.40) if note else 0

    data = [list(headers)] + [list(r) for r in (rows or [])]
    nrow = len(data)

    # ★ 行高按内容算，不压满正文区 ——
    #   原实现把表格高度拉到正文区全高再均分，实测 4 行表格每行 1.38in，
    #   表头被撑得过高、数据行大片空白。
    if row_heights is None:
        row_heights = [header_row_in] + [body_row_in] * (nrow - 1)
    if len(row_heights) != nrow:
        raise ValueError("row_heights 长度 %d 与行数 %d（含表头）不一致"
                         % (len(row_heights), nrow))

    table_h = C.inch(sum(row_heights))
    avail = h0 - note_h - (C.inch(0.14) if note else 0)
    if table_h > avail:
        raise ValueError(
            "表格需要 %.2f in，页面可用 %.2f in —— 请调小行高或拆成多页"
            % (table_h / C.E, avail / C.E))

    tstyle = dict(style or {})
    tstyle.setdefault("primary_dark", C.THEME["primary"])

    s.elements.append(M.make_element(
        "table", "table", [x0, y0, w0, table_h],
        table_data=data,
        table_style=tstyle,
        table_col_widths_emu=([C.inch(v) for v in col_widths]
                              if col_widths else None),
        table_row_heights_emu=[C.inch(v) for v in row_heights],
        name="Table_Main"))

    if note:
        s.elements.append(M.make_element(
            "table_note", "text",
            [x0, y0 + table_h + C.inch(0.14), w0, note_h],
            content=note, font_size_pt=C.SMALL_PT,
            font_color=C.THEME["text_muted"], align="left",
            name="Table_Note"))

    return s


__all__ = ["build"]
