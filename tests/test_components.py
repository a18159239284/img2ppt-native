# -*- coding: utf-8 -*-
"""测试类 2 · 组件生成测试（V4.0 阶段1）。

覆盖 9 类基础组件 + NATIVE_TABLE + TEXTBOX + render_component 白名单入口。
重点验证：
  - 每个组件真的在 slide 上产生了 shape
  - 红色填充组件设置了 shape.name（L3 豁免前提）
  - OUTER_RING 保留子元素引用
  - CORNER_ICON 返回 shape（原版返回 None）
  - 所有坐标是整数 EMU
"""

import unittest

from helpers import ps, new_prs, white_slide, TempDir, make_test_image


class TestBasicComponents(unittest.TestCase):
    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)

    def _assert_int_emu(self, sh):
        for attr in ("left", "top", "width", "height"):
            v = getattr(sh, attr, None)
            self.assertIsInstance(v, int, "%s.%s 必须是 int EMU，实际 %r"
                                  % (sh.name, attr, type(v)))

    def test_border_header(self):
        s = ps.BORDER_HEADER(self.slide, 0.3, 0.3, 12.7, 0.45, "标题")
        self.assertIsNotNone(s)
        self._assert_int_emu(s)
        self.assertIn("标题", s.text_frame.text)

    def test_fill_header_sets_name(self):
        """FILL_HEADER 是红色填充，必须设 shape.name 才能被 L3 豁免。"""
        s = ps.FILL_HEADER(self.slide, 0.3, 0.3, 4.0, 0.5, "banner")
        self.assertEqual(s.name, "FILL_HEADER")
        self._assert_int_emu(s)

    def test_pill_badge_sets_name(self):
        s = ps.PILL_BADGE(self.slide, 0.3, 1.0, 2.0, 0.4, "胶囊")
        self.assertEqual(s.name, "PILL_BADGE")

    def test_circle_num_sets_name(self):
        s = ps.CIRCLE_NUM(self.slide, 1.0, 2.0, 0.3, 7)
        self.assertEqual(s.name, "CIRCLE_NUM")
        self.assertIn("7", s.text_frame.text)

    def test_card_border(self):
        s = ps.CARD_BORDER(self.slide, 0.5, 1.0, 3.0, 1.5)
        self.assertEqual(s.name, "CARD_BORDER")
        self._assert_int_emu(s)

    def test_chain_arrow(self):
        s = ps.CHAIN_ARROW(self.slide, 4.0, 2.0, 0.22, 0.20)
        self.assertEqual(s.name, "CHAIN_ARROW")
        self._assert_int_emu(s)

    def test_line_text(self):
        s = ps.LINE_TEXT(self.slide, 0.3, 0.85, 12.7, 0.3,
                         [("副标题", 13, True, ps.RED)])
        self.assertEqual(s.name, "LINE_TEXT")
        self.assertIn("副标题", s.text_frame.text)

    def test_outer_ring_keeps_children(self):
        """OUTER_RING 必须保留 label/icon 引用（原版丢弃，导致整页 group 后看不见）。"""
        ring = ps.OUTER_RING(self.slide, 3.0, 3.0, 0.5, label="环形标签")
        self.assertEqual(ring.name, "OUTER_RING")
        self.assertTrue(hasattr(ring, "_children"), "必须附加 _children 属性")
        self.assertEqual(len(ring._children), 1, "只有 label 时应有 1 个子元素")
        self.assertEqual(ring._children[0].name, "OUTER_RING_Label")
        self.assertIn("环形标签", ring._children[0].text_frame.text)

    def test_outer_ring_with_icon_and_label(self):
        with TempDir() as d:
            icon = make_test_image(d / "icon.png", 64, 64)
            ring = ps.OUTER_RING(self.slide, 3.0, 3.0, 0.5,
                                 icon_path=str(icon), label="标签")
            names = [c.name for c in ring._children]
            self.assertIn("OUTER_RING_Icon", names)
            self.assertIn("OUTER_RING_Label", names)
            self.assertEqual(len(ring._children), 2)

    def test_outer_ring_no_children_when_none(self):
        ring = ps.OUTER_RING(self.slide, 3.0, 3.0, 0.5)
        self.assertEqual(ring._children, [], "无 icon/label 时子元素应为空列表")

    def test_corner_icon_returns_shape(self):
        """CORNER_ICON 原版没有 return（隐式 None），必须返回 shape。"""
        with TempDir() as d:
            icon = make_test_image(d / "icon.png", 64, 64)
            s = ps.CORNER_ICON(self.slide, 1.0, 1.0, 1.0, 1.0, str(icon))
            self.assertIsNotNone(s, "CORNER_ICON 必须返回 shape，不能是 None")
            self.assertEqual(s.name, "CORNER_ICON")


class TestNativeTable(unittest.TestCase):
    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)
        self.data = [
            ["维度", "摘要要求", "商机信号"],
            ["算力", "构建全国一体算力网", "算力中心需求"],
            ["算法", "发展通用大模型", "行业模型落地窗口"],
        ]

    def test_creates_real_table(self):
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data)
        self.assertTrue(s.has_table)
        self.assertEqual(len(s.table.rows), 3)
        self.assertEqual(len(s.table.columns), 3)

    def test_header_content(self):
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data)
        self.assertEqual(s.table.cell(0, 0).text, "维度")
        self.assertEqual(s.table.cell(1, 0).text, "算力")

    def test_equal_column_widths_by_default(self):
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data)
        widths = [c.width for c in s.table.columns]
        self.assertEqual(len(set(widths)), 1, "默认应等宽，实际 %s" % widths)

    def test_custom_column_widths(self):
        """V4.0 新增：支持 style["col_widths"] 自定义列宽（案例 C 实战需求）。"""
        style = {"col_widths": [1.0, 2.0, 3.0]}
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data, style)
        widths = [c.width for c in s.table.columns]
        self.assertEqual(len(set(widths)), 3, "自定义列宽应各不相同，实际 %s" % widths)
        # 比例应保持 1:2:3
        total = sum(widths)
        self.assertAlmostEqual(widths[0] / total, 1 / 6, places=4)
        self.assertAlmostEqual(widths[2] / total, 3 / 6, places=4)

    def test_custom_col_widths_wrong_length_falls_back(self):
        """列宽数量不匹配时必须回退等宽，不报错。"""
        style = {"col_widths": [1.0, 2.0]}   # 只有 2 个但有 3 列
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data, style)
        widths = [c.width for c in s.table.columns]
        self.assertEqual(len(set(widths)), 1, "数量不匹配应回退等宽")

    def test_empty_data_raises(self):
        with self.assertRaises(ValueError):
            ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, [])

    def test_table_name_set(self):
        s = ps.render_native_table(self.slide, 0.8, 1.4, 11.7, 2.8, self.data)
        self.assertEqual(s.name, "NATIVE_TABLE")


class TestRenderTextbox(unittest.TestCase):
    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)

    def test_basic(self):
        s = ps.render_textbox(self.slide, 0.8, 4.4, 11.7, 0.9, "长文本内容")
        self.assertEqual(s.name, "TEXTBOX")
        self.assertIn("长文本内容", s.text_frame.text)

    def test_int_emu(self):
        s = ps.render_textbox(self.slide, 0.8, 4.4, 11.7, 0.9, "x")
        self.assertIsInstance(s.left, int)
        self.assertIsInstance(s.width, int)


class TestRenderComponent(unittest.TestCase):
    """render_component 白名单入口。"""

    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)

    def test_all_registered_types_exist(self):
        for key in ps.COMPONENT_REGISTRY:
            self.assertTrue(callable(ps.COMPONENT_REGISTRY[key]),
                            "%s 必须可调用" % key)

    def test_unknown_type_raises(self):
        with self.assertRaises(ValueError) as ctx:
            ps.render_component(self.slide, "NOT_EXIST")
        self.assertIn("不在白名单", str(ctx.exception))

    def test_registry_group_points_to_compat_entry(self):
        """registry 的 GROUP 必须走兼容入口，不能直接指向弃用函数。"""
        self.assertEqual(ps.COMPONENT_REGISTRY["GROUP"].__name__, "_group_entry")

    def test_group_via_registry_new_interface(self):
        shapes = [self.slide.shapes.add_textbox(0, 0, 914400, 457200)
                  for _ in range(3)]
        elems = [s._element for s in shapes]
        g = ps.render_component(self.slide, "GROUP",
                                elements=elems, group_name="G_New")
        self.assertIsNotNone(g)
        self.assertEqual(len(g.shapes), 3)

    def test_group_via_registry_old_interface_warns(self):
        """旧 shape_ids 接口仍可用，但必须发 UserWarning。"""
        import warnings
        shapes = [self.slide.shapes.add_textbox(0, 0, 914400, 457200)
                  for _ in range(3)]
        ids = [s.shape_id for s in shapes]
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            g = ps.render_component(self.slide, "GROUP",
                                    shape_ids=ids, group_name="G_Old")
        self.assertIsNotNone(g)
        self.assertTrue(any(issubclass(x.category, UserWarning) for x in w),
                        "旧接口必须发 UserWarning")

    def test_group_via_registry_no_args_raises(self):
        with self.assertRaises(ValueError):
            ps.render_component(self.slide, "GROUP", group_name="G")


class TestExports(unittest.TestCase):
    """__all__ 必须导出关键新接口。"""

    def test_group_elements_xml_exported(self):
        self.assertIn("group_elements_xml", ps.__all__)

    def test_group_elements_still_exported(self):
        self.assertIn("group_elements", ps.__all__)

    def test_px_to_emu_exported(self):
        self.assertIn("px_to_emu", ps.__all__)

    def test_detect_font_exported(self):
        self.assertIn("detect_font", ps.__all__)

    def test_star_import_gets_new_api(self):
        ns = {}
        exec("from ppt_styles import *", ns)
        self.assertIn("group_elements_xml", ns)
        self.assertIn("px_to_emu", ns)


if __name__ == "__main__":
    unittest.main(verbosity=2)
