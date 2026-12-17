# -*- coding: utf-8 -*-
"""测试类 1 · 核心函数单元测试（V4.0 阶段1）。

覆盖：detect_font / px_to_inch / px_to_emu / inch_to_emu / emu_to_inch /
normalize_hex / _shape_rect / _group_xml 边界。
"""

import unittest
import warnings

from helpers import ps, new_prs, white_slide, TempDir


class TestDetectFont(unittest.TestCase):
    """detect_font 必须真实探测，不能只按 os.name 取候选首项。"""

    def test_returns_available_font(self):
        font = ps.detect_font()
        self.assertIsInstance(font, str)
        self.assertTrue(font.strip(), "返回的字体名不能为空")

    def test_preferred_available_no_warning(self):
        """首选字体可用时不应发警告。"""
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            font = ps.detect_font("Microsoft YaHei")
        self.assertEqual(font, "Microsoft YaHei")
        self.assertEqual(len(w), 0, "首选可用时不应有警告：%s" % [str(x.message) for x in w])

    def test_unavailable_preferred_falls_back_with_warning(self):
        """首选字体不可用时必须回退并告警，不得静默返回不存在的字体。"""
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            font = ps.detect_font("绝对不存在的字体XYZ_999")
        self.assertNotEqual(font, "绝对不存在的字体XYZ_999",
                            "不得静默返回不存在的字体")
        self.assertTrue(any(issubclass(x.category, UserWarning) for x in w),
                        "回退必须发出 UserWarning")

    def test_font_is_available_true_for_known(self):
        ok, why = ps._font_is_available("Microsoft YaHei")
        self.assertTrue(ok, why)

    def test_font_is_available_false_for_unknown(self):
        ok, why = ps._font_is_available("绝对不存在的字体XYZ_999")
        self.assertFalse(ok, why)

    def test_font_is_available_unregistered_name(self):
        """未登记文件名的字体必须返回不可用，而不是假定可用。"""
        ok, why = ps._font_is_available("SomeUnregisteredFont")
        self.assertFalse(ok)
        self.assertIn("未登记", why)

    def test_text_font_name_is_probed(self):
        """模块级 TEXT_FONT_NAME 必须来自真实探测，不是硬编码。"""
        ok, _ = ps._font_is_available(ps.TEXT_FONT_NAME)
        self.assertTrue(ok, "TEXT_FONT_NAME=%r 必须是真实可用的字体" % ps.TEXT_FONT_NAME)


class TestUnitConversion(unittest.TestCase):
    """单位换算：px_to_emu 必须返回 int EMU。"""

    def test_px_to_inch_linear(self):
        # V4.1 返工 R-04：slide_size 用由标准 EMU 反算的 DEFAULT_16_9_INCHES
        x, y = ps.px_to_inch(960, 540, (1920, 1080), ps.DEFAULT_16_9_INCHES)
        self.assertAlmostEqual(x, 6.6667, places=3)
        self.assertAlmostEqual(y, 3.75, places=3)

    def test_px_to_inch_origin(self):
        x, y = ps.px_to_inch(0, 0, (1920, 1080))
        self.assertEqual((x, y), (0.0, 0.0))

    def test_px_to_emu_returns_int(self):
        """px_to_emu 必须返回 int —— 浮点 EMU 会让整个 group 在 PowerPoint 不可见。"""
        x, y = ps.px_to_emu(640, 360, (1920, 1080))
        self.assertIsInstance(x, int, "x_emu 必须是 int，实际 %r" % type(x))
        self.assertIsInstance(y, int, "y_emu 必须是 int，实际 %r" % type(y))

    def test_px_to_emu_matches_inch_path(self):
        x_in, y_in = ps.px_to_inch(640, 360, (1920, 1080))
        x_emu, y_emu = ps.px_to_emu(640, 360, (1920, 1080))
        self.assertEqual(x_emu, ps.inch_to_emu(x_in))
        self.assertEqual(y_emu, ps.inch_to_emu(y_in))

    def test_inch_to_emu_int(self):
        v = ps.inch_to_emu(2.5)
        self.assertIsInstance(v, int)
        self.assertEqual(v, 2286000)

    def test_inch_to_emu_roundtrip(self):
        for inch in (0.0, 0.3, 1.0, 2.5, 13.333):
            emu = ps.inch_to_emu(inch)
            self.assertIsInstance(emu, int)
            self.assertAlmostEqual(ps.emu_to_inch(emu), inch, places=4)

    def test_emu_to_inch(self):
        self.assertAlmostEqual(ps.emu_to_inch(914400), 1.0, places=6)

    def test_px_to_emu_non_integer_inch_still_int(self):
        """即使英寸值是小数，EMU 也必须是整数。"""
        x, y = ps.px_to_emu(123, 456, (1920, 1080), ps.DEFAULT_16_9_INCHES)
        self.assertIsInstance(x, int)
        self.assertIsInstance(y, int)

    def test_px_to_emu_roundtrip_to_standard_canvas(self):
        """★ R-04：px → EMU 往返必须精确回到标准画布值。"""
        x, y = ps.px_to_emu(1920, 1080, (1920, 1080), ps.DEFAULT_16_9_INCHES)
        self.assertEqual(x, ps.CANVAS_16_9_EMU[0],
                         "满宽像素应映射到标准画布宽 12192000")
        self.assertEqual(y, ps.CANVAS_16_9_EMU[1],
                         "满高像素应映射到标准画布高 6858000")


class TestNormalizeHex(unittest.TestCase):
    """色值归一化。"""

    def test_snap_to_standard(self):
        # D91820 的近似色应吸附到 D91820
        self.assertEqual(ps.normalize_hex("#D91821"), "D91820")

    def test_far_color_unchanged(self):
        self.assertEqual(ps.normalize_hex("#123456"), "123456")

    def test_empty_and_none(self):
        self.assertEqual(ps.normalize_hex(""), "")
        self.assertIsNone(ps.normalize_hex(None))

    def test_invalid_length(self):
        self.assertEqual(ps.normalize_hex("#FFF"), "#FFF")

    def test_invalid_hex_chars(self):
        self.assertEqual(ps.normalize_hex("#GGGGGG"), "#GGGGGG")

    def test_lowercase_uppercased(self):
        self.assertEqual(ps.normalize_hex("#d91820"), "D91820")


class TestShapeRect(unittest.TestCase):
    """_shape_rect 从 OOXML 取包围盒。"""

    def test_normal_shape(self):
        prs = new_prs()
        s = white_slide(prs)
        sh = s.shapes.add_textbox(0, 0, ps.inch_to_emu(1.0), ps.inch_to_emu(0.5))
        rect = ps._shape_rect(sh._element)
        self.assertIsNotNone(rect)
        x, y, cx, cy = rect
        self.assertEqual(cx, ps.inch_to_emu(1.0))
        self.assertEqual(cy, ps.inch_to_emu(0.5))

    def test_element_without_xfrm(self):
        """没有 xfrm 的元素应返回 None，不抛异常。"""
        from lxml import etree
        from pptx.oxml.ns import qn
        el = etree.SubElement(etree.Element(qn("p:sp")), qn("p:spPr"))
        self.assertIsNone(ps._shape_rect(el))

    def test_group_element_supported(self):
        """★ V4.0 修复：Group 的 xfrm 在 p:grpSpPr 下，原版取不到 → 返回 None。"""
        prs = new_prs()
        s = white_slide(prs)
        shapes = [s.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                  for i in range(3)]
        g = ps.group_elements_xml(s, [x._element for x in shapes], "G")
        rect = ps._shape_rect(g._element)
        self.assertIsNotNone(rect, "Group 元素必须能取到包围盒")
        x, y, cx, cy = rect
        self.assertGreater(cx, 0)
        self.assertGreater(cy, 0)

    def test_regroup_group(self):
        """★ 回归：Group 可以被再次分组（阶段1 修复前会返回 None）。"""
        prs = new_prs()
        s = white_slide(prs)
        shapes = [s.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                  for i in range(3)]
        g1 = ps.group_elements_xml(s, [x._element for x in shapes], "G1")
        g2 = ps.group_elements_xml(s, [g1._element], "G2")
        self.assertIsNotNone(g2, "对 Group 再分组必须成功")


class TestGroupXml(unittest.TestCase):
    """_group_xml 边界。"""

    def test_empty_elements_returns_none(self):
        prs = new_prs()
        s = white_slide(prs)
        self.assertIsNone(ps._group_xml(s, [], "G"))

    def test_group_preserves_all_elements(self):
        """分组必须保留全部元素，不丢任何一个。"""
        prs = new_prs()
        s = white_slide(prs)
        shapes = [s.shapes.add_textbox(0, 0, ps.inch_to_emu(1), ps.inch_to_emu(0.5))
                  for _ in range(5)]
        elems = [sh._element for sh in shapes]
        g = ps._group_xml(s, elems, "G_Test")
        self.assertIsNotNone(g)
        self.assertEqual(len(g.shapes), 5, "分组后子元素数应为 5")

    def test_group_name_set(self):
        prs = new_prs()
        s = white_slide(prs)
        sh = s.shapes.add_textbox(0, 0, ps.inch_to_emu(1), ps.inch_to_emu(0.5))
        g = ps._group_xml(s, [sh._element], "MyGroup")
        self.assertEqual(g.name, "MyGroup")


if __name__ == "__main__":
    unittest.main(verbosity=2)
