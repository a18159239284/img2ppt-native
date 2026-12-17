# -*- coding: utf-8 -*-
"""测试类 7 · 照片提取脚本测试（V4.0 阶段1）。

覆盖阶段0 确认的两处必崩 Bug：
  Bug 1 · 缺 import os（line 256 用 os.environ.get）
  Bug 2 · orig_w / orig_h 引用早于赋值（大图 >1920px 触发缩放分支时 UnboundLocalError）

测试必须真实跑脚本，不能只做静态检查。
"""

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import (DEV_ROOT, ps, new_prs, white_slide, TempDir,
                     make_test_image, make_big_background_pptx)

SCRIPT = DEV_ROOT / "scripts" / "06_extract_photos.py"


def load_module():
    spec = importlib.util.spec_from_file_location("m06", str(SCRIPT))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestModuleImports(unittest.TestCase):
    def test_module_imports_without_error(self):
        """★ Bug 1 回归：原版缺 import os，import 阶段不崩但运行到 line 256 必崩。"""
        m = load_module()
        self.assertTrue(hasattr(m, "os"), "模块必须已导入 os")

    def test_os_environ_usable(self):
        """原版 line 256 用 os.environ.get，这里直接验证可用。"""
        m = load_module()
        v = m.os.environ.get("IMG2PPT_MAX_INPAINT_SIDE", "1920")
        self.assertIsInstance(v, str)


class TestLoadBbox(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_dict_with_photos(self):
        with TempDir() as d:
            p = d / "b.json"
            p.write_text(json.dumps({"photos": [{"id": "a", "bbox": [0, 0, 10, 10]}]}),
                         encoding="utf-8")
            r = self.m.load_bbox(str(p))
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["id"], "a")

    def test_plain_list(self):
        with TempDir() as d:
            p = d / "b.json"
            p.write_text(json.dumps([{"id": "a", "bbox": [0, 0, 10, 10]}]),
                         encoding="utf-8")
            r = self.m.load_bbox(str(p))
        self.assertEqual(len(r), 1)

    def test_invalid_format_raises(self):
        with TempDir() as d:
            p = d / "b.json"
            p.write_text(json.dumps({"wrong": 1}), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.m.load_bbox(str(p))


class TestCropPhotos(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_basic_crop(self):
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            out = d / "out"
            r = self.m.crop_photos(str(img),
                                   [{"id": "p1", "bbox": [10, 10, 100, 80]}], out)
            self.assertIn("p1", r)
            self.assertTrue((out / "p1.png").exists())

    def test_missing_field_raises(self):
        """V4.0 新增：bbox 条目缺字段必须明确报错。"""
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            with self.assertRaises(ValueError):
                self.m.crop_photos(str(img), [{"bbox": [0, 0, 10, 10]}], d / "o")

    def test_bad_bbox_length_raises(self):
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            with self.assertRaises(ValueError):
                self.m.crop_photos(str(img), [{"id": "p", "bbox": [0, 0, 10]}], d / "o")

    def test_zero_area_bbox_raises(self):
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            with self.assertRaises(ValueError):
                self.m.crop_photos(str(img), [{"id": "p", "bbox": [10, 10, 10, 10]}],
                                   d / "o")

    def test_bbox_out_of_image_raises(self):
        with TempDir() as d:
            img = make_test_image(d / "src.png", 100, 100)
            with self.assertRaises(ValueError):
                self.m.crop_photos(str(img), [{"id": "p", "bbox": [500, 500, 600, 600]}],
                                   d / "o")

    def test_unreadable_image_raises(self):
        with TempDir() as d:
            bad = d / "notimage.png"
            bad.write_text("这不是图片", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.m.crop_photos(str(bad), [{"id": "p", "bbox": [0, 0, 10, 10]}],
                                   d / "o")

    def test_multiple_photos(self):
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            photos = [{"id": "p%d" % i, "bbox": [i * 20, i * 20, i * 20 + 50, i * 20 + 50]}
                      for i in range(4)]
            r = self.m.crop_photos(str(img), photos, d / "out")
        self.assertEqual(len(r), 4)


class TestFindBigBackground(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_finds_big_picture(self):
        with TempDir() as d:
            img = make_test_image(d / "bg.png", 800, 600)
            pptx = make_big_background_pptx(d / "t.pptx", img)
            from pptx import Presentation
            prs = Presentation(str(pptx))
            slide = prs.slides[0]
            area = prs.slide_width * prs.slide_height
            shape, big = self.m.find_big_background(slide, area)
        self.assertIsNotNone(shape, "应找到大背景 PICTURE")
        self.assertIsNotNone(big)

    def test_returns_none_when_no_big_picture(self):
        prs = new_prs()
        slide = white_slide(prs)
        slide.shapes.add_textbox(0, 0, 914400, 457200)
        area = prs.slide_width * prs.slide_height
        shape, big = self.m.find_big_background(slide, area)
        self.assertIsNone(shape)
        self.assertIsNone(big)

    def test_small_picture_not_matched(self):
        with TempDir() as d:
            img = make_test_image(d / "s.png", 100, 100)
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_picture(str(img), 0, 0, width=ps.inch_to_emu(1.0))
            area = prs.slide_width * prs.slide_height
            shape, _ = self.m.find_big_background(slide, area)
        self.assertIsNone(shape, "小图不应被当作大背景")


class TestEndToEndCLI(unittest.TestCase):
    """★ 真实跑 CLI —— 验证两处必崩 Bug 已修复。"""

    def _run(self, args, env_extra=None):
        import os
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        return subprocess.run([sys.executable, str(SCRIPT)] + args,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env)

    def _prepare(self, d, big_w=2400, big_h=1350):
        """准备：大图（>1920 触发缩放分支）+ bbox + 大背景 PPTX。"""
        img = make_test_image(d / "source.png", big_w, big_h)
        pptx = make_big_background_pptx(d / "in.pptx", img)
        bbox = d / "bbox.json"
        bbox.write_text(json.dumps({
            "photos": [
                {"id": "photo_01", "bbox": [200, 200, 600, 500]},
                {"id": "photo_02", "bbox": [800, 300, 1200, 700]},
            ]
        }), encoding="utf-8")
        return img, pptx, bbox

    def test_small_image_runs(self):
        """正例：小图（≤1920）正常跑完。"""
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 1200, 675)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out)])
            self.assertEqual(p.returncode, 0, "stderr:\n%s\nstdout:\n%s"
                             % (p.stderr, p.stdout))
            self.assertTrue(out.exists(), "应产出 PPTX")

    def test_big_image_no_unbound_error(self):
        """★ Bug 2 回归：大图 >1920px 触发缩放分支，原版必抛 UnboundLocalError。"""
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 2400, 1350)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out)])
            self.assertNotIn("UnboundLocalError", p.stderr,
                             "Bug 2 未修复：\n%s" % p.stderr)
            self.assertNotIn("NameError", p.stderr,
                             "Bug 1 未修复：\n%s" % p.stderr)
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)
            self.assertTrue(out.exists())

    def test_env_var_not_set_no_name_error(self):
        """★ Bug 1 回归：未设 IMG2PPT_MAX_INPAINT_SIDE 时原版抛 NameError。"""
        import os
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 2400, 1350)
            out = d / "out.pptx"
            env = {k: v for k, v in os.environ.items()
                   if k != "IMG2PPT_MAX_INPAINT_SIDE"}
            p = subprocess.run([sys.executable, str(SCRIPT),
                                "--image", str(img), "--bbox", str(bbox),
                                "--pptx", str(pptx), "--out", str(out)],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", env=env)
            self.assertNotIn("NameError", p.stderr,
                             "Bug 1 未修复：\n%s" % p.stderr)
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)

    def test_env_var_invalid_value_falls_back(self):
        """V4.0 新增：环境变量非法时回退 1920，不崩。"""
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 2400, 1350)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out)],
                          env_extra={"IMG2PPT_MAX_INPAINT_SIDE": "不是数字"})
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)
            self.assertIn("不是合法整数", p.stderr)

    def test_env_var_zero_falls_back(self):
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 2400, 1350)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out)],
                          env_extra={"IMG2PPT_MAX_INPAINT_SIDE": "0"})
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)

    def test_no_inpaint_flag(self):
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 1200, 675)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out), "--no-inpaint"])
            self.assertEqual(p.returncode, 0, "stderr:\n%s" % p.stderr)

    def test_photos_become_independent_pictures(self):
        """产出 PPTX 里照片应是独立 PICTURE。"""
        with TempDir() as d:
            img, pptx, bbox = self._prepare(d, 1200, 675)
            out = d / "out.pptx"
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(out)])
            self.assertEqual(p.returncode, 0, p.stderr)
            from pptx import Presentation
            from pptx.enum.shapes import MSO_SHAPE_TYPE
            prs = Presentation(str(out))
            pics = [sh for sh in prs.slides[0].shapes
                    if sh.shape_type == MSO_SHAPE_TYPE.PICTURE]
            # 1 张大背景 + 2 张照片
            self.assertGreaterEqual(len(pics), 3,
                                    "应有 1 张大背景 + 2 张独立照片，实际 %d" % len(pics))

    def test_missing_input_file_clear_error(self):
        """V4.0 新增：输入文件不存在时明确报错并退出 2。"""
        with TempDir() as d:
            p = self._run(["--image", str(d / "nope.png"),
                           "--bbox", str(d / "nope.json"),
                           "--pptx", str(d / "nope.pptx"),
                           "--out", str(d / "o.pptx")])
            self.assertEqual(p.returncode, 2)
            self.assertIn("输入文件不存在", p.stderr)

    def test_no_big_background_exits(self):
        """没有大背景图时保持原有 sys.exit(1) 行为。"""
        with TempDir() as d:
            img = make_test_image(d / "src.png", 400, 300)
            prs = new_prs()
            slide = white_slide(prs)
            slide.shapes.add_textbox(0, 0, 914400, 457200)
            pptx = d / "nobg.pptx"
            prs.save(str(pptx))
            bbox = d / "b.json"
            bbox.write_text(json.dumps({"photos": [{"id": "p", "bbox": [0, 0, 50, 50]}]}),
                            encoding="utf-8")
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(d / "o.pptx")])
            self.assertEqual(p.returncode, 1)
            self.assertIn("没有大背景图", p.stderr)

    def test_empty_photos_exits(self):
        with TempDir() as d:
            img, pptx, _ = self._prepare(d, 1200, 675)
            bbox = d / "empty.json"
            bbox.write_text(json.dumps({"photos": []}), encoding="utf-8")
            p = self._run(["--image", str(img), "--bbox", str(bbox),
                           "--pptx", str(pptx), "--out", str(d / "o.pptx")])
            self.assertEqual(p.returncode, 2)
            self.assertIn("没有任何照片条目", p.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
