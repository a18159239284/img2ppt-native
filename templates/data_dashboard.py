# -*- coding: utf-8 -*-
"""templates/data_dashboard —— 场景模板 ③：数据看板页。

形态
----
标题 + 指标卡（KPI）+ 柱状图 + 数值标签。
对标 G02「抓经营·客户用」（图表 + 指标 + 数值标签）。

⚠️ 数值纪律
-----------
模板**不编数字**。``metrics`` / ``bars`` 的值全部由调用方传入；
模板只负责排版。缺值就传 None，不要填 0（0 会被读成"实测为零"）。

用法
----
::

    from templates import data_dashboard as tpl
    schema = tpl.build(
        title="客户经营看板",
        metrics=[
            {"label": "ARPU(元)", "value": "68.5", "delta": "+8.7%"},
            {"label": "客户数", "value": "1.15亿"},
        ],
        bars=[
            {"label": "1月", "value": 42, "display": "42"},
            {"label": "2月", "value": 55, "display": "55"},
        ],
    )
"""

from __future__ import annotations

from schemas import model as M
from . import _common as C


def build(title, metrics=None, bars=None, subtitle=None,
          page_id="data_dashboard", src_size=(1920, 1080),
          metric_cols=4, bar_height_ratio=0.72):
    """生成数据看板页 Schema。

    Args:
        title: 标题
        metrics: 指标卡列表，每项 ``{"label","value","delta"(可选),"accent"(可选)}``
        bars: 柱状图数据，每项 ``{"label","value"(数值),"display"(显示文本,可选)}``
        subtitle: 副标题
        page_id: 页面 id
        src_size: 源图尺寸
        metric_cols: 指标卡列数
        bar_height_ratio: 柱图区占正文高度比例

    Returns:
        PageSchema

    Raises:
        ValueError: metrics 与 bars 都为空 / bar value 非数值
    """
    if not metrics and not bars:
        raise ValueError("metrics 与 bars 不能同时为空 —— 看板页至少要有一组数据")

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    box = C.body_box(s)
    x0, y0, w0, h0 = box
    cur_y = y0

    # ---- 指标卡 ----
    if metrics:
        mrows = (len(metrics) + metric_cols - 1) // metric_cols
        mh = C.inch(1.05) if bars else h0
        mbox = [x0, cur_y, w0, mh]
        cells = C.grid_cells(mbox, metric_cols, mrows, gap_in=0.2)
        for i, m in enumerate(metrics):
            cx, cy, cw, ch = cells[i]
            accent = bool(m.get("accent"))
            s.elements.append(M.make_element(
                "metric%d_bg" % (i + 1), "round_rect", [cx, cy, cw, ch],
                fill=C.THEME["card_bg"],
                line=C.THEME["accent"] if accent else C.THEME["line"],
                radius_emu=C.inch(0.10),
                name="Metric_BG_%d" % (i + 1)))
            pad = C.inch(0.14)
            # 三行排布（卡片高 1.05in，pad 0.14 → 可用 0.77in）：
            #   label 0.14~0.36 · value 0.40~0.70 · delta 0.72~0.91
            s.elements.append(M.make_element(
                "metric%d_label" % (i + 1), "text",
                [cx + pad, cy + pad, cw - 2 * pad, C.inch(0.22)],
                content=m.get("label") or "", font_size_pt=C.SMALL_PT,
                font_color=C.THEME["text_muted"], align="left",
                name="Metric_Label_%d" % (i + 1)))
            s.elements.append(M.make_element(
                "metric%d_value" % (i + 1), "text",
                [cx + pad, cy + C.inch(0.40), cw - 2 * pad, C.inch(0.30)],
                content=str(m.get("value") or ""), font_size_pt=20, bold=True,
                font_color=C.THEME["accent"] if accent
                else C.THEME["primary_dark"],
                align="left", name="Metric_Value_%d" % (i + 1)))
            if m.get("delta"):
                s.elements.append(M.make_element(
                    "metric%d_delta" % (i + 1), "text",
                    [cx + pad, cy + C.inch(0.72), cw - 2 * pad, C.inch(0.19)],
                    content=m["delta"], font_size_pt=C.SMALL_PT,
                    font_color=C.THEME["text_muted"], align="left",
                    name="Metric_Delta_%d" % (i + 1)))
        cur_y += mh + C.inch(0.28)

    # ---- 柱状图 ----
    if bars:
        values = []
        for b in bars:
            v = b.get("value")
            if not isinstance(v, (int, float)):
                raise ValueError(
                    "bars[%d].value 必须是数值（用于算柱高），实际 %r。"
                    "显示文本请放 display 字段" % (bars.index(b), v))
            values.append(float(v))
        vmax = max(values) if values else 1.0
        if vmax <= 0:
            raise ValueError("bars 的最大值必须 > 0，否则柱高无法计算")

        chart_h = C.round_emu((y0 + h0 - cur_y) * bar_height_ratio)
        label_h = C.inch(0.30)
        base_y = cur_y + chart_h

        n = len(bars)
        gap = C.inch(0.22)
        bw = C.round_emu((w0 - gap * (n - 1)) / n)

        # 基线
        s.elements.append(M.make_element(
            "bar_baseline", "line",
            [x0, base_y, w0, 0],
            line=C.THEME["line"], name="Bar_Baseline"))

        bar_ids = []
        for i, b in enumerate(bars):
            bx = x0 + i * (bw + gap)
            bh = C.round_emu(chart_h * (float(b["value"]) / vmax))
            by = base_y - bh
            bid = "bar%d" % (i + 1)
            s.elements.append(M.make_element(
                bid, "rect", [bx, by, bw, bh],
                fill=C.THEME["primary"], name="Bar_%d" % (i + 1)))
            bar_ids.append(bid)
            # 数值标签（柱顶上方）
            disp = b.get("display")
            if disp is None:
                disp = str(b["value"])
            s.elements.append(M.make_element(
                "bar%d_value" % (i + 1), "text",
                [bx, by - C.inch(0.28), bw, C.inch(0.26)],
                content=str(disp), font_size_pt=C.SMALL_PT, bold=True,
                font_color=C.THEME["primary_dark"], align="center",
                name="Bar_Value_%d" % (i + 1)))
            # 类目标签（基线下方）
            s.elements.append(M.make_element(
                "bar%d_label" % (i + 1), "text",
                [bx, base_y + C.inch(0.06), bw, label_h],
                content=b.get("label") or "", font_size_pt=C.SMALL_PT,
                font_color=C.THEME["text_muted"], align="center",
                name="Bar_Label_%d" % (i + 1)))

        s.relations.append(M.make_relation("branches", "bar_baseline", bar_ids))

    return s


__all__ = ["build"]
