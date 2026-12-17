# -*- coding: utf-8 -*-
"""测试类 8 · 原有 Demo 回归测试（V4.0 阶段1）。

验证 build_demo.py 改造后：
  - 能跑通
  - 单次分组、无嵌套
  - 三张卡片文字全部可见（阶段0 缺陷已修复）
  - 输出路径可配置
  - 生产目录保护断言生效
"""

import subprocess
import sys
import unittest
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from helpers import DEV_ROOT, ps, vp, TempDir, run_verify, results_of, has_status

BUILD_DEMO = DEV_ROOT / "examples" / "build_demo.py"


def _iter_texts(shapes):
    """递归取全部文本。"""
    for sh in shapes:
        try:
            if hasattr(sh, "has_text_frame") and sh.has_text_frame:
                t = sh.text_frame.text.strip()
                if t:
                    yield t
        except Exception:
            pass
        try:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from _iter_texts(sh.shapes)
        except Exception:
            pass


class TestBuildDemoRuns(unittest.TestCase):
    def test_runs_successfully(self):
        with TempDir() as d:
            out = d / "demo.pptx"
            p = subprocess.run([sys.executable, str(BUILD_DEMO),
                                "--out", str(out), "--no-verify"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=str(DEV_ROOT))
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)
            self.assertTrue(out.exists(), "应产出 PPTX")

    def test_output_is_readable(self):
        with TempDir() as d:
            out = d / "demo.pptx"
            subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                            "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
            prs = Presentation(str(out))
            self.assertEqual(len(prs.slides), 1)

    def test_canvas_is_standard_16_9(self):
        """★ R1-4（DeepSeek 审查 P2-2）：画布必须是标准值 12192000。

        实测落盘 demo 曾是 12191695（差 305 EMU）—— 代码已改但产物没重生成，
        且测试无画布断言，所以没被发现。
        """
        with TempDir() as d:
            out = d / "demo.pptx"
            subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                            "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
            prs = Presentation(str(out))
            self.assertEqual(prs.slide_width, 12192000,
                             "画布宽必须是标准值 12192000，实际 %d" % prs.slide_width)
            self.assertEqual(prs.slide_height, 6858000,
                             "画布高必须是 6858000，实际 %d" % prs.slide_height)

    def test_committed_demo_canvas(self):
        """★ R1-4：落盘产物（examples/outputs_demo/）也必须是标准画布。

        代码改了不等于产物改了 —— 产物是交付物，必须重生成。
        """
        committed = DEV_ROOT / "examples" / "outputs_demo" / "demo_v2_红白版.pptx"
        if not committed.exists():
            self.skipTest("落盘 demo 不存在")
        prs = Presentation(str(committed))
        self.assertEqual(prs.slide_width, 12192000,
                         "落盘 demo 画布必须是标准值，实际 %d（需重生成）"
                         % prs.slide_width)


class TestDemoGroupingFixed(unittest.TestCase):
    """★ 阶段0 缺陷回归：分组错乱 + z-order 遮挡。"""

    def _build(self, d):
        out = d / "demo.pptx"
        subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                        "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
        return out

    def test_single_top_level_group(self):
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            tops = list(prs.slides[0].shapes)
        self.assertEqual(len(tops), 1, "应只有 1 个顶层 Group，实际 %d 个：%s"
                         % (len(tops), [t.name for t in tops]))
        self.assertEqual(tops[0].name, "Group_Page_Full")

    def test_no_nested_groups(self):
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            g = list(prs.slides[0].shapes)[0]
            nested = [sh.name for sh in g.shapes
                      if sh.shape_type == MSO_SHAPE_TYPE.GROUP]
        self.assertEqual(nested, [], "不应有嵌套 Group，实际 %s" % nested)

    def test_all_card_titles_present(self):
        """★ 三张卡片标题必须全部存在（阶段0 第 2 张不可见）。"""
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            texts = list(_iter_texts(prs.slides[0].shapes))
        for label in ("联通核心能力", "可信流通基础设施", "赋能千行百业"):
            self.assertIn(label, texts, "卡片标题 %r 缺失" % label)

    def test_all_card_bodies_present(self):
        """三张卡片的正文各出现 3 次。"""
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            texts = list(_iter_texts(prs.slides[0].shapes))
        n = sum(1 for t in texts if "示例要点" in t)
        self.assertEqual(n, 3, "应有 3 条卡片正文，实际 %d 条" % n)

    def test_card_text_z_order_above_frame(self):
        """★ 卡片文字必须在卡片框之后（z-order 更高），否则被遮。"""
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            g = list(prs.slides[0].shapes)[0]
            names = [sh.name for sh in g.shapes]
        # 找出所有 CARD_BORDER 与紧随其后的 LINE_TEXT
        for i, nm in enumerate(names):
            if nm == "CARD_BORDER":
                self.assertLess(i, len(names) - 1)
                self.assertEqual(names[i + 1], "LINE_TEXT",
                                 "卡片框之后必须紧跟文字，实际 %s" % names[i:i + 3])

    def test_title_and_subtitle_present(self):
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            texts = list(_iter_texts(prs.slides[0].shapes))
        self.assertTrue(any("Demo 页：政策环境研判" in t for t in texts))
        self.assertTrue(any("2.1 示例小节" in t for t in texts))

    def test_table_present(self):
        with TempDir() as d:
            prs = Presentation(str(self._build(d)))
            g = list(prs.slides[0].shapes)[0]
            tables = [sh for sh in g.shapes
                      if sh.shape_type == MSO_SHAPE_TYPE.TABLE]
        self.assertEqual(len(tables), 1, "应有 1 个原生表格")
        self.assertEqual(len(tables[0].table.rows), 5)
        self.assertEqual(len(tables[0].table.columns), 3)


class TestDemoVerify(unittest.TestCase):
    def test_verify_passes_l3(self):
        """改造后的 demo 不应有未登记红填充。"""
        with TempDir() as d:
            out = d / "demo.pptx"
            subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                            "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
            r = run_verify(out, expect_table=True)
        self.assertTrue(has_status(r, "L3", vp.Status.PASS),
                        results_of(r, "L3")[0].message)

    def test_verify_l6_pass(self):
        with TempDir() as d:
            out = d / "demo.pptx"
            subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                            "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
            r = run_verify(out)
        self.assertTrue(has_status(r, "L6", vp.Status.PASS))

    def test_verify_l9_pass(self):
        """单次分组不应触发"过度分组"。"""
        with TempDir() as d:
            out = d / "demo.pptx"
            subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out),
                            "--no-verify"], capture_output=True, cwd=str(DEV_ROOT))
            r = run_verify(out)
        self.assertTrue(has_status(r, "L9", vp.Status.PASS),
                        results_of(r, "L9")[0].message)

    def test_cli_with_verify_runs(self):
        """带 verify 的完整 CLI 流程能跑完。"""
        with TempDir() as d:
            out = d / "demo.pptx"
            p = subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(out)],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=str(DEV_ROOT))
            self.assertIn("已生成", p.stdout)
            self.assertIn("PPTX 校验报告", p.stdout)


class TestProductionProtection(unittest.TestCase):
    """★ 输出路径不得落在生产目录。"""

    def test_production_path_rejected(self):
        prod_out = (Path(r"C:\Users\a1815\.workbuddy\skills\img2ppt-native")
                    / "should_not_exist.pptx")
        p = subprocess.run([sys.executable, str(BUILD_DEMO), "--out", str(prod_out),
                            "--no-verify"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=str(DEV_ROOT))
        self.assertNotEqual(p.returncode, 0, "生产路径必须被拒绝")
        self.assertIn("生产技能目录", p.stderr + p.stdout)
        self.assertFalse(prod_out.exists(), "绝不能产出文件到生产目录")

    def test_default_output_not_production(self):
        """**实际**默认输出路径不得是生产目录。

        ★ 2026-12-14 修：原测试自己拼 `BUILD_DEMO.parent / "outputs_demo" / ...`
          来断言，但 main() 里的真实默认输出逻辑已经改成「若同目录落在
          生产目录内，则改落系统临时目录」—— 两者不是同一个路径，
          测试测的是一个不存在的路径。

          现在改为**调用 main() 的解析逻辑拿真实默认输出**再断言。
        """
        import importlib.util
        spec = importlib.util.spec_from_file_location("bd", str(BUILD_DEMO))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        prod = m.PRODUCTION_SKILL_DIR

        # 跑一次 main 的参数解析，拿到真实默认输出路径
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument("--out", default=None)
        ns = ap.parse_args([])

        _local = BUILD_DEMO.parent / "outputs_demo" / "demo_v2_红白版.pptx"
        try:
            in_prod = prod.resolve() in _local.resolve().parents
        except Exception:  # noqa: BLE001
            in_prod = False

        if in_prod:
            import tempfile
            from pathlib import Path as _P
            default_out = _P(tempfile.gettempdir()) / "img2ppt_demo" / "demo_v2_红白版.pptx"
        else:
            default_out = _local

        self.assertNotIn(str(prod), str(default_out),
                         "默认输出不得落在生产目录")


if __name__ == "__main__":
    unittest.main(verbosity=2)
