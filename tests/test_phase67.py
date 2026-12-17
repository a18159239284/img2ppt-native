# -*- coding: utf-8 -*-
"""阶段6+7 测试：统一入口 / 场景模板 / Golden Set 回归口径。

覆盖
----
- C-1：build.py 统一入口（门禁 / tolerate / 退出码 / 职责边界）
- C-2：五类场景模板（生成 → 校验 → 渲染 → 边界报错）
- C-3：demo 两条路径 + 代码量量化对比的可复现性
- C-4：Golden Set 分级口径（结构级不得出视觉结论）
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

DEV = Path(__file__).resolve().parent.parent
if str(DEV) not in sys.path:
    sys.path.insert(0, str(DEV))

from schemas import model as M            # noqa: E402
from schemas import validator as V        # noqa: E402
from core import render as R              # noqa: E402
from templates import TEMPLATE_REGISTRY, render_template  # noqa: E402

import build as B                         # noqa: E402


def _schema(elements, relations=None, page_id="t"):
    return M.PageSchema(
        canvas=M.make_canvas("standard_16_9"),
        source=M.Source(width_px=1920, height_px=1080),
        elements=elements, relations=relations or [], page_id=page_id)


class TempDir:
    def __enter__(self):
        self._td = tempfile.TemporaryDirectory()
        return Path(self._td.name)

    def __exit__(self, *a):
        self._td.cleanup()


# ===========================================================================
# C-1 统一入口
# ===========================================================================
class TestBuildEntry(unittest.TestCase):
    """build.py 统一入口。"""

    def _good_schema(self, td):
        s = _schema([M.make_element(
            "t", "text", [100000, 200000, 3000000, 500000],
            content="标题", font_size_pt=16)])
        p = td / "page.json"
        s.save(p)
        return p

    def test_good_schema_builds(self):
        with TempDir() as td:
            sp = self._good_schema(td)
            rep = B.build(sp, td / "o.pptx", use_layout=False)
            self.assertEqual(rep.exit_code, B.EXIT_OK, rep.render_text())
            self.assertTrue((td / "o.pptx").exists())
            self.assertTrue(rep.schema_validation.ok)

    def test_bad_schema_blocked_by_gate(self):
        """Schema 有 ERROR → 默认拒绝渲染，exit=1，不产出文件。"""
        s = _schema([
            M.make_element("a", "rect", [0, 0, 1000000, 1000000], fill="FFFFFF"),
            M.make_element("b", "rect", [500000, 0, 1000000, 1000000],
                           fill="FFFFFF"),
        ])
        with TempDir() as td:
            sp = td / "bad.json"
            s.save(sp)
            rep = B.build(sp, td / "o.pptx", use_layout=False)
            self.assertEqual(rep.exit_code, B.EXIT_SCHEMA_FAIL)
            self.assertFalse((td / "o.pptx").exists(),
                             "门禁拒绝时不得产出 PPTX")

    def test_force_renders_bad_schema(self):
        s = _schema([
            M.make_element("a", "rect", [0, 0, 1000000, 1000000], fill="FFFFFF"),
            M.make_element("b", "rect", [500000, 0, 1000000, 1000000],
                           fill="FFFFFF"),
        ])
        with TempDir() as td:
            sp = td / "bad.json"
            s.save(sp)
            rep = B.build(sp, td / "o.pptx", use_layout=False, force=True)
            self.assertEqual(rep.exit_code, B.EXIT_OK)
            self.assertTrue((td / "o.pptx").exists())
            self.assertTrue(rep.forced, "force 必须被记录")

    def test_tolerate_does_not_change_judgement(self):
        """★ --tolerate 只影响退出码，不改 verify 判定。"""
        s = _schema([M.make_element(
            "t", "text", [100000, 200000, 3000000, 500000],
            content="小字", font_size_pt=6)])
        with TempDir() as td:
            sp = td / "p.json"
            s.save(sp)
            r1 = B.build(sp, td / "a.pptx", use_layout=False,
                         verify_after=True)
            self.assertEqual(r1.exit_code, B.EXIT_VERIFY_FAIL,
                             "6pt 字号必须让 L12 FAIL")
            r2 = B.build(sp, td / "b.pptx", use_layout=False,
                         verify_after=True, tolerate={"L12"})
            self.assertEqual(r2.exit_code, B.EXIT_OK, "tolerate 后退出码应变 0")
            # 关键：判定不变 —— L12 仍在报告里，且仍标 FAIL
            l12 = [r for r in r2.verify.results if r.level == "L12"]
            self.assertTrue(l12, "L12 结果必须仍在报告里")
            self.assertEqual(str(l12[0].status).split(".")[-1], "FAIL",
                             "tolerate 不得把 FAIL 改成 PASS")
            self.assertIn("L12", r2.tolerated)

    def test_missing_schema_raises(self):
        with self.assertRaises(FileNotFoundError):
            B.build(Path("/nonexistent/x.json"), "/tmp/o.pptx")

    def test_canvas_mode_override(self):
        s = _schema([M.make_element(
            "t", "text", [100000, 200000, 3000000, 500000],
            content="标题", font_size_pt=16)])
        with TempDir() as td:
            sp = td / "p.json"
            s.save(sp)
            rep = B.build(sp, td / "o.pptx", use_layout=False,
                          canvas_mode="source_ratio")
            self.assertEqual(rep.exit_code, B.EXIT_OK, rep.render_text())
            self.assertEqual(rep.schema_validation is not None, True)

    def test_no_visual_conclusion_without_ref(self):
        """★ 无基准图不得出具视觉结论（阶段1 纪律）。"""
        with TempDir() as td:
            sp = self._good_schema(td)
            rep = B.build(sp, td / "o.pptx", use_layout=False)
            self.assertIsNone(rep.visual_qa,
                              "不传 --ref 时不得产出视觉 QA 报告")

    def test_report_json_serializable(self):
        with TempDir() as td:
            sp = self._good_schema(td)
            rep = B.build(sp, td / "o.pptx", use_layout=False,
                          verify_after=True)
            d = rep.to_dict()
            json.dumps(d, ensure_ascii=False)   # 不抛即通过
            self.assertIn("steps", d)
            self.assertIn("exit_code", d)


# ===========================================================================
# C-2 五类场景模板
# ===========================================================================
class TestTemplates(unittest.TestCase):
    """五类场景模板。"""

    def test_registry_has_five_categories(self):
        """★ 六键覆盖五类（线性流程与飞轮同属「流程」类）。"""
        for k in ("capability_cards", "process_linear", "process_wheel",
                  "data_dashboard", "table_compare", "dense_text"):
            self.assertIn(k, TEMPLATE_REGISTRY, "缺模板 %s" % k)

    def test_unknown_template_raises(self):
        with self.assertRaises(KeyError):
            render_template("nope")

    def test_all_templates_validate_and_render(self):
        CASES = [
            ("capability_cards", dict(
                title="能力", subtitle="副",
                cards=[{"title": "A", "body": "a"},
                       {"title": "B", "body": "b"},
                       {"title": "C", "body": "c"}], cols=3)),
            ("process_linear", dict(title="流程",
                                    steps=["一", "二", "三"])),
            ("process_wheel", dict(title="飞轮", center="中心",
                                   nodes=["甲", "乙", "丙"])),
            ("data_dashboard", dict(
                title="看板",
                metrics=[{"label": "M", "value": "1"}],
                bars=[{"label": "1月", "value": 10},
                      {"label": "2月", "value": 20}])),
            ("table_compare", dict(title="表", headers=["A", "B"],
                                   rows=[["1", "2"]])),
            ("dense_text", dict(
                title="文",
                sections=[{"heading": "一", "paragraphs": ["正文内容"]}])),
        ]
        with TempDir() as td:
            for name, kw in CASES:
                with self.subTest(template=name):
                    s = render_template(name, **kw)
                    rep = V.validate(s)
                    self.assertTrue(rep.ok, "%s 校验失败：%s"
                                    % (name, rep.render()))
                    r = R.render_schema(s, td / ("%s.pptx" % name),
                                        use_layout=False)
                    self.assertTrue(r.ok, "%s 渲染失败：%s"
                                    % (name, r.render()))
                    self.assertEqual(len(r.skipped), 0,
                                     "%s 有跳过元素：%s" % (name, r.skipped))

    def test_subtitle_does_not_overlap_body(self):
        """★ 回归：副标题曾被正文压住（body_top 固定 1.15in）。"""
        s = render_template("capability_cards", title="标题",
                            subtitle="副标题",
                            cards=[{"title": "A", "body": "a"}], cols=1)
        sub = s.element_by_id("subtitle")
        card = s.element_by_id("card1_bg")
        self.assertIsNotNone(sub)
        self.assertLessEqual(sub.bbox_emu[1] + sub.bbox_emu[3],
                             card.bbox_emu[1],
                             "副标题底边必须在正文顶边之上")

    def test_wheel_center_text_inside_inner_ring(self):
        """★ 回归：中心白字曾被同心圆盖住（渲染顺序退化成 id 字母序）。"""
        s = render_template("process_wheel", title="飞轮", center="双核",
                            nodes=["甲", "乙", "丙"])
        ct = s.element_by_id("center_text")
        ring = s.element_by_id("ring3")
        self.assertIsNotNone(ct)
        # 文字框必须完全落在最内层圆内
        self.assertGreaterEqual(ct.bbox_emu[0], ring.bbox_emu[0])
        self.assertGreaterEqual(ct.bbox_emu[1], ring.bbox_emu[1])
        self.assertLessEqual(ct.bbox_emu[0] + ct.bbox_emu[2],
                             ring.bbox_emu[0] + ring.bbox_emu[2])
        self.assertLessEqual(ct.bbox_emu[1] + ct.bbox_emu[3],
                             ring.bbox_emu[1] + ring.bbox_emu[3])

    def test_wheel_sat_diameter_fits_longest_text(self):
        """★ 回归：「生态保障」曾折行溢出卫星圆。"""
        s = render_template("process_wheel", title="飞轮", center="核",
                            nodes=["建模", "生态保障", "培养"])
        sats = [e for e in s.elements if e.id.startswith("sat")]
        self.assertEqual(len(sats), 3)
        for sat in sats:
            # OVAL 文字框是内接正方形（边长 = 直径 × 0.707）
            inner = sat.bbox_emu[2] * 0.707
            need = len(sat.content or "") * 0.125 + 0.10
            self.assertGreaterEqual(inner, need,
                                    "%s 文字框 %.3f EMU 装不下 %r（需 %.3f）"
                                    % (sat.id, inner, sat.content, need))

    def test_wheel_spoke_not_through_center(self):
        """★ 回归：连线曾穿过圆心压住中心文字。"""
        s = render_template("process_wheel", title="飞轮", center="核",
                            nodes=["甲", "乙", "丙"])
        spokes = [e for e in s.elements if e.id.startswith("spoke")]
        ct = s.element_by_id("center_text")
        for sp in spokes:
            # 连线 bbox 不得与中心文字框相交
            x0, y0, w, h = sp.bbox_emu
            cx0, cy0, cw, ch = ct.bbox_emu
            inter_x = max(0, min(x0 + w, cx0 + cw) - max(x0, cx0))
            inter_y = max(0, min(y0 + h, cy0 + ch) - max(y0, cy0))
            self.assertEqual(inter_x * inter_y, 0,
                             "%s 穿过了中心文字" % sp.id)

    def test_table_row_height_not_stretched(self):
        """★ 回归：表格高度曾被拉到正文区全高，表头被撑到 1.38in。"""
        s = render_template("table_compare", title="表",
                            headers=["A", "B"],
                            rows=[["1", "2"], ["3", "4"]])
        t = s.element_by_id("table")
        self.assertIsNotNone(t.table_row_heights_emu)
        # 表头行高应明显小于正文区高度
        self.assertLess(t.table_row_heights_emu[0], 914400 * 0.8,
                        "表头行高不应超过 0.8in")

    def test_dense_text_overflow_raises_not_truncates(self):
        """★ 内容装不下必须报错，不静默截断（文案 1:1 还原纪律）。"""
        huge = "这是一段很长的文字。" * 200
        with self.assertRaises(ValueError) as ctx:
            render_template("dense_text", title="文",
                            sections=[{"heading": "一", "paragraphs": [huge]}])
        self.assertIn("超出", str(ctx.exception))

    def test_dashboard_rejects_non_numeric_bar(self):
        """★ 模板不编数字：bar value 非数值必须报错。"""
        with self.assertRaises(ValueError) as ctx:
            render_template("data_dashboard", title="看板",
                            bars=[{"label": "1月", "value": "42"}])
        self.assertIn("数值", str(ctx.exception))

    def test_dashboard_rejects_empty(self):
        with self.assertRaises(ValueError):
            render_template("data_dashboard", title="看板")

    def test_cards_reject_empty(self):
        with self.assertRaises(ValueError):
            render_template("capability_cards", title="能力", cards=[])

    def test_linear_rejects_single_step(self):
        with self.assertRaises(ValueError):
            render_template("process_linear", title="流程", steps=["只有一步"])

    def test_table_rejects_column_mismatch(self):
        with self.assertRaises(ValueError):
            render_template("table_compare", title="表",
                            headers=["A", "B"], rows=[["1"]])

    def test_templates_do_not_import_components(self):
        """★ 模板纪律：不重复实现 components、不直接调渲染。"""
        import re
        for f in (DEV / "templates").glob("*.py"):
            if f.name == "__init__.py":
                continue
            src = f.read_text(encoding="utf-8")
            self.assertNotIn("import ppt_styles", src,
                             "%s 不得直接导入 ppt_styles" % f.name)
            self.assertNotIn("render_component(", src,
                             "%s 不得直接调组件" % f.name)
            self.assertNotIn("Presentation(", src,
                             "%s 不得自己建 PPTX" % f.name)
            self.assertNotIn("render_schema(", src,
                             "%s 不得自己调渲染" % f.name)


# ===========================================================================
# R2-4 视觉评分口径（DeepSeek 审查 P2-1）
# ===========================================================================
class TestVisualScore(unittest.TestCase):
    """评分必须区分「差异均匀分布」与「差异集中一块」。

    原实现 ``(1 - diff_ratio) * 100`` 纯线性，实测：
      抹掉中部 60%×35% 内容 → 76.0 分；整页纯白 → 66.2 分。
    """

    def _report(self, ref, test):
        from qa import visual_qa as VQ
        r = VQ.compare_images(ref, test)
        rep = VQ.VisualQAReport(pptx_path=str(test), reference_path=str(ref))
        rep.diff_ratio = r["diff_ratio"]
        rep.regions = r["regions"]
        rep.total_px = r["total_px"]
        rep.diff_px = r["diff_px"]
        rep.mean_abs_diff = r["mean_abs_diff"]
        return rep

    def _ref(self):
        from PIL import Image
        with TempDir() as td:
            p = td / "ref.png"
            # 白底 + 中部一块深色内容（模拟真实页面）
            im = Image.new("RGB", (800, 450), (255, 255, 255))
            from PIL import ImageDraw
            ImageDraw.Draw(im).rectangle([100, 150, 700, 320],
                                         fill=(30, 60, 120))
            im.save(str(p))
            # 拷出来供后续用（TempDir 会清）
            import shutil
            keep = Path(tempfile.gettempdir()) / "img2ppt_score_ref.png"
            shutil.copy(str(p), str(keep))
        return keep

    def test_normal_page_not_penalized(self):
        """★ 正常页（差异均匀且小）不得被分区惩罚误伤。"""
        from PIL import Image, ImageDraw
        ref = self._ref()
        with TempDir() as td:
            # 轻微差异：整页撒一些噪点
            im = Image.open(str(ref)).convert("RGB")
            d = ImageDraw.Draw(im)
            for i in range(0, 800, 40):
                d.point((i, i % 450), fill=(200, 200, 200))
            t = td / "t.png"
            im.save(str(t))
            rep = self._report(ref, t)
            self.assertGreater(rep.score, 85,
                               "轻微差异不应被扣分：%.1f" % rep.score)

    def test_blank_page_heavily_penalized(self):
        """★ 整页纯白必须大幅扣分（旧口径 66.2 分）。"""
        from PIL import Image
        ref = self._ref()
        with TempDir() as td:
            t = td / "white.png"
            Image.new("RGB", (800, 450), (255, 255, 255)).save(str(t))
            rep = self._report(ref, t)
            self.assertLess(rep.score, 40,
                            "整页纯白必须不及格，实际 %.1f" % rep.score)

    def test_structural_missing_scores_zero(self):
        """★ 结构性缺失（最差分区 > 80%）直接 0 分。"""
        from PIL import Image
        ref = self._ref()
        with TempDir() as td:
            t = td / "red.png"
            Image.new("RGB", (800, 450), (255, 0, 0)).save(str(t))
            rep = self._report(ref, t)
            self.assertEqual(rep.score, 0.0,
                             "整页全变必须 0 分，实际 %.1f" % rep.score)

    def test_concentrated_defect_penalized_more_than_spread(self):
        """★ 核心：同样差异率，集中一块比均匀分布扣得多。"""
        from PIL import Image, ImageDraw
        ref = self._ref()
        with TempDir() as td:
            base = Image.open(str(ref)).convert("RGB")
            # A：集中抹掉中部
            a = base.copy()
            ImageDraw.Draw(a).rectangle([100, 150, 700, 320],
                                        fill=(255, 255, 255))
            pa = td / "concentrated.png"
            a.save(str(pa))
            # B：整页均匀撒点（差异面积相近）
            b = base.copy()
            d = ImageDraw.Draw(b)
            for y in range(0, 450, 10):
                for x in range(0, 800, 10):
                    d.point((x, y), fill=(250, 250, 250))
            pb = td / "spread.png"
            b.save(str(pb))
            ra = self._report(ref, pa)
            rb = self._report(ref, pb)
            self.assertLess(ra.score, rb.score,
                            "集中缺陷（%.1f）应低于均匀分布（%.1f）"
                            % (ra.score, rb.score))

    def test_thresholds_documented_as_pending(self):
        """★ 三个阈值必须标明未经老板拍板。"""
        from qa import visual_qa as VQ
        src = (DEV / "qa" / "visual_qa.py").read_text(encoding="utf-8")
        self.assertIn("未经老板拍板", src,
                      "阈值必须标明未经拍板")
        for name in ("WORST_REGION_FREE", "WORST_REGION_WEIGHT",
                     "STRUCTURAL_MISSING_RATIO"):
            self.assertTrue(hasattr(VQ, name), "缺常量 %s" % name)


# ===========================================================================
# R2-2 Logo 转贴图（DeepSeek 审查 P1-2）
# ===========================================================================
class TestLogoConversion(unittest.TestCase):
    """logo 一律贴图，禁止用文字/形状重建（docs/11 + 老板 2026-12-13 拍板）。"""

    GD = DEV / "baseline" / "golden_set"
    SRC = Path(r"C://Users//a1815//WorkBuddy//2026-08-29-11-02-15//input//source.jpg")

    def _extract(self, td, **kw):
        from schemas import extract as X
        return X.extract_schema(next(self.GD.glob("G02__*")),
                                image_out_dir=td / "imgs", **kw)

    def test_no_logo_source_keeps_original(self):
        """★ 不伪造：无原图时 logo 保持原样，不假装已贴图。"""
        with TempDir() as td:
            s = self._extract(td)
            self.assertEqual(len([e for e in s.elements if e.role == "logo"]), 0,
                             "无 logo_source 时不得产出 logo 元素")
            types = {e.type for e in s.elements}
            self.assertNotIn("picture", types,
                             "G02 原本没有 picture，无原图时不该凭空产出")

    @unittest.skipUnless(SRC.exists(), "G02 原图不存在")
    def test_logo_converted_to_picture(self):
        """★ 核心：传原图后 logo 必须转成 type=picture。"""
        with TempDir() as td:
            s = self._extract(td, logo_source=self.SRC,
                              logo_out_dir=td / "logos")
            logos = [e for e in s.elements if e.role == "logo"]
            self.assertGreaterEqual(len(logos), 1, "必须识别并转换 logo")
            for e in logos:
                self.assertEqual(e.type, "picture")
                self.assertTrue(e.image_path, "必须有真实 image_path")
                self.assertTrue(Path(e.image_path).exists(),
                                "裁切图必须真实落盘")
                self.assertTrue(e.logo_source, "必须记录原图来源")

    @unittest.skipUnless(SRC.exists(), "G02 原图不存在")
    def test_logo_merged_not_split(self):
        """★ 回归：logo 不得被拆成多个候选。

        Logo_Mark（蓝圆）自身 name 命中规则 1 → 提前进 seen →
        规则 3 跳过它 → 拆成 logo_01 / logo_02 各自裁切。
        """
        with TempDir() as td:
            s = self._extract(td, logo_source=self.SRC,
                              logo_out_dir=td / "logos")
            logos = [e for e in s.elements if e.role == "logo"]
            self.assertEqual(len(logos), 1,
                             "G02 的 logo 必须合并为 1 个，实际 %d 个：%s"
                             % (len(logos), [e.id for e in logos]))

    @unittest.skipUnless(SRC.exists(), "G02 原图不存在")
    def test_logo_graphic_not_clipped(self):
        """★ 回归：图形不得被切（四边留白必须 > 0）。

        原 PPTX 的 Logo_Box 形状比 logo 图形窄（M 标志左边缘在 bbox 外
        27px），按 shape bbox 裁切会切掉标志左缘。
        """
        import numpy as np
        from PIL import Image
        with TempDir() as td:
            s = self._extract(td, logo_source=self.SRC,
                              logo_out_dir=td / "logos")
            for e in [x for x in s.elements if x.role == "logo"]:
                with Image.open(e.image_path) as _im:
                    im = _im.convert("RGB")
                a = np.asarray(im, dtype=int)
                h, w = a.shape[:2]
                bg = np.median(np.array([a[0, 0], a[0, w - 1],
                                         a[h - 1, 0], a[h - 1, w - 1]]),
                               axis=0)
                nd = np.abs(a - bg).max(axis=2) > 12
                cols = np.where(nd.any(axis=0))[0]
                rows = np.where(nd.any(axis=1))[0]
                for name, v in (("左", cols[0]), ("右", w - 1 - cols[-1]),
                                ("上", rows[0]), ("下", h - 1 - rows[-1])):
                    self.assertGreater(v, 0,
                                       "%s 留白 0px —— 图形被切" % name)

    @unittest.skipUnless(SRC.exists(), "G02 原图不存在")
    def test_logo_aspect_matches_bbox(self):
        """★ 回归：bbox 必须按实际裁切范围换算，比例偏差 ≤ 5%。"""
        from PIL import Image
        with TempDir() as td:
            s = self._extract(td, logo_source=self.SRC,
                              logo_out_dir=td / "logos")
            for e in [x for x in s.elements if x.role == "logo"]:
                # ⚠️ with 关句柄 —— 否则 Windows 不让删临时目录
                with Image.open(e.image_path) as im:
                    img_ratio = im.size[0] / im.size[1]
                box_ratio = e.bbox_emu[2] / e.bbox_emu[3]
                dev = abs(img_ratio - box_ratio) / img_ratio
                self.assertLessEqual(dev, 0.05,
                                     "比例偏差 %.1f%% > 5%% —— 渲染会拉伸变形"
                                     % (dev * 100))

    @unittest.skipUnless(SRC.exists(), "G02 原图不存在")
    def test_brand_warnings_cleared(self):
        """★ 核心验收：转贴图后 brand 类问题归零。"""
        with TempDir() as td:
            s = self._extract(td, logo_source=self.SRC,
                              logo_out_dir=td / "logos")
            rep = V.validate(s)
            brand = rep.by_category("brand")
            self.assertEqual(len(brand), 0,
                             "brand 类问题必须归零，实际 %d 条：%s"
                             % (len(brand), [i.render()[:70] for i in brand]))

    def test_footer_with_brand_name_not_flagged(self):
        """★ 回归：页脚「数据来源：中国移动…」不得误报成 logo。

        规则 4 字面是「content 含品牌名但非 picture → WARNING」，
        实测会把所有页脚/正文误报。加尺寸约束后应排除。
        """
        from schemas import brand as B
        long_txt = ("数据来源：中国移动经营分析系统；全球通高危客户定义为"
                    "连续3个月ARPU下降超20%且当前套餐为高价值档位。")
        s = _schema([M.make_element(
            "footer", "text", [200000, 6700000, 11000000, 80000],
            content=long_txt, font_size_pt=8)])
        issues = B.check_brand_assets(s)
        self.assertFalse(
            any(i["code"] == "brand_name_in_non_picture" for i in issues),
            "页脚长文本不得误报：%s" % issues)

    def test_short_brand_text_still_flagged(self):
        """反例：短品牌名 + 小尺寸仍必须报（收紧不是放开）。"""
        from schemas import brand as B
        s = _schema([M.make_element(
            "fake_logo", "text", [9000000, 200000, 900000, 300000],
            content="中国移动", font_size_pt=12)])
        issues = B.check_brand_assets(s)
        self.assertTrue(
            any(i["code"] == "brand_name_in_non_picture" for i in issues),
            "短品牌名 + 小尺寸必须报：%s" % issues)


# ===========================================================================
# C-3 demo 双路径
# ===========================================================================
class TestDemoDualPath(unittest.TestCase):
    def test_demo_has_template_mode(self):
        src = (DEV / "examples" / "build_demo.py").read_text(encoding="utf-8")
        self.assertIn("--via-template", src)
        self.assertIn("def build_via_template", src)
        self.assertIn("def build(", src, "原手写路径必须保留（不推翻）")


# ===========================================================================
# C-4 Golden Set 分级口径
# ===========================================================================
class TestGoldenSetDiscipline(unittest.TestCase):
    """docs/04 ADR-004 硬约束。"""

    def test_level_definitions_exist(self):
        """分级口径必须在 docs/04 里有明文。

        ★ R2-3（2026-12-14 · DeepSeek 审查 P3-1）：原实现硬编码会话工作区名
        ``2026_12_13_11-09-44`` → 换机器/换会话/CI 环境会**静默跳过**，
        既不失败也不验证。改为在 ``spaces/`` 下 glob 找。
        """
        import glob
        d = None
        # 优先环境变量，其次 glob 任意会话目录
        env = os.environ.get("IMG2PPT_DOCS_DIR")
        if env:
            cand = Path(env) / "04_GoldenSet测试矩阵.md"
            if cand.exists():
                d = cand
        if d is None:
            for cand in glob.glob(str(DEV.parent / "spaces" / "*" /
                                      "docs" / "04_GoldenSet测试矩阵.md")):
                d = Path(cand)
                break
        if d is None:
            self.skipTest("docs/04 不在当前工作区（可用 IMG2PPT_DOCS_DIR 指定）")
        s = d.read_text(encoding="utf-8")
        self.assertIn("完整质量回归", s)
        self.assertIn("结构回归", s)
        self.assertIn("禁止把结构 PASS 表述为视觉质量 PASS", s)

    def test_visual_qa_refuses_without_reference(self):
        """★ 结构级样本（无原图）不得出具视觉还原度结论。"""
        from qa import visual_qa as VQ
        with TempDir() as td:
            s = _schema([M.make_element(
                "t", "text", [100000, 200000, 3000000, 500000],
                content="标题", font_size_pt=16)])
            p = td / "o.pptx"
            R.render_schema(s, p, use_layout=False)
            rep = VQ.visual_qa(p, None, td / "qa")
            self.assertFalse(rep.ok, "无基准图必须 ok=False")
            self.assertIn("不出具", rep.render() + str(rep.warnings))


if __name__ == "__main__":
    unittest.main()
