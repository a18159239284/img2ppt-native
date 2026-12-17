# -*- coding: utf-8 -*-
"""测试类 4 · 多页 PPT 验证测试（V4.0 阶段1）。

原版强制单页（len(prs.slides) != 1 直接 return False），
且 L2 色值白名单只读 ppt/slides/slide1.xml —— 第 2 页起完全不被检查。
V4.0 改为逐页检查。
"""

import unittest

from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches

from helpers import (ps, vp, new_prs, white_slide, TempDir,
                     run_verify, results_of, status_of, has_status)


class TestMultiPageBasic(unittest.TestCase):
    def _build(self, d, n_pages, page_fn=None):
        path = d / "multi.pptx"
        prs = new_prs()
        for i in range(n_pages):
            slide = white_slide(prs)
            if page_fn:
                page_fn(prs, slide, i)
            else:
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        prs.save(str(path))
        return path

    def test_two_pages_accepted(self):
        """★ 原版会直接 return False；V4.0 必须接受多页。"""
        with TempDir() as d:
            p = self._build(d, 2)
            r = run_verify(p)
        self.assertEqual(r.meta["slides"], 2)
        self.assertNotIn("期望 1 页", str([x.message for x in r.results]))

    def test_five_pages_accepted(self):
        with TempDir() as d:
            p = self._build(d, 5)
            r = run_verify(p)
        self.assertEqual(r.meta["slides"], 5)

    def test_l1_counts_all_pages(self):
        """L1 统计必须覆盖全部页，不是只算第 1 页。"""
        def fn(prs, slide, i):
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        with TempDir() as d:
            p = self._build(d, 3, fn)
            r = run_verify(p)
        msg = results_of(r, "L1")[0].message
        # 3 页 × 3 个 = 9 个顶层 shape
        self.assertIn("顶层shape=9", msg, msg)

    def test_empty_deck(self):
        """0 页的 PPTX 不应崩溃。"""
        with TempDir() as d:
            path = d / "empty.pptx"
            prs = new_prs()
            prs.save(str(path))
            r = run_verify(path)
        self.assertEqual(r.meta["slides"], 0)


class TestL2ScansAllPages(unittest.TestCase):
    """★ L2 原版只读 slide1.xml，第 2 页的违规色值完全检测不到。"""

    def test_violation_on_page2_detected(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            # 第 1 页：合规
            s1 = white_slide(prs)
            sh1 = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            sh1.fill.solid()
            sh1.fill.fore_color.rgb = ps.RED
            # 第 2 页：违规色值
            s2 = white_slide(prs)
            sh2 = s2.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            sh2.fill.solid()
            sh2.fill.fore_color.rgb = RGBColor(0x12, 0x34, 0x56)
            prs.save(str(path))
            r = run_verify(path)

        self.assertTrue(has_status(r, "L2", vp.Status.FAIL),
                        "第 2 页的违规色值必须被检测到（原版只读 slide1.xml 会漏）")
        fails = [x for x in results_of(r, "L2") if x.status == vp.Status.FAIL]
        self.assertTrue(any(x.page == 2 for x in fails),
                        "FAIL 必须归属到第 2 页")

    def test_violation_on_page3_detected(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            for i in range(3):
                s = white_slide(prs)
                sh = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
                sh.fill.solid()
                sh.fill.fore_color.rgb = (ps.RED if i < 2
                                          else RGBColor(0xAB, 0xCD, 0xEF))
            prs.save(str(path))
            r = run_verify(path)
        fails = [x for x in results_of(r, "L2") if x.status == vp.Status.FAIL]
        self.assertTrue(any(x.page == 3 for x in fails))

    def test_all_pages_clean_pass(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            for _ in range(3):
                s = white_slide(prs)
                sh = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
                sh.fill.solid()
                sh.fill.fore_color.rgb = ps.RED
            prs.save(str(path))
            r = run_verify(path)
        self.assertFalse(has_status(r, "L2", vp.Status.FAIL))
        passes = [x for x in results_of(r, "L2") if x.status == vp.Status.PASS]
        self.assertEqual(len(passes), 3, "3 页应各有一条 PASS 记录")


class TestL3ScansAllPages(unittest.TestCase):
    def test_red_fill_on_page2_detected(self):
        """第 2 页的无出处红填充必须被检出（WARNING）。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            s1 = white_slide(prs)
            s1.shapes.add_textbox(0, 0, 914400, 457200)
            s2 = white_slide(prs)
            sh = s2.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            sh.name = "Unregistered"
            sh.fill.solid()
            sh.fill.fore_color.rgb = ps.RED
            prs.save(str(path))
            r = run_verify(path)
        uns = [x for x in results_of(r, "L3") if "无出处" in x.name]
        self.assertTrue(uns, "第 2 页红填充必须被检出")
        self.assertIn("p2", " ".join(uns[0].evidence))


class TestL4L8L9AllPages(unittest.TestCase):
    def test_l4_statistics_cover_all_pages(self):
        """★ R-02：L4 判定为 SKIPPED，但统计仍须覆盖全部页。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            for _ in range(3):
                s = white_slide(prs)
                b = s.shapes.add_textbox(0, 0, 914400, 457200)
                b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            prs.save(str(path))
            r = run_verify(path)
        stats = [x for x in results_of(r, "L4") if "统计" in x.name]
        self.assertTrue(stats, "统计条必须存在")
        self.assertIn("段落 3 个", stats[0].message,
                      "3 页各 1 段应统计为 3 段")

    def test_l4_judgement_skipped_without_baseline(self):
        """无原图基准 → L4 判定必须 SKIPPED（不得报"非左对齐 N 处"）。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            for _ in range(3):
                s = white_slide(prs)
                b = s.shapes.add_textbox(0, 0, 914400, 457200)
                b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            prs.save(str(path))
            r = run_verify(path)
        judge = [x for x in results_of(r, "L4") if x.name == "文本排版"]
        self.assertTrue(judge)
        self.assertEqual(judge[0].status, vp.Status.SKIPPED)
        all_msg = " ".join(x.message for x in results_of(r, "L4"))
        self.assertNotIn("非左对齐", all_msg)

    def test_l9_detects_ungrouped_page(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            # 第 1 页有分组
            s1 = white_slide(prs)
            shapes = [s1.shapes.add_textbox(0, 0, 914400, 457200) for _ in range(3)]
            ps.group_elements_xml(s1, [x._element for x in shapes], "G1")
            # 第 2 页无分组
            s2 = white_slide(prs)
            for _ in range(3):
                s2.shapes.add_textbox(0, 0, 914400, 457200)
            prs.save(str(path))
            r = run_verify(path)
        self.assertTrue(has_status(r, "L9", vp.Status.WARNING),
                        "第 2 页未分组应被检出")
        ungrouped = [x for x in results_of(r, "L9") if "未分组" in x.name]
        ev = ungrouped[0].evidence
        self.assertTrue(any("p2" in e for e in ev), ev)


class TestL7MultiPageTable(unittest.TestCase):
    def test_table_on_page2_satisfies_expect_table(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            s1 = white_slide(prs)
            s1.shapes.add_textbox(0, 0, 914400, 457200)
            s2 = white_slide(prs)
            ps.render_native_table(s2, 0.8, 1.4, 6.0, 2.0, [["a", "b"], ["1", "2"]])
            prs.save(str(path))
            r = run_verify(path, expect_table=True)
        self.assertTrue(has_status(r, "L7", vp.Status.PASS),
                        "表格在第 2 页也应满足 expect-table")

    def test_no_table_anywhere_fail(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            for _ in range(2):
                s = white_slide(prs)
                s.shapes.add_textbox(0, 0, 914400, 457200)
            prs.save(str(path))
            r = run_verify(path, expect_table=True)
        self.assertTrue(has_status(r, "L7", vp.Status.FAIL))


if __name__ == "__main__":
    unittest.main(verbosity=2)
