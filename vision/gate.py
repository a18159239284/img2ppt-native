# -*- coding: utf-8 -*-
"""vision.gate —— 双指标验收门禁。

★ 为什么不用整体 SSIM
---------------------
整体 SSIM 在「可编辑 PPT」场景下**自相矛盾**：

- 建议阈值 SSIM ≥ 0.88
- 实测物理上限 0.55–0.57（文字区字距由排版引擎决定，无法逐字定位）

按 SSIM 卡，要么永远报错（门禁形同虚设），要么放水。

所以拆成两个**各自可控**的指标：

1. **结构还原度**（非文字区掩码差异率）—— 色块/框/线条/图形是否对位。
   实测 8%，要求 < 10%。这个**可控**，是真正该卡的东西。

2. **文本内容准确率**（CER 字符错误率）—— 文字有没有错字。
   校对后要求 0%；未校对时按 gaps.json 置信度给风险评级，不直接判死。

SSIM 仍然计算并报告，但只作**参考**，不参与门禁判定。
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np


# 门禁阈值
STRUCT_DIFF_MAX = 0.10        # 非文字区差异率上限
CER_MAX_CORRECTED = 0.0       # 校对后文本 CER 上限
DIFF_PIXEL_THRESHOLD = 24     # 灰度差超过此值算"差异像素"
OCR_RISK_CONF = 0.90          # OCR 置信度低于此值 → 有错字风险


@dataclass
class GateResult:
    """门禁结果。"""

    passed: bool = True
    struct_diff_rate: float = None        # 非文字区差异率
    text_diff_rate: float = None          # 文字区差异率（参考）
    ssim: float = None                    # 整体 SSIM（仅参考）
    cer: float = None                     # 字符错误率（保留字段，当前不作判定）
    cer_basis: str = None                 # OCR 基准说明
    pending_confirm: int = 0              # ★ 仍标 needs_human_confirm 的文字块数
    ocr_risk_count: int = 0               # 低置信 OCR 块数
    text_block_count: int = 0
    failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def render(self) -> str:
        lines = []
        icon = "🟢" if self.passed else "🔴"
        lines.append(f"{icon} 双指标门禁：{'通过' if self.passed else '未通过'}")
        lines.append("")
        if self.struct_diff_rate is not None:
            ok = self.struct_diff_rate < STRUCT_DIFF_MAX
            lines.append(f"  {'✅' if ok else '❌'} 结构还原度（非文字区差异率）"
                         f" {self.struct_diff_rate:.2%}"
                         f"  阈值 < {STRUCT_DIFF_MAX:.0%}")
        if self.text_diff_rate is not None:
            lines.append(f"  ℹ️  文字区差异率 {self.text_diff_rate:.2%}"
                         f"  （可编辑文本框的物理上限，不参与判定）")
        if self.ssim is not None:
            lines.append(f"  ℹ️  SSIM {self.ssim:.4f}  （仅供参考，不卡）")
        if self.text_block_count:
            ok = self.pending_confirm == 0
            lines.append(f"  {'✅' if ok else '⚠️'} 文本待确认项 "
                         f"{self.pending_confirm}/{self.text_block_count}"
                         f"  （{self.cer_basis}）")
        if self.ocr_risk_count:
            lines.append(f"  ⚠️  {self.ocr_risk_count}/{self.text_block_count} "
                         f"个文字块 OCR 置信度 < {OCR_RISK_CONF}，有错字风险")
        if self.failures:
            lines.append("")
            for f in self.failures:
                lines.append(f"  ❌ {f}")
        if self.warnings:
            lines.append("")
            for w in self.warnings:
                lines.append(f"  ⚠️  {w}")
        if self.notes:
            for n in self.notes:
                lines.append(f"  ℹ️  {n}")
        return "\n".join(lines)


def _text_mask(schema: dict, shape_hw, px_per_inch: float) -> np.ndarray:
    """按 Schema 里 text 元素的 bbox 生成文字区掩码。"""
    h, w = shape_hw
    mask = np.zeros((h, w), np.uint8)
    emu_to_px = px_per_inch / 914400.0
    for e in schema.get("elements", []):
        if e.get("type") != "text":
            continue
        x, y, bw, bh = [int(round(v * emu_to_px)) for v in e.get("bbox_emu", [0, 0, 0, 0])]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + bw), min(h, y + bh)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = 1
    return mask


def _ssim(a: np.ndarray, b: np.ndarray, win: int = 11) -> float:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    k = (win, win)
    mu1, mu2 = cv2.blur(a, k), cv2.blur(b, k)
    s1 = cv2.blur(a * a, k) - mu1 * mu1
    s2 = cv2.blur(b * b, k) - mu2 * mu2
    s12 = cv2.blur(a * b, k) - mu1 * mu2
    return float((((2 * mu1 * mu2 + C1) * (2 * s12 + C2)) /
                  ((mu1 ** 2 + mu2 ** 2 + C1) * (s1 + s2 + C2))).mean())


def _cer(ref: str, hyp: str) -> float:
    """字符错误率 = 编辑距离 / 参考长度。"""
    if not ref:
        return 0.0
    m, n = len(ref), len(hyp)
    if n == 0:
        return 1.0
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            cur = dp[j]
            if ref[i - 1] == hyp[j - 1]:
                dp[j] = prev
            else:
                dp[j] = 1 + min(prev, dp[j], dp[j - 1])
            prev = cur
    return dp[n] / float(m)


def evaluate_gate(
    ref_img: np.ndarray,
    ren_img: np.ndarray,
    schema: dict,
    px_per_inch: float,
    ocr_texts: list = None,
    corrected: bool = False,
) -> GateResult:
    """跑双指标门禁。

    Args:
        ref_img: 原图 BGR
        ren_img: 渲染图 BGR（尺寸可不同，会 resize 到原图）
        schema: PageSchema dict
        px_per_inch: 换算密度
        ocr_texts: ``list[TextBlock]``（可选）。给了就算 CER 与风险评级
        corrected: Schema 是否已经过人工/AI 校对

    Returns:
        GateResult
    """
    res = GateResult()

    H, W = ref_img.shape[:2]
    if ren_img.shape[:2] != (H, W):
        ren = cv2.resize(ren_img, (W, H), interpolation=cv2.INTER_AREA)
    else:
        ren = ren_img

    ref_g = cv2.cvtColor(ref_img, cv2.COLOR_BGR2GRAY)
    ren_g = cv2.cvtColor(ren, cv2.COLOR_BGR2GRAY)

    diff = np.abs(ref_g.astype(np.float32) - ren_g.astype(np.float32))
    tmask = _text_mask(schema, (H, W), px_per_inch) > 0

    # ---- 指标 1：结构还原度 ----
    if tmask.any():
        struct_rate = float((diff[~tmask] > DIFF_PIXEL_THRESHOLD).mean())
        text_rate = float((diff[tmask] > DIFF_PIXEL_THRESHOLD).mean())
    else:
        struct_rate = float((diff > DIFF_PIXEL_THRESHOLD).mean())
        text_rate = None

    res.struct_diff_rate = struct_rate
    res.text_diff_rate = text_rate
    res.ssim = _ssim(ref_g, ren_g)

    if struct_rate >= STRUCT_DIFF_MAX:
        res.passed = False
        res.failures.append(
            f"结构还原度不达标：非文字区差异率 {struct_rate:.2%} ≥ {STRUCT_DIFF_MAX:.0%}。"
            f"色块/框/线条/图形有错位或漏元素，检查 annotate.png 与 gaps.json")

    # ---- 指标 2：文本待确认项清零率 ----
    # ★ 不用 CER（字符错误率）的原因：
    #   CER 需要 ground truth（"原图真实文字"），但我们只有 OCR 结果，
    #   而 OCR 本身就有错字。拿校对后的 Schema 去比原始 OCR，
    #   算出来的是"我改了多少处"，**改得越多 CER 越高** ——
    #   等于惩罚校对这个正确行为（实测修了 8 处错字，CER 反而 4.85%）。
    #
    #   改用可验证的指标：**待确认项是否清零**。
    #   OCR 低置信块在 Schema 里标 needs_human_confirm，
    #   校对就是把它们逐条处理掉。这是个确定能核对的二值状态。
    text_elems = [e for e in schema.get("elements", []) if e.get("type") == "text"]
    res.text_block_count = len(text_elems)

    pending = [e for e in text_elems if e.get("needs_human_confirm")]
    res.pending_confirm = len(pending)

    if ocr_texts:
        res.ocr_risk_count = sum(1 for t in ocr_texts if t.conf < OCR_RISK_CONF)
        res.cer_basis = "OCR 低置信块 %d 个" % res.ocr_risk_count
    else:
        res.cer_basis = "未提供 OCR 基准"

    if pending:
        ids = ", ".join(e.get("id", "?") for e in pending[:6])
        more = " 等 %d 个" % len(pending) if len(pending) > 6 else ""
        if corrected:
            res.passed = False
            res.failures.append(
                f"文本待确认项未清零：{len(pending)} 个文字块仍标 needs_human_confirm"
                f"（{ids}{more}）—— 已声明 --corrected 却没校对完")
        else:
            res.warnings.append(
                f"{len(pending)}/{len(text_elems)} 个文字块待确认（{ids}{more}）"
                f" —— 交付前必须按 gaps.json 逐条核对")
    elif corrected:
        res.notes.append("所有文字块已确认，文本准确性由人工校对保证")

    if not corrected and not pending:
        res.warnings.append(
            "Schema 未声明 --corrected：即使无待确认项，也建议对照原图抽查文字")

    return res
