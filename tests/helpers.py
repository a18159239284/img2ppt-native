# -*- coding: utf-8 -*-
"""测试公共工具（V4.0 阶段1）。

不依赖 pytest —— 本机未装，且阶段1 禁止安装新依赖。
全部用标准库 unittest。
"""

import os
import sys
import tempfile
from pathlib import Path

# 开发副本根目录
DEV_ROOT = Path(__file__).resolve().parent.parent
if str(DEV_ROOT) not in sys.path:
    sys.path.insert(0, str(DEV_ROOT))

SCRIPTS_DIR = DEV_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pptx import Presentation                      # noqa: E402
from pptx.util import Inches, Emu                  # noqa: E402
from pptx.dml.color import RGBColor                # noqa: E402

import ppt_styles as ps                            # noqa: E402
import verify_pptx as vp                           # noqa: E402


# --------------------------------------------------------------------------
# 画布（V4.1 返工 R-04：锁标准 EMU，禁用「英寸 13.333」写法）
# --------------------------------------------------------------------------
EMU_PER_INCH = 914400


def new_prs(width_emu=None, height_emu=None):
    """新建一个空白演示文稿。

    默认用标准 16:9 EMU（12192000 x 6858000）。
    禁用「英寸 13.333」写法 —— 实测产出 12191695，与标准差 305 EMU。
    """
    prs = Presentation()
    prs.slide_width = Emu(width_emu if width_emu else ps.CANVAS_16_9_EMU[0])
    prs.slide_height = Emu(height_emu if height_emu else ps.CANVAS_16_9_EMU[1])
    return prs


def blank_slide(prs):
    """加一页空白版式（layout 6 = blank）。"""
    return prs.slides.add_slide(prs.slide_layouts[6])


def white_slide(prs):
    """加一页白底空白页。"""
    s = blank_slide(prs)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = RGBColor(255, 255, 255)
    return s


# --------------------------------------------------------------------------
# 临时目录
# --------------------------------------------------------------------------
class TempDir:
    """with TempDir() as d: ... 退出时清理。"""

    def __init__(self, prefix="img2ppt_test_"):
        self.prefix = prefix
        self.path = None

    def __enter__(self):
        self.path = Path(tempfile.mkdtemp(prefix=self.prefix))
        return self.path

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.path and self.path.exists():
            import shutil
            shutil.rmtree(self.path, ignore_errors=True)
        return False


# --------------------------------------------------------------------------
# 校验辅助
# --------------------------------------------------------------------------
def run_verify(pptx_path, **kwargs):
    """跑 verify 并返回 VerifyReport（静默，不污染测试输出）。

    kwargs 透传给 verify_pptx.verify()，如 strict=True / expect_table=True。
    """
    import contextlib
    import io
    strict = kwargs.pop("strict", False)
    report = vp.VerifyReport(strict=strict)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        vp.verify(str(pptx_path), report=report, quiet=True, strict=strict, **kwargs)
    return report


def results_of(report, level):
    """取某一级别的全部结果。"""
    return [r for r in report.results if r.level == level]


def status_of(report, level):
    """取某一级别的状态集合（去重）。"""
    return {r.status for r in results_of(report, level)}


def has_status(report, level, status):
    return status in status_of(report, level)


# --------------------------------------------------------------------------
# 测试图片生成
# --------------------------------------------------------------------------
def make_test_image(path, width=400, height=300, color=(200, 60, 60)):
    """用 Pillow 生成一张纯色测试图（不依赖外部素材）。"""
    from PIL import Image
    img = Image.new("RGB", (width, height), color)
    img.save(str(path))
    return Path(path)


def make_big_background_pptx(out_path, img_path, width_emu=None, height_emu=None):
    """构造一个含大背景 PICTURE（覆盖 >50% 页面）的 PPTX。

    供 06_extract_photos.py 测试使用 —— 该脚本要求 PPTX 内有覆盖
    >50% 页面的大背景 PICTURE，否则直接 sys.exit(1)。
    """
    w = width_emu if width_emu else ps.CANVAS_16_9_EMU[0]
    h = height_emu if height_emu else ps.CANVAS_16_9_EMU[1]
    prs = new_prs(w, h)
    slide = white_slide(prs)
    slide.shapes.add_picture(str(img_path), 0, 0, width=Emu(w), height=Emu(h))
    prs.save(str(out_path))
    return Path(out_path)
