# -*- coding: utf-8 -*-
"""V4.0 布局引擎。

★ 依据 ``docs/02_PageSchema单位规范.md`` §七「布局类型枚举」+「布局约束字段」

目标（路线图阶段3）
------------------
让坐标不再靠手算。Schema 表达**布局规则**（layout + gap + padding + flex +
min_height），引擎求解出具体坐标 —— 文字变长时重新分配空间，而不是让文字
压到图标上。

六类布局
--------
| layout     | 语义 |
|------------|------|
| absolute   | 高度还原的固定位置（子元素 bbox 原样保留） |
| horizontal | 横向排列 |
| vertical   | 纵向排列 |
| grid       | 卡片与矩阵（需 cols） |
| flow       | 流程图（横向 + 自动插入连接间距） |
| stack      | 上下层叠（子元素共享同一 bbox） |

约束字段
--------
- ``gap_emu``：子元素间距
- ``padding_emu``：{left, right, top, bottom} 内边距
- ``flex``：弹性权重（主轴剩余空间分配）
- ``min_height_emu`` / ``max_height_emu``：主轴尺寸上下限（vertical 时是高度）

产出
----
``LayoutResult`` —— 每个元素的**求解后 bbox**（整数 EMU）+ 求解过程记录。

★ 铁律
------
1. 所有产出坐标必须是**整数 EMU**（python-pptx 严格模式拒绝非整数）
2. 布局引擎**不碰** ppt_styles / 组件渲染 —— 只算坐标
3. 未知约束**不静默忽略**，记进 ``warnings``
"""

from __future__ import annotations

from dataclasses import dataclass, field

from schemas import model as _m
from schemas import units as _u
from schemas import thresholds as _th


# ===========================================================================
# 结果模型
# ===========================================================================
@dataclass
class LayoutResult:
    """布局求解结果。

    Attributes:
        boxes: {element_id: [x, y, w, h]} —— 求解后整数 EMU
        warnings: 求解过程中的提示（未知约束 / 空间不足 / 溢出等）
        overflow: 溢出画布的元素 id 列表
        stats: 求解统计
    """
    boxes: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    overflow: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def bbox(self, eid):
        return self.boxes.get(eid)

    def add_warning(self, eid, message):
        self.warnings.append({"element": eid, "message": message})

    def render(self):
        lines = ["布局求解结果（%d 个元素）" % len(self.boxes)]
        for eid, b in self.boxes.items():
            lines.append("  %-28s x=%-10d y=%-10d w=%-10d h=%-10d"
                         % (eid, b[0], b[1], b[2], b[3]))
        if self.warnings:
            lines.append("-" * 68)
            lines.append("警告 %d 条：" % len(self.warnings))
            for w in self.warnings:
                lines.append("  ⚠️ %s: %s" % (w["element"], w["message"]))
        if self.overflow:
            lines.append("溢出画布 %d 个：%s" % (len(self.overflow),
                                              ", ".join(self.overflow)))
        return "\n".join(lines)


# ===========================================================================
# 布局引擎
# ===========================================================================
class LayoutEngine:
    """从 PageSchema 求解元素坐标。

    用法::

        engine = LayoutEngine(schema)
        result = engine.solve()

    求解顺序
    --------
    1. 根元素（parent_id is None）按 z_index 排序，逐个求解
    2. 容器元素先定自身 bbox，再递归求解子元素
    3. 绝对定位元素（layout=absolute 或未声明 layout）保留原 bbox
    """

    def __init__(self, schema):
        self.schema = schema
        self.result = LayoutResult()
        self._solved = set()

    # ---- 入口 ----
    def solve(self):
        """求解全页布局。

        Returns:
            LayoutResult
        """
        s = self.schema
        cw, ch = s.canvas.width_emu, s.canvas.height_emu

        # 根元素按 z_index 稳定排序
        roots = sorted(s.roots(), key=lambda e: (e.z_index, e.id))
        for e in roots:
            self._solve_element(e, container_box=None)

        # 未被任何容器覆盖的孤立元素（parent_id 指向不存在的 id）也要落地
        for e in s.elements:
            if e.id not in self._solved:
                self.result.add_warning(
                    e.id, "元素未被任何容器求解（parent_id=%r 可能悬空），"
                          "按原始 bbox 落地" % e.parent_id)
                self._place_absolute(e, container_box=None)

        # 越界检查
        for eid, b in self.result.boxes.items():
            x, y, w, h = b
            if x < 0 or y < 0 or x + w > cw or y + h > ch:
                self.result.overflow.append(eid)

        self.result.stats["elements"] = len(self.result.boxes)
        self.result.stats["warnings"] = len(self.result.warnings)
        self.result.stats["overflow"] = len(self.result.overflow)
        return self.result

    # ---- 单元素求解 ----
    def _solve_element(self, e, container_box):
        """求解一个元素（容器则递归）。"""
        if e.id in self._solved:
            return
        self._solved.add(e.id)

        layout = e.layout
        children = self.schema.children_of(e.id)

        # 非容器 / absolute / 未声明 layout → 绝对定位
        if not children or layout in (None, "absolute"):
            self._place_absolute(e, container_box)
            # 子元素若存在但容器未声明 layout，按各自 bbox 落地
            for c in children:
                self._place_absolute(c, container_box=None)
            return

        # 容器自身 bbox 必须先确定
        if e.bbox_emu and all(_u.is_int_emu(v) for v in e.bbox_emu) \
                and e.bbox_emu[2] > 0 and e.bbox_emu[3] > 0:
            self.result.boxes[e.id] = list(e.bbox_emu)
            box = list(e.bbox_emu)
        elif container_box is not None:
            box = list(container_box)
            self.result.boxes[e.id] = box
        else:
            self.result.add_warning(
                e.id, "容器无有效 bbox 且无父容器可用，无法求解；"
                      "按原始 bbox 落地")
            self._place_absolute(e, container_box=None)
            for c in children:
                self._place_absolute(c, container_box=None)
            return

        # 排序：优先用容器 children 列表声明的顺序（★ 唯一权威顺序）
        ordered = self._ordered_children(e, children)

        # 按 layout 分派
        if layout == "horizontal":
            self._layout_linear(e, ordered, box, axis="x")
        elif layout == "vertical":
            self._layout_linear(e, ordered, box, axis="y")
        elif layout == "flow":
            self._layout_linear(e, ordered, box, axis="x", flow=True)
        elif layout == "grid":
            self._layout_grid(e, ordered, box)
        elif layout == "stack":
            self._layout_stack(e, ordered, box)
        else:
            self.result.add_warning(
                e.id, "未知布局 %r，按 absolute 处理" % layout)
            for c in ordered:
                self._place_absolute(c, container_box=None)

    def _ordered_children(self, container, children):
        """确定子元素的布局顺序。

        ★ 顺序优先级（阶段3 · 2026-12-13 定）：
          1. ``container.children`` 列表声明的顺序 —— **唯一权威**
          2. 若 children 列表缺失/不完整，退化为 (z_index, id) 并**记 warning**

        为什么不用 (z_index, id) 排序：
          z_index 表达的是**前后层级（遮挡关系）**，不是**排列顺序**。
          两者混用会让「未设 z_index 的元素」退化成按 id 字母序，
          布局结果不可预测（实测：desc 排到 icon 前面）。
        """
        declared = list(container.children or [])
        by_id = {c.id: c for c in children}

        ordered = [by_id[cid] for cid in declared if cid in by_id]
        missing = [c for c in children if c.id not in declared]

        if missing:
            self.result.add_warning(
                container.id,
                "有 %d 个子元素未在 children 列表中声明顺序（%s），"
                "已按 (z_index, id) 追加到末尾 —— "
                "建议在 children 中显式声明全部子元素以保证布局可复现"
                % (len(missing), ", ".join(c.id for c in missing)))
            ordered.extend(sorted(missing, key=lambda c: (c.z_index, c.id)))

        return ordered

    # ---- absolute ----
    def _place_absolute(self, e, container_box):
        """绝对定位：保留原 bbox（整数化）。"""
        if e.id in self._solved and e.id in self.result.boxes:
            return
        self._solved.add(e.id)
        bbox = e.bbox_emu
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            self.result.boxes[e.id] = [_u.round_emu(v) for v in bbox]
        else:
            self.result.add_warning(e.id, "bbox_emu 非法，无法落地")
            self.result.boxes[e.id] = [0, 0, 0, 0]

    # ---- horizontal / vertical / flow ----
    def _layout_linear(self, container, children, box, axis="x", flow=False):
        """线性布局（横向 / 纵向 / 流程）。

        主轴剩余空间按 flex 权重分配；无 flex 的子元素保持自身主轴尺寸。
        """
        pad = self._padding(container)
        gap = container.gap_emu or 0
        cx, cy, cw, ch = box

        # 内容区
        if axis == "x":
            main_start = cx + pad["left"]
            main_size = cw - pad["left"] - pad["right"]
            cross_start = cy + pad["top"]
            cross_size = ch - pad["top"] - pad["bottom"]
        else:
            main_start = cy + pad["top"]
            main_size = ch - pad["top"] - pad["bottom"]
            cross_start = cx + pad["left"]
            cross_size = cw - pad["left"] - pad["right"]

        # 顺序已由 _ordered_children 确定，此处不再重排
        ordered = children
        n = len(ordered)
        if n == 0:
            return

        total_gap = gap * (n - 1)

        # 每个子元素的主轴「固有尺寸」与「弹性权重」
        fixed_total = 0
        flex_total = 0.0
        for c in ordered:
            natural = self._natural_main_size(c, axis)
            if c.flex:
                flex_total += float(c.flex)
            else:
                fixed_total += natural

        free = main_size - total_gap - fixed_total

        # 空间不足
        if free < 0:
            self.result.add_warning(
                container.id,
                "%s 布局空间不足：内容需 %d EMU，可用 %d EMU，"
                "缺口 %d EMU —— 子元素会被压缩"
                % ("横向" if axis == "x" else "纵向",
                   fixed_total + total_gap, main_size, -free))

        cursor = main_start
        for c in ordered:
            natural = self._natural_main_size(c, axis)
            if c.flex and flex_total > 0:
                main_len = _u.round_emu(max(0, free) * float(c.flex) / flex_total)
            else:
                main_len = natural

            # 主轴尺寸上下限（vertical 时 min/max_height 生效）
            main_len = self._clamp_main(c, main_len, axis)

            cross_len = self._natural_cross_size(c, axis, cross_size)

            if axis == "x":
                self.result.boxes[c.id] = [
                    _u.round_emu(cursor), _u.round_emu(cross_start),
                    _u.round_emu(main_len), _u.round_emu(cross_len)]
            else:
                self.result.boxes[c.id] = [
                    _u.round_emu(cross_start), _u.round_emu(cursor),
                    _u.round_emu(cross_len), _u.round_emu(main_len)]

            cursor += main_len + gap
            self._solved.add(c.id)

            # 子元素若自己也是容器，递归
            grandchildren = self.schema.children_of(c.id)
            if grandchildren:
                self._solve_element(c, container_box=self.result.boxes[c.id])

        if flow and n > 1:
            self.result.stats.setdefault("flow_links", []).append(
                {"container": container.id,
                 "from": [c.id for c in ordered[:-1]],
                 "to": [c.id for c in ordered[1:]],
                 "gap_emu": gap})

    # ---- grid ----
    def _layout_grid(self, container, children, box):
        """网格布局。

        列数来源（按优先级）：
          1. ``container.extra["cols"]``
          2. 由子元素数量与画布宽度自动推断（记 warning）
        """
        pad = self._padding(container)
        gap = container.gap_emu or 0
        cx, cy, cw, ch = box

        inner_w = cw - pad["left"] - pad["right"]
        inner_h = ch - pad["top"] - pad["bottom"]

        # 顺序已由 _ordered_children 确定，此处不再重排
        ordered = children
        n = len(ordered)
        if n == 0:
            return

        cols = None
        if container.extra and "cols" in container.extra:
            try:
                cols = int(container.extra["cols"])
            except (TypeError, ValueError):
                cols = None
        if not cols or cols <= 0:
            # 自动推断：尽量接近正方形网格
            import math
            cols = max(1, int(math.ceil(math.sqrt(n))))
            self.result.add_warning(
                container.id,
                "grid 未声明 cols（extra.cols），自动推断为 %d —— "
                "建议显式声明以保证可复现" % cols)

        rows = int((n + cols - 1) // cols)
        cell_w = (inner_w - gap * (cols - 1)) / cols if cols > 1 else inner_w
        cell_h = (inner_h - gap * (rows - 1)) / rows if rows > 1 else inner_h

        # ★ 返工 R1-4（DeepSeek 审查 P2-1）：单元格非正时**拒绝求解**，
        #   不写零尺寸 —— 原实现写 max(0, cell_w) 产出 w=0,h=0 的脏 shape，
        #   渲染出来是看不见的垃圾元素。
        if cell_w <= 0 or cell_h <= 0:
            self.result.add_warning(
                container.id,
                "grid 单元格尺寸非正（w=%.0f, h=%.0f）—— 间距或内边距过大，"
                "**拒绝求解 %d 个子元素**（不产出零尺寸脏 shape）。"
                "请减小 gap_emu / padding_emu 或增大容器"
                % (cell_w, cell_h, n))
            self.result.stats.setdefault("rejected", []).append({
                "container": container.id,
                "reason": "grid_cell_non_positive",
                "cell_w": cell_w, "cell_h": cell_h,
                "children": [c.id for c in ordered],
            })
            # 标记为已处理，避免 solve() 末尾当孤立元素再落地
            for c in ordered:
                self._solved.add(c.id)
            return

        for i, c in enumerate(ordered):
            r, col = divmod(i, cols)
            x = cx + pad["left"] + col * (cell_w + gap)
            y = cy + pad["top"] + r * (cell_h + gap)
            self.result.boxes[c.id] = [
                _u.round_emu(x), _u.round_emu(y),
                _u.round_emu(cell_w), _u.round_emu(cell_h)]
            self._solved.add(c.id)
            grandchildren = self.schema.children_of(c.id)
            if grandchildren:
                self._solve_element(c, container_box=self.result.boxes[c.id])

        self.result.stats.setdefault("grids", []).append(
            {"container": container.id, "cols": cols, "rows": rows})

    # ---- stack ----
    def _layout_stack(self, container, children, box):
        """层叠布局：所有子元素共享容器的整个内容区。"""
        pad = self._padding(container)
        cx, cy, cw, ch = box
        inner = [
            _u.round_emu(cx + pad["left"]),
            _u.round_emu(cy + pad["top"]),
            _u.round_emu(max(0, cw - pad["left"] - pad["right"])),
            _u.round_emu(max(0, ch - pad["top"] - pad["bottom"])),
        ]
        # stack 的层叠顺序由 z_index 决定（这是真正的遮挡语义），
        # 但遍历顺序沿用 _ordered_children 的结果
        for c in children:
            self.result.boxes[c.id] = list(inner)
            self._solved.add(c.id)
            grandchildren = self.schema.children_of(c.id)
            if grandchildren:
                self._solve_element(c, container_box=list(inner))

    # ---- 辅助 ----
    @staticmethod
    def _padding(container):
        """取内边距，缺省 0。"""
        pad = container.padding_emu or {}
        return {
            "left": int(pad.get("left", 0) or 0),
            "right": int(pad.get("right", 0) or 0),
            "top": int(pad.get("top", 0) or 0),
            "bottom": int(pad.get("bottom", 0) or 0),
        }

    @staticmethod
    def _natural_main_size(e, axis):
        """子元素在主轴上的固有尺寸。"""
        bbox = e.bbox_emu
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            return _u.round_emu(bbox[2] if axis == "x" else bbox[3])
        return 0

    @staticmethod
    def _natural_cross_size(e, axis, cross_size):
        """子元素在交叉轴上的尺寸：优先自身 bbox，否则撑满。"""
        bbox = e.bbox_emu
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            v = bbox[3] if axis == "x" else bbox[2]
            if v and v > 0:
                return _u.round_emu(v)
        return _u.round_emu(cross_size)

    @staticmethod
    def _clamp_main(e, value, axis):
        """主轴尺寸上下限（vertical 用 min/max_height，horizontal 用 min/max_width）。"""
        if axis == "y":
            lo, hi = e.min_height_emu, e.max_height_emu
        else:
            lo = e.extra.get("min_width_emu") if e.extra else None
            hi = e.extra.get("max_width_emu") if e.extra else None
        if lo is not None and value < lo:
            value = lo
        if hi is not None and value > hi:
            value = hi
        return _u.round_emu(value)


# ===========================================================================
# 便捷入口
# ===========================================================================
def solve(schema):
    """求解 PageSchema 的布局。

    Args:
        schema: PageSchema

    Returns:
        LayoutResult
    """
    return LayoutEngine(schema).solve()


def apply_to_schema(schema, result):
    """把求解结果写回 schema 的 bbox_emu（原地修改）。

    ⚠️ 会覆盖原 bbox —— 调用方如需保留原始值请先深拷贝。

    Returns:
        PageSchema（同一个对象）
    """
    for e in schema.elements:
        b = result.boxes.get(e.id)
        if b is not None:
            e.bbox_emu = list(b)
    return schema


__all__ = ["LayoutResult", "LayoutEngine", "solve", "apply_to_schema"]
