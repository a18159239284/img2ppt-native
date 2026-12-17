# -*- coding: utf-8 -*-
"""V4.0 开发包A · schemas 层测试。

覆盖：
  - thresholds：待拍板项标记完整性
  - units：取整方向 / EMU 整数铁律 / DPI 显式 / 单位违规检测
  - model：构造 / 序列化往返 / 枚举
  - validator：四类校验（结构性/数值性/几何性/质量性）
  - extract：PPTX → Schema 提取 + 结构等价比对
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas import thresholds as th          # noqa: E402
from schemas import units as u                # noqa: E402
from schemas import model as m                # noqa: E402
from schemas import validator as v            # noqa: E402
from schemas import extract as X              # noqa: E402

from helpers import TempDir, new_prs, white_slide   # noqa: E402


# ===========================================================================
class TestThresholds(unittest.TestCase):
    """阈值配置 —— 待拍板项必须如实标记。"""

    def test_pending_items_marked(self):
        for name, (val, status, src) in th.PENDING_ITEMS.items():
            self.assertEqual(status, th.PENDING,
                             "%s 必须标记 PENDING（不得假装已定）" % name)
            self.assertTrue(src, "%s 必须有来源说明" % name)

    def test_confirmed_items_marked(self):
        for name, (val, status, src) in th.CONFIRMED_ITEMS.items():
            self.assertEqual(status, th.CONFIRMED, name)
            self.assertTrue(src, name)

    def test_canvas_standard_value(self):
        """老板 D-5 已决：标准 16:9 = 12192000 × 6858000。"""
        self.assertEqual(th.CANVAS_16_9_EMU, (12192000, 6858000))
        self.assertEqual(th.CANVAS_16_9_STATUS, th.CONFIRMED)

    def test_pending_report_complete(self):
        rep = th.pending_report()
        self.assertGreaterEqual(len(rep), 8)
        for r in rep:
            self.assertIn("name", r)
            self.assertIn("value", r)
            self.assertIn("status", r)
            self.assertIn("source", r)

    def test_is_pending(self):
        self.assertTrue(th.is_pending("EMU_ROUNDING"))
        self.assertFalse(th.is_pending("CANVAS_16_9_EMU"))

    def test_no_business_code_hardcodes_threshold(self):
        """业务代码不得硬编码阈值 —— 必须从 thresholds 取。

        检查方式：核心模块里不应出现这些字面量（阈值本身除外）。
        """
        forbidden = {
            "0.85": ["core/layout.py", "core/render.py"],
            "0.30": ["core/layout.py", "core/render.py"],
        }
        for literal, files in forbidden.items():
            for f in files:
                p = ROOT / f
                if not p.exists():
                    continue
                src = p.read_text(encoding="utf-8")
                # 允许注释里出现，禁止代码里出现
                code_lines = [ln for ln in src.split("\n")
                              if not ln.strip().startswith("#")]
                joined = "\n".join(code_lines)
                self.assertNotIn(literal, joined,
                                 "%s 不得硬编码阈值 %s" % (f, literal))


# ===========================================================================
class TestUnitsRounding(unittest.TestCase):
    """取整 —— 必须显式方向，.5 进位（非银行家舍入）。"""

    def test_half_up_not_bankers(self):
        """★ 关键：0.5/1.5/2.5 必须都进位，不能取偶。"""
        self.assertEqual(u.round_emu(0.5, "half_up"), 1)
        self.assertEqual(u.round_emu(1.5, "half_up"), 2)
        self.assertEqual(u.round_emu(2.5, "half_up"), 3)   # 银行家会得 2
        self.assertEqual(u.round_emu(3.5, "half_up"), 4)   # 银行家会得 4

    def test_negative_half_up(self):
        self.assertEqual(u.round_emu(-0.5, "half_up"), -1)
        self.assertEqual(u.round_emu(-1.5, "half_up"), -2)

    def test_half_even_mode(self):
        self.assertEqual(u.round_emu(2.5, "half_even"), 2)
        self.assertEqual(u.round_emu(3.5, "half_even"), 4)

    def test_floor_ceil(self):
        self.assertEqual(u.round_emu(1.9, "floor"), 1)
        self.assertEqual(u.round_emu(1.1, "ceil"), 2)

    def test_int_passthrough(self):
        self.assertEqual(u.round_emu(1234), 1234)
        self.assertIsInstance(u.round_emu(1234), int)

    def test_float_int_equivalent(self):
        """1234.0 → 1234（但 is_int_emu 仍拒绝它）。"""
        self.assertEqual(u.round_emu(1234.0), 1234)
        self.assertFalse(u.is_int_emu(1234.0))

    def test_illegal_mode_raises(self):
        with self.assertRaises(u.UnitError):
            u.round_emu(1.5, "nope")

    def test_nan_inf_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(u.UnitError):
                u.round_emu(bad)

    def test_bool_rejected(self):
        with self.assertRaises(u.UnitError):
            u.round_emu(True)


# ===========================================================================
class TestUnitsIntEmu(unittest.TestCase):
    """EMU 整数铁律 —— 拒绝 float 即使值等价于整数。"""

    def test_accepts_int(self):
        self.assertTrue(u.is_int_emu(1234))
        self.assertTrue(u.is_int_emu(0))
        self.assertTrue(u.is_int_emu(-5))

    def test_rejects_float(self):
        self.assertFalse(u.is_int_emu(1234.0))
        self.assertFalse(u.is_int_emu(1234.5))

    def test_rejects_bool_and_str(self):
        self.assertFalse(u.is_int_emu(True))
        self.assertFalse(u.is_int_emu("1234"))
        self.assertFalse(u.is_int_emu(None))


# ===========================================================================
class TestUnitsDpi(unittest.TestCase):
    """DPI 必须显式 —— 禁止隐式默认 96。"""

    def test_dpi_none_raises(self):
        with self.assertRaises(u.UnitError) as ctx:
            u.px_to_emu_by_dpi(100, None)
        self.assertIn("显式", str(ctx.exception))

    def test_dpi_zero_raises(self):
        with self.assertRaises(u.UnitError):
            u.px_to_emu_by_dpi(100, 0)

    def test_dpi_negative_raises(self):
        with self.assertRaises(u.UnitError):
            u.px_to_emu_by_dpi(100, -96)

    def test_dpi_96_explicit_ok(self):
        self.assertEqual(u.px_to_emu_by_dpi(96, 96), 914400)

    def test_dpi_150(self):
        self.assertEqual(u.px_to_emu_by_dpi(150, 150), 914400)

    def test_default_dpi_is_none(self):
        """DEFAULT_DPI 刻意为 None，强制显式传。"""
        self.assertIsNone(u.DEFAULT_DPI)


# ===========================================================================
class TestUnitsCanvasMapping(unittest.TestCase):
    """画布映射 + 系数一致性（docs/02 §四 模式A）。"""

    def test_px_to_emu_by_canvas(self):
        v = u.px_to_emu_by_canvas(753, (1506, 843), (12192000, 6858000), "x")
        self.assertEqual(v, 6096000)
        self.assertIsInstance(v, int)

    def test_axis_w_h_same_as_x_y(self):
        args = ((1506, 843), (12192000, 6858000))
        self.assertEqual(u.px_to_emu_by_canvas(100, *args, "x"),
                         u.px_to_emu_by_canvas(100, *args, "w"))
        self.assertEqual(u.px_to_emu_by_canvas(100, *args, "y"),
                         u.px_to_emu_by_canvas(100, *args, "h"))

    def test_illegal_axis(self):
        with self.assertRaises(u.UnitError):
            u.px_to_emu_by_canvas(100, (1506, 843), (12192000, 6858000), "z")

    def test_zero_src_size(self):
        with self.assertRaises(u.UnitError):
            u.px_to_emu_by_canvas(100, (0, 843), (12192000, 6858000), "x")

    def test_case_b_ratio_deviation(self):
        """★ 案例 B 实测：kx=8093.59 ky=8135.23，偏差 0.514%。"""
        kx, ky = u.canvas_ratio_factors((1506, 843), (12188952, 6858000))
        self.assertAlmostEqual(kx, 8093.59, places=1)
        self.assertAlmostEqual(ky, 8135.23, places=1)
        dev = u.ratio_deviation(kx, ky)
        self.assertGreater(dev, 0.005)
        self.assertLess(dev, 0.006)

    def test_standard_canvas_no_deviation(self):
        """标准 16:9 画布 + 16:9 源图 → 无偏差。"""
        kx, ky = u.canvas_ratio_factors((1920, 1080), (12192000, 6858000))
        self.assertLess(u.ratio_deviation(kx, ky), 1e-6)

    def test_non_16_9_source_has_deviation(self):
        """★ 1506×843 不是 16:9，套标准画布必有 0.489% 偏差。"""
        kx, ky = u.canvas_ratio_factors((1506, 843), (12192000, 6858000))
        dev = u.ratio_deviation(kx, ky)
        self.assertGreater(dev, 0.004)
        self.assertLess(dev, 0.005)

    def test_ratio_deviation_zero_kx(self):
        with self.assertRaises(u.UnitError):
            u.ratio_deviation(0, 1)


# ===========================================================================
class TestUnitsViolation(unittest.TestCase):
    """单位混用检测。"""

    def test_emu_suffix_ok(self):
        self.assertIsNone(u.detect_unit_violation("bbox_emu", [1, 2, 3, 4]))
        self.assertIsNone(u.detect_unit_violation("gap_emu", 109728))

    def test_float_in_emu_list(self):
        msg = u.detect_unit_violation("bbox_emu", [1, 2.0, 3, 4])
        self.assertIsNotNone(msg)
        self.assertIn("bbox_emu[1]", msg)
        self.assertIn("float", msg)

    def test_float_scalar_emu(self):
        msg = u.detect_unit_violation("x_emu", 100.5)
        self.assertIsNotNone(msg)
        self.assertIn("float", msg)

    def test_px_suffix_forbidden(self):
        for name in ("width_px", "x_px", "size_px"):
            msg = u.detect_unit_violation(name, 100)
            self.assertIsNotNone(msg, name)
            self.assertIn("_px", msg)

    def test_inch_suffix_forbidden(self):
        for name in ("width_inch", "x_in", "gap_cm", "h_mm"):
            self.assertIsNotNone(u.detect_unit_violation(name, 1), name)

    def test_pt_exception_allowed(self):
        """字号是唯一例外（docs/02 §五）。"""
        self.assertIsNone(u.detect_unit_violation("font_size_pt", 9))

    def test_coord_field_without_suffix(self):
        for name in ("x", "y", "width", "height", "bbox", "gap", "padding"):
            msg = u.detect_unit_violation(name, 100)
            self.assertIsNotNone(msg, name)
            self.assertIn("_emu", msg)

    def test_non_coord_field_ok(self):
        self.assertIsNone(u.detect_unit_violation("content", "文字"))
        self.assertIsNone(u.detect_unit_violation("id", "card_01"))


# ===========================================================================
class TestModelConstruct(unittest.TestCase):
    """数据模型构造与枚举。"""

    def test_enums_complete(self):
        self.assertEqual(len(m.ELEMENT_TYPES), 12)
        self.assertEqual(len(m.LAYOUT_TYPES), 6)
        self.assertEqual(len(m.RELATION_TYPES), 6)
        self.assertEqual(len(m.CANVAS_MODES), 3)

    def test_make_canvas_standard(self):
        c = m.make_canvas("standard_16_9")
        self.assertEqual((c.width_emu, c.height_emu), (12192000, 6858000))
        self.assertEqual(c.mode, "standard_16_9")

    def test_make_canvas_source_ratio(self):
        c = m.make_canvas("source_ratio", src_size=(1506, 843))
        self.assertEqual(c.height_emu, 6858000)
        self.assertGreater(c.width_emu, 0)

    def test_make_canvas_source_ratio_needs_src(self):
        with self.assertRaises(ValueError):
            m.make_canvas("source_ratio")

    def test_make_canvas_custom_needs_explicit(self):
        """docs/02 §四 模式C：不允许隐式推导。"""
        with self.assertRaises(ValueError):
            m.make_canvas("custom")

    def test_make_canvas_illegal_mode(self):
        with self.assertRaises(ValueError):
            m.make_canvas("nope")

    def test_make_relation_illegal(self):
        with self.assertRaises(ValueError):
            m.make_relation("nope", "a", "b")

    def test_element_helpers(self):
        e = m.make_element("t1", "text", [0, 0, 100, 100], content="x")
        self.assertTrue(e.is_text())
        self.assertFalse(e.is_container())
        self.assertEqual(e.area_emu(), 10000)

    def test_container_helpers(self):
        e = m.make_element("c1", "composite", [0, 0, 100, 100])
        self.assertTrue(e.is_container())
        self.assertFalse(e.is_text())


# ===========================================================================
class TestModelSerialization(unittest.TestCase):
    """序列化往返。"""

    def _sample(self):
        return m.PageSchema(
            canvas=m.make_canvas("standard_16_9"),
            source=m.Source(width_px=1506, height_px=843),
            page_id="p1",
            elements=[
                m.make_element("card", "composite", [0, 0, 1000, 1000],
                               layout="vertical", children=["title"]),
                m.make_element("title", "text", [0, 0, 800, 200],
                               parent_id="card", content="标题",
                               font_size_pt=11),
            ],
            relations=[m.make_relation("contains", "card", "title")],
        )

    def test_roundtrip(self):
        s = self._sample()
        s2 = m.PageSchema.from_dict(s.to_dict())
        self.assertEqual(len(s2.elements), len(s.elements))
        self.assertEqual(len(s2.relations), len(s.relations))
        self.assertEqual(s2.relations[0].type, "contains")
        self.assertEqual(s2.relations[0].from_id, "card")

    def test_relation_uses_from_to_keys(self):
        """JSON 里必须是 from/to（from 是 Python 关键字）。"""
        d = self._sample().to_dict()
        r = d["relations"][0]
        self.assertIn("from", r)
        self.assertIn("to", r)
        self.assertNotIn("from_id", r)

    def test_unknown_fields_go_to_extra(self):
        """未知字段不丢弃，收进 extra。"""
        s = m.PageSchema.from_dict({
            "canvas": {"width_emu": 12192000, "height_emu": 6858000,
                       "mode": "standard_16_9"},
            "source": {"width_px": 1506, "height_px": 843},
            "elements": [{"id": "a", "type": "rect",
                          "bbox_emu": [0, 0, 10, 10],
                          "my_custom_field": "keep_me"}],
        })
        self.assertEqual(s.elements[0].extra.get("my_custom_field"), "keep_me")

    def test_none_fields_omitted(self):
        d = self._sample().to_dict()
        e = d["elements"][1]
        self.assertNotIn("image_path", e)
        self.assertNotIn("table_data", e)

    def test_save_and_load(self):
        with TempDir() as td:
            p = td / "s.json"
            self._sample().save(p)
            s2 = m.PageSchema.load(p)
            self.assertEqual(s2.page_id, "p1")
            self.assertEqual(len(s2.elements), 2)

    def test_to_json_valid(self):
        s = self._sample().to_json()
        json.loads(s)   # 不抛即通过


# ===========================================================================
class TestValidatorStructural(unittest.TestCase):
    """结构性校验。"""

    def _base(self, elements=None, relations=None):
        return m.PageSchema(
            canvas=m.make_canvas("standard_16_9"),
            source=m.Source(width_px=1506, height_px=843),
            elements=elements or [],
            relations=relations or [],
        )

    def test_valid_schema_passes(self):
        s = self._base([
            m.make_element("t1", "text", [0, 0, 100, 100],
                           content="x", font_size_pt=12),
        ])
        rep = v.validate(s)
        self.assertTrue(rep.ok, rep.render())

    def test_wrong_schema_version(self):
        s = self._base()
        s.schema_version = "v3.0"
        rep = v.validate(s)
        self.assertTrue(any("schema_version" == i.path for i in rep.errors))

    def test_wrong_unit(self):
        s = self._base()
        s.unit = "px"
        rep = v.validate(s)
        msgs = [i.message for i in rep.errors if i.path == "unit"]
        self.assertTrue(msgs)
        self.assertIn("EMU", msgs[0])

    def test_duplicate_id(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 10, 10]),
            m.make_element("a", "rect", [20, 0, 10, 10]),
        ])
        rep = v.validate(s)
        errs = [i for i in rep.errors if "重复" in i.message]
        self.assertTrue(errs)
        self.assertIn("elements[1].id", errs[0].path)

    def test_dangling_parent_id(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 10, 10], parent_id="ghost"),
        ])
        rep = v.validate(s)
        self.assertTrue(any("悬空引用" in i.message for i in rep.errors))

    def test_self_parent(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 10, 10], parent_id="a"),
        ])
        rep = v.validate(s)
        self.assertTrue(any("自引用" in i.message for i in rep.errors))

    def test_dangling_relation(self):
        s = self._base(
            [m.make_element("a", "rect", [0, 0, 10, 10])],
            [m.make_relation("contains", "a", "ghost")],
        )
        rep = v.validate(s)
        self.assertTrue(any("ghost" in i.message for i in rep.errors))

    def test_children_parent_mismatch(self):
        s = self._base([
            m.make_element("c", "composite", [0, 0, 100, 100],
                           children=["a"]),
            m.make_element("a", "rect", [0, 0, 10, 10], parent_id=None),
        ])
        rep = v.validate(s)
        self.assertTrue(any("不一致" in i.message for i in rep.errors))

    def test_semantic_id_warning(self):
        """docs/02 §五：禁止 shape_N 无语义 ID。"""
        s = self._base([
            m.make_element("shape_1", "rect", [0, 0, 10, 10]),
        ])
        rep = v.validate(s)
        self.assertTrue(any("无语义" in i.message for i in rep.warnings))

    def test_px_field_in_extra_caught(self):
        """透传字段同样受单位约束。

        注意：``Element`` 构造器不接受未知 kwarg，未知字段必须经
        ``from_dict`` 进入 extra。直接构造时用 ``extra=`` 显式传。
        """
        s = self._base([
            m.make_element("a", "rect", [0, 0, 10, 10],
                           extra={"width_px": 100}),
        ])
        rep = v.validate(s)
        self.assertTrue(any("_px" in i.message for i in rep.errors),
                        rep.render())

    def test_px_field_via_from_dict_caught(self):
        """经 from_dict 进入 extra 的 px 字段同样被拦。"""
        rep, sch = v.validate_dict({
            "canvas": {"width_emu": 12192000, "height_emu": 6858000,
                       "mode": "standard_16_9"},
            "source": {"width_px": 1506, "height_px": 843},
            "elements": [{"id": "a", "type": "rect",
                          "bbox_emu": [0, 0, 10, 10],
                          "width_px": 100}],
        })
        self.assertTrue(any("_px" in i.message for i in rep.errors))


# ===========================================================================
class TestValidatorNumeric(unittest.TestCase):
    """数值性校验。"""

    def _base(self, elements=None):
        return m.PageSchema(
            canvas=m.make_canvas("standard_16_9"),
            source=m.Source(width_px=1506, height_px=843),
            elements=elements or [],
        )

    def test_float_bbox_rejected(self):
        s = self._base([m.make_element("a", "rect", [0, 0, 100.5, 100])])
        rep = v.validate(s)
        errs = [i for i in rep.errors if "bbox_emu" in i.path]
        self.assertTrue(errs)
        self.assertIn("float", errs[0].message)

    def test_bbox_float_reported_once(self):
        """★ 同一个 float 不得被 structural 与 numeric 各报一次。"""
        s = self._base([m.make_element("a", "rect", [0, 0, 100.5, 100])])
        rep = v.validate(s)
        n = sum(1 for i in rep.issues
                if "bbox_emu" in i.path and "100.5" in i.message)
        self.assertEqual(n, 1, rep.render())

    def test_bbox_wrong_length(self):
        s = self._base([m.make_element("a", "rect", [0, 0, 100])])
        rep = v.validate(s)
        self.assertTrue(any("长度 4" in i.message for i in rep.errors))

    def test_bbox_zero_width(self):
        s = self._base([m.make_element("a", "rect", [0, 0, 0, 100])])
        rep = v.validate(s)
        self.assertTrue(any("宽度 w 必须 > 0" in i.message for i in rep.errors))

    def test_bbox_negative_height(self):
        s = self._base([m.make_element("a", "rect", [0, 0, 100, -5])])
        rep = v.validate(s)
        self.assertTrue(any("高度 h 必须 > 0" in i.message for i in rep.errors))

    def test_illegal_element_type(self):
        s = self._base([m.make_element("a", "nope", [0, 0, 10, 10])])
        rep = v.validate(s)
        self.assertTrue(any("非法元素类型" in i.message for i in rep.errors))

    def test_illegal_layout(self):
        s = self._base([m.make_element("a", "composite", [0, 0, 10, 10],
                                       layout="nope")])
        rep = v.validate(s)
        self.assertTrue(any("非法布局枚举" in i.message for i in rep.errors))

    def test_text_needs_font_size(self):
        s = self._base([m.make_element("a", "text", [0, 0, 10, 10],
                                       content="x")])
        rep = v.validate(s)
        self.assertTrue(any("font_size_pt" in i.path for i in rep.errors))

    def test_text_needs_content(self):
        """质量性：不允许空内容蒙混。"""
        s = self._base([m.make_element("a", "text", [0, 0, 10, 10],
                                       content="", font_size_pt=12)])
        rep = v.validate(s)
        self.assertTrue(any("content" in i.path for i in rep.errors))

    def test_confidence_out_of_range(self):
        s = self._base([m.make_element("a", "rect", [0, 0, 10, 10],
                                       confidence=1.5)])
        rep = v.validate(s)
        self.assertTrue(any("confidence" in i.path for i in rep.errors))

    def test_picture_needs_path(self):
        s = self._base([m.make_element("a", "picture", [0, 0, 10, 10])])
        rep = v.validate(s)
        self.assertTrue(any("image_path" in i.path for i in rep.errors))

    def test_table_needs_data(self):
        s = self._base([m.make_element("a", "table", [0, 0, 10, 10])])
        rep = v.validate(s)
        self.assertTrue(any("table_data" in i.path for i in rep.errors))

    def test_table_ragged_rows(self):
        s = self._base([m.make_element(
            "a", "table", [0, 0, 10, 10],
            table_data=[["a", "b"], ["c"]])])
        rep = v.validate(s)
        self.assertTrue(any("列数不一致" in i.message for i in rep.errors))

    def test_table_col_widths_mismatch(self):
        s = self._base([m.make_element(
            "a", "table", [0, 0, 10, 10],
            table_data=[["a", "b"]], table_col_widths_emu=[100])])
        rep = v.validate(s)
        self.assertTrue(any("列宽数" in i.message for i in rep.errors))

    def test_dpi_explicit_required(self):
        s = self._base()
        s.source.dpi_basis = "explicit"
        s.source.dpi = None
        rep = v.validate(s)
        self.assertTrue(any("dpi" in i.path for i in rep.errors))

    def test_dpi_not_applicable_with_dpi_warns(self):
        s = self._base()
        s.source.dpi_basis = "not_applicable"
        s.source.dpi = 96
        rep = v.validate(s)
        self.assertTrue(any("dpi" in i.path for i in rep.warnings))

    def test_canvas_float_rejected(self):
        s = self._base()
        s.canvas.width_emu = 12192000.0
        rep = v.validate(s)
        self.assertTrue(any("canvas.width_emu" == i.path for i in rep.errors))


# ===========================================================================
class TestValidatorGeometric(unittest.TestCase):
    """几何性校验。"""

    def _base(self, elements=None, canvas=None, src=None):
        return m.PageSchema(
            canvas=canvas or m.make_canvas("standard_16_9"),
            source=src or m.Source(width_px=1506, height_px=843),
            elements=elements or [],
        )

    def test_source_ratio_deviation_error(self):
        """★ 案例 B：kx≠ky 必须 ERROR。"""
        s = self._base(canvas=m.Canvas(
            width_emu=12188952, height_emu=6858000, mode="source_ratio"))
        rep = v.validate(s)
        errs = [i for i in rep.errors if i.path == "canvas"]
        self.assertTrue(errs)
        self.assertIn("系数不一致", errs[0].message)
        self.assertIn("0.51", errs[0].message)

    def test_source_ratio_ok(self):
        """★ source_ratio 必须配「按原图比例算的画布」。

        1506×843 的比例是 1.7865，**不是** 16:9（1.7778），差 0.489%。
        若硬套标准 12192000×6858000 画布，x/y 系数必然不等 → 校验器报 ERROR
        是**正确行为**。故本用例用 make_canvas('source_ratio', src_size=...)。
        """
        c = m.make_canvas("source_ratio", src_size=(1506, 843))
        s = self._base(canvas=c)
        rep = v.validate(s)
        self.assertFalse([i for i in rep.errors if i.path == "canvas"],
                         rep.render())

    def test_source_ratio_with_standard_canvas_errors(self):
        """★ 反例：原图非 16:9 却套标准画布 → 必须 ERROR。"""
        s = self._base(canvas=m.Canvas(
            width_emu=12192000, height_emu=6858000, mode="source_ratio"))
        rep = v.validate(s)
        errs = [i for i in rep.errors if i.path == "canvas"]
        self.assertTrue(errs, "原图 1506x843 非 16:9，套标准画布必须报错")
        self.assertIn("0.489%", errs[0].message)

    def test_source_ratio_16_9_source_ok(self):
        """原图本身是 16:9 时，标准画布无偏差。"""
        s = self._base(canvas=m.Canvas(
            width_emu=12192000, height_emu=6858000, mode="source_ratio"),
            src=m.Source(width_px=1920, height_px=1080))
        rep = v.validate(s)
        self.assertFalse([i for i in rep.errors if i.path == "canvas"])

    def test_out_of_canvas_left(self):
        s = self._base([m.make_element("a", "rect", [-100, 0, 10, 10])])
        rep = v.validate(s)
        self.assertTrue(any("左边界" in i.message for i in rep.errors))

    def test_out_of_canvas_right(self):
        s = self._base([m.make_element(
            "a", "rect", [12191900, 0, 1000, 10])])
        rep = v.validate(s)
        self.assertTrue(any("右边界" in i.message for i in rep.errors))

    def test_out_of_canvas_bottom(self):
        s = self._base([m.make_element(
            "a", "rect", [0, 6857900, 10, 1000])])
        rep = v.validate(s)
        self.assertTrue(any("下边界" in i.message for i in rep.errors))

    def test_font_below_fail_threshold(self):
        """★ R1-1：Schema 层字号给 WARNING（docs/02 §九 允许 WARNING/ERROR），
        真正的 FAIL 拦截在产物层 verify_pptx.check_l12。
        两层都判 FAIL 属重复惩罚，且会让真实页面无法通过 Schema 校验。
        """
        s = self._base([m.make_element(
            "a", "text", [0, 0, 1000000, 500000], content="x",
            font_size_pt=6.5)])
        rep = v.validate(s)
        warns = [i for i in rep.warnings if "font_size_pt" in i.path]
        self.assertTrue(warns, "低于硬下限必须给 WARNING：%s" % rep.render())
        self.assertEqual(warns[0].basis, "threshold")
        self.assertIn("L12", warns[0].message, "必须指明产物层 L12 会 FAIL")
        self.assertFalse([i for i in rep.errors if "font_size_pt" in i.path],
                         "Schema 层不得判 ERROR")

    def test_font_between_thresholds_warns(self):
        s = self._base([m.make_element(
            "a", "text", [0, 0, 1000000, 500000], content="x",
            font_size_pt=7.5)])
        rep = v.validate(s)
        self.assertTrue(any("font_size_pt" in i.path for i in rep.warnings))
        self.assertFalse(any("font_size_pt" in i.path for i in rep.errors))

    def test_font_ok(self):
        s = self._base([m.make_element(
            "a", "text", [0, 0, 100, 100], content="x", font_size_pt=11)])
        rep = v.validate(s)
        self.assertFalse([i for i in rep.issues if "font_size_pt" in i.path])

    def test_overlap_absolute_detected(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 1000000, 1000000]),
            m.make_element("b", "rect", [500000, 0, 1000000, 1000000]),
        ])
        rep = v.validate(s)
        self.assertTrue(any("重叠" in i.message for i in rep.errors))
        self.assertEqual(rep.stats["overlaps"], 1)

    def test_overlap_pending_layout_skipped(self):
        """★ grid 布局的占位 bbox 不判重叠（真实坐标由布局引擎求解）。

        注意：子元素 bbox 必须够大（> 0.05 in），否则会被当装饰细线过滤。
        """
        s = self._base([
            m.make_element("g", "composite", [0, 0, 5000000, 5000000],
                           layout="grid", children=["c1", "c2"]),
            m.make_element("c1", "rect", [0, 0, 1000000, 1000000],
                           parent_id="g", fill="FFFFFF"),
            m.make_element("c2", "rect", [0, 0, 1000000, 1000000],
                           parent_id="g", fill="FFFFFF"),
        ])
        rep = v.validate(s)
        self.assertFalse([i for i in rep.errors if "重叠" in i.message],
                         rep.render())
        self.assertGreater(rep.stats["overlap_skipped_pending_layout"], 0,
                           rep.stats)

    def test_overlap_no_overlap_ok(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 1000, 1000]),
            m.make_element("b", "rect", [2000, 0, 1000, 1000]),
        ])
        rep = v.validate(s)
        self.assertEqual(rep.stats["overlaps"], 0)

    def test_overlap_different_parents_not_compared(self):
        """★ 不同 parent 的子元素不算同层级，不判重叠。

        注意：两个容器 p1/p2 自身同在顶层且 bbox 相同 → 它们这一对会被判。
        故本例只断言「子元素 a/b 之间不判」，用 overlaps 数排除容器那一对。
        """
        s = self._base([
            m.make_element("p1", "composite", [0, 0, 5000, 5000],
                           children=["a"]),
            m.make_element("p2", "composite", [5000, 0, 5000, 5000],
                           children=["b"]),
            m.make_element("a", "rect", [0, 0, 1000, 1000], parent_id="p1"),
            m.make_element("b", "rect", [0, 0, 1000, 1000], parent_id="p2"),
        ])
        rep = v.validate(s)
        # a 与 b 坐标完全相同但 parent 不同 → 不得被判
        self.assertFalse([i for i in rep.errors
                          if "elements[a]" in i.path and "elements[b]" in i.path],
                         rep.render())


# ===========================================================================
class TestValidatorQuality(unittest.TestCase):
    """质量性校验 —— confidence 阈值 + 禁止静默猜测。"""

    def _base(self, elements):
        return m.PageSchema(
            canvas=m.make_canvas("standard_16_9"),
            source=m.Source(width_px=1506, height_px=843),
            elements=elements,
        )

    def test_low_confidence_must_mark(self):
        s = self._base([m.make_element(
            "a", "rect", [0, 0, 10, 10], confidence=0.5)])
        rep = v.validate(s)
        errs = [i for i in rep.errors if "needs_human_confirm" in i.path]
        self.assertTrue(errs)
        self.assertEqual(errs[0].basis, "threshold")

    def test_low_confidence_marked_ok(self):
        s = self._base([m.make_element(
            "a", "rect", [0, 0, 10, 10], confidence=0.5,
            needs_human_confirm=True)])
        rep = v.validate(s)
        self.assertFalse([i for i in rep.errors
                          if "needs_human_confirm" in i.path])

    def test_low_confidence_marked_false_error(self):
        """★ 禁止把不确定元素当确定。"""
        s = self._base([m.make_element(
            "a", "rect", [0, 0, 10, 10], confidence=0.5,
            needs_human_confirm=False)])
        rep = v.validate(s)
        errs = [i for i in rep.errors if "needs_human_confirm" in i.path]
        self.assertTrue(errs)
        self.assertIn("禁止", errs[0].message)

    def test_high_confidence_ok(self):
        s = self._base([m.make_element(
            "a", "rect", [0, 0, 10, 10], confidence=0.95)])
        rep = v.validate(s)
        self.assertFalse([i for i in rep.issues
                          if "needs_human_confirm" in i.path])

    def test_high_confidence_marked_warns(self):
        s = self._base([m.make_element(
            "a", "rect", [0, 0, 10, 10], confidence=0.95,
            needs_human_confirm=True)])
        rep = v.validate(s)
        self.assertTrue(any("请确认是否刻意" in i.message
                            for i in rep.warnings))

    def test_low_confidence_stats(self):
        s = self._base([
            m.make_element("a", "rect", [0, 0, 10, 10], confidence=0.5),
            m.make_element("b", "rect", [20, 0, 10, 10], confidence=0.95),
        ])
        rep = v.validate(s)
        self.assertEqual(rep.stats["low_confidence"], 1)


# ===========================================================================
class TestValidatorReport(unittest.TestCase):
    """报告模型。"""

    def test_counts(self):
        rep = v.ValidationReport()
        rep.error("structural", "p", "m")
        rep.warning("numeric", "p", "m")
        rep.info("quality", "p", "m")
        self.assertEqual(rep.counts, {"ERROR": 1, "WARNING": 1, "INFO": 1})

    def test_ok_semantics(self):
        rep = v.ValidationReport()
        rep.warning("numeric", "p", "m")
        self.assertTrue(rep.ok, "WARNING 不阻断")
        rep.error("numeric", "p", "m")
        self.assertFalse(rep.ok)

    def test_by_category(self):
        rep = v.ValidationReport()
        rep.error("structural", "p1", "m")
        rep.error("numeric", "p2", "m")
        self.assertEqual(len(rep.by_category("structural")), 1)

    def test_to_dict(self):
        rep = v.ValidationReport()
        rep.error("structural", "p", "m")
        d = rep.to_dict()
        json.dumps(d, ensure_ascii=False)
        self.assertIn("issues", d)

    def test_issue_render_has_path(self):
        i = v.Issue(v.ERROR, "structural", "elements[3].bbox_emu[1]", "msg")
        self.assertIn("elements[3].bbox_emu[1]", i.render())
        self.assertIn("msg", i.render())

    def test_validate_dict_unparsable(self):
        rep, sch = v.validate_dict({"canvas": "not_a_dict"})
        self.assertFalse(rep.ok)
        self.assertIsNone(sch)
        self.assertIn("<root>", rep.issues[0].path)


# ===========================================================================
class TestExtract(unittest.TestCase):
    """PPTX → Schema 反向提取。"""

    def _simple_pptx(self, td):
        prs = new_prs()
        s = white_slide(prs)
        s.shapes.add_textbox(457200, 457200, 3657600, 548640)
        p = td / "t.pptx"
        prs.save(str(p))
        return p

    def test_extract_basic(self):
        with TempDir() as td:
            p = self._simple_pptx(td)
            s = X.extract_schema(p)
        self.assertEqual(s.canvas.width_emu, 12192000)
        self.assertEqual(s.canvas.height_emu, 6858000)
        self.assertGreater(len(s.elements), 0)

    def test_extract_canvas_mode_custom(self):
        """PPTX 无原图信息 → custom。"""
        with TempDir() as td:
            s = X.extract_schema(self._simple_pptx(td))
        self.assertEqual(s.canvas.mode, "custom")
        self.assertEqual(s.source.dpi_basis, "not_applicable")

    def test_extract_page_index_oob(self):
        with TempDir() as td:
            p = self._simple_pptx(td)
            with self.assertRaises(IndexError):
                X.extract_schema(p, page_index=99)

    def test_extract_picture_without_dir_no_path(self):
        """★ 不传 image_out_dir 时 image_path 必须为 None（不伪造）。"""
        from pptx.util import Emu
        with TempDir() as td:
            prs = new_prs()
            s = white_slide(prs)
            # 用一个真实存在的小 PNG
            from PIL import Image
            img = td / "x.png"
            Image.new("RGB", (10, 10), "red").save(str(img))
            s.shapes.add_picture(str(img), Emu(0), Emu(0),
                                 width=Emu(914400), height=Emu(914400))
            p = td / "t.pptx"
            prs.save(str(p))
            sch = X.extract_schema(p)
        pics = [e for e in sch.elements if e.type == "picture"]
        self.assertEqual(len(pics), 1)
        self.assertIsNone(pics[0].image_path)

    def test_extract_picture_with_dir(self):
        """★ 传 image_out_dir 时必须真导出图片（否则 G03 重建必缺元素）。"""
        from pptx.util import Emu
        from PIL import Image
        with TempDir() as td:
            prs = new_prs()
            s = white_slide(prs)
            img = td / "x.png"
            Image.new("RGB", (10, 10), "blue").save(str(img))
            s.shapes.add_picture(str(img), Emu(0), Emu(0),
                                 width=Emu(914400), height=Emu(914400))
            p = td / "t.pptx"
            prs.save(str(p))
            outdir = td / "imgs"
            sch = X.extract_schema(p, image_out_dir=outdir)
            pics = [e for e in sch.elements if e.type == "picture"]
            self.assertEqual(len(pics), 1)
            self.assertIsNotNone(pics[0].image_path)
            # ★ 断言必须在 with 块内 —— TempDir 退出后会清理
            self.assertTrue(Path(pics[0].image_path).exists(),
                            "图片必须真落盘：%s" % pics[0].image_path)
            self.assertGreater(Path(pics[0].image_path).stat().st_size, 0)

    def test_extract_group_makes_composite(self):
        import ppt_styles as ps
        with TempDir() as td:
            prs = new_prs()
            s = white_slide(prs)
            shapes = [s.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                      for i in range(3)]
            ps.group_elements_xml(s, [x._element for x in shapes], "G1")
            p = td / "t.pptx"
            prs.save(str(p))
            sch = X.extract_schema(p)
        comps = [e for e in sch.elements if e.type == "composite"]
        self.assertEqual(len(comps), 1)
        self.assertTrue(comps[0].children)
        self.assertTrue(sch.relations)

    def test_extract_table_carries_style(self):
        """★ 表格样式必须携带（G03 表头是蓝 1A5B8C）。"""
        import ppt_styles as ps
        from pptx.dml.color import RGBColor
        with TempDir() as td:
            prs = new_prs()
            s = white_slide(prs)
            ps.render_native_table(
                s, 0.5, 0.5, 6.0, 2.0,
                [["头A", "头B"], ["a", "b"]],
                style={"primary_dark": RGBColor(0x1A, 0x5B, 0x8C)})
            p = td / "t.pptx"
            prs.save(str(p))
            sch = X.extract_schema(p)
        tbls = [e for e in sch.elements if e.type == "table"]
        self.assertEqual(len(tbls), 1)
        self.assertEqual(tbls[0].table_style.get("primary_dark"), "1A5B8C")

    def test_extract_table_carries_row_heights(self):
        import ppt_styles as ps
        with TempDir() as td:
            prs = new_prs()
            s = white_slide(prs)
            ps.render_native_table(s, 0.5, 0.5, 6.0, 2.0,
                                   [["h"], ["a"], ["b"]])
            p = td / "t.pptx"
            prs.save(str(p))
            sch = X.extract_schema(p)
        tbls = [e for e in sch.elements if e.type == "table"]
        self.assertEqual(len(tbls[0].table_row_heights_emu), 3)

    def test_compare_structure_equal(self):
        """★ R1-3：compare_structure 吃 PPTX 路径，同一文件比自身应等价。"""
        with TempDir() as td:
            p = self._simple_pptx(td)
            r = X.compare_structure(p, p)
        self.assertTrue(r["equivalent"], r["checks"])

    def test_compare_structure_not_schema_self_compare(self):
        """★ R1-3 回归：不得再接受 Schema 对象（那是自比自，永远成立）。

        DeepSeek 审查 P1-2：原实现 compare_structure(schema_a, schema_b)
        从不读原始 PPTX，传同一份 Schema 两次也返回 True。

        现在函数只吃路径 —— 传 Schema 必然抛异常（找不到包）。
        """
        with TempDir() as td:
            p = self._simple_pptx(td)
            s = X.extract_schema(p)
            # 必须抛异常：Schema 对象不是合法 PPTX 路径
            with self.assertRaises(Exception) as ctx:
                X.compare_structure(s, s)
            self.assertNotIsInstance(ctx.exception, AssertionError)
            # 正常路径必须可用（证明不是函数坏了）
            self.assertTrue(X.compare_structure(p, p)["equivalent"])

    def test_compare_structure_diff_canvas(self):
        with TempDir() as td:
            pa = self._simple_pptx(td)
            # 造一个不同画布的 PPTX
            from pptx import Presentation
            from pptx.util import Emu
            prs = Presentation()
            prs.slide_width = Emu(9999999)
            prs.slide_height = Emu(6858000)
            prs.slides.add_slide(prs.slide_layouts[6])
            pb = td / "b.pptx"
            prs.save(str(pb))
            r = X.compare_structure(pa, pb)
        self.assertFalse(r["equivalent"])
        self.assertTrue(any(not c["ok"] for c in r["checks"]))

    def test_compare_structure_diff_type_distribution(self):
        """★ R1-3 核心：类型分布变化必须被抓到（P1-2 的盲区）。"""
        with TempDir() as td:
            from pptx import Presentation
            from pptx.util import Emu
            from pptx.enum.shapes import MSO_SHAPE
            # A：1 个文本框
            pa = td / "a.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            s.shapes.add_textbox(Emu(0), Emu(0), Emu(1000000), Emu(500000))
            prs.save(str(pa))
            # B：1 个 AUTO_SHAPE（总数相同，类型不同）
            pb = td / "b.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(0), Emu(0), Emu(1000000), Emu(500000))
            prs.save(str(pb))
            r = X.compare_structure(pa, pb)
        self.assertFalse(r["equivalent"], "类型分布不同必须判不等价")
        self.assertTrue(any("shape_type" in c["name"] for c in r["checks"]))

    def test_compare_structure_diff_fill(self):
        """★ R1-1 回归：填充色丢失必须被抓到。"""
        with TempDir() as td:
            from pptx import Presentation
            from pptx.util import Emu
            from pptx.enum.shapes import MSO_SHAPE
            from pptx.dml.color import RGBColor
            pa = td / "a.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            sh = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(0), Emu(0), Emu(1000000), Emu(500000))
            sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor(0xD9, 0x18, 0x20)
            prs.save(str(pa))
            pb = td / "b.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            sh = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(0), Emu(0), Emu(1000000), Emu(500000))
            sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor(0x1A, 0x5B, 0x8C)
            prs.save(str(pb))
            r = X.compare_structure(pa, pb)
        self.assertFalse(r["equivalent"], "填充色不同必须判不等价")
        self.assertTrue(any("填充色" in c["name"] for c in r["checks"]))

    def test_compare_structure_text_set(self):
        """文本集合变化必须被抓到。"""
        with TempDir() as td:
            from pptx import Presentation
            from pptx.util import Emu
            pa = td / "a.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            b = s.shapes.add_textbox(Emu(0), Emu(0), Emu(1000000), Emu(500000))
            b.text_frame.text = "原文"
            prs.save(str(pa))
            pb = td / "b.pptx"
            prs = Presentation(); prs.slide_width=Emu(12192000); prs.slide_height=Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            b = s.shapes.add_textbox(Emu(0), Emu(0), Emu(1000000), Emu(500000))
            b.text_frame.text = "改过"
            prs.save(str(pb))
            r = X.compare_structure(pa, pb)
        self.assertFalse(r["equivalent"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
