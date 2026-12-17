# -*- coding: utf-8 -*-
"""V4.0 Schema → PPTX 渲染接口（core 层）。

★ 依据：路线图阶段2「页面结构解析与渲染接口」+ 开发包 A 目标
        「让 AI 能够把原图理解结果转化为结构化页面，再由引擎完成布局」

职责
----
把 **PageSchema** 渲染成 **PPTX**：

    Schema ──► 布局求解（core.layout）──► 逐元素调组件（ppt_styles）──► PPTX

⚠️ 边界（docs/07 §4.3）
----------------------
- 本模块**不是** ``build.py`` 统一入口（那是阶段6）
- 不做视觉识别（vision 的事）
- 不做校验（qa 的事）—— 调用方自行跑 verify

⚠️ 与 ppt_styles 的关系
----------------------
core 不应依赖 components（docs/07 §2.2）。但本模块是**装配层**，
职责就是把布局结果交给组件渲染，因此**允许**单向调用 ppt_styles。
ppt_styles 绝不反向依赖 core。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from schemas import model as _m
from schemas import units as _u
from core import layout as _layout


# ===========================================================================
# 结果模型
# ===========================================================================
@dataclass
class RenderResult:
    """渲染结果。

    Attributes:
        pptx_path: 输出路径（成功时）
        rendered: 成功渲染的元素 id
        skipped: 跳过的元素 id（附原因）
        warnings: 渲染过程警告
        groups: 实际创建的 Group 名
    """
    pptx_path: str = None
    rendered: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    groups: list = field(default_factory=list)
    layout_result: object = None
    validation: object = None      # ★ 返工 R1-1：校验报告（validate_first 时有值）
    stats: dict = field(default_factory=dict)   # ★ R1-4：渲染统计

    @property
    def ok(self):
        return self.pptx_path is not None

    def add_skip(self, eid, reason):
        self.skipped.append({"element": eid, "reason": reason})

    def add_warning(self, eid, message):
        self.warnings.append({"element": eid, "message": message})

    def render(self):
        lines = ["渲染结果：%s" % (self.pptx_path or "失败")]
        lines.append("  成功 %d 个 / 跳过 %d 个 / 警告 %d 条 / Group %d 个"
                     % (len(self.rendered), len(self.skipped),
                        len(self.warnings), len(self.groups)))
        if self.skipped:
            lines.append("  跳过：")
            for s in self.skipped:
                lines.append("    - %s：%s" % (s["element"], s["reason"]))
        if self.warnings:
            lines.append("  警告：")
            for w in self.warnings:
                lines.append("    - %s：%s" % (w["element"], w["message"]))
        return "\n".join(lines)


# ===========================================================================
# 渲染器
# ===========================================================================
class SchemaRenderer:
    """把 PageSchema 渲染成 PPTX。

    用法::

        r = SchemaRenderer(schema)
        result = r.render("out.pptx")
    """

    def __init__(self, schema, use_layout=True, autofit=False):
        """
        Args:
            schema: PageSchema
            use_layout: True 时先跑布局引擎求解坐标；False 时直接用 Schema 的 bbox
            autofit: ★ R1-4（P2-10）—— True 时文本溢出按实测高度撑高框。
                **默认 False**：保坐标保真（模型化要求 ≤1 EMU）。
        """
        self.schema = schema
        self.use_layout = use_layout
        self.autofit = autofit
        self.result = RenderResult()
        self._boxes = {}
        self._elements = {}          # id → 已创建的 shape（供分组用）
        self._container_elements = {}  # 容器 id → [子 shape._element]

    # ---- 入口 ----
    def render(self, out_path, validate_first=True, force=False):
        """渲染到 PPTX。

        Args:
            out_path: 输出路径
            validate_first: ★ 返工 R1-1（DeepSeek 审查 P1-3）—— 渲染前先跑
                Schema 校验，``has_error`` 时拒绝渲染。**默认开启**。
            force: True 时即使校验有 ERROR 也渲染（显式豁免，需调用方主动传）

        Returns:
            RenderResult

        ⚠️ 门禁的意义：原实现不校验，57 个 ERROR 的 Schema 照样渲染成功 ——
        「Schema→校验→渲染」这条链在代码里没有门禁。
        """
        # ★ 校验门禁
        if validate_first:
            try:
                from schemas import validator as _v
                rep = _v.validate(self.schema)
                self.result.validation = rep
                if rep.has_error and not force:
                    self.result.add_warning(
                        "<root>",
                        "Schema 校验未通过（ERROR=%d），拒绝渲染。"
                        "如需强行渲染请传 force=True。"
                        % rep.counts["ERROR"])
                    for i in rep.errors[:10]:
                        self.result.add_warning("<root>",
                                                "  " + i.render()[:120])
                    return self.result
            except ImportError:
                self.result.add_warning(
                    "<root>", "schemas.validator 不可用，跳过校验门禁")

        try:
            from pptx import Presentation
            from pptx.util import Emu
        except ImportError as e:
            self.result.add_warning("<root>", "python-pptx 不可用：%s" % e)
            return self.result

        # ---- 1. 布局求解 ----
        if self.use_layout:
            lr = _layout.solve(self.schema)
            self.result.layout_result = lr
            self._boxes = dict(lr.boxes)
            for w in lr.warnings:
                self.result.add_warning(w["element"], "[布局] " + w["message"])
        else:
            self._boxes = {e.id: list(e.bbox_emu) for e in self.schema.elements}

        # ---- 2. 建画布 ----
        prs = Presentation()
        prs.slide_width = Emu(self.schema.canvas.width_emu)
        prs.slide_height = Emu(self.schema.canvas.height_emu)
        slide = prs.slides.add_slide(prs.slide_layouts[6])   # 空白版式

        # ---- 3. 按 z_index 渲染（保证遮挡顺序）----
        # ★ 阶段6 修正（2026-12-14）：z_index 相同时必须**保持 Schema 声明顺序**。
        #   原实现 key=(z_index, id) 在 z_index 全为 0 时退化成 id 字母序 ——
        #   与阶段3 布局引擎修过的「顺序退化成字母序」是同一个病根，渲染器漏了。
        #   实测后果：飞轮模板的 `center_text` 字母序排在 `ring1/2/3` 之前，
        #   先画字后画圆，中心白字被圆完全盖住（PDF 文本层有字、PNG 看不到）。
        #
        #   兼容性：extract_schema 提取时 z_index 是递增赋的（= 列表索引），
        #   加 idx 作次级键不改变任何现有产物的渲染顺序。
        indexed = list(enumerate(self.schema.elements))
        ordered = [e for _, e in sorted(indexed,
                                        key=lambda p: (p[1].z_index, p[0]))]
        for e in ordered:
            self._render_element(slide, e)

        # ---- 4. 容器分组 ----
        self._apply_groups(slide)

        # ---- 5. 落盘 ----
        try:
            prs.save(str(out_path))
            self.result.pptx_path = str(out_path)
        except Exception as ex:  # noqa: BLE001
            self.result.add_warning("<root>", "保存失败：%s: %s"
                                    % (type(ex).__name__, ex))
        return self.result

    # ---- 单元素 ----
    def _render_element(self, slide, e):
        box = self._boxes.get(e.id)
        if box is None:
            self.result.add_skip(e.id, "布局未产出 bbox")
            return
        x, y, w, h = box

        # ★ 直线允许零高/零宽（水平线 h=0、垂直线 w=0 是合法输入），
        #   其他类型必须 w>0 且 h>0
        if e.type == "line":
            if w < 0 or h < 0:
                self.result.add_skip(e.id, "直线 bbox 尺寸为负（w=%d, h=%d）"
                                     % (w, h))
                return
        elif w <= 0 or h <= 0:
            self.result.add_skip(e.id, "bbox 尺寸非正（w=%d, h=%d）" % (w, h))
            return

        try:
            shape = self._dispatch(slide, e, x, y, w, h)
        except Exception as ex:  # noqa: BLE001
            self.result.add_skip(e.id, "渲染异常 %s: %s"
                                 % (type(ex).__name__, ex))
            return

        if shape is None:
            return   # 容器类本身不产出 shape，已在 _dispatch 里记 skip

        # 统一设 name（供 verify 登记表匹配）
        if e.name:
            try:
                shape.name = e.name
            except Exception:  # noqa: BLE001
                pass
        self._elements[e.id] = shape
        self.result.rendered.append(e.id)

    def _dispatch(self, slide, e, x, y, w, h):
        """按 type 分派到具体渲染方式。"""
        import ppt_styles as ps
        from pptx.util import Emu

        t = e.type

        # ---- 容器：不产出 shape，只登记 ----
        if t in ("group", "composite"):
            self.result.add_skip(e.id, "容器类元素不直接产出 shape"
                                       "（其子元素单独渲染）")
            return None

        # ---- 文本 ----
        if t in ("text", "rich_text"):
            from pptx.enum.text import PP_ALIGN
            align = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
                     "right": PP_ALIGN.RIGHT,
                     "justify": PP_ALIGN.JUSTIFY}.get(
                         (e.align or "left").lower(), PP_ALIGN.LEFT)
            color = _hex_to_rgb(e.font_color) if e.font_color else ps.BLACK
            # ★ 返工 R1-4（DeepSeek 审查 P2-10）：文本测量回灌渲染
            #   原实现「测了不用」—— core.textmeasure 只被 verify 调，渲染不用，
            #   阶段3「排版引擎」名不副实。现在渲染时用测量结果：
            #     1. 溢出预警（不等 verify 的 L8，构建期就报）
            #     2. autofit=True 时按实测高度撑高文本框
            #   ⚠️ 默认不改尺寸 —— 模型化要求坐标保真（≤1 EMU）。
            h_used = self._apply_text_measure(e, x, y, w, h)
            shape = ps.render_textbox(
                slide, _u.emu_to_inch(x), _u.emu_to_inch(y),
                _u.emu_to_inch(w), _u.emu_to_inch(h_used),
                e.content or "", font_size=e.font_size_pt or 12,
                color=color, bold=bool(e.bold), align=align,
                # ★ 字体名（2026-12-14）：由 vision.fontmatch 识别后写入
                #   Schema；不传则组件用默认 Microsoft YaHei。
                font_name=getattr(e, "font_name", None),
                line_spacing=(e.line_spacing or 1.20))
            # ★ B-0a：按原件还原排版属性（margin / anchor）
            #   组件默认 margin=0.04in 会吃掉窄框宽度导致折行
            self._apply_text_frame_props(shape, e)
            # ★ B-0a（复审 P1-N）：多字号按 run 重写
            if e.rich_runs:
                self._write_rich_runs(shape, e)
            return shape

        # ---- 矩形 / 圆角矩形（可能带文字）----
        if t in ("rect", "round_rect"):
            fill = _hex_to_rgb(e.fill) if e.fill else ps.WHITE
            line = _hex_to_rgb(e.line) if e.line else None
            rad = e.radius_emu if t == "round_rect" else None
            if t == "round_rect" and rad is None:
                rad = ps.RAD_CARD
            shape = ps._add_rect(
                slide, _u.emu_to_inch(x), _u.emu_to_inch(y),
                _u.emu_to_inch(w), _u.emu_to_inch(h),
                fill=fill, line=line,
                rad=(rad / 914400.0 if rad else None),
                lw=(e.line_width_pt or ps.LW_BASE),
                name=e.name)
            # ★ 返工 R1-2（DeepSeek 审查 P1-1）：色块带文字时必须写进形状
            #   原实现只画底板，文字丢失 → 白字红底变白字白底，渲染不可见。
            if e.content:
                self._write_text_into_shape(shape, e)
                # ★ B-0a：色块里的多字号同样按 run 还原
                if e.rich_runs:
                    self._write_rich_runs(shape, e)
            return shape

        # ---- 圆（可能带文字）----
        if t == "circle":
            fill = _hex_to_rgb(e.fill) if e.fill else None
            line = _hex_to_rgb(e.line) if e.line else None
            r = min(w, h) / 2.0
            shape = ps._add_oval(
                slide, _u.emu_to_inch(x + w / 2), _u.emu_to_inch(y + h / 2),
                _u.emu_to_inch(r), fill=fill, line=line,
                lw=(e.line_width_pt or ps.LW_BASE), name=e.name)
            if e.content:
                self._write_text_into_shape(shape, e)
            return shape

        # ---- 直线 ----
        if t == "line":
            from pptx.util import Emu
            from pptx.enum.shapes import MSO_CONNECTOR
            conn = slide.shapes.add_connector(
                MSO_CONNECTOR.STRAIGHT,
                Emu(x), Emu(y), Emu(x + w), Emu(y + h))
            if e.line:
                conn.line.color.rgb = _hex_to_rgb(e.line)
            if e.line_width_pt:
                from pptx.util import Pt
                conn.line.width = Pt(e.line_width_pt)
            if e.name:
                conn.name = e.name
            return conn

        # ---- 箭头 ----
        if t == "arrow":
            color = _hex_to_rgb(e.fill) if e.fill else ps.LIGHT_RED
            shape = ps.CHAIN_ARROW(
                slide, _u.emu_to_inch(x), _u.emu_to_inch(y),
                _u.emu_to_inch(w), _u.emu_to_inch(h), color=color)
            return shape

        # ---- 图片（★ B-1：保比例，logo 不得变形）----
        if t == "picture":
            if not e.image_path:
                self.result.add_skip(e.id, "type=picture 但无 image_path")
                return None
            w_use, h_use, note = self._fit_picture_ratio(e, w, h)
            shape = ps._add_picture(
                slide, e.image_path, _u.emu_to_inch(x), _u.emu_to_inch(y),
                w=_u.emu_to_inch(w_use), h=_u.emu_to_inch(h_use), name=e.name)
            if note:
                self.result.add_warning(e.id, note)
            return shape

        # ---- 表格 ----
        if t == "table":
            # Schema 的 table_style → 组件的 style 契约（单位换算）
            style = _table_style_for_component(e)
            ncol = len(e.table_data[0]) if e.table_data else 0
            nrow = len(e.table_data) if e.table_data else 0

            # ★ B-1：列宽 / 行高走组件 API（不再绕过组件直接设 table）
            if e.table_col_widths_emu:
                if len(e.table_col_widths_emu) == ncol:
                    style = dict(style or {})
                    style["col_widths"] = [_u.emu_to_inch(v)
                                           for v in e.table_col_widths_emu]
                else:
                    self.result.add_warning(
                        e.id, "table_col_widths_emu 数量 %d 与列数 %d 不一致，"
                              "已忽略" % (len(e.table_col_widths_emu), ncol))
            if e.table_row_heights_emu:
                if len(e.table_row_heights_emu) == nrow:
                    style = dict(style or {})
                    style["row_heights"] = [_u.emu_to_inch(v)
                                            for v in e.table_row_heights_emu]
                else:
                    self.result.add_warning(
                        e.id, "table_row_heights_emu 数量 %d 与行数 %d 不一致，"
                              "已忽略" % (len(e.table_row_heights_emu), nrow))

            shape = ps.render_native_table(
                slide, _u.emu_to_inch(x), _u.emu_to_inch(y),
                _u.emu_to_inch(w), _u.emu_to_inch(h),
                e.table_data or [[""]], style=style)
            return shape

        # ---- 图表 ----
        if t == "chart":
            self.result.add_skip(
                e.id, "type=chart 需手绘组件（bar_* 命名域），"
                      "Schema 层暂不自动生成 —— 请用 composite + rect 拼装")
            return None

        self.result.add_skip(e.id, "未知元素类型 %r" % t)
        return None

    # ---- 图片保比例 ----
    def _fit_picture_ratio(self, e, w, h):
        """按原图比例修正 bbox，避免 logo / 品牌资产被拉伸变形。

        ★ B-1（2026-12-13 · docs/11 品牌资产规范）新增。

        根因：``_add_picture`` 同时传 w 和 h 会**强制拉伸**，不保原图比例。
        实测：4:1 的 logo 贴进 1:1 的 bbox → 实际比例变成 1.00，品牌变形。

        策略
        ----
        - 读原图真实尺寸，算原图比例
        - 偏差 ≤ 5%（``ASPECT_TOLERANCE``）：保持 bbox（微小差异不值得位移）
        - 偏差 > 5%：**宽度为准**，高度按原图比例重算，并记 warning

        Returns:
            (w_use, h_use, note) —— 实际使用的宽高（EMU）+ 说明
        """
        ASPECT_TOLERANCE = 0.05
        try:
            from PIL import Image
            im = Image.open(e.image_path)
            iw, ih = im.size
        except Exception as ex:  # noqa: BLE001
            # 读不到原图尺寸 → 不猜，按 bbox 原样贴
            return w, h, None

        if iw <= 0 or ih <= 0 or w <= 0 or h <= 0:
            return w, h, None

        src_aspect = iw / ih
        box_aspect = w / h
        dev = abs(src_aspect - box_aspect) / src_aspect

        if dev <= ASPECT_TOLERANCE:
            return w, h, None

        # 宽度为准，高度按原图比例重算
        h_use = _u.round_emu(w / src_aspect)
        note = ("图片宽高比被修正：原图 %.3f vs bbox %.3f（偏差 %.1f%% > %.0f%%）"
                " —— 宽度保持 %d EMU，高度按原图比例改为 %d EMU"
                "（避免品牌资产拉伸变形）"
                % (src_aspect, box_aspect, dev * 100,
                   ASPECT_TOLERANCE * 100, w, h_use))
        self.result.stats["pictures_ratio_fixed"] = \
            self.result.stats.get("pictures_ratio_fixed", 0) + 1
        return w, h_use, note

    # ---- 文本测量回灌 ----
    def _apply_text_measure(self, e, x, y, w, h):
        """用 ``core.textmeasure`` 测量文本，回灌到渲染。

        ★ 返工 R1-4（DeepSeek 审查 P2-10）新增。

        行为
        ----
        1. **溢出预警**：实测需要高度 > 框高 → 记 warning（不等 verify L8）
        2. **autofit**（可选）：``self.autofit=True`` 时按实测高度撑高文本框

        ⚠️ 默认不改尺寸 —— 模型化要求坐标保真（实测 ≤1 EMU）。
        擅自改尺寸会让「重建结构等价」失效。

        Returns:
            int —— 实际使用的高度（EMU）
        """
        if not e.content:
            return h
        try:
            from core import textmeasure as _tm
        except ImportError:
            return h

        try:
            r = _tm.check_overflow(
                e.content, w, h, e.font_size_pt or 12,
                font_name="Microsoft YaHei", line_spacing=1.0, margin_emu=0)
        except Exception:  # noqa: BLE001
            return h

        if not r["measurable"]:
            # 测量不可用（字体回退等）→ 不猜，不改尺寸
            return h

        if r["overflow"]:
            self.result.add_warning(
                e.id,
                "[文本测量] 文本溢出：%s —— %s"
                % (r["reason"],
                   "已按 autofit 撑高" if self.autofit
                   else "未改尺寸（保坐标保真），由 verify L8 复核"))
            if self.autofit:
                return _u.round_emu(r["needed_height_emu"])

        self.result.stats["text_measured"] = \
            self.result.stats.get("text_measured", 0) + 1
        return h

    # ---- 文本框排版属性还原 ----
    def _apply_text_frame_props(self, shape, e):
        """按 Schema 还原文本框 margin / anchor。

        ★ B-0a 延伸（2026-12-13）新增。

        根因：``ppt_styles.render_textbox`` 强制
        ``margin_left = margin_right = Inches(0.04)``，
        而原件实测 margin 全为 0 —— 窄框（如 0.487 in 宽的 `+8.7GB`）
        被吃掉 0.08 in 就折成两行。

        Args:
            shape: 已创建的文本框
            e: Element（读 margin_emu / vertical_anchor）
        """
        from pptx.util import Emu
        from pptx.enum.text import MSO_ANCHOR

        try:
            tf = shape.text_frame
            if e.margin_emu:
                tf.margin_left = Emu(int(e.margin_emu.get("left", 0)))
                tf.margin_right = Emu(int(e.margin_emu.get("right", 0)))
                tf.margin_top = Emu(int(e.margin_emu.get("top", 0)))
                tf.margin_bottom = Emu(int(e.margin_emu.get("bottom", 0)))
            if e.vertical_anchor:
                tf.vertical_anchor = {
                    "top": MSO_ANCHOR.TOP,
                    "middle": MSO_ANCHOR.MIDDLE,
                    "bottom": MSO_ANCHOR.BOTTOM,
                }.get(e.vertical_anchor, MSO_ANCHOR.TOP)
        except Exception as ex:  # noqa: BLE001
            self.result.add_warning(
                e.id, "排版属性还原失败：%s: %s" % (type(ex).__name__, ex))

    # ---- 多字号 run 还原 ----
    def _write_rich_runs(self, shape, e):
        """按 ``rich_runs`` 逐 run 写入，保留字号层级。

        ★ B-0a（2026-12-13 · 复审 P1-N）新增。

        原实现只发一个 ``font_size``，多字号被压平成 ``max(sizes)`` ——
        实测 G02 的「China Mobile」(9pt) 被撑成 13pt → 折三行压住图形。

        实现要点：
          - 保留原段落结构（``\n`` 拆段）
          - 每个 run 用自己的 size_pt / bold / color
          - run 属性缺失时回退元素级属性（不伪造）
        """
        import ppt_styles as ps
        from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
        from pptx.util import Inches

        try:
            tf = shape.text_frame
            tf.clear()
            tf.word_wrap = True
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf.margin_left = tf.margin_right = Inches(ps.TEXT_MARGIN_IN)
            tf.margin_top = tf.margin_bottom = 0
            # ★ B-0a 延伸：先按原件还原排版属性，再写 runs
            self._apply_text_frame_props(shape, e)

            align = {
                "left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
                "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY,
            }.get((e.align or "left").lower(), PP_ALIGN.LEFT)

            # 按 \n 拆段（run.text 里可能含换行）
            paragraphs = [[]]
            for run in (e.rich_runs or []):
                parts = (run.get("text") or "").split("\n")
                for i, part in enumerate(parts):
                    if i > 0:
                        paragraphs.append([])
                    if part:
                        paragraphs[-1].append(dict(run, text=part))

            for pi, runs in enumerate(paragraphs):
                para = tf.paragraphs[0] if pi == 0 else tf.add_paragraph()
                para.alignment = align
                para.space_before = para.space_after = 0
                para.line_spacing = e.line_spacing or ps.TEXT_LINE_SP
                for run in runs:
                    r = para.add_run()
                    r.text = run.get("text") or ""
                    size = run.get("size_pt") or e.font_size_pt or 12
                    bold = run.get("bold")
                    if bold is None:
                        bold = bool(e.bold)
                    col = run.get("color") or e.font_color
                    color = _hex_to_rgb(col) if col else ps.BLACK
                    ps.setfont(r, size, bold, color,
                               font_name=run.get("font") or getattr(e, "font_name", None))

            self.result.stats["rich_runs_written"] = \
                self.result.stats.get("rich_runs_written", 0) + 1
        except Exception as ex:  # noqa: BLE001
            self.result.add_warning(
                e.id, "rich_runs 写入失败：%s: %s" % (type(ex).__name__, ex))

    # ---- 文本写入形状 ----
    def _write_text_into_shape(self, shape, e):
        """把文字写进已有形状的 text_frame（色块带文字场景）。

        ★ 返工 R1-2（DeepSeek 审查 P1-1）新增。

        对齐方式：默认居中（色块标题条的常见形态），
        ``e.align`` 显式声明时按声明。
        """
        import ppt_styles as ps
        from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
        from pptx.util import Inches

        try:
            tf = shape.text_frame
            tf.clear()
            tf.word_wrap = True
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf.margin_left = tf.margin_right = Inches(ps.TEXT_MARGIN_IN)
            tf.margin_top = tf.margin_bottom = 0
            # ★ B-0a 延伸：按原件还原排版属性
            self._apply_text_frame_props(shape, e)
            p = tf.paragraphs[0]
            p.alignment = {
                "left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER,
                "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY,
            }.get((e.align or "center").lower(), PP_ALIGN.CENTER)
            p.space_before = p.space_after = 0
            p.line_spacing = e.line_spacing or ps.TEXT_LINE_SP
            r = p.add_run()
            r.text = e.content
            color = _hex_to_rgb(e.font_color) if e.font_color else ps.WHITE
            ps.setfont(r, e.font_size_pt or 12, bool(e.bold), color)
        except Exception as ex:  # noqa: BLE001
            self.result.add_warning(
                e.id, "文字写入形状失败：%s: %s" % (type(ex).__name__, ex))

    # ---- 分组 ----
    def _apply_groups(self, slide):
        """把容器声明的 children 打包成 Group。

        ★ 必须用 ``group_elements_xml`` + ``_element`` 列表
          （``group_elements`` 传 shape_id 会丢前导 shape，见 SKILL.md §3.2 Bug 2）
        """
        import ppt_styles as ps

        for e in self.schema.elements:
            if not e.children:
                continue
            elems = []
            for cid in e.children:
                sh = self._elements.get(cid)
                if sh is None:
                    continue
                elems.append(sh._element)
            if len(elems) < 2:
                continue
            gname = e.name or ("Group_%s" % e.id)
            try:
                ps.group_elements_xml(slide, elems, gname)
                self.result.groups.append(gname)
            except Exception as ex:  # noqa: BLE001
                self.result.add_warning(
                    e.id, "分组失败：%s: %s" % (type(ex).__name__, ex))


# ===========================================================================
# 便捷入口
# ===========================================================================
def render_schema(schema, out_path, use_layout=True, validate_first=True,
                  force=False, autofit=False):
    """渲染 PageSchema 到 PPTX。

    Args:
        schema: PageSchema
        out_path: 输出 PPTX 路径
        use_layout: 是否先跑布局引擎
        validate_first: ★ 渲染前跑 Schema 校验，有 ERROR 则拒绝（默认开启）
        force: True 时忽略校验 ERROR 强行渲染

    Returns:
        RenderResult
    """
    return SchemaRenderer(schema, use_layout=use_layout, autofit=autofit).render(
        out_path, validate_first=validate_first, force=force)


def _table_style_for_component(e):
    """Schema 的 table_style → ``render_native_table`` 的 style 契约。

    Schema 存的是十六进制字符串（'1A5B8C'），组件要的是 RGBColor；
    这里做转换。转换失败的项目**丢弃**（让组件走默认），不伪造。

    Returns:
        dict 或 None
    """
    if not e.table_style:
        return None
    out = {}
    color_keys = ("primary_dark", "primary_light",
                  "head_text_color", "body_text_color")
    for k, v in e.table_style.items():
        if v is None:
            continue
        if k in color_keys:
            try:
                out[k] = _hex_to_rgb(v)
            except Exception:  # noqa: BLE001
                continue          # 非法色值丢弃，不伪造
        else:
            out[k] = v
    return out or None


def _hex_to_rgb(hex_str):
    """'D91820' / '#D91820' → RGBColor。"""
    from pptx.dml.color import RGBColor
    s = str(hex_str).lstrip("#").upper()
    if len(s) != 6:
        raise ValueError("非法色值 %r（应为 6 位十六进制）" % hex_str)
    return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


__all__ = ["RenderResult", "SchemaRenderer", "render_schema"]
