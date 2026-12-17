# -*- coding: utf-8 -*-
"""测试类 10 · 异常输入与边界条件测试（V4.0 阶段1）。"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches

from helpers import (DEV_ROOT, ps, vp, new_prs, white_slide, TempDir,
                     make_test_image, run_verify, results_of, has_status)

VERIFY_CLI = DEV_ROOT / "verify_pptx.py"


class TestVerifyBadInput(unittest.TestCase):
    """verify 对异常输入必须明确处理，不崩溃。"""

    def test_file_not_exists(self):
        ok = vp.verify("/绝对不存在的路径/nope.pptx")
        self.assertFalse(ok, "文件不存在必须返回 False")

    def test_corrupted_file(self):
        with TempDir() as d:
            p = d / "bad.pptx"
            p.write_bytes("这不是一个合法的 PPTX 文件内容".encode("utf-8"))
            ok = vp.verify(str(p))
        self.assertFalse(ok, "损坏文件必须返回 False 而不是抛异常")

    def test_empty_file(self):
        with TempDir() as d:
            p = d / "empty.pptx"
            p.write_bytes(b"")
            ok = vp.verify(str(p))
        self.assertFalse(ok)

    def test_zero_slide_deck(self):
        """0 页 PPTX 不崩溃。"""
        with TempDir() as d:
            p = d / "z.pptx"
            prs = new_prs()
            prs.save(str(p))
            r = run_verify(p)
        self.assertEqual(r.meta["slides"], 0)
        self.assertIsNotNone(r)

    def test_directory_as_path(self):
        with TempDir() as d:
            ok = vp.verify(str(d))
        self.assertFalse(ok)


class TestVerifyCLI(unittest.TestCase):
    def _run(self, args):
        return subprocess.run([sys.executable, str(VERIFY_CLI)] + args,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace")

    def test_no_args(self):
        p = self._run([])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("usage", (p.stderr + p.stdout).lower())

    def test_help(self):
        p = self._run(["--help"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("--strict", p.stdout)

    def test_missing_file_exit_code(self):
        p = self._run(["/不存在/nope.pptx"])
        self.assertNotEqual(p.returncode, 0)

    def test_bad_expect_json(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            white_slide(prs)
            prs.save(str(path))
            p = self._run([str(path), "--expect", "这不是JSON"])
        self.assertEqual(p.returncode, 3)
        self.assertIn("不是合法 JSON", p.stderr)

    def test_json_export(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            prs.save(str(path))
            out = d / "report.json"
            p = self._run([str(path), "--json", str(out)])
            self.assertTrue(out.exists(), p.stderr)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("results", data)
            self.assertIn("counts", data)
            self.assertIn("exit_code", data)
            self.assertEqual(data["meta"]["slides"], 1)

    def test_quiet_mode(self):
        """quiet 模式不输出 PASS/INFO 明细行，但汇总行保留。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            prs.save(str(path))
            p = self._run([str(path), "--quiet"])
        self.assertNotIn("✅ PASS", p.stdout, "quiet 不应输出 PASS 明细行")
        self.assertNotIn("ℹ️ INFO", p.stdout, "quiet 不应输出 INFO 明细行")
        self.assertIn("汇总", p.stdout, "汇总行必须保留")


class TestVerifyReportModel(unittest.TestCase):
    """VerifyReport 结果模型（V4.1 返工 · 含 R-03 basis 拦截）。"""

    def test_add_and_counts(self):
        r = vp.VerifyReport()
        r.add("L1", "x", vp.Status.PASS, "ok", basis=vp.Basis.SPEC.value)
        r.add("L2", "y", vp.Status.FAIL, "bad", basis=vp.Basis.SPEC.value)
        self.assertEqual(r.counts["PASS"], 1)
        self.assertEqual(r.counts["FAIL"], 1)
        self.assertTrue(r.has_fail)
        self.assertEqual(r.exit_code, 2)

    def test_no_fail_exit_zero(self):
        r = vp.VerifyReport()
        r.add("L1", "x", vp.Status.PASS, "ok", basis=vp.Basis.SPEC.value)
        r.add("L2", "y", vp.Status.WARNING, "warn", basis=vp.Basis.SPEC.value)
        self.assertFalse(r.has_fail)
        self.assertEqual(r.exit_code, 0)

    def test_skipped_not_counted_as_pass(self):
        r = vp.VerifyReport()
        r.add("L10", "x", vp.Status.SKIPPED, "无法判定")
        self.assertEqual(r.counts["SKIPPED"], 1)
        self.assertEqual(r.counts["PASS"], 0)
        self.assertFalse(r.has_fail, "SKIPPED 不应导致 FAIL")
        self.assertIn("未判定", r.render())

    def test_strict_upgrade(self):
        r = vp.VerifyReport(strict=True)
        r.add("L4", "x", vp.Status.WARNING, "soft", soft=True,
              basis=vp.Basis.SPEC.value)
        self.assertEqual(r.results[0].status, vp.Status.FAIL)
        self.assertIn("[strict 升级]", r.results[0].message)

    def test_no_upgrade_for_hard(self):
        r = vp.VerifyReport(strict=True)
        r.add("L3", "x", vp.Status.FAIL, "hard", soft=False,
              basis=vp.Basis.SPEC.value)
        self.assertEqual(r.results[0].status, vp.Status.FAIL)
        self.assertNotIn("[strict 升级]", r.results[0].message)

    def test_to_dict_serializable(self):
        r = vp.VerifyReport()
        r.add("L1", "x", vp.Status.PASS, "ok", evidence=["a", "b"])
        d = r.to_dict()
        s = json.dumps(d, ensure_ascii=False)
        self.assertIn("L1", s)
        self.assertEqual(len(d["results"]), 1)


# ===========================================================================
class TestBasisInterception(unittest.TestCase):
    """★ R-03：basis=none 禁止 WARNING/FAIL，强制降级为 SKIPPED。

    老板 D-1：「遵循原图的逻辑，而不是你定义靠没靠左是错还是对」
    → 无基准就闭嘴。
    """

    def test_none_basis_warning_downgraded(self):
        r = vp.VerifyReport()
        r.add("L4", "x", vp.Status.WARNING, "无基准的警告")
        self.assertEqual(r.results[0].status, vp.Status.SKIPPED,
                         "basis=none 的 WARNING 必须降级为 SKIPPED")
        self.assertIn("[无基准·禁止判定]", r.results[0].message)

    def test_none_basis_fail_downgraded(self):
        r = vp.VerifyReport()
        r.add("L3", "x", vp.Status.FAIL, "无基准的失败")
        self.assertEqual(r.results[0].status, vp.Status.SKIPPED,
                         "basis=none 的 FAIL 必须降级为 SKIPPED")
        self.assertFalse(r.has_fail, "被拦截的 FAIL 不得影响退出码")

    def test_none_basis_strict_not_upgraded(self):
        """拦截优先于 strict 升级 —— 无基准时 strict 也不能判错。"""
        r = vp.VerifyReport(strict=True)
        r.add("L4", "x", vp.Status.WARNING, "soft", soft=True)
        self.assertEqual(r.results[0].status, vp.Status.SKIPPED)
        self.assertNotIn("[strict 升级]", r.results[0].message)

    def test_none_basis_info_allowed(self):
        """INFO 不受限（统计信息不是判定）。"""
        r = vp.VerifyReport()
        r.add("L1", "x", vp.Status.INFO, "统计")
        self.assertEqual(r.results[0].status, vp.Status.INFO)

    def test_none_basis_skipped_allowed(self):
        r = vp.VerifyReport()
        r.add("L10", "x", vp.Status.SKIPPED, "无法判定")
        self.assertEqual(r.results[0].status, vp.Status.SKIPPED)

    def test_spec_basis_allowed(self):
        r = vp.VerifyReport()
        r.add("L2", "x", vp.Status.FAIL, "有基准", basis=vp.Basis.SPEC.value)
        self.assertEqual(r.results[0].status, vp.Status.FAIL)

    def test_original_image_basis_allowed(self):
        r = vp.VerifyReport()
        r.add("L10", "x", vp.Status.FAIL, "有原图基准",
              basis=vp.Basis.ORIGINAL_IMAGE.value)
        self.assertEqual(r.results[0].status, vp.Status.FAIL)

    def test_intercepted_recorded(self):
        """被拦截的记录必须留痕，供审计复核。"""
        r = vp.VerifyReport()
        r.add("L4", "x", vp.Status.WARNING, "无基准")
        self.assertEqual(len(r.intercepted), 1)
        self.assertEqual(r.intercepted[0]["original_status"], "WARNING")

    def test_basis_violations_zero(self):
        """★ R-03 验收：basis_violations 恒为 0。"""
        r = vp.VerifyReport()
        for st in (vp.Status.WARNING, vp.Status.FAIL):
            r.add("L9", "x", st, "无基准")
        r.add("L2", "y", vp.Status.FAIL, "有基准", basis=vp.Basis.SPEC.value)
        self.assertEqual(len(r.basis_violations), 0,
                         "basis=none 却判错的记录必须为 0")

    def test_basis_in_dict(self):
        r = vp.VerifyReport()
        r.add("L2", "x", vp.Status.FAIL, "有基准", basis=vp.Basis.SPEC.value)
        d = r.to_dict()
        self.assertEqual(d["results"][0]["basis"], "spec")
        self.assertIn("basis_violations", d)
        self.assertIn("intercepted", d)

    def test_basis_in_render(self):
        r = vp.VerifyReport()
        r.add("L2", "x", vp.Status.FAIL, "有基准", basis=vp.Basis.SPEC.value)
        self.assertIn("basis=spec", r.render())


class TestEdgeGeometry(unittest.TestCase):
    """几何边界。"""

    def test_zero_size_shape(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            b = slide.shapes.add_textbox(0, 0, 0, 0)
            b.text_frame.text = "文本"
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r, "零尺寸 shape 不应导致崩溃")

    def test_negative_margin_text_frame(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            b = slide.shapes.add_textbox(0, 0, Inches(2), Inches(1))
            b.text_frame.text = "x"
            try:
                b.text_frame.margin_left = -100
            except Exception:
                pass
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r)

    def test_shape_outside_canvas(self):
        """画布外的 shape 不应崩溃。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(Inches(20), Inches(20), Inches(2), Inches(1))
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r)

    def test_very_long_text(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            b = slide.shapes.add_textbox(0, 0, Inches(2), Inches(1))
            b.text_frame.text = "长" * 5000
            prs.save(str(path))
            r = run_verify(path)
        self.assertTrue(has_status(r, "L8", vp.Status.WARNING),
                        "超长文本应触发 L8 溢出")

    def test_many_shapes(self):
        """大量 shape 性能与稳定性。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            for i in range(200):
                slide.shapes.add_textbox(0, i * 10000, 914400, 457200)
            prs.save(str(path))
            r = run_verify(path)
        msg = results_of(r, "L1")[0].message
        self.assertIn("顶层shape=200", msg)

    def test_deeply_nested_groups(self):
        """多层嵌套 Group 不应栈溢出。"""
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            elems = [slide.shapes.add_textbox(0, i * 100000, 914400, 457200)._element
                     for i in range(3)]
            g1 = ps.group_elements_xml(slide, elems, "G1")
            g2 = ps.group_elements_xml(slide, [g1._element], "G2")
            g3 = ps.group_elements_xml(slide, [g2._element], "G3")
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r, "多层嵌套不应崩溃")
        msg = results_of(r, "L1")[0].message
        self.assertIn("递归shape=", msg)


class TestL8EstimatorEdge(unittest.TestCase):
    """L8 估算器边界。"""

    def test_empty_text_frame(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(0, 0, Inches(2), Inches(1))
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r)

    def test_whitespace_only_text(self):
        with TempDir() as d:
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            b = slide.shapes.add_textbox(0, 0, Inches(2), Inches(1))
            b.text_frame.text = "   \n  \n "
            prs.save(str(path))
            r = run_verify(path)
        self.assertIsNotNone(r)

    def test_estimate_returns_tuple(self):
        prs = new_prs()
        slide = white_slide(prs)
        b = slide.shapes.add_textbox(0, 0, Inches(4), Inches(1))
        b.text_frame.text = "短文本"
        result = vp._estimate_text_overflow(b)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        self.assertIn(result[0], (True, False, None))


class TestPhotosBboxEdge(unittest.TestCase):
    """L10 bbox 输入边界。"""

    def _pptx(self, d):
        path = d / "t.pptx"
        prs = new_prs()
        slide = white_slide(prs)
        slide.shapes.add_textbox(0, 0, 914400, 457200)
        prs.save(str(path))
        return path

    def test_bbox_px_without_image_size_fail(self):
        with TempDir() as d:
            path = self._pptx(d)
            bbox = d / "b.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "p", "bbox": [0, 0, 10, 10]}],
                "unit": "px"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL),
                        "unit=px 缺 image_size 必须 FAIL")

    def test_bbox_zero_area_fail(self):
        with TempDir() as d:
            path = self._pptx(d)
            bbox = d / "b.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "p", "bbox": [1, 1, 1, 1]}],
                "unit": "inch"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL))

    def test_bbox_emu_unit(self):
        with TempDir() as d:
            img = make_test_image(d / "p.png", 200, 200)
            path = d / "t.pptx"
            prs = new_prs()
            slide = white_slide(prs)
            pic = slide.shapes.add_picture(str(img), Inches(2), Inches(2),
                                           width=Inches(2), height=Inches(1.5))
            pic.name = "photo_01"
            prs.save(str(path))
            bbox = d / "b.json"
            bbox.write_text(json.dumps({
                "photos": [{"id": "photo_01",
                            "bbox": [2 * 914400, 2 * 914400,
                                     4 * 914400, 3.5 * 914400]}],
                "unit": "emu"}), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.PASS),
                        results_of(r, "L10")[0].message)

    def test_bbox_malformed_json_fail(self):
        with TempDir() as d:
            path = self._pptx(d)
            bbox = d / "b.json"
            bbox.write_text("这不是 JSON", encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL))

    def test_bbox_wrong_top_type_fail(self):
        with TempDir() as d:
            path = self._pptx(d)
            bbox = d / "b.json"
            bbox.write_text(json.dumps("字符串不是对象"), encoding="utf-8")
            r = run_verify(path, photos_bbox=str(bbox))
        self.assertTrue(has_status(r, "L10", vp.Status.FAIL))


class TestComponentEdge(unittest.TestCase):
    """组件边界。"""

    def test_native_table_single_cell(self):
        prs = new_prs()
        slide = white_slide(prs)
        s = ps.render_native_table(slide, 0.5, 0.5, 2.0, 1.0, [["唯一"]])
        self.assertEqual(len(s.table.rows), 1)
        self.assertEqual(len(s.table.columns), 1)

    def test_native_table_ragged_rows(self):
        """行长度不一致时以第一行为准，不崩溃。"""
        prs = new_prs()
        slide = white_slide(prs)
        try:
            s = ps.render_native_table(slide, 0.5, 0.5, 4.0, 2.0,
                                       [["a", "b"], ["1"]])
            self.assertIsNotNone(s)
        except IndexError:
            pass  # 允许抛 IndexError，但不得是其他异常

    def test_circle_num_string_number(self):
        prs = new_prs()
        slide = white_slide(prs)
        s = ps.CIRCLE_NUM(slide, 1.0, 1.0, 0.3, "07")
        self.assertIn("07", s.text_frame.text)

    def test_outer_ring_zero_radius(self):
        prs = new_prs()
        slide = white_slide(prs)
        ring = ps.OUTER_RING(slide, 1.0, 1.0, 0.0)
        self.assertIsNotNone(ring)

    def test_line_text_empty_parts(self):
        prs = new_prs()
        slide = white_slide(prs)
        s = ps.LINE_TEXT(slide, 0.5, 0.5, 2.0, 0.5, [])
        self.assertIsNotNone(s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
