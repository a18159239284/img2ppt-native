# -*- coding: utf-8 -*-
"""测试类 6 · 分组功能测试（V4.0 阶段1）。

重点验证阶段0 实测发现的缺陷已修复：
  - 原版 group_elements(shape_ids) 连续调用 4 次 → 4 个 Group 全部装错内容
  - 前 3 个 Group 被嵌套吞入第 4 个
  - 第 2 张卡片文字被 z-order 遮挡，渲染不可见
"""

import unittest
import warnings

from pptx.enum.shapes import MSO_SHAPE_TYPE

from helpers import ps, new_prs, white_slide, TempDir, run_verify, results_of


class TestGroupElementsXml(unittest.TestCase):
    """新接口 group_elements_xml(elements)。"""

    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)

    def _add(self, n, dx=1000000):
        return [self.slide.shapes.add_textbox(i * dx, 0, 914400, 457200)
                for i in range(n)]

    def test_all_elements_kept(self):
        shapes = self._add(6)
        g = ps.group_elements_xml(self.slide, [s._element for s in shapes], "G")
        self.assertEqual(len(g.shapes), 6, "分组必须保留全部 6 个元素")

    def test_empty_returns_none(self):
        self.assertIsNone(ps.group_elements_xml(self.slide, [], "G"))

    def test_group_is_top_level(self):
        shapes = self._add(3)
        ps.group_elements_xml(self.slide, [s._element for s in shapes], "G")
        tops = list(self.slide.shapes)
        self.assertEqual(len(tops), 1, "分组后顶层应只剩 1 个 Group")
        self.assertEqual(tops[0].shape_type, MSO_SHAPE_TYPE.GROUP)

    def test_group_name(self):
        shapes = self._add(2)
        g = ps.group_elements_xml(self.slide, [s._element for s in shapes], "MyGroup")
        self.assertEqual(g.name, "MyGroup")

    def test_text_content_preserved(self):
        shapes = self._add(3)
        for i, s in enumerate(shapes):
            s.text_frame.text = "文本%d" % i
        g = ps.group_elements_xml(self.slide, [s._element for s in shapes], "G")
        texts = sorted(sh.text_frame.text for sh in g.shapes)
        self.assertEqual(texts, ["文本0", "文本1", "文本2"])

    def test_z_order_preserved(self):
        """★ 元素在 Group 内的顺序必须与传入顺序一致（决定遮挡关系）。"""
        shapes = self._add(4)
        for i, s in enumerate(shapes):
            s.text_frame.text = "T%d" % i
        g = ps.group_elements_xml(self.slide, [s._element for s in shapes], "G")
        order = [sh.text_frame.text for sh in g.shapes]
        self.assertEqual(order, ["T0", "T1", "T2", "T3"],
                         "Group 内元素顺序必须保持传入顺序，实际 %s" % order)

    def test_multiple_groups_independent(self):
        """多次调用 group_elements_xml（用 _element）必须互不干扰。"""
        a = self._add(3, dx=0)
        b = self._add(3, dx=3000000)
        ga = ps.group_elements_xml(self.slide, [s._element for s in a], "GA")
        gb = ps.group_elements_xml(self.slide, [s._element for s in b], "GB")
        self.assertEqual(len(ga.shapes), 3)
        self.assertEqual(len(gb.shapes), 3)
        tops = list(self.slide.shapes)
        self.assertEqual(len(tops), 2, "应产生 2 个独立顶层 Group")

    def test_mixed_element_types(self):
        """不同类型元素（文本框/形状/表格）可混合分组。"""
        t = self.slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.slide.shapes.add_shape(1, 1000000, 0, 914400, 457200)
        tbl = ps.render_native_table(self.slide, 0, 1000000, 3.0, 1.0,
                                     [["a"], ["b"]])
        g = ps.group_elements_xml(self.slide,
                                  [t._element, r._element, tbl._element], "GMix")
        self.assertEqual(len(g.shapes), 3)


class TestGroupElementsDeprecated(unittest.TestCase):
    """旧接口 group_elements(shape_ids) —— 保留兼容但必须告警。"""

    def setUp(self):
        self.prs = new_prs()
        self.slide = white_slide(self.prs)

    def test_emits_user_warning(self):
        """★ 必须是 UserWarning（默认可见），不是 DeprecationWarning（默认静默）。"""
        shapes = [self.slide.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                  for i in range(3)]
        ids = [s.shape_id for s in shapes]
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            ps.group_elements(self.slide, ids, "G")
        cats = [x.category for x in w]
        self.assertIn(UserWarning, cats,
                      "必须发 UserWarning，实际类别：%s" % cats)
        self.assertNotIn(DeprecationWarning, cats,
                         "不应再用 DeprecationWarning（Python 默认静默）")

    def test_warns_even_for_single_shape(self):
        """原版 len>=3 才警告；V4.0 改为无条件警告。"""
        s = self.slide.shapes.add_textbox(0, 0, 914400, 457200)
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            ps.group_elements(self.slide, [s.shape_id], "G")
        self.assertTrue(any(issubclass(x.category, UserWarning) for x in w),
                        "单 shape 也应警告")

    def test_still_functional(self):
        """旧接口仍可用（不得直接崩）。"""
        shapes = [self.slide.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                  for i in range(3)]
        ids = [s.shape_id for s in shapes]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            g = ps.group_elements(self.slide, ids, "G")
        self.assertIsNotNone(g, "旧接口必须仍能返回 Group")

    def test_empty_ids_returns_none(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.assertIsNone(ps.group_elements(self.slide, [], "G"))


class TestSingleGroupDemoPattern(unittest.TestCase):
    """★ 复现阶段0 缺陷并验证修复：单次 group 不会装错内容、不会遮挡文字。"""

    def test_four_sequential_groups_wrong_content_regression(self):
        """反例演示：旧接口连续多次调用会装错内容、丢前导 shape、产生嵌套。

        这个测试**记录缺陷行为**，不是断言它正确 —— 用来证明缺陷真实存在。
        实测行为（阶段1 复现）：
          - slide.shapes[sid] 按 spTree **位置**索引，不是 Shape ID
          - 前导 shape 留在顶层没被分组
          - Group 内装的是错位的 shape
          - 后续 Group 被嵌套进最后一个 Group
        """
        prs = new_prs()
        slide = white_slide(prs)
        groups = []
        for gi, n in enumerate((1, 1, 1, 11)):
            ids = []
            for i in range(n):
                sh = slide.shapes.add_textbox(0, (gi * 10 + i) * 300000, 914400, 457200)
                sh.text_frame.text = "G%d_%d" % (gi, i)
                ids.append(sh.shape_id)
            groups.append(ids)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for gi, ids in enumerate(groups):
                ps.group_elements(slide, ids, "Group%d" % gi)

        tops = list(slide.shapes)
        # 缺陷特征 1：有 shape 留在顶层没被分组
        loose = [t for t in tops if t.shape_type != MSO_SHAPE_TYPE.GROUP]
        self.assertGreater(len(loose), 0,
                           "旧接口应留下未分组的顶层 shape（缺陷特征），实际顶层 %d 个"
                           % len(tops))

        # 缺陷特征 2：最后一个 Group 内出现嵌套 Group
        last_group = [t for t in tops if t.shape_type == MSO_SHAPE_TYPE.GROUP][-1]
        nested = [sh.name for sh in last_group.shapes
                  if sh.shape_type == MSO_SHAPE_TYPE.GROUP]
        self.assertGreater(len(nested), 0,
                           "应出现嵌套 Group（缺陷特征），实际 %s" % nested)

        # 缺陷特征 3：Group 内文本不是预期的全部 14 条（装错 + 丢失）
        texts = [sh.text_frame.text for sh in last_group.shapes
                 if hasattr(sh, "text_frame") and sh.has_text_frame
                 and sh.text_frame.text]
        all_expected = {"G%d_%d" % (g, i) for g, n in enumerate((1, 1, 1, 11))
                       for i in range(n)}
        missing = all_expected - set(texts)
        self.assertGreater(len(missing), 0,
                           "应有文本丢失（缺陷特征），实际丢失 %s" % sorted(missing))

    def test_single_group_xml_correct_content(self):
        """★ 正例：单次 group_elements_xml 全部元素正确归属、无嵌套。"""
        prs = new_prs()
        slide = white_slide(prs)
        elems = []
        for i, name in enumerate(("HEADER", "TABLE", "BODY", "BOTTOM")):
            s = slide.shapes.add_textbox(0, i * 1000000, 914400, 457200)
            s.text_frame.text = name
            elems.append(s._element)

        g = ps.group_elements_xml(slide, elems, "Group_Page_Full")

        tops = list(slide.shapes)
        self.assertEqual(len(tops), 1, "应只有 1 个顶层 Group")
        self.assertEqual(tops[0].name, "Group_Page_Full")
        self.assertEqual(len(g.shapes), 4, "4 个元素全部在 Group 内")
        nested = [sh for sh in g.shapes if sh.shape_type == MSO_SHAPE_TYPE.GROUP]
        self.assertEqual(len(nested), 0, "不应有任何嵌套 Group")
        texts = sorted(sh.text_frame.text for sh in g.shapes)
        self.assertEqual(texts, ["BODY", "BOTTOM", "HEADER", "TABLE"])

    def test_card_text_not_occluded_by_its_own_frame(self):
        """★ 回归：卡片框先画、文字后画 → 文字 z-order 在框之上，不被遮挡。

        阶段0 实测：第 2 张卡片文字被 z-order 更高的白色圆角矩形盖住。
        """
        prs = new_prs()
        slide = white_slide(prs)
        elems = []
        for i in range(3):
            sx = 0.8 + i * 3.9
            frame = ps.CARD_BORDER(slide, sx, 5.5, 3.6, 1.4)
            elems.append(frame._element)
            title = ps.LINE_TEXT(slide, sx, 5.6, 3.6, 0.3,
                                 [("卡片%d" % i, 11, True, ps.DARK_RED)])
            elems.append(title._element)
        ps.group_elements_xml(slide, elems, "Group_Page_Full")

        with TempDir() as d:
            path = d / "cards.pptx"
            prs.save(str(path))
            from pptx import Presentation
            p2 = Presentation(str(path))
            sl = p2.slides[0]
            group = list(sl.shapes)[0]
            names = [sh.name for sh in group.shapes]
            # 顺序必须是 框,文字,框,文字,框,文字
            self.assertEqual(names, ["CARD_BORDER", "LINE_TEXT"] * 3,
                             "z-order 必须保持创建顺序，实际 %s" % names)


class TestGroupVerifyIntegration(unittest.TestCase):
    """分组后的 PPTX 过 L9 校验。"""

    def test_single_group_passes_l9(self):
        prs = new_prs()
        slide = white_slide(prs)
        elems = []
        for i in range(5):
            s = slide.shapes.add_textbox(0, i * 500000, 914400, 457200)
            elems.append(s._element)
        ps.group_elements_xml(slide, elems, "G")
        with TempDir() as d:
            path = d / "t.pptx"
            prs.save(str(path))
            r = run_verify(path)
        from helpers import has_status, vp
        self.assertTrue(has_status(r, "L9", vp.Status.PASS),
                        results_of(r, "L9")[0].message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
