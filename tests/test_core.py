# -*- coding: utf-8 -*-
"""V4.0 开发包A · core 层测试。

覆盖：
  - layout：六类布局 / flex 分配 / padding / 溢出警告 / 整数 EMU
  - textmeasure：真实测量 / 断行 / 溢出 / 字体回退 / 字号判定
  - geometry：交集 / 重叠率 / 分母口径 / 越界
  - render：Schema → PPTX 全链路
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas import model as m                    # noqa: E402
from schemas import thresholds as th              # noqa: E402
from core import layout as L                      # noqa: E402
from core import textmeasure as tm                # noqa: E402
from core import geometry as geo                  # noqa: E402
from core import render as R                      # noqa: E402

from helpers import TempDir                       # noqa: E402


def _schema(elements, canvas=None, source=None, relations=None):
    return m.PageSchema(
        canvas=canvas or m.make_canvas("standard_16_9"),
        source=source or m.Source(width_px=1920, height_px=1080),
        elements=elements,
        relations=relations or [],
    )


# ===========================================================================
class TestLayoutAbsolute(unittest.TestCase):
    """absolute / 未声明 layout。"""

    def test_absolute_keeps_bbox(self):
        s = _schema([
            m.make_element("a", "rect", [100, 200, 300, 400]),
        ])
        r = L.solve(s)
        self.assertEqual(r.boxes["a"], [100, 200, 300, 400])

    def test_no_layout_is_absolute(self):
        s = _schema([
            m.make_element("c", "composite", [0, 0, 1000, 1000],
                           children=["a"]),
            m.make_element("a", "rect", [50, 60, 70, 80], parent_id="c"),
        ])
        r = L.solve(s)
        self.assertEqual(r.boxes["a"], [50, 60, 70, 80])

    def test_all_integer_emu(self):
        s = _schema([
            m.make_element("a", "rect", [100.4, 200.6, 300.5, 400.2]),
        ])
        r = L.solve(s)
        for v in r.boxes["a"]:
            self.assertIsInstance(v, int)


# ===========================================================================
class TestLayoutVertical(unittest.TestCase):
    """纵向布局 + flex。"""

    def _card(self, children_spec):
        kids = [c[0] for c in children_spec]
        els = [m.make_element(
            "card", "composite", [0, 0, 3657600, 2743200],
            layout="vertical", gap_emu=109728,
            padding_emu={"left": 146304, "right": 146304,
                         "top": 109728, "bottom": 109728},
            children=kids)]
        for eid, bbox, kw in children_spec:
            els.append(m.make_element(eid, "text", bbox,
                                      parent_id="card", **kw))
        return _schema(els)

    def test_order_follows_children_list(self):
        """★ 顺序由 children 列表决定，不用 (z_index, id) 排序。"""
        s = self._card([
            ("icon", [0, 0, 411480, 411480], {}),
            ("title", [0, 0, 3383280, 256032], {"content": "t",
                                                "font_size_pt": 11}),
            ("desc", [0, 0, 3383280, 1828800], {"content": "d",
                                                "font_size_pt": 9,
                                                "flex": 1}),
        ])
        r = L.solve(s)
        self.assertLess(r.boxes["icon"][1], r.boxes["title"][1])
        self.assertLess(r.boxes["title"][1], r.boxes["desc"][1])
        self.assertEqual(len(r.warnings), 0, r.render())

    def test_order_not_alphabetical(self):
        """★ 反例：desc 字母序在 icon 前，但 children 声明 icon 在前。"""
        s = self._card([
            ("icon", [0, 0, 411480, 411480], {}),
            ("desc", [0, 0, 3383280, 1828800], {"content": "d",
                                                "font_size_pt": 9}),
        ])
        r = L.solve(s)
        self.assertLess(r.boxes["icon"][1], r.boxes["desc"][1],
                        "顺序必须按 children 声明，不是 id 字母序")

    def test_undeclared_child_warns(self):
        """★ 未在 children 声明的子元素必须警告。"""
        els = [
            m.make_element("row", "composite", [0, 0, 5000000, 500000],
                           layout="horizontal", gap_emu=100000,
                           children=["a"]),
            m.make_element("a", "rect", [0, 0, 900000, 400000],
                           parent_id="row"),
            m.make_element("b", "rect", [0, 0, 900000, 400000],
                           parent_id="row"),
        ]
        r = L.solve(_schema(els))
        self.assertTrue(r.warnings)
        self.assertIn("b", r.warnings[0]["message"])

    def test_flex_gets_remaining_space(self):
        s = self._card([
            ("fixed", [0, 0, 3383280, 500000], {}),
            ("flexy", [0, 0, 3383280, 100000], {"flex": 1}),
        ])
        r = L.solve(s)
        self.assertEqual(r.boxes["fixed"][3], 500000)
        self.assertGreater(r.boxes["flexy"][3], 500000)

    def test_padding_applied(self):
        s = self._card([("a", [0, 0, 1000, 1000], {})])
        r = L.solve(s)
        # 左内边距 146304
        self.assertEqual(r.boxes["a"][0], 146304)

    def test_min_height_clamped(self):
        s = self._card([
            ("a", [0, 0, 1000, 100], {"min_height_emu": 500000}),
        ])
        r = L.solve(s)
        self.assertEqual(r.boxes["a"][3], 500000)

    def test_gap_applied(self):
        s = self._card([
            ("a", [0, 0, 1000, 1000], {}),
            ("b", [0, 0, 1000, 1000], {}),
        ])
        r = L.solve(s)
        gap = r.boxes["b"][1] - (r.boxes["a"][1] + r.boxes["a"][3])
        self.assertEqual(gap, 109728)


# ===========================================================================
class TestLayoutHorizontal(unittest.TestCase):
    """横向布局。"""

    def test_horizontal_order(self):
        els = [
            m.make_element("row", "composite", [0, 0, 5000000, 500000],
                           layout="horizontal", gap_emu=100000,
                           children=["a", "b", "c"]),
        ] + [m.make_element(x, "rect", [0, 0, 900000, 400000],
                            parent_id="row") for x in "abc"]
        r = L.solve(_schema(els))
        self.assertLess(r.boxes["a"][0], r.boxes["b"][0])
        self.assertLess(r.boxes["b"][0], r.boxes["c"][0])

    def test_space_shortage_warns(self):
        """★ 空间不足必须警告（不静默压缩）。"""
        els = [
            m.make_element("row", "composite", [0, 0, 1000000, 500000],
                           layout="horizontal", gap_emu=100000,
                           children=["a", "b", "c"]),
        ] + [m.make_element(x, "rect", [0, 0, 900000, 400000],
                            parent_id="row") for x in "abc"]
        r = L.solve(_schema(els))
        self.assertTrue(r.warnings)
        self.assertIn("空间不足", r.warnings[0]["message"])

    def test_flow_records_links(self):
        els = [
            m.make_element("flow", "composite", [0, 0, 5000000, 500000],
                           layout="flow", gap_emu=100000,
                           children=["a", "b"]),
            m.make_element("a", "rect", [0, 0, 900000, 400000],
                           parent_id="flow"),
            m.make_element("b", "rect", [0, 0, 900000, 400000],
                           parent_id="flow"),
        ]
        r = L.solve(_schema(els))
        self.assertIn("flow_links", r.stats)
        self.assertEqual(r.stats["flow_links"][0]["gap_emu"], 100000)


# ===========================================================================
class TestLayoutGrid(unittest.TestCase):
    """网格布局。"""

    def _grid(self, n, cols=None):
        kids = ["c%d" % i for i in range(n)]
        extra = {"cols": cols} if cols else {}
        els = [m.make_element("g", "composite",
                              [457200, 457200, 11277600, 5486400],
                              layout="grid", gap_emu=182880,
                              extra=extra, children=kids)]
        els += [m.make_element(k, "rect", [0, 0, 100, 100], parent_id="g")
                for k in kids]
        return _schema(els)

    def test_explicit_cols(self):
        r = L.solve(self._grid(6, cols=3))
        self.assertEqual(r.stats["grids"][0]["cols"], 3)
        self.assertEqual(r.stats["grids"][0]["rows"], 2)
        self.assertEqual(len(r.warnings), 0)

    def test_missing_cols_warns(self):
        """★ 未声明 cols 必须警告（自动推断不可复现）。"""
        r = L.solve(self._grid(6))
        self.assertTrue(r.warnings)
        self.assertIn("cols", r.warnings[0]["message"])

    def test_cells_same_row_share_y(self):
        r = L.solve(self._grid(6, cols=3))
        self.assertEqual(r.boxes["c0"][1], r.boxes["c1"][1])
        self.assertEqual(r.boxes["c1"][1], r.boxes["c2"][1])
        self.assertNotEqual(r.boxes["c0"][1], r.boxes["c3"][1])

    def test_all_int(self):
        r = L.solve(self._grid(6, cols=3))
        for b in r.boxes.values():
            for v in b:
                self.assertIsInstance(v, int)

    def test_cells_within_container(self):
        r = L.solve(self._grid(6, cols=3))
        g = r.boxes["g"]
        for i in range(6):
            b = r.boxes["c%d" % i]
            self.assertGreaterEqual(b[0], g[0])
            self.assertLessEqual(b[0] + b[2], g[0] + g[2])


# ===========================================================================
class TestLayoutStack(unittest.TestCase):
    """层叠布局。"""

    def test_all_share_content_box(self):
        els = [
            m.make_element("st", "composite", [0, 0, 1000000, 1000000],
                           layout="stack",
                           padding_emu={"left": 100, "right": 100,
                                        "top": 100, "bottom": 100},
                           children=["a", "b"]),
            m.make_element("a", "rect", [0, 0, 10, 10], parent_id="st"),
            m.make_element("b", "rect", [0, 0, 10, 10], parent_id="st"),
        ]
        r = L.solve(_schema(els))
        self.assertEqual(r.boxes["a"], r.boxes["b"])
        self.assertEqual(r.boxes["a"][0], 100)


# ===========================================================================
class TestLayoutResult(unittest.TestCase):
    """结果模型 + 越界。"""

    def test_overflow_detected(self):
        s = _schema([m.make_element("a", "rect",
                                    [12000000, 0, 1000000, 100])])
        r = L.solve(s)
        self.assertIn("a", r.overflow)

    def test_stats(self):
        s = _schema([m.make_element("a", "rect", [0, 0, 100, 100])])
        r = L.solve(s)
        self.assertEqual(r.stats["elements"], 1)

    def test_render_readable(self):
        s = _schema([m.make_element("a", "rect", [0, 0, 100, 100])])
        txt = L.solve(s).render()
        self.assertIn("a", txt)

    def test_apply_to_schema(self):
        s = _schema([m.make_element("a", "rect", [0, 0, 100, 100])])
        r = L.solve(s)
        L.apply_to_schema(s, r)
        self.assertEqual(s.elements[0].bbox_emu, [0, 0, 100, 100])

    def test_unknown_layout_warns(self):
        els = [
            m.make_element("c", "composite", [0, 0, 1000, 1000],
                           layout="diagonal", children=["a", "b"]),
            m.make_element("a", "rect", [0, 0, 10, 10], parent_id="c"),
            m.make_element("b", "rect", [20, 0, 10, 10], parent_id="c"),
        ]
        r = L.solve(_schema(els))
        self.assertTrue(any("未知布局" in w["message"] for w in r.warnings))

    def test_nested_container(self):
        """嵌套容器递归求解。"""
        els = [
            m.make_element("outer", "composite", [0, 0, 5000000, 5000000],
                           layout="vertical", gap_emu=0,
                           children=["inner"]),
            m.make_element("inner", "composite", [0, 0, 5000000, 2000000],
                           parent_id="outer", layout="horizontal",
                           gap_emu=0, children=["leaf"]),
            m.make_element("leaf", "rect", [0, 0, 1000000, 1000000],
                           parent_id="inner"),
        ]
        r = L.solve(_schema(els))
        self.assertIn("leaf", r.boxes)
        self.assertTrue(all(isinstance(v, int) for v in r.boxes["leaf"]))


# ===========================================================================
class TestTextMeasureBasic(unittest.TestCase):
    """文本测量基础。"""

    def test_capability(self):
        cap = tm.capability_report()
        self.assertTrue(cap["pil_available"])
        self.assertTrue(cap["measurable"], cap)

    def test_measure_line(self):
        m_ = tm.measure_line("客户特写", 9, "Microsoft YaHei")
        self.assertTrue(m_.measurable)
        self.assertGreater(m_.width_emu, 0)
        self.assertGreater(m_.height_emu, 0)
        self.assertEqual(m_.line_count, 1)
        self.assertFalse(m_.fallback_used)

    def test_longer_text_wider(self):
        a = tm.measure_line("客户", 9)
        b = tm.measure_line("客户特写测试", 9)
        self.assertGreater(b.width_emu, a.width_emu)

    def test_bigger_font_wider(self):
        a = tm.measure_line("客户特写", 9)
        b = tm.measure_line("客户特写", 18)
        self.assertGreater(b.width_emu, a.width_emu)

    def test_exact_font_no_fallback(self):
        for name in ("Microsoft YaHei", "SimHei", "SimSun"):
            m_ = tm.measure_line("测试", 10, name)
            self.assertFalse(m_.fallback_used, name)
            self.assertEqual(m_.font_name, name)

    def test_missing_font_marked_fallback(self):
        """★ 不存在的字体必须标记 fallback，不得静默冒充。"""
        m_ = tm.measure_line("测试", 10, "不存在的字体XYZ")
        self.assertTrue(m_.measurable)
        self.assertTrue(m_.fallback_used)
        self.assertNotEqual(m_.font_name, "不存在的字体XYZ")

    def test_latin_text(self):
        m_ = tm.measure_line("Hello World", 12)
        self.assertTrue(m_.measurable)
        self.assertGreater(m_.width_emu, 0)

    def test_empty_text(self):
        m_ = tm.measure_line("", 10)
        self.assertTrue(m_.measurable)
        self.assertEqual(m_.width_emu, 0)


# ===========================================================================
class TestTextMeasureWrap(unittest.TestCase):
    """真实断行。"""

    TEXT = "资源盘点及市场洞察是商企客户经理的第一项关键能力，需要建立完整的客户台账。"

    def test_narrower_box_more_lines(self):
        a = tm.wrap_text(self.TEXT, 3657600, 9)
        b = tm.wrap_text(self.TEXT, 914400, 9)
        self.assertGreater(b.line_count, a.line_count)

    def test_lines_cover_all_text(self):
        m_ = tm.wrap_text(self.TEXT, 1828800, 9)
        self.assertEqual("".join(m_.lines).replace(" ", ""),
                         self.TEXT.replace(" ", ""))

    def test_hard_newline_respected(self):
        m_ = tm.wrap_text("第一行\n第二行", 3657600, 9)
        self.assertEqual(m_.line_count, 2)

    def test_latin_word_not_split(self):
        """★ 拉丁词不拆（按空格断）。"""
        m_ = tm.wrap_text("Hello World Foo Bar", 914400, 12)
        for ln in m_.lines:
            for word in ("Hello", "World", "Foo", "Bar"):
                if word in ln:
                    self.assertIn(word, ln)

    def test_cjk_can_break_anywhere(self):
        m_ = tm.wrap_text("客户特写测试文字", 457200, 9)
        self.assertGreater(m_.line_count, 1)

    def test_block_height_scales_with_lines(self):
        a = tm.wrap_text(self.TEXT, 3657600, 9)
        b = tm.wrap_text(self.TEXT, 914400, 9)
        self.assertGreater(b.block_height_emu, a.block_height_emu)

    def test_zero_width_not_measurable(self):
        m_ = tm.wrap_text("x", 0, 9)
        self.assertFalse(m_.measurable)

    def test_all_lines_fit_box(self):
        """每行宽度不应超框（除非单字超框）。"""
        w = 1828800
        m_ = tm.wrap_text(self.TEXT, w, 9)
        for ln in m_.lines:
            lm = tm.measure_line(ln, 9)
            if len(ln) > 1:
                self.assertLessEqual(lm.width_emu, w * 1.02,
                                     "行 %r 超框" % ln)


# ===========================================================================
class TestTextMeasureOverflow(unittest.TestCase):
    """溢出判定。"""

    TEXT = "资源盘点及市场洞察是商企客户经理的第一项关键能力，需要建立完整的客户台账。"

    def test_overflow_detected(self):
        r = tm.check_overflow(self.TEXT, 1828800, 274320, 9)
        self.assertTrue(r["measurable"])
        self.assertTrue(r["overflow"])

    def test_no_overflow_big_box(self):
        r = tm.check_overflow(self.TEXT, 1828800, 1828800, 9)
        self.assertTrue(r["measurable"])
        self.assertFalse(r["overflow"])

    def test_fallback_not_measurable_by_default(self):
        """★ 回退字体默认不可用于判定。"""
        r = tm.check_overflow("x", 1000000, 1000000, 9,
                              font_name="不存在的字体XYZ")
        self.assertFalse(r["measurable"])
        self.assertFalse(r["overflow"], "不可判定时不得报溢出")
        self.assertTrue(r["fallback_used"])

    def test_fallback_allowed_explicitly(self):
        r = tm.check_overflow("x", 1000000, 1000000, 9,
                              font_name="不存在的字体XYZ",
                              allow_fallback=True)
        self.assertTrue(r["measurable"])

    def test_zero_area_not_measurable(self):
        r = tm.check_overflow("x", 100, 100, 9, margin_emu=100000)
        self.assertFalse(r["measurable"])
        self.assertFalse(r["overflow"])

    def test_margin_reduces_available(self):
        a = tm.check_overflow(self.TEXT, 1828800, 1828800, 9, margin_emu=0)
        b = tm.check_overflow(self.TEXT, 1828800, 1828800, 9,
                              margin_emu=400000)
        self.assertGreater(a["available_height_emu"],
                           b["available_height_emu"])

    def test_line_spacing_increases_need(self):
        a = tm.check_overflow(self.TEXT, 1828800, 1828800, 9, line_spacing=1.0)
        b = tm.check_overflow(self.TEXT, 1828800, 1828800, 9, line_spacing=2.0)
        self.assertGreater(b["needed_height_emu"], a["needed_height_emu"])


# ===========================================================================
class TestFontSizeVerdict(unittest.TestCase):
    """字号判定（阈值 PENDING）。"""

    def test_below_fail(self):
        v_, _ = tm.font_size_verdict(6.5)
        self.assertEqual(v_, "FAIL")

    def test_between_warn(self):
        for pt in (7.0, 7.5):
            v_, _ = tm.font_size_verdict(pt)
            self.assertEqual(v_, "WARN", pt)

    def test_ok(self):
        for pt in (8.0, 11, 22):
            v_, _ = tm.font_size_verdict(pt)
            self.assertEqual(v_, "OK", pt)

    def test_non_numeric(self):
        v_, _ = tm.font_size_verdict("abc")
        self.assertEqual(v_, "OK")

    def test_thresholds_from_config(self):
        """阈值必须来自 thresholds，不得硬编码。"""
        self.assertEqual(tm.font_size_verdict(th.FONT_SIZE_FAIL_PT - 0.1)[0],
                         "FAIL")
        self.assertEqual(tm.font_size_verdict(th.FONT_SIZE_FAIL_PT)[0], "WARN")


# ===========================================================================
class TestGeometry(unittest.TestCase):
    """几何计算。"""

    def test_intersection_none(self):
        self.assertEqual(geo.intersection([0, 0, 10, 10], [20, 0, 10, 10]), 0)

    def test_intersection_full(self):
        self.assertEqual(geo.intersection([0, 0, 10, 10], [0, 0, 10, 10]), 100)

    def test_intersection_partial(self):
        self.assertEqual(geo.intersection([0, 0, 10, 10], [5, 0, 10, 10]), 50)

    def test_area(self):
        self.assertEqual(geo.area([0, 0, 10, 20]), 200)

    def test_union_area(self):
        self.assertEqual(geo.union_area([0, 0, 10, 10], [5, 0, 10, 10]),
                         100 + 100 - 50)

    def test_overlap_ratio_min_area(self):
        """★ 小压大（案例 C 型）→ min_area 口径 100%。"""
        a = [0, 0, 3657600, 1828800]
        b = [3000000, 0, 457200, 274320]
        self.assertEqual(geo.overlap_ratio(a, b, "min_area"), 1.0)

    def test_overlap_ratio_equal_size(self):
        """★ 等大错位 → min_area 口径不敏感（实测 18%）。"""
        a = [457200, 457200, 3657600, 1828800]
        b = [3457200, 457200, 3657600, 1828800]
        r = geo.overlap_ratio(a, b, "min_area")
        self.assertAlmostEqual(r, 0.18, places=2)

    def test_overlap_ratio_denominators_differ(self):
        """不同分母口径结果不同（必须显式选）。"""
        a = [0, 0, 1000000, 1000000]
        b = [500000, 0, 1000000, 1000000]
        mn = geo.overlap_ratio(a, b, "min_area")
        un = geo.overlap_ratio(a, b, "union")
        self.assertNotAlmostEqual(mn, un)

    def test_overlap_ratio_no_overlap(self):
        self.assertEqual(geo.overlap_ratio([0, 0, 10, 10],
                                           [20, 0, 10, 10]), 0.0)

    def test_overlap_emu_inch(self):
        w, h = geo.overlap_emu_inch([0, 0, 914400, 914400],
                                    [457200, 0, 914400, 914400])
        self.assertAlmostEqual(w, 0.5, places=3)
        self.assertAlmostEqual(h, 1.0, places=3)

    def test_is_overlapping_threshold(self):
        a = [0, 0, 1000000, 1000000]
        b = [500000, 0, 1000000, 1000000]
        self.assertTrue(geo.is_overlapping(a, b))
        self.assertFalse(geo.is_overlapping(a, b, threshold=0.9))

    def test_out_of_canvas(self):
        self.assertIsNone(geo.out_of_canvas([0, 0, 100, 100], 1000, 1000))
        out = geo.out_of_canvas([-10, 0, 100, 100], 1000, 1000)
        self.assertTrue(any("left" in o for o in out))

    def test_text_content_box(self):
        b = geo.text_content_box([0, 0, 1000, 1000], 100, 100, 100, 100)
        self.assertEqual(b, [100, 100, 800, 800])

    def test_text_content_box_too_small(self):
        self.assertIsNone(geo.text_content_box([0, 0, 100, 100],
                                               100, 100, 100, 100))


# ===========================================================================
class TestRender(unittest.TestCase):
    """Schema → PPTX 渲染。"""

    def _simple(self):
        return _schema([
            m.make_element("title", "text", [457200, 274320, 11277600, 548640],
                           content="标题文字", font_size_pt=22, bold=True,
                           font_color="9B0A10"),
            m.make_element("box", "round_rect", [457200, 1005840, 3657600,
                                                 1828800],
                           fill="FFFFFF", line="D91820", radius_emu=91440),
        ])

    def test_render_ok(self):
        with TempDir() as td:
            out = td / "o.pptx"
            r = R.render_schema(self._simple(), out, use_layout=False)
            self.assertTrue(r.ok, r.render())
            self.assertTrue(out.exists())

    def test_render_canvas_size(self):
        from pptx import Presentation
        with TempDir() as td:
            out = td / "o.pptx"
            R.render_schema(self._simple(), out, use_layout=False)
            prs = Presentation(str(out))
            self.assertEqual(prs.slide_width, 12192000)
            self.assertEqual(prs.slide_height, 6858000)

    def test_render_all_types(self):
        els = [
            m.make_element("t", "text", [0, 0, 1000000, 500000],
                           content="文字", font_size_pt=12),
            m.make_element("r", "rect", [0, 600000, 1000000, 500000],
                           fill="FFFFFF"),
            m.make_element("rr", "round_rect", [0, 1200000, 1000000, 500000],
                           fill="FFFFFF", radius_emu=91440),
            m.make_element("c", "circle", [0, 1800000, 500000, 500000],
                           fill="D91820"),
            m.make_element("ln", "line", [0, 2400000, 1000000, 0],
                           line="D91820"),
            m.make_element("ar", "arrow", [0, 2600000, 500000, 200000],
                           fill="F2B8B8"),
            m.make_element("tb", "table", [0, 3000000, 3000000, 1000000],
                           table_data=[["a", "b"], ["1", "2"]]),
        ]
        with TempDir() as td:
            out = td / "o.pptx"
            r = R.render_schema(_schema(els), out, use_layout=False)
            self.assertEqual(len(r.skipped), 0, r.render())
            self.assertEqual(len(r.rendered), len(els))

    def test_container_not_rendered(self):
        els = [
            m.make_element("c", "composite", [0, 0, 1000000, 1000000],
                           layout="vertical", children=["a"]),
            m.make_element("a", "text", [0, 0, 500000, 200000],
                           parent_id="c", content="x", font_size_pt=12),
        ]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx")
            self.assertIn("c", [s["element"] for s in r.skipped])

    def test_container_groups_children(self):
        els = [
            m.make_element("c", "composite", [0, 0, 2000000, 1000000],
                           layout="horizontal", gap_emu=0,
                           children=["a", "b"]),
            m.make_element("a", "rect", [0, 0, 500000, 500000],
                           parent_id="c", fill="FFFFFF"),
            m.make_element("b", "rect", [0, 0, 500000, 500000],
                           parent_id="c", fill="FFFFFF"),
        ]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx")
            self.assertEqual(len(r.groups), 1, r.render())

    def test_shape_name_set(self):
        from pptx import Presentation
        with TempDir() as td:
            out = td / "o.pptx"
            R.render_schema(_schema([
                m.make_element("a", "rect", [0, 0, 1000, 1000],
                               fill="FFFFFF", name="FILL_HEADER"),
            ]), out, use_layout=False)
            prs = Presentation(str(out))
            names = [s.name for s in prs.slides[0].shapes]
            self.assertIn("FILL_HEADER", names)

    def test_unknown_type_skipped(self):
        els = [m.make_element("a", "chart", [0, 0, 1000000, 1000000])]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx",
                                use_layout=False)
            self.assertTrue(r.skipped)

    def test_picture_without_path_blocked_by_gate(self):
        """★ R1-1：picture 无 image_path 是 Schema ERROR → 门禁直接拒绝渲染。

        原实现不校验，缺 image_path 的元素走到 _dispatch 才 skip。
        现在门禁在渲染前就拦住（更早失败更好）。
        """
        els = [m.make_element("a", "picture", [0, 0, 1000000, 1000000])]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx",
                                use_layout=False)
            self.assertFalse(r.ok, "缺 image_path 必须被门禁拒")
            self.assertFalse((td / "o.pptx").exists())
            self.assertTrue(any("image_path" in w["message"]
                                for w in r.warnings), r.warnings)

    def test_picture_without_path_skipped_when_forced(self):
        """force=True 时走到 _dispatch，记 skip。"""
        els = [m.make_element("a", "picture", [0, 0, 1000000, 1000000])]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx",
                                use_layout=False, force=True)
            self.assertTrue(r.skipped, r.render())

    def test_table_style_passed(self):
        """★ table_style 必须传给组件（G03 表头蓝色）。"""
        from pptx import Presentation
        els = [m.make_element(
            "tb", "table", [0, 0, 3000000, 1000000],
            table_data=[["h1", "h2"], ["a", "b"]],
            table_style={"primary_dark": "1A5B8C"})]
        with TempDir() as td:
            out = td / "o.pptx"
            R.render_schema(_schema(els), out, use_layout=False)
            prs = Presentation(str(out))
            for sh in prs.slides[0].shapes:
                if getattr(sh, "has_table", False):
                    c = sh.table.cell(0, 0)
                    self.assertEqual(str(c.fill.fore_color.rgb), "1A5B8C")
                    return
            self.fail("未找到表格")

    def test_table_row_heights_applied(self):
        from pptx import Presentation
        els = [m.make_element(
            "tb", "table", [0, 0, 3000000, 3000000],
            table_data=[["h"], ["a"], ["b"]],
            table_row_heights_emu=[300000, 1000000, 1000000])]
        with TempDir() as td:
            out = td / "o.pptx"
            R.render_schema(_schema(els), out, use_layout=False)
            prs = Presentation(str(out))
            for sh in prs.slides[0].shapes:
                if getattr(sh, "has_table", False):
                    self.assertEqual(sh.table.rows[0].height, 300000)
                    return
            self.fail("未找到表格")

    def test_col_widths_mismatch_warns(self):
        els = [m.make_element(
            "tb", "table", [0, 0, 3000000, 1000000],
            table_data=[["a", "b"]],
            table_col_widths_emu=[100])]
        with TempDir() as td:
            r = R.render_schema(_schema(els), td / "o.pptx",
                                use_layout=False)
            self.assertTrue(any("不一致" in w["message"] for w in r.warnings))

    def test_layout_then_render(self):
        """★ 全链路：Schema → 布局 → 渲染。"""
        els = [
            m.make_element("card", "composite", [457200, 457200, 3657600,
                                                 2743200],
                           layout="vertical", gap_emu=109728,
                           padding_emu={"left": 146304, "right": 146304,
                                        "top": 109728, "bottom": 109728},
                           children=["icon", "title", "desc"]),
            m.make_element("icon", "rect", [0, 0, 411480, 411480],
                           parent_id="card", fill="D91820"),
            m.make_element("title", "text", [0, 0, 3383280, 256032],
                           parent_id="card", content="标题",
                           font_size_pt=11, min_height_emu=256032),
            m.make_element("desc", "text", [0, 0, 3383280, 1828800],
                           parent_id="card", content="正文",
                           font_size_pt=9, flex=1),
        ]
        with TempDir() as td:
            out = td / "o.pptx"
            r = R.render_schema(_schema(els), out, use_layout=True)
            self.assertTrue(r.ok, r.render())
            self.assertEqual(len(r.rendered), 3)

    def test_hex_to_rgb(self):
        from pptx.dml.color import RGBColor
        self.assertEqual(R._hex_to_rgb("D91820"),
                         RGBColor(0xD9, 0x18, 0x20))
        self.assertEqual(R._hex_to_rgb("#D91820"),
                         RGBColor(0xD9, 0x18, 0x20))

    def test_hex_to_rgb_illegal(self):
        with self.assertRaises(ValueError):
            R._hex_to_rgb("XYZ")

    def test_table_style_illegal_color_dropped(self):
        """非法色值丢弃，不伪造。"""
        e = m.make_element("t", "table", [0, 0, 10, 10],
                           table_data=[["a"]],
                           table_style={"primary_dark": "非法值",
                                        "head_font_size": 12})
        out = R._table_style_for_component(e)
        self.assertNotIn("primary_dark", out)
        self.assertEqual(out["head_font_size"], 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
