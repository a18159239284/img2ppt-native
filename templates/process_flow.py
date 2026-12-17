# -*- coding: utf-8 -*-
"""templates/process_flow —— 场景模板 ②：流程 / 飞轮页。

形态
----
标题 + 一串流程节点（圆角矩形）+ 节点间箭头，可选中心圆环（飞轮形态）。
对标 G04「人才管理闭环飞轮」与常见流程页。

两种子形态
----------
- ``linear``：横向线性流程（步骤 → 步骤 → 步骤）
- ``wheel``：中心圆环 + 四周卫星节点（闭环飞轮）

用法
----
::

    from templates import process_flow as tpl
    schema = tpl.build_linear(
        title="项目交付标准流程",
        steps=["需求诊断", "方案设计", "客户确认", "交付实施", "验收复盘"],
    )
    schema = tpl.build_wheel(
        title="人才管理闭环飞轮",
        center="双核三阶四环",
        nodes=["建模", "测评", "生态保障", "培养"],
    )
"""

from __future__ import annotations

import math

from schemas import model as M
from . import _common as C


def _node(s, nid, box, text, accent=False):
    x, y, w, h = box
    s.elements.append(M.make_element(
        nid, "round_rect", list(box),
        fill=C.THEME["card_bg"],
        line=C.THEME["accent"] if accent else C.THEME["primary"],
        radius_emu=C.inch(0.10),
        content=text, font_size_pt=C.BODY_PT, bold=True,
        font_color=C.THEME["primary_dark"], align="center",
        name="Flow_Node_%s" % nid))
    return nid


def build_linear(title, steps, subtitle=None, page_id="process_linear",
                 src_size=(1920, 1080), accent_first=False):
    """横向线性流程页。

    Args:
        title: 标题
        steps: 步骤文本列表（>= 2）
        subtitle: 副标题
        page_id: 页面 id
        src_size: 源图尺寸
        accent_first: 首个节点是否用 accent 色

    Returns:
        PageSchema

    Raises:
        ValueError: steps < 2
    """
    if len(steps) < 2:
        raise ValueError("线性流程至少 2 步，实际 %d" % len(steps))

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    n = len(steps)
    box = C.body_box(s)
    x0, y0, w0, h0 = box

    arrow_gap = C.inch(0.45)
    node_h = C.inch(1.0)
    node_w = C.round_emu((w0 - arrow_gap * (n - 1)) / n)
    node_y = y0 + C.round_emu((h0 - node_h) / 2)

    node_ids = []
    for i, text in enumerate(steps):
        nx = x0 + i * (node_w + arrow_gap)
        nid = "node%d" % (i + 1)
        _node(s, nid, [nx, node_y, node_w, node_h], text,
              accent=(accent_first and i == 0))
        node_ids.append(nid)

    # 箭头 + connects 关系
    for i in range(n - 1):
        ax = x0 + i * (node_w + arrow_gap) + node_w + C.inch(0.06)
        aw = arrow_gap - C.inch(0.12)
        ah = C.inch(0.26)
        ay = node_y + C.round_emu((node_h - ah) / 2)
        aid = "arrow%d" % (i + 1)
        s.elements.append(M.make_element(
            aid, "arrow", [ax, ay, aw, ah],
            fill=C.THEME["primary_light"], name="Flow_Arrow_%d" % (i + 1)))
        s.relations.append(M.make_relation(
            "connects", node_ids[i], node_ids[i + 1], via=aid))

    return s


def build_wheel(title, center, nodes, subtitle=None, page_id="process_wheel",
               src_size=(1920, 1080), ring_radius_in=1.55,
               sat_radius_in=0.52, orbit_in=2.6):
    """闭环飞轮页（中心圆环 + 卫星节点）。

    Args:
        title: 标题
        center: 中心文字（支持 \\n）
        nodes: 卫星节点文本列表（>= 3）
        subtitle: 副标题
        page_id: 页面 id
        src_size: 源图尺寸
        ring_radius_in: 中心圆环半径
        sat_radius_in: 卫星节点半径
        orbit_in: 卫星轨道半径

    Returns:
        PageSchema

    Raises:
        ValueError: nodes < 3
    """
    if len(nodes) < 3:
        raise ValueError("飞轮至少 3 个节点，实际 %d" % len(nodes))

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    box = C.body_box(s)
    cx = box[0] + C.round_emu(box[2] / 2)
    cy = box[1] + C.round_emu(box[3] / 2)

    # 中心圆（多层同心）
    rings = [
        {"r": ring_radius_in, "fill": C.THEME["primary_dark"]},
        {"r": ring_radius_in * 0.70, "fill": C.THEME["bg"]},
        {"r": ring_radius_in * 0.62, "fill": C.THEME["primary"]},
    ]
    ring_ids = []
    for i, spec in enumerate(rings):
        d = C.inch(spec["r"] * 2)
        rid = "ring%d" % (i + 1)
        s.elements.append(M.make_element(
            rid, "circle",
            [cx - C.round_emu(d / 2), cy - C.round_emu(d / 2), d, d],
            fill=spec["fill"], name="Wheel_Ring_%d" % (i + 1)))
        ring_ids.append(rid)

    # 中心文字
    # ★ 文字框宽度必须 < 最内层圆直径，否则白字会落到白环/白底上完全看不见
    #   （实测：框宽 = ring_radius*1.2 = 1.86in > 内圆直径 1.92in 的可视安全区，
    #    渲染出来中心无字）
    inner_d = rings[-1]["r"] * 2
    cw = C.inch(inner_d * 0.82)
    ch = C.inch(min(inner_d * 0.55, 0.8))
    s.elements.append(M.make_element(
        "center_text", "text",
        [cx - C.round_emu(cw / 2), cy - C.round_emu(ch / 2), cw, ch],
        content=center, font_size_pt=C.BODY_PT, bold=True,
        font_color=C.THEME["bg"], align="center", name="Wheel_Center_Text"))

    # 卫星节点（等角分布，从正上方起顺时针）
    # ★ 半径按最长文本自适应 —— 固定 0.52in 装不下 4 字（「生态保障」实测折行）。
    #   ⚠️ OVAL 的文字框是**内接正方形**（边长 = 直径 × 0.707），
    #      再减左右 margin，所以直径要给足：4 字 9pt ≈ 0.5in 文字宽
    #      → 需文字框 ≥ 0.58in → 直径 ≥ 0.82in。
    n = len(nodes)
    max_chars = max(len(t) for t in nodes)
    sat_r = max(sat_radius_in, (max_chars * 0.125 + 0.10) / 0.707 / 2)
    sat_ids = []
    for i, text in enumerate(nodes):
        ang = -math.pi / 2 + 2 * math.pi * i / n
        sx = cx + C.round_emu(C.inch(orbit_in) * math.cos(ang))
        sy = cy + C.round_emu(C.inch(orbit_in) * math.sin(ang))
        d = C.inch(sat_r * 2)          # ★ 直径 = 半径 × 2
        sid = "sat%d" % (i + 1)
        # 连线（圆环外缘 → 卫星内缘），**不过圆心** ——
        # 过圆心的十字线会压住中心文字（实测竖线穿过「三」字）。
        ux, uy = math.cos(ang), math.sin(ang)
        r_start = ring_radius_in * 1.02          # 圆环外缘
        r_end = orbit_in - sat_r                 # 卫星内缘
        if r_end > r_start:
            x_a = cx + C.round_emu(C.inch(r_start) * ux)
            y_a = cy + C.round_emu(C.inch(r_start) * uy)
            x_b = cx + C.round_emu(C.inch(r_end) * ux)
            y_b = cy + C.round_emu(C.inch(r_end) * uy)
            s.elements.append(M.make_element(
                "spoke%d" % (i + 1), "line",
                [min(x_a, x_b), min(y_a, y_b),
                 abs(x_b - x_a), abs(y_b - y_a)],
                line=C.THEME["primary_light"],
                name="Wheel_Spoke_%d" % (i + 1)))
        s.elements.append(M.make_element(
            sid, "circle",
            [sx - C.round_emu(d / 2), sy - C.round_emu(d / 2), d, d],
            fill=C.THEME["primary"], line=C.THEME["primary_light"],
            content=text, font_size_pt=C.SMALL_PT, bold=True,
            font_color=C.THEME["bg"], align="center",
            name="Wheel_Sat_%d" % (i + 1)))
        sat_ids.append(sid)

    # branches 关系（中心 → 全部卫星）
    s.relations.append(M.make_relation("branches", "ring1", sat_ids))
    return s


__all__ = ["build_linear", "build_wheel"]
