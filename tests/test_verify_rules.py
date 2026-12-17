# -*- coding: utf-8 -*-
"""测试类 3 · L1-L10 验证规则测试（V4.0 阶段1）。

每一级都必须有**正例与反例**，反例是真实构造的违规输入，不是断言代码里有检查。
"""

import unittest

from pptx.util import Inches, Emu
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE

from helpers import (ps, vp, new_prs, white_slide, TempDir, make_test_image,
                     run_verify, results_of, status_of, has_status)


class VerifyCase(unittest.TestCase):
    """公共：建 PPTX → 保存 → 跑 verify。"""

    def build_and_verify(self, build_fn, **kwargs):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            build_fn(prs, slide)
            prs.save(str(path))
            return run_verify(path, **kwargs)


# ===========================================================================
class TestL1Structure(VerifyCase):
    def test_counts_reported(self):
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L1", vp.Status.INFO))
        self.assertEqual(r.meta["slides"], 1)

    def test_expected_match_pass(self):
        def build(prs, slide):
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, expected={"shapes": 3})
        self.assertTrue(has_status(r, "L1", vp.Status.PASS))

    def test_expected_mismatch_warning(self):
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, expected={"shapes": 99})
        self.assertTrue(has_status(r, "L1", vp.Status.WARNING),
                        "expected 不符应 WARNING")

    def test_expected_mismatch_strict_fail(self):
        """strict 下 expected 不符必须升级为 FAIL。"""
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, expected={"shapes": 99}, strict=True)
        self.assertTrue(has_status(r, "L1", vp.Status.FAIL))


# ===========================================================================
class TestL2Color(VerifyCase):
    def test_allowed_color_pass(self):
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED          # D91820 在白名单
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L2", vp.Status.PASS))

    def test_disallowed_color_fail(self):
        """反例：真实构造一个白名单外色值。"""
        def build(prs, slide):
            from pptx.dml.color import RGBColor
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.fill.solid()
            s.fill.fore_color.rgb = RGBColor(0x12, 0x34, 0x56)   # 不在白名单
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L2", vp.Status.FAIL),
                        "白名单外色值必须 FAIL")

    def test_disallowed_color_no_strict_color_warning(self):
        def build(prs, slide):
            from pptx.dml.color import RGBColor
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.fill.solid()
            s.fill.fore_color.rgb = RGBColor(0x12, 0x34, 0x56)
        r = self.build_and_verify(build, strict_color=False)
        self.assertTrue(has_status(r, "L2", vp.Status.WARNING))


# ===========================================================================
class TestL3RedFill(VerifyCase):
    """L3 判据（V4.1 返工 · R-01）。

    新判据三分：
      - 合法（精确匹配登记表 / 原生图表）→ 不计问题
      - 遮挡型（红压文字 ≥30% 且红在上层）→ FAIL
      - 无出处型（名字不在登记表、不遮挡）→ WARNING（strict 下 FAIL）
    """

    def _l3(self, r):
        return [x for x in r.results if x.level == "L3"]

    def _summary(self, r):
        for x in self._l3(r):
            if x.name == "容器样式·汇总":
                return x
        return None

    def _by_name(self, r, key):
        return [x for x in self._l3(r) if key in x.name]

    # ---------------- 合法红 ----------------
    def test_no_red_fill_pass(self):
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.fill.solid()
            s.fill.fore_color.rgb = ps.WHITE
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))

    def test_registered_red_fill_is_legal_not_exempt(self):
        """★ D-2：组件库产出的红是**正确设计**，不是"豁免"。"""
        def build(prs, slide):
            ps.FILL_HEADER(slide, 0.3, 0.3, 4.0, 0.5, "banner")
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))
        msg = self._summary(r).message
        self.assertIn("合法 1", msg, msg)
        self.assertNotIn("豁免", msg, "不得再叫豁免")

    def test_pill_badge_legal(self):
        def build(prs, slide):
            ps.PILL_BADGE(slide, 0.3, 1.0, 2.0, 0.4, "胶囊")
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))

    def test_circle_num_legal(self):
        def build(prs, slide):
            ps.CIRCLE_NUM(slide, 1.0, 2.0, 0.3, 1)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))

    def test_border_header_lines_legal(self):
        def build(prs, slide):
            ps.BORDER_HEADER(slide, 0.3, 0.3, 12.7, 0.45, "标题")
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))
        self.assertIn("合法 2", self._summary(r).message)

    def test_chart_shape_legal(self):
        """R-05b：登记过的手绘图表柱判合法。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "bar_1"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))
        self.assertIn("合法 1", self._summary(r).message)

    # ---------------- 精确匹配（禁止子串）----------------
    def test_exact_match_not_substring(self):
        """★ R-01 验收：改名为 `Banner_随便乱加` 必须 WARNING，不得 PASS。

        审计方证据 3：原子串匹配实现把这类名字全部放行 → 等于没有校验。
        """
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Banner_随便乱加"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING),
                        "改名后的伪合法名必须 WARNING，不得 PASS")
        self.assertFalse(has_status(r, "L3", vp.Status.PASS))

    def test_pill_badge_garbage_suffix_not_legal(self):
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "PILL_BADGE_垃圾块"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING))

    def test_group_card_garbage_suffix_not_legal(self):
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Group_Card_乱涂的"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING))

    def test_bar_wildcard_not_legal(self):
        """★ R-05b：不得把 bar_* 通配成合法。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "bar_随便什么"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING),
                        "bar_* 不得通配成合法")

    def test_legal_list_is_bounded(self):
        """登记表不得无限扩大；且必须与 ppt_styles 一致。"""
        self.assertEqual(len(vp.LEGAL_RED_FILL_NAMES),
                         len(ps.LEGAL_RED_FILL_NAMES))
        self.assertEqual(vp.LEGAL_RED_FILL_NAMES, ps.LEGAL_RED_FILL_NAMES)
        self.assertEqual(vp.CHART_SHAPE_NAMES, ps.CHART_SHAPE_NAMES)
        self.assertEqual(len(vp.CHART_SHAPE_NAMES), 4, "手绘图表命名域固定 4 项")

    # ---------------- 遮挡型 ----------------
    def test_occluding_red_fill_fail(self):
        """★ R-01 验收：构造"红块压文字"必须 FAIL。

        这正是阶段0 demo 的 bug 形状：红块在 spTree 中位于文字之后，
        且矩形重叠 ≥30% → 文字被压不可见。
        """
        def build(prs, slide):
            t = slide.shapes.add_textbox(0, 0, Emu(1828800), Emu(457200))
            t.text_frame.text = "被压住的文字"
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0,
                                       Emu(1828800), Emu(457200))
            s.name = "Occluder"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.FAIL),
                        "红块压文字必须 FAIL")
        occ = self._by_name(r, "遮挡")
        self.assertTrue(occ, "必须有遮挡型记录")
        self.assertIn("遮挡文字 1 处", occ[0].message)
        self.assertIn("压住文本", " ".join(occ[0].evidence),
                      "evidence 必须指明被压住的文本 shape")

    def test_red_banner_text_above_not_occluding(self):
        """红底白字（文字在红块之上）不构成遮挡。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0,
                                       Emu(1828800), Emu(457200))
            s.name = "NotRegistered_Banner"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
            t = slide.shapes.add_textbox(0, 0, Emu(1828800), Emu(457200))
            t.text_frame.text = "文字在红块之上"
        r = self.build_and_verify(build)
        self.assertFalse(has_status(r, "L3", vp.Status.FAIL),
                         "文字在红块之上不构成遮挡，不得 FAIL")

    def test_red_block_own_text_not_self_occluding(self):
        """红块自身带文字（红底白字）不算自遮挡。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0,
                                       Emu(1828800), Emu(457200))
            s.name = "Banner"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
            s.text_frame.text = "白字标题"
        r = self.build_and_verify(build)
        self.assertFalse(has_status(r, "L3", vp.Status.FAIL))

    def test_small_overlap_below_threshold_not_occluding(self):
        """重叠 <30% 不判遮挡。"""
        def build(prs, slide):
            t = slide.shapes.add_textbox(0, 0, Emu(9144000), Emu(4572000))
            t.text_frame.text = "大文本框"
            # 红块只覆盖文本框很小一部分（<30%）
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0,
                                       Emu(914400), Emu(457200))
            s.name = "SmallRed"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertFalse(has_status(r, "L3", vp.Status.FAIL),
                         "重叠 <30% 不得判遮挡")

    # ---------------- 无出处型 ----------------
    def test_unregistered_red_fill_warning(self):
        """无出处 → WARNING（不是 FAIL）。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Random_Decor"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING),
                        "无出处应 WARNING")

    def test_unsourced_strict_fail(self):
        """strict 下无出处升级为 FAIL。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Random_Decor"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build, strict=True)
        self.assertTrue(has_status(r, "L3", vp.Status.FAIL),
                        "strict 下无出处必须 FAIL")

    def test_unsourced_evidence_has_coords(self):
        """evidence 必须输出 name + 坐标 + 尺寸（供人工判）。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Random_Decor"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        uns = self._by_name(r, "无出处")
        self.assertTrue(uns)
        ev = uns[0].evidence[0]
        self.assertIn("name=", ev)
        self.assertIn("in 尺寸=", ev)

    def test_detection_not_swallowed_by_line_error(self):
        """★ 核心回归：line.color.rgb 抛异常时 fill 检测不能被一起吞掉。

        原版把 fill 与 line 包在同一 try，except 里 continue，
        导致整个 shape 被跳过、红填充漏检。
        """
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Unregistered_Red"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED
            # 不设 line 颜色 → sh.line.color.rgb 会抛 _NoneColor
        r = self.build_and_verify(build)
        uns = self._by_name(r, "无出处")
        self.assertTrue(uns, "line 抛异常时 fill 检测仍必须生效（原版会漏检）")
        self.assertIn("无出处 1 处", uns[0].message)

    def test_multiple_unsourced_counted(self):
        def build(prs, slide):
            for i in range(4):
                s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,
                                           i * 1000000, 0, 914400, 457200)
                s.name = "Decor_%d" % i
                s.fill.solid()
                s.fill.fore_color.rgb = ps.RED
        r = self.build_and_verify(build)
        msg = self._summary(r).message
        self.assertIn("无出处 4", msg, msg)
        uns = self._by_name(r, "无出处")
        self.assertIn("无出处 4 处", uns[0].message)

    def test_mixed_legal_and_unsourced(self):
        def build(prs, slide):
            ps.FILL_HEADER(slide, 0.3, 0.3, 4.0, 0.5, "banner")   # 合法
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 2000000, 914400, 457200)
            s.name = "Bad_Decor"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.RED                          # 无出处
        r = self.build_and_verify(build)
        msg = self._summary(r).message
        self.assertIn("合法 1", msg)
        self.assertIn("无出处 1", msg)
        self.assertTrue(has_status(r, "L3", vp.Status.WARNING))

    # ---------------- 边界 ----------------
    def test_dark_red_not_counted(self):
        """L3 只卡主红 D91820，深红 9B0A10 不算。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.name = "Whatever"
            s.fill.solid()
            s.fill.fore_color.rgb = ps.DARK_RED
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))

    def test_gradient_fill_not_counted(self):
        """fill.type != 1（渐变/无填充）不应误报。"""
        def build(prs, slide):
            s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
            s.fill.background()   # 无填充
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS))


# ===========================================================================
class TestL4Alignment(VerifyCase):
    """L4 判据（V4.1 返工 · R-02）。

    删除"设计要求左对齐为主"内置前提；无原图基准 → SKIPPED。
    """

    def _l4(self, r):
        return [x for x in r.results if x.level == "L4"]

    def _judge(self, r):
        """取判定条（name 恰为"文本排版"，排除"·统计"）。"""
        for x in self._l4(r):
            if x.name == "文本排版":
                return x
        return None

    def test_no_baseline_skipped(self):
        """★ R-02 验收：无原图基准 → SKIPPED，不得判错。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build)
        j = self._judge(r)
        self.assertIsNotNone(j)
        self.assertEqual(j.status, vp.Status.SKIPPED,
                         "无基准必须 SKIPPED")
        self.assertIn("缺原图基准", j.message)

    def test_no_baseline_never_warns_or_fails(self):
        """无基准时不得出现任何 WARNING / FAIL。"""
        def build(prs, slide):
            for al in (PP_ALIGN.CENTER, PP_ALIGN.RIGHT, PP_ALIGN.LEFT):
                b = slide.shapes.add_textbox(0, 0, 914400, 457200)
                b.text_frame.paragraphs[0].alignment = al
        r = self.build_and_verify(build)
        for x in self._l4(r):
            self.assertNotIn(x.status, (vp.Status.WARNING, vp.Status.FAIL),
                             "无基准不得判错：%s" % x.message)

    def test_no_non_left_align_message(self):
        """不得再出现"非左对齐 N 处"这种内置审美表述。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build)
        all_msg = " ".join(x.message for x in self._l4(r))
        self.assertNotIn("非左对齐", all_msg)
        self.assertNotIn("设计要求左对齐为主", all_msg)

    def test_statistics_still_reported(self):
        """统计仍输出（INFO），供人工参考。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build)
        stats = [x for x in self._l4(r) if "统计" in x.name]
        self.assertTrue(stats, "统计条必须存在")
        self.assertEqual(stats[0].status, vp.Status.INFO)

    def test_align_distribution_reported(self):
        """对齐分布必须如实统计（不判定）。"""
        def build(prs, slide):
            for al in (PP_ALIGN.CENTER, PP_ALIGN.CENTER, PP_ALIGN.LEFT):
                b = slide.shapes.add_textbox(0, 0, 914400, 457200)
                b.text_frame.paragraphs[0].alignment = al
        r = self.build_and_verify(build)
        stats = [x for x in self._l4(r) if "统计" in x.name][0]
        self.assertIn("CENTER", stats.message)
        self.assertIn("LEFT", stats.message)

    def test_role_classification_reported(self):
        """分角色统计（标题/正文/数字标签/表格单元格）。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.text_frame.text = "12345"
        r = self.build_and_verify(build)
        stats = [x for x in self._l4(r) if "统计" in x.name][0]
        self.assertIn("数字标签", stats.message)

    def test_with_baseline_mismatch_warning(self):
        """有基准时不符 → WARNING（basis=original_image）。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.name = "TitleBox"
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build, align_baseline={"TitleBox": "LEFT"})
        j = self._judge(r)
        self.assertEqual(j.status, vp.Status.WARNING)
        self.assertEqual(j.basis, vp.Basis.ORIGINAL_IMAGE.value)

    def test_with_baseline_match_pass(self):
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.name = "TitleBox"
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build, align_baseline={"TitleBox": "CENTER"})
        j = self._judge(r)
        self.assertEqual(j.status, vp.Status.PASS)

    def test_with_baseline_mismatch_strict_fail(self):
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, 914400, 457200)
            b.name = "TitleBox"
            b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = self.build_and_verify(build, strict=True,
                                  align_baseline={"TitleBox": "LEFT"})
        j = self._judge(r)
        self.assertEqual(j.status, vp.Status.FAIL,
                         "strict 下与基准不符必须 FAIL")


# ===========================================================================
class TestL5ShapeWhitelist(VerifyCase):
    def test_normal_shapes_pass(self):
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L5", vp.Status.PASS))

    def test_disallowed_shape_fail(self):
        """反例：真实构造一个白名单外图形（CHART）。"""
        def build(prs, slide):
            from pptx.chart.data import CategoryChartData
            from pptx.enum.chart import XL_CHART_TYPE
            cd = CategoryChartData()
            cd.categories = ["a", "b"]
            cd.add_series("s", (1, 2))
            slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,
                                   0, 0, 914400, 457200, cd)
        r = self.build_and_verify(build, fail_on_disallowed=True)
        self.assertTrue(has_status(r, "L5", vp.Status.FAIL),
                        "CHART 必须被拦下")

    def test_disallowed_shape_no_fail_flag_warning(self):
        def build(prs, slide):
            from pptx.chart.data import CategoryChartData
            from pptx.enum.chart import XL_CHART_TYPE
            cd = CategoryChartData()
            cd.categories = ["a"]
            cd.add_series("s", (1,))
            slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,
                                   0, 0, 914400, 457200, cd)
        r = self.build_and_verify(build, fail_on_disallowed=False)
        self.assertTrue(has_status(r, "L5", vp.Status.WARNING))


# ===========================================================================
class TestL6NativeCoverage(VerifyCase):
    def test_small_picture_pass(self):
        def build(prs, slide):
            pass
        with TempDir() as d:
            img = make_test_image(d / "s.png", 100, 100)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_picture(str(img), 0, 0, width=Inches(1.0))
            prs.save(str(path))
            r = run_verify(path)
        self.assertTrue(has_status(r, "L6", vp.Status.PASS))

    def test_wide_picture_fail(self):
        """反例：宽度超过页面 30% 的未标记 Picture = 截图作弊。"""
        with TempDir() as d:
            img = make_test_image(d / "big.png", 800, 600)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_picture(str(img), 0, 0, width=Inches(10.0))
            prs.save(str(path))
            r = run_verify(path)
        self.assertTrue(has_status(r, "L6", vp.Status.FAIL),
                        "超宽未标记 Picture 必须 FAIL")

    def test_wide_picture_with_photo_tag_pass(self):
        """带 Photo 标记的大图允许（真照片）。"""
        with TempDir() as d:
            img = make_test_image(d / "photo.png", 800, 600)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            pic = slide.shapes.add_picture(str(img), 0, 0, width=Inches(10.0))
            pic.name = "photo_01"
            prs.save(str(path))
            r = run_verify(path)
        self.assertTrue(has_status(r, "L6", vp.Status.PASS),
                        "带 photo 标记的大图应豁免")


# ===========================================================================
class TestL7Table(VerifyCase):
    def test_no_expect_table_info(self):
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L7", vp.Status.INFO),
                        "未声明 expect-table 时应为 INFO，不判定")

    def test_expect_table_missing_fail(self):
        """反例：声明有表格但 PPT 里没有 Table。"""
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, expect_table=True)
        self.assertTrue(has_status(r, "L7", vp.Status.FAIL))

    def test_expect_table_present_pass(self):
        def build(prs, slide):
            ps.render_native_table(slide, 0.8, 1.4, 6.0, 2.0,
                                   [["a", "b"], ["1", "2"]])
        r = self.build_and_verify(build, expect_table=True)
        self.assertTrue(has_status(r, "L7", vp.Status.PASS))


# ===========================================================================
class TestL8Overflow(VerifyCase):
    def test_short_text_pass(self):
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, Inches(4.0), Inches(1.0))
            b.text_frame.text = "短"
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L8", vp.Status.PASS))

    def test_long_text_in_small_box_warning(self):
        """反例：小框塞长文本 → 估算溢出。"""
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, Inches(1.0), Inches(0.3))
            b.text_frame.text = "这是一段非常非常长的文本内容" * 10
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L8", vp.Status.WARNING))

    def test_long_text_strict_fail(self):
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, Inches(1.0), Inches(0.3))
            b.text_frame.text = "长文本" * 40
        r = self.build_and_verify(build, strict=True)
        self.assertTrue(has_status(r, "L8", vp.Status.FAIL),
                        "strict 下 L8 必须 FAIL")

    def test_empty_text_not_overflow(self):
        def build(prs, slide):
            b = slide.shapes.add_textbox(0, 0, Inches(1.0), Inches(0.3))
            b.text_frame.text = ""
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L8", vp.Status.PASS))


# ===========================================================================
class TestL9Grouping(VerifyCase):
    """L9 分组（V4.1 返工 · R-06 修文案 bug + 补 basis）。"""

    def _l9(self, r):
        return [x for x in r.results if x.level == "L9"]

    def _summary(self, r):
        for x in self._l9(r):
            if x.name == "分组·汇总":
                return x
        return None

    def test_no_group_warning(self):
        """未分组有 SKILL.md 明文依据 → WARNING（basis=spec）。"""
        def build(prs, slide):
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L9", vp.Status.WARNING))
        ungrouped = [x for x in self._l9(r) if "未分组" in x.name]
        self.assertEqual(ungrouped[0].basis, vp.Basis.SPEC.value)

    def test_normal_group_pass(self):
        def build(prs, slide):
            shapes = [slide.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                      for i in range(3)]
            ps.group_elements_xml(slide, [s._element for s in shapes], "G")
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L9", vp.Status.PASS))

    def test_over_grouped_intercepted_as_skipped(self):
        """★ 过度分组阈值 40 是经验值、无文档依据 → basis=none → 拦截为 SKIPPED。"""
        def build(prs, slide):
            shapes = [slide.shapes.add_textbox(0, i * 100000, 914400, 457200)
                      for i in range(50)]
            ps.group_elements_xml(slide, [s._element for s in shapes], "BigG")
        r = self.build_and_verify(build)
        over = [x for x in self._l9(r) if "过度分组" in x.name]
        self.assertTrue(over, "过度分组记录必须存在")
        self.assertEqual(over[0].status, vp.Status.SKIPPED,
                         "阈值无依据 → 不得判错")
        self.assertIn("[无基准·禁止判定]", over[0].message)
        self.assertEqual(len(r.intercepted), 1, "拦截必须留痕")

    def test_no_group_strict_fail(self):
        def build(prs, slide):
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, strict=True)
        self.assertTrue(has_status(r, "L9", vp.Status.FAIL))

    # ---------------- R-06：运算符优先级 bug ----------------
    def test_both_problems_summary_lists_both(self):
        """★ R-06 验收：两种问题并存时 summary 必须同时输出两项。

        原实现 ``A if C1 else [] + B if C2 else []`` 被解析为
        ``A if C1 else (B + D if C2 else E)``，导致漏掉"存在过度分组"。
        """
        def build(prs, slide):
            # 第 1 页：未分组
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
            # 第 2 页：过度分组
            s2 = prs.slides.add_slide(prs.slide_layouts[6])
            shapes = [s2.shapes.add_textbox(0, i * 100000, 914400, 457200)
                      for i in range(50)]
            ps.group_elements_xml(s2, [s._element for s in shapes], "BigG")
        r = self.build_and_verify(build)
        msg = self._summary(r).message
        self.assertIn("存在未分组页面", msg, msg)
        self.assertIn("存在过度分组", msg,
                      "★ 两种问题并存时不得漏掉过度分组（原 bug）")

    def test_single_problem_summary(self):
        """只有一种问题时 summary 只列那一项。"""
        def build(prs, slide):
            for _ in range(3):
                slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        msg = self._summary(r).message
        self.assertIn("存在未分组页面", msg)
        self.assertNotIn("存在过度分组", msg)

    def test_no_problem_summary_clean(self):
        def build(prs, slide):
            shapes = [slide.shapes.add_textbox(i * 1000000, 0, 914400, 457200)
                      for i in range(3)]
            ps.group_elements_xml(slide, [s._element for s in shapes], "G")
        r = self.build_and_verify(build)
        msg = self._summary(r).message
        self.assertIn("分组结构正常", msg)


# ===========================================================================
class TestL10PhotoIndependence(VerifyCase):
    def test_no_bbox_skipped_not_pass(self):
        """★ 无 photos_bbox 输入时必须 SKIPPED，不得虚假 PASS。"""
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build)
        self.assertTrue(has_status(r, "L10", vp.Status.SKIPPED),
                        "无 bbox 输入必须 SKIPPED，不能 PASS")
        self.assertFalse(has_status(r, "L10", vp.Status.PASS))

    def test_bbox_covered_pass(self):
        """正例：bbox 区域被独立 PICTURE 覆盖。"""
        import json
        with TempDir() as d:
            img = make_test_image(d / "p.png", 400, 300)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            pic = slide.shapes.add_picture(str(img), Inches(2.0), Inches(2.0),
                                           width=Inches(2.0), height=Inches(1.5))
            pic.name = "photo_01"
            prs.save(str(path))
            bbox = d / "bbox.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "photo_01", "bbox": [2.0, 2.0, 4.0, 3.5]}],
                "unit": "inch"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.PASS), results_of(r, "L10")[0].message)

    def test_bbox_not_covered_fail(self):
        """反例：声明了照片但没有独立 PICTURE（被吞进大图/缺失）。"""
        import json
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            prs.save(str(path))
            bbox = d / "bbox.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "photo_01", "bbox": [2.0, 2.0, 4.0, 3.5]}],
                "unit": "inch"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL))

    def test_big_background_not_counted_as_independent(self):
        """反例：整页大背景不能算独立照片。"""
        import json
        with TempDir() as d:
            img = make_test_image(d / "bg.png", 800, 600)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            # V4.1 返工 R-04：用标准 EMU，不用「英寸 13.333」写法
            slide.shapes.add_picture(str(img), 0, 0,
                                     width=Emu(ps.CANVAS_16_9_EMU[0]),
                                     height=Emu(ps.CANVAS_16_9_EMU[1]))
            prs.save(str(path))
            bbox = d / "bbox.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "photo_01", "bbox": [1.0, 1.0, 3.0, 3.0]}],
                "unit": "inch"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL),
                        "大背景不能算独立照片")

    def test_bbox_file_missing_fail(self):
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        r = self.build_and_verify(build, photos_bbox="/不存在的路径/bbox.json")
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL),
                        "bbox 文件不存在应 FAIL 而不是崩")

    def test_empty_photos_skipped(self):
        import json
        def build(prs, slide):
            slide.shapes.add_textbox(0, 0, 914400, 457200)
        with TempDir() as d:
            bbox = d / "bbox.json"
            bbox.write_text(json.dumps({"photos": []}), encoding="utf-8")
            r = self.build_and_verify(build, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.SKIPPED))


# ===========================================================================
class TestStrictReallyWorks(unittest.TestCase):
    """★ strict 必须真正影响结果 —— 原版加不加输出逐字相同。"""

    def _pptx_with_soft_violations(self, d):
        path = d / "soft.pptx"
        prs = new_prs()
        slide = white_slide(prs)
        b = slide.shapes.add_textbox(0, 0, Inches(1.0), Inches(0.3))
        b.text_frame.text = "长文本" * 40
        b.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        prs.save(str(path))
        return path

    def test_default_vs_strict_differ(self):
        with TempDir() as d:
            p = self._pptx_with_soft_violations(d)
            r_default = run_verify(p)
            r_strict = run_verify(p, strict=True)
        self.assertNotEqual(r_default.counts, r_strict.counts,
                            "strict 必须改变结果统计")
        self.assertEqual(r_default.counts["FAIL"], 0)
        self.assertGreater(r_strict.counts["FAIL"], 0)

    def test_exit_code_differs(self):
        with TempDir() as d:
            p = self._pptx_with_soft_violations(d)
            r_default = run_verify(p)
            r_strict = run_verify(p, strict=True)
        self.assertEqual(r_default.exit_code, 0)
        self.assertEqual(r_strict.exit_code, 2)

    def test_strict_message_marked(self):
        with TempDir() as d:
            p = self._pptx_with_soft_violations(d)
            r = run_verify(p, strict=True)
        upgraded = [x for x in r.results
                    if x.soft and x.status == vp.Status.FAIL]
        self.assertTrue(upgraded, "strict 升级项应存在")
        for x in upgraded:
            self.assertIn("[strict 升级]", x.message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
