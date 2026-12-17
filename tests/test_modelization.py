# -*- coding: utf-8 -*-
"""V4.0 开发包A · G02/G03 模型化专项测试。

★ 对应路线图阶段2 验收条件：
  「G02 / G03 用 Schema 描述后能重建出结构等价的 PPTX」

本测试是**阶段2 的硬交付物验证**，不是单元测试 —— 它跑真实 Golden Set 样本。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from schemas import extract as X          # noqa: E402
from schemas import validator as V        # noqa: E402
from core import render as R              # noqa: E402

GOLDEN = ROOT / "baseline" / "golden_set"
OUT = ROOT / "phases" / "phase_2_3" / "schemas"


def _sample(sid):
    hits = sorted(GOLDEN.glob("%s__*" % sid))
    return hits[0] if hits else None


class TestModelizationBase(unittest.TestCase):
    """前提：样本与输出目录就绪。"""

    def test_golden_set_present(self):
        for sid in ("G02", "G03"):
            self.assertIsNotNone(_sample(sid), "Golden Set 缺 %s" % sid)

    def test_output_dir_writable(self):
        OUT.mkdir(parents=True, exist_ok=True)
        self.assertTrue(OUT.is_dir())


class TestG02Modelization(unittest.TestCase):
    """G02：87 个 shape 的复杂页面。"""

    @classmethod
    def setUpClass(cls):
        cls.src = _sample("G02")
        cls.schema = X.extract_schema(cls.src,
                                      image_out_dir=OUT / "G02_images")
        cls.rebuilt = OUT / "G02_rebuilt.pptx"
        # ★ R1-1：门禁默认开启；G02 有原版固有的真实 ERROR（内容越界 0.194 in、
        #   标签被蓝条盖住），模型化是「验证 Schema 表达力」不是「生产渲染」，
        #   故显式 force=True 并在 test_known_errors_whitelisted 里登记。
        cls.result = R.render_schema(cls.schema, cls.rebuilt,
                                     use_layout=False, force=True)
        cls.validation = V.validate(cls.schema)

    def test_extract_element_count(self):
        """G02 实测递归 shape 87 个。"""
        self.assertEqual(len(self.schema.elements), 87)

    def test_extract_relations(self):
        """G02 是单 Group 页面 → 86 条 contains 关系。"""
        self.assertEqual(len(self.schema.relations), 86)

    def test_extract_canvas(self):
        """G02 是历史遗留画布 12188952。"""
        self.assertEqual(self.schema.canvas.width_emu, 12188952)
        self.assertEqual(self.schema.canvas.height_emu, 6858000)

    def test_render_succeeds(self):
        self.assertTrue(self.result.ok, self.result.render())

    def test_render_no_skip_except_container(self):
        """只允许容器类被跳过。"""
        for s in self.result.skipped:
            self.assertIn("容器", s["reason"], s)

    def test_structure_equivalent(self):
        """★ 核心验收：结构等价（原件 PPTX vs 重建 PPTX 真实比对）。

        返工 R1-3（DeepSeek 审查 P1-2）：原实现比的是
        ``compare_structure(self.schema, self.rebuilt_schema)`` ——
        rebuilt_schema 由同一份 schema 渲染后再提取，属闭环自比自，永远成立。
        现在直接比两个 PPTX 文件。
        """
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertTrue(cmp["equivalent"],
                        [c for c in cmp["checks"] if not c["ok"]])

    def test_type_distribution_matches(self):
        """★ R1-3 核心：逐类型计数必须一致（P1-2 的盲区）。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        ta, tb = cmp["detail"]["types_a"], cmp["detail"]["types_b"]
        self.assertEqual(ta, tb, "类型分布必须一致：原 %s vs 重建 %s" % (ta, tb))
        self.assertEqual(ta.get("TEXT_BOX"), 52)
        self.assertEqual(ta.get("AUTO_SHAPE"), 34)

    def test_fill_distribution_matches(self):
        """★ R1-1 回归：填充色分布必须一致（丢填充能被抓到）。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertEqual(cmp["detail"]["fills_a"], cmp["detail"]["fills_b"])
        self.assertIn("D91820", cmp["detail"]["fills_a"], "红横幅必须保留")
        self.assertIn("1A5B8C", cmp["detail"]["fills_a"], "蓝条必须保留")

    def test_text_set_matches(self):
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertTrue(any(c["name"] == "文本集合一致" and c["ok"]
                            for c in cmp["checks"]))

    def test_recursive_shape_count_preserved(self):
        """重建后递归 shape 数不变（原件 vs 重建 PPTX 真实统计）。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertEqual(cmp["detail"]["total_a"], 87)
        self.assertEqual(cmp["detail"]["total_b"], 87)

    def test_group_preserved(self):
        """G02 的单 Group 结构保留。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertEqual(cmp["detail"]["types_a"].get("GROUP"), 1)
        self.assertEqual(cmp["detail"]["types_b"].get("GROUP"), 1)

    def test_no_errors_after_nested_judgement_fix(self):
        """★ R2-1（2026-12-14 · DeepSeek 审查 P1-3）：G02 校验必须零 ERROR。

        原状：3 个 ERROR 全是「白卡片 ∩ 柱状图柱子」判成重叠违规 ——
        柱子底部超出卡片下沿 0.194in，不满足原「完全包覆」豁免条件。
        看图确认这是**原版真实设计**（图表元素立在背景框上并延伸出去）。

        后果：真实案例 G02 走统一入口默认被拒，必须 --force，
        统一入口的「默认拒绝」在真实样本上变成常态绕行。

        修法：豁免条件放宽为「面积比 ≥4 且 在内 ≥40%」（thresholds.py）。
        本测试锁住「修完后 G02 必须零 ERROR」，防止判据回退。
        """
        self.assertEqual(
            len(self.validation.errors), 0,
            "G02 必须零 ERROR（P1-3 判据修复后）：%s"
            % [i.render()[:80] for i in self.validation.errors])
        self.assertTrue(self.validation.ok, self.validation.render())

    def test_nested_skip_still_active(self):
        """★ R2-1：嵌套豁免必须仍在生效（不是靠删规则换来的零 ERROR）。"""
        self.assertGreater(
            self.validation.stats.get("overlap_skipped_nested", 0), 0,
            "嵌套豁免计数必须 > 0 —— 零 ERROR 应来自判据修正，"
            "不是来自规则被删除")

    def test_equal_size_overlap_still_reported(self):
        """★ R2-1 反例：判据放宽后，等大元素错位仍必须判重叠。

        面积比是本判据的核心 —— 只看「在内比例」会让两个等大卡片
        错位一半（50% 在内、面积比 1.0）被误豁免。
        """
        from schemas import model as _m
        from schemas import validator as _v
        s = _m.PageSchema(
            canvas=_m.make_canvas("standard_16_9"),
            source=_m.Source(width_px=1920, height_px=1080),
            elements=[
                _m.make_element("a", "rect", [0, 0, 3657600, 1828800],
                                fill="FFFFFF"),
                _m.make_element("b", "rect", [1828800, 0, 3657600, 1828800],
                                fill="FFFFFF"),
            ])
        rep = _v.validate(s)
        self.assertFalse(rep.ok, "两等大卡片错位必须判 ERROR")
        self.assertTrue(any("∩" in i.path for i in rep.errors),
                        "必须报出重叠 ERROR：%s" % rep.render())

    def test_render_gate_blocks_by_default(self):
        """★ R1-1：门禁默认开启 —— 有 ERROR 时不传 force 必须拒绝渲染。

        ⚠️ R2-1 改动（2026-12-14）：原实现拿 G02 当「有 ERROR」的样本，
        但 P1-3 修完后 G02 已零 ERROR，该前提不成立。
        改为**自造有 ERROR 的 Schema**，门禁能力本身必须继续被测。
        """
        from core import render as _R
        from schemas import model as _m
        import tempfile
        bad = _m.PageSchema(
            canvas=_m.make_canvas("standard_16_9"),
            source=_m.Source(width_px=1920, height_px=1080),
            elements=[
                _m.make_element("a", "rect", [0, 0, 3657600, 1828800],
                                fill="FFFFFF"),
                _m.make_element("b", "rect", [1828800, 0, 3657600, 1828800],
                                fill="FFFFFF"),
            ])
        with tempfile.TemporaryDirectory() as td:
            r = _R.render_schema(bad, Path(td) / "blocked.pptx",
                                 use_layout=False)
            self.assertFalse(r.ok, "有 ERROR 时默认必须拒绝渲染")
            self.assertFalse((Path(td) / "blocked.pptx").exists(),
                             "被拒时不得产出 PPTX")

    def test_g02_renders_without_force(self):
        """★ R2-1：G02 现在必须能免 --force 渲染（P1-3 的核心诉求）。"""
        from core import render as _R
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            r = _R.render_schema(self.schema, Path(td) / "clean.pptx",
                                 use_layout=False)
            self.assertTrue(r.ok, "G02 免 force 必须成功：%s" % r.render())
            self.assertTrue((Path(td) / "clean.pptx").exists())

    def test_validator_runs(self):
        """校验器能跑（允许报问题 —— G02 有真实 6pt 小字）。"""
        rep = V.validate(self.schema)
        self.assertIsInstance(rep.counts["ERROR"], int)


class TestG03Modelization(unittest.TestCase):
    """G03：64 个 shape + 17 张图 + 1 个表格。"""

    @classmethod
    def setUpClass(cls):
        cls.src = _sample("G03")
        cls.schema = X.extract_schema(cls.src,
                                      image_out_dir=OUT / "G03_images")
        cls.rebuilt = OUT / "G03_rebuilt.pptx"
        cls.result = R.render_schema(cls.schema, cls.rebuilt,
                                     use_layout=False, force=True)
        cls.validation = V.validate(cls.schema)

    def test_extract_element_count(self):
        self.assertEqual(len(self.schema.elements), 64)

    def test_extract_canvas(self):
        """G03 是 custom 画布 12801600 × 5627370。"""
        self.assertEqual(self.schema.canvas.width_emu, 12801600)
        self.assertEqual(self.schema.canvas.height_emu, 5627370)

    def test_pictures_exported(self):
        """★ 17 张图必须真导出（否则重建必缺元素）。"""
        pics = [e for e in self.schema.elements if e.type == "picture"]
        self.assertEqual(len(pics), 17)
        for p in pics:
            self.assertIsNotNone(p.image_path, "图片 %s 未导出" % p.id)
            self.assertTrue(Path(p.image_path).exists(),
                            "图片未落盘：%s" % p.image_path)

    def test_table_extracted(self):
        tbls = [e for e in self.schema.elements if e.type == "table"]
        self.assertEqual(len(tbls), 1)
        self.assertTrue(tbls[0].table_data)

    def test_table_style_carried(self):
        """★ 表头蓝色 1A5B8C 必须携带（组件默认是深红）。"""
        tbl = [e for e in self.schema.elements if e.type == "table"][0]
        self.assertEqual(tbl.table_style.get("primary_dark"), "1A5B8C")

    def test_table_row_heights_carried(self):
        """★ 行高必须携带（组件均分会把表头撑高一倍）。"""
        tbl = [e for e in self.schema.elements if e.type == "table"][0]
        self.assertTrue(tbl.table_row_heights_emu)
        # 原版表头行 307238，其余约 980236
        self.assertEqual(tbl.table_row_heights_emu[0], 307238)

    def test_table_col_widths_carried(self):
        tbl = [e for e in self.schema.elements if e.type == "table"][0]
        self.assertEqual(len(tbl.table_col_widths_emu), 4)

    def test_render_all_succeeds(self):
        """★ 17 张图全部成功渲染（0 跳过）。"""
        self.assertTrue(self.result.ok, self.result.render())
        self.assertEqual(len(self.result.skipped), 0, self.result.render())
        self.assertEqual(len(self.result.rendered), 64)

    def test_structure_equivalent(self):
        """★ 核心验收：结构等价（原件 PPTX vs 重建 PPTX 真实比对）。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertTrue(cmp["equivalent"],
                        [c for c in cmp["checks"] if not c["ok"]])

    def test_known_errors_whitelisted(self):
        """★ R1-1：G03 的 ERROR 只允许几何类（原版固有：图标压文字）。"""
        cats = {}
        for i in self.validation.errors:
            cats[i.category] = cats.get(i.category, 0) + 1
        self.assertEqual(set(cats), {"geometric"},
                         "G03 只允许几何类 ERROR：%s" % cats)

    def test_type_distribution_matches(self):
        """★ R1-3 核心：逐类型计数必须一致。"""
        cmp = X.compare_structure(self.src, self.rebuilt)
        self.assertEqual(cmp["detail"]["types_a"], cmp["detail"]["types_b"])
        self.assertEqual(cmp["detail"]["types_a"].get("PICTURE"), 17)
        self.assertEqual(cmp["detail"]["types_a"].get("TABLE"), 1)

    def test_rebuilt_table_header_blue(self):
        """★ 重建后表头必须是蓝色（不是组件默认的深红）。"""
        from pptx import Presentation
        prs = Presentation(str(self.rebuilt))
        for sh in prs.slides[0].shapes:
            if getattr(sh, "has_table", False):
                c = sh.table.cell(0, 0)
                self.assertEqual(str(c.fill.fore_color.rgb), "1A5B8C")
                return
        self.fail("重建版未找到表格")

    def test_rebuilt_row_heights(self):
        """★ 重建后表头行高必须是 307238（不是均分的 847099）。"""
        from pptx import Presentation
        prs = Presentation(str(self.rebuilt))
        for sh in prs.slides[0].shapes:
            if getattr(sh, "has_table", False):
                self.assertEqual(sh.table.rows[0].height, 307238)
                return
        self.fail("重建版未找到表格")


class TestModelizationArtifacts(unittest.TestCase):
    """交付物落盘。"""

    def test_schema_json_saved(self):
        for sid in ("G02", "G03"):
            p = OUT / ("%s_extracted.json" % sid)
            self.assertTrue(p.exists(), "缺 %s" % p.name)
            self.assertGreater(p.stat().st_size, 1000)

    def test_rebuilt_pptx_saved(self):
        for sid in ("G02", "G03"):
            p = OUT / ("%s_rebuilt.pptx" % sid)
            self.assertTrue(p.exists(), "缺 %s" % p.name)

    def test_render_previews_saved(self):
        """渲染预览图必须落盘（视觉核对依据）。"""
        rd = OUT / "render"
        for name in ("G02_rebuilt_p01.png", "G03_rebuilt_p01.png",
                     "G03_ORIGINAL_p01.png"):
            self.assertTrue((rd / name).exists(), "缺 %s" % name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
