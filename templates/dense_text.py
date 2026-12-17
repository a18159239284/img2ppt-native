# -*- coding: utf-8 -*-
"""templates/dense_text —— 场景模板 ⑤：文字密集方案页。

形态
----
标题 + 分级正文段落（章节小标题 + 正文），可两栏。
对标「方案说明页 / 制度页」这类文字为主的页面。

⚠️ 内容纪律（用户级 MEMORY.md）
-------------------------------
**模板只排版，不改内容**。调用方传入什么文字就排什么文字，
不增不减、不加总结句、不补过渡语。

用法
----
::

    from templates import dense_text as tpl
    schema = tpl.build(
        title="商企客户经理培养方案",
        sections=[
            {"heading": "一、项目背景",
             "paragraphs": ["商企客户经理是……", "随着竞争加剧……"]},
            {"heading": "二、核心挑战",
             "paragraphs": ["1. 资源盘点不系统：……"]},
        ],
        columns=1,
    )
"""

from __future__ import annotations

from core import textmeasure as TM
from schemas import model as M
from . import _common as C


def _measure_block(text, width_emu, font_pt, line_spacing=1.18):
    """实测文本块高度（EMU）。测不到时按估算兜底并返回 False。"""
    m = TM.wrap_text(text, width_emu, font_pt)
    if not m.measurable:
        return None, False
    return C.U.round_emu(m.block_height_emu * line_spacing), True


def build(title, sections, subtitle=None, page_id="dense_text",
          src_size=(1920, 1080), columns=1, body_pt=None,
          heading_pt=None):
    """生成文字密集方案页 Schema。

    Args:
        title: 标题
        sections: 章节列表，每项
            ``{"heading": str(可选), "paragraphs": [str, ...]}``
        subtitle: 副标题
        page_id: 页面 id
        src_size: 源图尺寸
        columns: 栏数（1 或 2）
        body_pt / heading_pt: 字号（缺省走公共常量）

    Returns:
        PageSchema

    Raises:
        ValueError: sections 为空 / columns 不在 (1,2) /
            **内容超出页面可用区域**（不静默截断）
    """
    if not sections:
        raise ValueError("sections 不能为空")
    if columns not in (1, 2):
        raise ValueError("columns 只支持 1 或 2，实际 %r" % columns)

    body_pt = body_pt or C.BODY_PT
    heading_pt = heading_pt or C.H2_PT
    LS = 1.18

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    box = C.body_box(s)
    x0, y0, w0, h0 = box
    col_gap = C.inch(0.34)
    col_w = C.round_emu((w0 - col_gap * (columns - 1)) / columns)

    n = 0
    overflow = []
    for ci in range(columns):
        # 每栏从上往下排；内容按顺序均分到各栏
        my_sections = sections[ci::columns] if columns > 1 else sections
        cx = x0 + ci * (col_w + col_gap)
        cur_y = y0

        for sec in my_sections:
            heading = sec.get("heading")
            if heading:
                hh, ok = _measure_block(heading, col_w, heading_pt, LS)
                if hh is None:
                    hh, ok = C.inch(0.32), False
                if cur_y + hh > y0 + h0:
                    overflow.append("heading %r（需 %.2f in，剩 %.2f in）"
                                    % (heading[:24], hh / C.E,
                                       (y0 + h0 - cur_y) / C.E))
                    break
                s.elements.append(M.make_element(
                    "h%d" % n, "text", [cx, cur_y, col_w, hh],
                    content=heading, font_size_pt=heading_pt, bold=True,
                    font_color=C.THEME["primary_dark"], align="left",
                    line_spacing=LS, name="Section_Heading_%d" % n))
                cur_y += hh + C.inch(0.08)
                n += 1

            for para in (sec.get("paragraphs") or []):
                if not para:
                    continue
                ph, ok = _measure_block(para, col_w, body_pt, LS)
                if ph is None:
                    ph, ok = C.inch(0.30), False
                if cur_y + ph > y0 + h0:
                    overflow.append("paragraph %r（需 %.2f in，剩 %.2f in）"
                                    % (para[:24], ph / C.E,
                                       (y0 + h0 - cur_y) / C.E))
                    break
                s.elements.append(M.make_element(
                    "p%d" % n, "text", [cx, cur_y, col_w, ph],
                    content=para, font_size_pt=body_pt,
                    font_color=C.THEME["text"], align="left",
                    line_spacing=LS, name="Section_Body_%d" % n))
                cur_y += ph + C.inch(0.10)
                n += 1

    # ★ 内容装不下必须报错，不静默截断 —— 静默丢内容违反「文案 1:1 还原」纪律
    if overflow:
        raise ValueError(
            "内容超出页面可用区域（%d 处）。模板**不截断、不压缩字号**"
            "（内容纪律：文案必须 1:1 还原）。请改用 columns=2、"
            "调小字号，或拆成多页：\n  - %s"
            % (len(overflow), "\n  - ".join(overflow)))

    return s


__all__ = ["build"]
