# -*- coding: utf-8 -*-
"""V4.0 视觉 QA 闭环（qa 层）。

★ 阶段5（开发包 B）：路线图「让『看起来对不对』这件事可被自动发现」

职责
----
1. **渲染**：PPTX → PDF（LibreOffice）→ PNG
2. **对照**：与原图并排 + 像素级差异量化
3. **评分**：给出可量化的还原度分数
4. **定位**：指出差异集中在哪些区域

⚠️ 边界（阶段1 纪律延续）
------------------------
- **不得**对结构级样本（G01 / G04 无原图）出具视觉还原度结论
- 像素差异只说明「画面差多少」，**不等于**「内容对不对」
- 文字内容是否一致由 PDF 文本层比对，不靠像素

口径固定（避免各次报告数字不可比）
----------------------------------
- 渲染 DPI：**120**
- 差异判定：**逐像素 RGB 三通道绝对差之和 > 30** 计为差异像素
- 差异率 = 差异像素数 / 总像素数
- 平均绝对差 = 所有像素三通道绝对差的均值

（该口径与 DeepSeek 审查口径一致，便于交叉复核）
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# ===========================================================================
# 口径常量
# ===========================================================================
RENDER_DPI = 120

# ★ R2-4（2026-12-14）：分区加权评分参数（M4 建议值，未经老板拍板）
WORST_REGION_FREE = 0.30         # 最差分区差异率 ≤ 30% 不扣分（正常页约 10%）
WORST_REGION_WEIGHT = 1.5        # 超免罚线后每 1% 扣 1.5 分
STRUCTURAL_MISSING_RATIO = 0.80  # 最差分区 > 80% 判结构性缺失 → 直接 0 分
DIFF_THRESHOLD = 30          # RGB 三通道绝对差之和 > 30 计为差异
SOFFICE_CANDIDATES = [
    r"C:\Program Files\LibreOffice\program\soffice.com",
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    "/usr/bin/soffice",
    "/usr/bin/libreoffice",
]


# ===========================================================================
# 结果模型
# ===========================================================================
@dataclass
class VisualQAReport:
    """视觉 QA 报告。

    Attributes:
        ok: 是否成功完成对照
        reason: ok=False 时的原因
        pptx_path / reference_path: 被测文件与基准图
        render_png / reference_png: 渲染图与基准图路径
        diff_png: 差异图路径
        diff_ratio: 差异像素占比（0-1）
        mean_abs_diff: 平均绝对差
        total_px / diff_px: 像素统计
        regions: 分区差异明细
        text_ok / text_detail: 文本层比对结果
        warnings: 提示
    """
    ok: bool = False
    reason: str = None
    pptx_path: str = None
    reference_path: str = None
    render_png: str = None
    reference_png: str = None
    diff_png: str = None
    diff_ratio: float = None
    mean_abs_diff: float = None
    total_px: int = 0
    diff_px: int = 0
    regions: list = field(default_factory=list)
    text_ok: bool = None
    text_detail: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    @property
    def score(self):
        """还原度评分（0-100）。

        ★ R2-4 修正（2026-12-14 · DeepSeek 审查 P2-1）
        ---------------------------------------------
        原实现是 ``(1 - diff_ratio) * 100`` 纯线性，实测失真：
          - 抹掉中部 60%×35% 内容 → **76.0 分**（应大幅不及格）
          - 整页纯白 → **66.2 分**（应接近 0）

        根因：线性公式**不区分差异分布** —— 34% 均匀分布（细微渲染差异）
        与 34% 集中一块（内容缺失）得分相同。

        新口径
        ------
        ``base = (1 - diff_ratio) * 100``
        ``penalty = max(0, (最差分区 - WORST_REGION_FREE) * 100 * WORST_REGION_WEIGHT)``
        ``score = max(0, base - penalty)``
        最差分区 > STRUCTURAL_MISSING_RATIO → 结构性缺失 → 直接 0 分。

        实测验证
        --------
        | 场景            | diff% | 最差区 | 旧分 | 新分 |
        | G02 正常重建    | 6.34  | 10.2%  | 93.7 | 93.7 | ← 不误伤
        | G03 正常重建    | 7.64  | 10.2%  | 92.4 | 92.4 | ← 不误伤
        | 抹中部 60%×35%  | 24.0  | 57.3%  | 76.0 | 35.0 |
        | 整页纯白        | 33.8  | 61.0%  | 66.2 | 19.7 |
        | 整页纯红        | 100   | 100%   | 0.0  | 0.0  | ← 结构性缺失

        ⚠️ 这是**画面相似度**，不是**内容正确性**。
        文本层一致但像素差异大 → 可能是字体渲染差异；
        像素差异小但文本不一致 → 是内容错误（更严重）。

        ⚠️ 三个阈值是 M4 建议值，**未经老板拍板**
           （与 schemas/thresholds.py 的 PENDING 项同性质）。
        """
        if self.diff_ratio is None:
            return None

        base = (1 - self.diff_ratio) * 100

        # 最差分区差异率
        worst = 0.0
        for r in (self.regions or []):
            worst = max(worst, float(r.get("ratio", 0.0)))

        # 结构性缺失：整块连续缺失 → 直接 0 分
        if worst > STRUCTURAL_MISSING_RATIO:
            return 0.0

        # 分区惩罚：最差分区超免罚线才扣（正常页最差区约 10%，不受影响）
        penalty = max(0.0, (worst - WORST_REGION_FREE) * 100 * WORST_REGION_WEIGHT)
        return round(max(0.0, base - penalty), 1)

    def render(self):
        lines = ["=" * 72]
        lines.append("视觉 QA 报告")
        lines.append("=" * 72)
        if not self.ok:
            lines.append("❌ 未完成：%s" % self.reason)
            for w in self.warnings:
                lines.append("  ⚠️ %s" % w)
            return "\n".join(lines)

        lines.append("被测 PPTX : %s" % self.pptx_path)
        lines.append("基准图    : %s" % self.reference_path)
        lines.append("-" * 72)
        lines.append("差异率    : %.3f%%（%d / %d 像素）"
                     % (self.diff_ratio * 100, self.diff_px, self.total_px))
        lines.append("平均绝对差: %.3f" % self.mean_abs_diff)
        lines.append("还原度评分: %.1f / 100" % self.score)
        lines.append("-" * 72)
        lines.append("口径：%d DPI 渲染，逐像素 RGB 绝对差之和 > %d 计为差异"
                     % (RENDER_DPI, DIFF_THRESHOLD))

        if self.regions:
            lines.append("-" * 72)
            lines.append("分区差异（定位用）：")
            for r in self.regions:
                lines.append("  %-18s %6.2f%%" % (r["name"], r["ratio"] * 100))

        if self.text_ok is not None:
            lines.append("-" * 72)
            lines.append("文本层比对: %s" % ("✅ 一致" if self.text_ok else "❌ 不一致"))
            d = self.text_detail
            if d:
                lines.append("  基准 %d 行 / 被测 %d 行" % (d.get("ref_lines", 0),
                                                        d.get("test_lines", 0)))
                for t in (d.get("only_ref") or [])[:5]:
                    lines.append("    仅基准有: %r" % t[:60])
                for t in (d.get("only_test") or [])[:5]:
                    lines.append("    仅被测有: %r" % t[:60])

        if self.warnings:
            lines.append("-" * 72)
            for w in self.warnings:
                lines.append("⚠️ %s" % w)
        lines.append("=" * 72)
        return "\n".join(lines)

    def to_dict(self):
        return {
            "ok": self.ok, "reason": self.reason,
            "pptx_path": self.pptx_path, "reference_path": self.reference_path,
            "diff_ratio": self.diff_ratio, "mean_abs_diff": self.mean_abs_diff,
            "total_px": self.total_px, "diff_px": self.diff_px,
            "score": self.score, "regions": self.regions,
            "text_ok": self.text_ok, "text_detail": self.text_detail,
            "warnings": self.warnings,
            "口径": {"render_dpi": RENDER_DPI, "diff_threshold": DIFF_THRESHOLD},
        }


# ===========================================================================
# 渲染
# ===========================================================================
def find_soffice():
    """找 LibreOffice 可执行文件。"""
    for c in SOFFICE_CANDIDATES:
        if Path(c).exists():
            return c
    which = shutil.which("soffice") or shutil.which("libreoffice")
    return which


def pptx_to_png(pptx_path, out_dir, dpi=RENDER_DPI, prefix=None):
    """PPTX → PDF → PNG。

    Args:
        pptx_path: PPTX 路径
        out_dir: 输出目录
        dpi: 渲染 DPI
        prefix: PNG 文件名前缀

    Returns:
        (list[Path] PNG 路径列表, str 错误信息或 None)
    """
    soffice = find_soffice()
    if not soffice:
        return [], "LibreOffice 不可用（未找到 soffice）"

    pptx_path = Path(pptx_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = prefix or pptx_path.stem

    with tempfile.TemporaryDirectory() as prof:
        try:
            r = subprocess.run(
                [soffice, "--headless", "--norestore",
                 "-env:UserInstallation=file:///%s" % prof.replace("\\", "/"),
                 "--convert-to", "pdf", "--outdir", str(out_dir),
                 str(pptx_path)],
                capture_output=True, text=True, timeout=300)
        except Exception as e:  # noqa: BLE001
            return [], "LibreOffice 转换异常：%s: %s" % (type(e).__name__, e)

    pdf = out_dir / (pptx_path.stem + ".pdf")
    if not pdf.exists():
        return [], "PDF 未生成：%s" % (r.stderr or r.stdout)[:200]

    # PDF → PNG
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return [], "PyMuPDF 不可用"

    pngs = []
    try:
        doc = fitz.open(str(pdf))
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72))
            p = out_dir / ("%s_p%02d.png" % (prefix, i))
            pix.save(str(p))
            pngs.append(p)
        doc.close()
    except Exception as e:  # noqa: BLE001
        return [], "PDF→PNG 失败：%s: %s" % (type(e).__name__, e)

    return pngs, None


# ===========================================================================
# 像素对照
# ===========================================================================
def compare_images(ref_png, test_png, diff_out=None, region_bands=None):
    """像素级对照。

    口径（固定）：
      - 逐像素 RGB 三通道绝对差之和 > ``DIFF_THRESHOLD`` 计为差异
      - 尺寸不一致时先 resize 到基准图尺寸再比

    Args:
        ref_png: 基准图
        test_png: 被测图
        diff_out: 差异图输出路径（可选）
        region_bands: 分区列表 ``[(name, y0_ratio, y1_ratio), ...]``

    Returns:
        dict 或 None（失败）
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return None

    try:
        ref = Image.open(str(ref_png)).convert("RGB")
        test = Image.open(str(test_png)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None

    if ref.size != test.size:
        test = test.resize(ref.size, Image.LANCZOS)

    a = np.asarray(ref, dtype=int)
    b = np.asarray(test, dtype=int)
    d = np.abs(a - b)

    # ★ B-2 修正（2026-12-13）：分母必须是**像素数**，不是元素数
    #   ``d.size`` 是 h*w*3（元素数），``diff_mask.sum()`` 是 h*w（像素数），
    #   混用会把差异率低估 3 倍。实测纯红 vs 纯蓝：
    #   错误口径 0.3333，正确口径 1.0000。
    #   ⚠️ 此 bug 影响开发包 A 报告里的所有像素差异数字（2.838% 等实际是 3 倍）。
    total = diff_mask_size = None
    diff_mask = d.sum(axis=2) > DIFF_THRESHOLD
    total = int(diff_mask.size)          # 像素数 h*w
    diff_px = int(diff_mask.sum())

    regions = []
    h = d.shape[0]
    bands = region_bands or [
        ("顶部 0-8%", 0.00, 0.08),
        ("上部 8-35%", 0.08, 0.35),
        ("中部 35-70%", 0.35, 0.70),
        ("底部 70-100%", 0.70, 1.00),
    ]
    for name, y0, y1 in bands:
        r0, r1 = int(h * y0), int(h * y1)
        sub = diff_mask[r0:r1]
        if sub.size:
            regions.append({"name": name,
                            "ratio": float(sub.sum()) / sub.size})

    if diff_out:
        try:
            Image.fromarray((d.clip(0, 255)).astype("uint8")).save(str(diff_out))
        except Exception:  # noqa: BLE001
            pass

    return {
        "diff_ratio": diff_px / total if total else 0.0,
        "mean_abs_diff": float(d.mean()),
        "total_px": total,
        "diff_px": diff_px,
        "regions": regions,
        "size": ref.size,
    }


# ===========================================================================
# 文本层比对
# ===========================================================================
def compare_text_layers(ref_pdf, test_pdf, page_index=0):
    """PDF 文本层比对（内容是否一致，与像素无关）。

    Args:
        ref_pdf / test_pdf: PDF 路径
        page_index: 页序号

    Returns:
        dict 或 None
    """
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return None

    def lines_of(pdf):
        doc = fitz.open(str(pdf))
        if page_index >= len(doc):
            doc.close()
            return []
        out = []
        for blk in doc[page_index].get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                t = "".join(sp["text"] for sp in ln["spans"]).strip()
                if t:
                    out.append(t)
        doc.close()
        return out

    try:
        ra, rb = lines_of(ref_pdf), lines_of(test_pdf)
    except Exception:  # noqa: BLE001
        return None

    only_a = [t for t in ra if t not in rb]
    only_b = [t for t in rb if t not in ra]
    return {
        "ref_lines": len(ra), "test_lines": len(rb),
        "only_ref": only_a, "only_test": only_b,
        "ok": not only_a and not only_b,
    }


# ===========================================================================
# 主入口
# ===========================================================================
def visual_qa(pptx_path, reference_image, out_dir, check_text=True,
              ref_pdf=None):
    """视觉 QA 主入口。

    Args:
        pptx_path: 被测 PPTX
        reference_image: 基准图（原图 PNG/JPG）
        out_dir: 输出目录
        check_text: 是否做文本层比对（需要基准 PDF）
        ref_pdf: 基准 PDF（不传则跳过文本比对）

    Returns:
        VisualQAReport

    ⚠️ 边界
    ------
    无基准图 → ``ok=False``，**不出具视觉结论**。
    阶段1 纪律：不得对结构级样本（G01/G04 无原图）出具视觉还原度结论。
    """
    rep = VisualQAReport()
    rep.pptx_path = str(pptx_path)
    rep.reference_path = str(reference_image) if reference_image else None

    if not reference_image or not Path(reference_image).exists():
        rep.reason = "无基准图，不出具视觉还原度结论（阶段1 纪律）"
        return rep

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---- 渲染 ----
    pngs, err = pptx_to_png(pptx_path, out_dir)
    if err:
        rep.reason = "渲染失败：%s" % err
        return rep
    if not pngs:
        rep.reason = "渲染未产出 PNG"
        return rep

    rep.render_png = str(pngs[0])
    rep.reference_png = str(reference_image)

    # ---- 像素对照 ----
    diff_png = out_dir / (Path(pptx_path).stem + "_diff.png")
    cmp = compare_images(reference_image, pngs[0], diff_out=diff_png)
    if cmp is None:
        rep.reason = "像素对照失败（Pillow/NumPy 不可用或读图失败）"
        return rep

    rep.ok = True
    rep.diff_png = str(diff_png) if diff_png.exists() else None
    rep.diff_ratio = cmp["diff_ratio"]
    rep.mean_abs_diff = cmp["mean_abs_diff"]
    rep.total_px = cmp["total_px"]
    rep.diff_px = cmp["diff_px"]
    rep.regions = cmp["regions"]

    # ---- 文本层比对 ----
    if check_text and ref_pdf and Path(ref_pdf).exists():
        test_pdf = out_dir / (Path(pptx_path).stem + ".pdf")
        if test_pdf.exists():
            d = compare_text_layers(ref_pdf, test_pdf)
            if d:
                rep.text_ok = d["ok"]
                rep.text_detail = d
                if not d["ok"]:
                    rep.warnings.append(
                        "文本层不一致（内容差异，比像素差异更严重）")
    elif check_text:
        rep.warnings.append("未提供基准 PDF，跳过文本层比对")

    return rep


__all__ = [
    "RENDER_DPI", "DIFF_THRESHOLD", "SOFFICE_CANDIDATES",
    "VisualQAReport",
    "find_soffice", "pptx_to_png", "compare_images", "compare_text_layers",
    "visual_qa",
]
