# -*- coding: utf-8 -*-
"""V4.0 开发包B · 阶段4+5 测试。

覆盖：
  - brand：logo 识别 / 裁切 / 透明化 / 品牌资产校验（docs/11）
  - rich_runs：多字号还原（复审 P1-N）
  - 排版属性：margin / line_spacing / anchor 还原
  - 组件升级：CONCENTRIC_RINGS / 表格行高 / picture 保比例
  - visual_qa：渲染对照闭环
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas import model as m          # noqa: E402
from schemas import brand as B          # noqa: E402
from schemas import extract as X        # noqa: E402
from schemas import validator as V      # noqa: E402
from core import render as R            # noqa: E402
from qa import visual_qa as VQ          # noqa: E402

from helpers import TempDir             # noqa: E402

import ppt_styles as ps                 # noqa: E402

GOLDEN = ROOT / "baseline" / "golden_set"


def _sample(sid):
    hits = sorted(GOLDEN.glob("%s__*" % sid))
    return hits[0] if hits else None


def _schema(elements, relations=None):
    return m.PageSchema(
        canvas=m.make_canvas("standard_16_9"),
        source=m.Source(width_px=1920, height_px=1080),
        elements=elements, relations=relations or [],
    )


# ===========================================================================
class TestBrandRecognition(unittest.TestCase):
    """docs/11 §三 识别规则。"""

    def test_name_keywords(self):
        for n in ("Logo_Box", "Brand_Mark", "企业标识", "公司徽标", "LOGO"):
            self.assertTrue(B.is_logo_by_name(n), n)
        for n in ("TextBox 1", "Card_01", None, ""):
            self.assertFalse(B.is_logo_by_name(n), n)

    def test_corner_position(self):
        canvas = (12192000, 6858000)
        # 右上角小图 → 命中
        ok, d = B.is_logo_by_position([10829228, 162704, 1181664, 602007], canvas)
        self.assertTrue(ok, d)
        # 页面正中 → 不命中
        ok2, _ = B.is_logo_by_position([5000000, 3000000, 1000000, 500000], canvas)
        self.assertFalse(ok2)
        # 角上但太高 → 不命中
        ok3, d3 = B.is_logo_by_position([100000, 100000, 2000000, 1500000], canvas)
        self.assertFalse(ok3, d3)

    def test_corner_aspect_bounds(self):
        canvas = (12192000, 6858000)
        # 比例 1.0 < 1.2 → 不命中
        ok, d = B.is_logo_by_position([100000, 100000, 500000, 500000], canvas)
        self.assertFalse(ok, d)
        self.assertFalse(d["aspect_ok"])

    def test_detect_logos_only_picture_for_corner(self):
        """★ 实施修正：规则 2 只对 picture 生效。

        规范字面未限定类型，实测会把角上的普通页脚文字判成 logo。
        """
        s = _schema([
            m.make_element("t1", "text", [100000, 100000, 900000, 300000],
                           content="页脚文字", font_size_pt=9),
            m.make_element("p1", "picture", [11000000, 150000, 900000, 300000],
                           image_path="x.png"),
        ])
        cands = B.detect_logos(s)
        ids = {eid for c in cands for eid in c.element_ids}
        self.assertIn("p1", ids, "角上的图片应识别为 logo")
        self.assertNotIn("t1", ids, "角上的纯文字不应判为 logo")

    def test_detect_logos_by_name(self):
        s = _schema([
            m.make_element("a", "rect", [0, 0, 1000000, 500000],
                           name="Logo_Box", fill="D91820"),
            m.make_element("b", "text", [2000000, 0, 1000000, 500000],
                           content="普通文字", font_size_pt=12),
        ])
        cands = B.detect_logos(s)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0].reason, "name")
        self.assertIn("a", cands[0].element_ids)


# ===========================================================================
class TestBrandCrop(unittest.TestCase):
    """docs/11 §四 裁切硬参数。"""

    def test_bbox_emu_to_px(self):
        px = B.bbox_emu_to_px([10829228, 162704, 1181664, 602007],
                              (1506, 843), (12188952, 6858000))
        self.assertEqual(len(px), 4)
        self.assertLess(px[0], px[2])
        self.assertLess(px[1], px[3])
        # 外扩 padding 生效
        self.assertGreaterEqual(px[0], 0)
        self.assertLessEqual(px[2], 1506)

    def test_padding_applied(self):
        """外扩 6px（规范要求 4~8）。"""
        bbox = [1000000, 1000000, 1000000, 500000]
        px = B.bbox_emu_to_px(bbox, (1506, 843), (12188952, 6858000))
        # 无 padding 时的理论值
        kx = 12188952 / 1506
        ky = 6858000 / 843
        raw_x0 = int(bbox[0] / kx)
        self.assertEqual(px[0], max(0, raw_x0 - B.CROP_PADDING_PX))

    def test_crop_logo_basic(self):
        from PIL import Image
        with TempDir() as td:
            src = td / "src.png"
            Image.new("RGB", (1506, 843), (255, 255, 255)).save(str(src))
            r = B.crop_logo(src, [1000000, 1000000, 1000000, 500000],
                            (1506, 843), (12188952, 6858000),
                            td / "logo.png")
            self.assertTrue(r["ok"], r["warnings"])
            self.assertTrue((td / "logo.png").exists())
            self.assertGreater(r["size_px"][0], 0)

    def test_crop_dpi_warning(self):
        """低分辨率必须警告（规范 §四）。"""
        from PIL import Image
        with TempDir() as td:
            src = td / "src.png"
            Image.new("RGB", (1506, 843), (255, 255, 255)).save(str(src))
            # 大 bbox + 少像素 → 低 DPI
            r = B.crop_logo(src, [0, 0, 6000000, 3000000],
                            (1506, 843), (12188952, 6858000),
                            td / "logo.png")
            self.assertFalse(r["dpi_ok"])
            self.assertTrue(any("DPI" in w for w in r["warnings"]))

    def test_crop_transparent_samples_bg(self):
        """★ 背景采样透明化（规范未覆盖非白底，实测发现）。"""
        from PIL import Image
        import numpy as np
        with TempDir() as td:
            src = td / "src.png"
            # 灰蓝底 + 红色块
            im = Image.new("RGB", (400, 200), (223, 219, 240))
            from PIL import ImageDraw
            ImageDraw.Draw(im).rectangle([100, 50, 300, 150],
                                         fill=(217, 24, 32))
            im.save(str(src))
            r = B.crop_logo(src, [0, 0, 12192000, 6858000],
                            (400, 200), (12192000, 6858000),
                            td / "logo.png", make_transparent=True)
            self.assertTrue(r["ok"], r["warnings"])
            self.assertIsNotNone(r["bg_color"])
            self.assertGreater(r["transparent_px"], 0)
            out = Image.open(str(td / "logo.png")).convert("RGBA")
            a = np.asarray(out.split()[3])
            self.assertGreater((a == 0).sum(), 0, "应有透明像素")
            self.assertGreater((a == 255).sum(), 0, "主体应保留")


# ===========================================================================
class TestBrandValidation(unittest.TestCase):
    """docs/11 §五 四条校验规则。"""

    def test_rebuilt_logo_warns(self):
        s = _schema([
            m.make_element("a", "rect", [0, 0, 1000000, 500000],
                           name="Logo_Box", fill="D91820"),
        ])
        issues = B.check_brand_assets(s)
        codes = {i["code"] for i in issues}
        self.assertIn("brand_asset_rebuilt", codes)

    def test_picture_missing_image_fails(self):
        """logo 缺图 → FAIL（不是 WARNING）。"""
        s = _schema([
            m.make_element("a", "picture", [0, 0, 1000000, 500000],
                           name="Logo_Main"),
        ])
        cands = B.detect_logos(s)
        issues = B.check_brand_assets(s, cands)
        miss = [i for i in issues if i["code"] == "picture_missing_image"]
        self.assertTrue(miss)
        self.assertEqual(miss[0]["severity"], "FAIL")

    def test_aspect_distortion_warns(self):
        from PIL import Image
        with TempDir() as td:
            img = td / "logo.png"
            Image.new("RGB", (400, 100), (217, 24, 32)).save(str(img))
            s = _schema([
                m.make_element("a", "picture", [0, 0, 1000000, 1000000],
                               image_path=str(img)),
            ])
            issues = B.check_brand_assets(s)
            codes = {i["code"] for i in issues}
            self.assertIn("aspect_distorted", codes)

    def test_brand_name_in_text_warns(self):
        s = _schema([
            m.make_element("a", "text", [0, 0, 1000000, 500000],
                           content="中国移动 China Mobile", font_size_pt=12),
        ])
        issues = B.check_brand_assets(s)
        codes = {i["code"] for i in issues}
        self.assertIn("brand_name_in_non_picture", codes)

    def test_validator_integrates_brand(self):
        """validator 已集成品牌校验。"""
        s = _schema([
            m.make_element("a", "rect", [0, 0, 1000000, 500000],
                           name="Logo_Box", fill="D91820"),
        ])
        rep = V.validate(s)
        self.assertTrue(rep.by_category("brand"),
                        "品牌校验应产出问题")
        self.assertIn("brand_issues", rep.stats)

    def test_validator_brand_can_disable(self):
        s = _schema([
            m.make_element("a", "rect", [0, 0, 1000000, 500000],
                           name="Logo_Box", fill="D91820"),
        ])
        rep = V.validate(s, check_brand=False)
        self.assertFalse(rep.by_category("brand"))


# ===========================================================================
class TestRichRuns(unittest.TestCase):
    """复审 P1-N：多字号还原。"""

    def test_model_has_rich_runs(self):
        e = m.make_element("t", "text", [0, 0, 1000, 500],
                           content="x", font_size_pt=12)
        self.assertIsNone(e.rich_runs)

    def test_extract_keeps_multi_size(self):
        """多字号元素必须保留 run 级样式。"""
        p = _sample("G02")
        if p is None:
            self.skipTest("G02 不存在")
        s = X.extract_schema(p)
        rr = [e for e in s.elements if e.rich_runs]
        self.assertGreaterEqual(len(rr), 5, "G02 实测 6 个多字号元素")
        for e in rr:
            sizes = {r["size_pt"] for r in e.rich_runs if r["size_pt"]}
            self.assertGreater(len(sizes), 1,
                               "%s 应有多档字号" % e.name)

    def test_single_size_no_rich_runs(self):
        """单字号元素不存 rich_runs（避免冗余）。"""
        p = _sample("G02")
        if p is None:
            self.skipTest("G02 不存在")
        s = X.extract_schema(p)
        single = [e for e in s.elements
                  if e.type == "text" and not e.rich_runs and e.content]
        self.assertGreater(len(single), 0)
        for e in single[:5]:
            self.assertIsNone(e.rich_runs)

    def test_render_writes_runs(self):
        """渲染后字号档必须保留。"""
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        p = _sample("G02")
        if p is None:
            self.skipTest("G02 不存在")
        s = X.extract_schema(p)
        with TempDir() as td:
            out = td / "o.pptx"
            r = R.render_schema(s, out, use_layout=False, force=True)
            self.assertTrue(r.ok, r.render())
            self.assertGreaterEqual(r.stats.get("rich_runs_written", 0), 5)

            prs = Presentation(str(out))

            def walk(shapes):
                for sh in shapes:
                    yield sh
                    if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                        yield from walk(sh.shapes)

            multi = 0
            for sh in walk(prs.slides[0].shapes):
                try:
                    if not (hasattr(sh, "has_text_frame") and sh.has_text_frame):
                        continue
                    sizes = set()
                    for para in sh.text_frame.paragraphs:
                        for run in para.runs:
                            if run.font.size:
                                sizes.add(run.font.size.pt)
                    if len(sizes) > 1:
                        multi += 1
                except Exception:  # noqa: BLE001
                    pass
            self.assertGreaterEqual(multi, 5, "重建件应保留多字号")


# ===========================================================================
class TestTextFrameProps(unittest.TestCase):
    """B-0a 延伸：margin / line_spacing / anchor 还原。"""

    def test_extract_collects_props(self):
        p = _sample("G02")
        if p is None:
            self.skipTest("G02 不存在")
        s = X.extract_schema(p)
        texts = [e for e in s.elements if e.type == "text" and e.content]
        self.assertGreater(len(texts), 0)
        for e in texts[:5]:
            self.assertIsNotNone(e.margin_emu, e.name)
            self.assertIsNotNone(e.line_spacing, e.name)

    def test_render_restores_margin(self):
        """★ 窄框必须不被组件默认 margin 吃掉宽度。"""
        from pptx import Presentation
        s = _schema([
            m.make_element("t", "text", [0, 0, 445147, 114300],
                           content="+8.7GB", font_size_pt=8,
                           margin_emu={"left": 0, "right": 0,
                                       "top": 0, "bottom": 0},
                           line_spacing=1.18, vertical_anchor="middle"),
        ])
        with TempDir() as td:
            out = td / "o.pptx"
            r = R.render_schema(s, out, use_layout=False)
            self.assertTrue(r.ok, r.render())
            prs = Presentation(str(out))
            tf = prs.slides[0].shapes[0].text_frame
            self.assertEqual(tf.margin_left, 0,
                             "margin 必须按 Schema 还原为 0")
            self.assertEqual(tf.margin_right, 0)

    def test_narrow_box_no_wrap(self):
        """窄框 + margin 还原后不应折行。"""
        from pptx import Presentation
        s = _schema([
            m.make_element("t", "text", [0, 0, 445147, 114300],
                           content="+8.7GB", font_size_pt=8,
                           margin_emu={"left": 0, "right": 0,
                                       "top": 0, "bottom": 0},
                           line_spacing=1.18),
        ])
        with TempDir() as td:
            out = td / "o.pptx"
            R.render_schema(s, out, use_layout=False)
            prs = Presentation(str(out))
            self.assertEqual(prs.slides[0].shapes[0].text_frame.text,
                             "+8.7GB")


# ===========================================================================
class TestComponentsUpgrade(unittest.TestCase):
    """阶段4 组件能力。"""

    def test_concentric_rings_exists(self):
        self.assertTrue(hasattr(ps, "CONCENTRIC_RINGS"))
        self.assertIn("CONCENTRIC_RINGS", ps.__all__)
        self.assertIs(ps.COMPONENT_REGISTRY["CONCENTRIC_RINGS"],
                      ps.CONCENTRIC_RINGS)

    def test_concentric_rings_all_layers_in_children(self):
        """★ 全部层必须进 _children（否则外层留在顶层未分组）。"""
        from pptx import Presentation
        from pptx.util import Emu
        from pptx.dml.color import RGBColor
        with TempDir() as td:
            prs = Presentation()
            prs.slide_width = Emu(12192000)
            prs.slide_height = Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            NAVY = RGBColor(0x14, 0x3D, 0x6B)
            WHITE = RGBColor(0xFF, 0xFF, 0xFF)
            rings = [{"r": 1.6, "fill": NAVY}, {"r": 1.1, "fill": WHITE},
                     {"r": 0.6, "fill": NAVY}]
            c = ps.CONCENTRIC_RINGS(s, 6.67, 4.25, rings,
                                    center_text="中心文字")
            self.assertEqual(len(c._children), 4, "3 层 + 1 文字框")
            ps.group_elements_xml(
                s, [c._element] + [x._element for x in c._children], "G")
            out = td / "o.pptx"
            prs.save(str(out))
            p = Presentation(str(out))
            tops = list(p.slides[0].shapes)
            self.assertEqual(len(tops), 1, "应只有 1 个顶层 Group")
            self.assertEqual(len(list(tops[0].shapes)), 4)

    def test_concentric_rings_invalid_r(self):
        from pptx import Presentation
        from pptx.util import Emu
        prs = Presentation()
        prs.slide_width = Emu(12192000)
        prs.slide_height = Emu(6858000)
        s = prs.slides.add_slide(prs.slide_layouts[6])
        with self.assertRaises(ValueError):
            ps.CONCENTRIC_RINGS(s, 5, 5, [{"fill": None}])
        with self.assertRaises(ValueError):
            ps.CONCENTRIC_RINGS(s, 5, 5, [])

    def test_table_row_heights_component_api(self):
        """★ 表格行高走组件 API（不再绕过组件）。"""
        from pptx import Presentation
        from pptx.util import Emu
        with TempDir() as td:
            prs = Presentation()
            prs.slide_width = Emu(12192000)
            prs.slide_height = Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            sh = ps.render_native_table(
                s, 0.5, 0.5, 6.0, 3.0,
                [["h"], ["a"], ["b"]],
                style={"row_heights": [0.336, 1.072, 1.072]})
            self.assertEqual(sh.table.rows[0].height, 307238)
            out = td / "o.pptx"
            prs.save(str(out))

    def test_table_default_equal_rows(self):
        from pptx import Presentation
        from pptx.util import Emu
        prs = Presentation()
        prs.slide_width = Emu(12192000)
        prs.slide_height = Emu(6858000)
        s = prs.slides.add_slide(prs.slide_layouts[6])
        sh = ps.render_native_table(s, 0.5, 0.5, 6.0, 3.0,
                                    [["h"], ["a"]])
        # 不传 row_heights → 均分
        self.assertEqual(sh.table.rows[0].height,
                         sh.table.rows[1].height)

    def test_picture_ratio_preserved(self):
        """★ logo 不得拉伸变形。"""
        from PIL import Image
        from pptx import Presentation
        with TempDir() as td:
            img = td / "logo.png"
            Image.new("RGB", (400, 100), (217, 24, 32)).save(str(img))
            s = _schema([
                m.make_element("lg", "picture", [0, 0, 1828800, 1828800],
                               image_path=str(img), role="logo"),
            ])
            out = td / "o.pptx"
            r = R.render_schema(s, out, use_layout=False)
            self.assertTrue(r.ok, r.render())
            self.assertEqual(r.stats.get("pictures_ratio_fixed"), 1)
            prs = Presentation(str(out))
            sh = prs.slides[0].shapes[0]
            self.assertAlmostEqual(sh.width / sh.height, 4.0, places=2,
                                   msg="比例必须保原图 4.0")

    def test_picture_ratio_within_tolerance_kept(self):
        """偏差 ≤ 5% 保持 bbox（不值得位移）。"""
        from PIL import Image
        from pptx import Presentation
        with TempDir() as td:
            img = td / "logo.png"
            Image.new("RGB", (400, 100), (217, 24, 32)).save(str(img))
            # bbox 比例 4.1（偏差 2.5% < 5%）
            s = _schema([
                m.make_element("lg", "picture", [0, 0, 1828800, 446049],
                               image_path=str(img)),
            ])
            out = td / "o.pptx"
            r = R.render_schema(s, out, use_layout=False)
            self.assertIsNone(r.stats.get("pictures_ratio_fixed"))
            prs = Presentation(str(out))
            sh = prs.slides[0].shapes[0]
            self.assertEqual(sh.height, 446049)

    def test_outer_ring_label_not_lost(self):
        """OUTER_RING 的 label 必须能收进 group。"""
        from pptx import Presentation
        from pptx.util import Emu
        from pptx.dml.color import RGBColor
        with TempDir() as td:
            prs = Presentation()
            prs.slide_width = Emu(12192000)
            prs.slide_height = Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            ring = ps.OUTER_RING(s, 6.67, 2.70, 0.42,
                                 fill=RGBColor(0x14, 0x3D, 0x6B),
                                 label="建模", label_size=10)
            ps.group_elements_xml(
                s, [ring._element] + [x._element for x in ring._children],
                "G_建模")
            out = td / "o.pptx"
            prs.save(str(out))
            p = Presentation(str(out))
            tops = list(p.slides[0].shapes)
            self.assertEqual(len(tops), 1)
            texts = [k.text_frame.text for k in tops[0].shapes
                     if hasattr(k, "has_text_frame") and k.has_text_frame
                     and k.text_frame.text]
            self.assertIn("建模", texts, "label 必须在组内")


# ===========================================================================
class TestVisualQA(unittest.TestCase):
    """阶段5 视觉 QA 闭环。"""

    def test_no_reference_no_conclusion(self):
        """★ 无基准图必须不出结论（阶段1 纪律）。"""
        with TempDir() as td:
            rep = VQ.visual_qa(ROOT / "examples" / "outputs_demo"
                               / "demo_v2_红白版.pptx", None, td)
        self.assertFalse(rep.ok)
        self.assertIn("无基准图", rep.reason)
        self.assertIsNone(rep.diff_ratio)
        self.assertIsNone(rep.score)

    def test_missing_reference_file(self):
        with TempDir() as td:
            rep = VQ.visual_qa(ROOT / "examples" / "outputs_demo"
                               / "demo_v2_红白版.pptx",
                               td / "nope.png", td)
        self.assertFalse(rep.ok)

    def test_compare_images_identical(self):
        from PIL import Image
        with TempDir() as td:
            p = td / "a.png"
            Image.new("RGB", (200, 100), (255, 0, 0)).save(str(p))
            r = VQ.compare_images(p, p)
        self.assertIsNotNone(r)
        self.assertEqual(r["diff_ratio"], 0.0)
        self.assertEqual(r["diff_px"], 0)

    def test_compare_images_different(self):
        from PIL import Image
        with TempDir() as td:
            a = td / "a.png"
            b = td / "b.png"
            Image.new("RGB", (200, 100), (255, 0, 0)).save(str(a))
            Image.new("RGB", (200, 100), (0, 0, 255)).save(str(b))
            r = VQ.compare_images(a, b)
        self.assertIsNotNone(r)
        self.assertGreater(r["diff_ratio"], 0.9)
        self.assertGreater(r["mean_abs_diff"], 100)

    def test_compare_images_regions(self):
        from PIL import Image, ImageDraw
        with TempDir() as td:
            a = td / "a.png"
            b = td / "b.png"
            Image.new("RGB", (200, 100), (255, 255, 255)).save(str(a))
            im = Image.new("RGB", (200, 100), (255, 255, 255))
            # 只改底部
            ImageDraw.Draw(im).rectangle([0, 80, 200, 100], fill=(0, 0, 0))
            im.save(str(b))
            r = VQ.compare_images(a, b)
        regions = {x["name"]: x["ratio"] for x in r["regions"]}
        bottom = [k for k in regions if "底部" in k]
        self.assertTrue(bottom)
        self.assertGreater(regions[bottom[0]], 0.1)
        top = [k for k in regions if "顶部" in k]
        if top:
            self.assertEqual(regions[top[0]], 0.0)

    def test_score_calculation(self):
        rep = VQ.VisualQAReport()
        rep.diff_ratio = 0.05
        self.assertAlmostEqual(rep.score, 95.0, places=1)
        rep.diff_ratio = 0.0
        self.assertAlmostEqual(rep.score, 100.0, places=1)

    def test_score_none_when_no_diff(self):
        rep = VQ.VisualQAReport()
        self.assertIsNone(rep.score)

    def test_to_dict_serializable(self):
        rep = VQ.VisualQAReport()
        rep.ok = True
        rep.diff_ratio = 0.02
        d = rep.to_dict()
        json.dumps(d, ensure_ascii=False)
        self.assertIn("口径", d)
        self.assertEqual(d["口径"]["render_dpi"], VQ.RENDER_DPI)

    def test_find_soffice(self):
        s = VQ.find_soffice()
        self.assertTrue(s, "环境应有 LibreOffice")
        self.assertTrue(Path(s).exists())

    def test_constants_fixed(self):
        """口径必须固定（避免各次报告数字不可比）。"""
        self.assertEqual(VQ.RENDER_DPI, 120)
        self.assertEqual(VQ.DIFF_THRESHOLD, 30)


# ===========================================================================
class TestG04Flywheel(unittest.TestCase):
    """阶段4 验收：G04 飞轮圆环能用组件替代手画。"""

    def test_flywheel_expressible(self):
        from pptx import Presentation
        from pptx.util import Emu
        from pptx.dml.color import RGBColor
        with TempDir() as td:
            prs = Presentation()
            prs.slide_width = Emu(12192000)
            prs.slide_height = Emu(6858000)
            s = prs.slides.add_slide(prs.slide_layouts[6])
            NAVY = RGBColor(0x14, 0x3D, 0x6B)
            WHITE = RGBColor(0xFF, 0xFF, 0xFF)
            TEAL = RGBColor(0x2E, 0x8B, 0x8B)
            LIGHT = RGBColor(0xB8, 0xDC, 0xE6)
            rings = [{"r": 1.60, "fill": NAVY}, {"r": 1.10, "fill": WHITE},
                     {"r": 1.02, "fill": TEAL}, {"r": 0.67, "fill": WHITE},
                     {"r": 0.95, "fill": NAVY},
                     {"r": 0.55, "fill": NAVY, "line": LIGHT}]
            c = ps.CONCENTRIC_RINGS(
                s, 6.67, 4.25, rings,
                center_text="双核三阶四环\n实战化人才培养体系")
            ps.group_elements_xml(
                s, [c._element] + [x._element for x in c._children],
                "G_Center")
            for label, cx, cy in [("建模", 6.67, 2.70), ("测评", 8.21, 4.25),
                                  ("生态保障", 6.67, 5.80), ("培养", 5.12, 4.25)]:
                r = ps.OUTER_RING(s, cx, cy, 0.42, fill=NAVY, line=LIGHT,
                                  label=label, label_size=10, color=WHITE
                                  if False else None) \
                    if False else ps.OUTER_RING(
                        s, cx, cy, 0.42, fill=NAVY, line=LIGHT,
                        label=label, label_size=10, label_color=WHITE)
                ps.group_elements_xml(
                    s, [r._element] + [x._element for x in r._children],
                    "G_%s" % label)
            out = td / "g04.pptx"
            prs.save(str(out))
            p = Presentation(str(out))
            tops = list(p.slides[0].shapes)
            self.assertEqual(len(tops), 5, "应 5 个 Group（1 中心 + 4 卫星）")
            alltext = []
            for t in tops:
                for k in t.shapes:
                    if hasattr(k, "has_text_frame") and k.has_text_frame \
                            and k.text_frame.text.strip():
                        alltext.append(k.text_frame.text.strip())
            self.assertEqual(len(alltext), 5, "5 段文字都在组内")
            for label in ("建模", "测评", "生态保障", "培养"):
                self.assertIn(label, alltext, "%s 未丢失" % label)


if __name__ == "__main__":
    unittest.main(verbosity=2)
