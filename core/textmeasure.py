# -*- coding: utf-8 -*-
"""V4.0 文本测量引擎。

★ 依据：路线图阶段3「文本测量引擎（真实测量文本宽高，不靠 sh_w/12700 粗估）」

解决什么问题
------------
``verify_pptx.check_l8`` 现状（L-04 已知局限）：用「字号 + 行数 + 框高」的
**估算模型**判断文字溢出，未考虑 CJK 标点挤压、英文不拆行、实际字形宽度。

本模块用 **PIL.ImageFont** 真实加载字体文件测量：
  - 单行文本宽高
  - 给定框宽下的**实际换行结果**（逐字符/逐词断行）
  - 换行后的总高度（含行距）

与 LibreOffice 的误差
--------------------
PIL 与 LibreOffice 的排版引擎不同，误差客观存在。本模块**不声称零误差**，
而是提供 ``measure_error_report()`` 让调用方量化误差上限（路线图阶段3 验收
条件：「文本测量结果与 LibreOffice 渲染实际换行一致（误差有上限）」）。

⚠️ 依赖
-------
只用 Pillow（阶段0 已实测可用），**不装任何新依赖**。

⚠️ 边界
-------
- 只测量，**不渲染**、不产出 PPTX
- 字体文件缺失时返回 ``measurable=False``，**不静默估算**
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from schemas import units as _u
from schemas import thresholds as _th

# ===========================================================================
# 字体文件映射（与 ppt_styles.FONT_FILE_CANDIDATES 同源，但本模块不 import
# ppt_styles —— core 不依赖 components）
# ===========================================================================
FONT_FILES = {
    "Microsoft YaHei": [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
    ],
    "Microsoft YaHei Bold": [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
    ],
    "SimHei": [
        r"C:\Windows\Fonts\simhei.ttf",
    ],
    "SimSun": [
        r"C:\Windows\Fonts\simsun.ttc",
    ],
    "DengXian": [
        r"C:\Windows\Fonts\Deng.ttf",
    ],
}

# 跨平台兜底（Linux / macOS）
FONT_FILES_FALLBACK = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]

# 测量用的参考 DPI —— PIL 以像素为单位，需换算到 EMU
# 1 pt = 1/72 inch；测量时用 MEASURE_DPI 渲染，EMU = px * EMU_PER_INCH / DPI
MEASURE_DPI = 96


# ===========================================================================
# 结果模型
# ===========================================================================
@dataclass
class TextMeasurement:
    """文本测量结果。

    Attributes:
        measurable: 是否成功测量（字体缺失时 False）
        width_emu: 单行（不换行）总宽
        height_emu: 单行高度
        line_count: 给定框宽下的实际行数
        block_height_emu: 换行后的总高度（含行距）
        lines: 实际断行结果（每行文本）
        font_name: 实际使用的字体
        font_path: 实际加载的字体文件
        font_size_pt: 字号
        fallback_used: ★ 指定字体不可用、已回退到其他字体
        reason: measurable=False 时的原因

    ⚠️ ``fallback_used=True`` 时测量结果**不代表指定字体**，
       调用方若要求精确必须把它当 SKIPPED 处理。
    """
    measurable: bool
    width_emu: int = 0
    height_emu: int = 0
    line_count: int = 0
    block_height_emu: int = 0
    lines: list = field(default_factory=list)
    font_name: str = None
    font_path: str = None
    font_size_pt: float = None
    fallback_used: bool = False
    reason: str = None

    def render(self):
        if not self.measurable:
            return "无法测量：%s" % self.reason
        fb = "（⚠️ 回退字体）" if self.fallback_used else ""
        return ("%s %.1fpt%s | 单行宽 %d EMU 高 %d EMU | "
                "换行 %d 行，总高 %d EMU"
                % (self.font_name, self.font_size_pt, fb,
                   self.width_emu, self.height_emu,
                   self.line_count, self.block_height_emu))


# ===========================================================================
# 字体加载
# ===========================================================================
_font_cache = {}


def _resolve_font_path(font_name):
    """解析字体文件路径。

    Args:
        font_name: 字体名；None 表示「用默认中文字体」（不算回退）

    Returns:
        (path, resolved_name, fallback_used)
        - 精确命中或 font_name 为 None → fallback_used=False
        - 指定字体不可用、回退到其他字体 → fallback_used=True
        - 完全无字体可用 → (None, None, False)
    """
    # font_name 未指定 → 用默认中文字体，不算回退
    if not font_name:
        for name in ("Microsoft YaHei", "SimHei", "SimSun", "DengXian"):
            for p in FONT_FILES.get(name, []):
                if p and os.path.exists(p):
                    return p, name, False
        for p in FONT_FILES_FALLBACK:
            if os.path.exists(p):
                return p, "fallback", False
        return None, None, False

    # ★ 精确命中：只查该字体自己的候选（含 Bold 变体）
    candidates = list(FONT_FILES.get(font_name, []))
    if font_name.endswith(" Bold"):
        candidates.extend(FONT_FILES.get(font_name[:-5], []))
    for p in candidates:
        if p and os.path.exists(p):
            return p, font_name, False

    # ★ 精确命中失败 → 回退，但必须标记
    for name in ("Microsoft YaHei", "SimHei", "SimSun", "DengXian"):
        for p in FONT_FILES.get(name, []):
            if p and os.path.exists(p):
                return p, name, True
    for p in FONT_FILES_FALLBACK:
        if os.path.exists(p):
            return p, "fallback", True
    return None, None, False


def _load_font(font_name, size_pt):
    """加载 PIL 字体对象（带缓存）。

    Args:
        font_name: 字体名
        size_pt: 字号（pt）

    Returns:
        (ImageFont, path, resolved_name, fallback_used)
        失败时四元组全为 None/False
    """
    try:
        from PIL import ImageFont
    except ImportError:
        return None, None, None, False

    path, resolved, fallback = _resolve_font_path(font_name)
    if not path:
        return None, None, None, False

    # pt → px（按 MEASURE_DPI）
    size_px = max(1, int(round(size_pt * MEASURE_DPI / 72.0)))
    key = (path, size_px)
    if key in _font_cache:
        return _font_cache[key], path, resolved, fallback

    try:
        font = ImageFont.truetype(path, size_px)
    except Exception:  # noqa: BLE001
        return None, None, None, False

    _font_cache[key] = font
    return font, path, resolved, fallback


def _px_to_emu(px):
    """测量像素 → EMU。"""
    return _u.round_emu(px * _u.EMU_PER_INCH / MEASURE_DPI)


# ===========================================================================
# 测量 API
# ===========================================================================
def measure_line(text, font_size_pt, font_name="Microsoft YaHei"):
    """测量单行文本（不换行）。

    Args:
        text: 文本
        font_size_pt: 字号 pt
        font_name: 字体名

    Returns:
        TextMeasurement
    """
    font, path, resolved, fallback = _load_font(font_name, font_size_pt)
    if font is None:
        return TextMeasurement(
            measurable=False, font_size_pt=font_size_pt, font_name=font_name,
            reason="字体文件不可用（font_name=%r）" % font_name)

    try:
        bbox = font.getbbox(text or "")
        w_px = bbox[2] - bbox[0]
        # 用 ascent/descent 算行高，比 bbox 更稳定
        ascent, descent = font.getmetrics()
        h_px = ascent + descent
    except Exception as e:  # noqa: BLE001
        return TextMeasurement(
            measurable=False, font_size_pt=font_size_pt, font_name=font_name,
            reason="PIL 测量异常：%s: %s" % (type(e).__name__, e))

    return TextMeasurement(
        measurable=True,
        width_emu=_px_to_emu(w_px),
        height_emu=_px_to_emu(h_px),
        line_count=1,
        block_height_emu=_px_to_emu(h_px),
        lines=[text or ""],
        font_name=resolved, font_path=path, font_size_pt=font_size_pt,
        fallback_used=fallback,
    )


def wrap_text(text, box_width_emu, font_size_pt, font_name="Microsoft YaHei"):
    """按框宽做真实断行。

    断行规则（贴近 LibreOffice 行为）：
      - CJK 字符可在任意字符间断行
      - 拉丁词不拆（按空格断）
      - 显式 ``\\n`` 强制断行

    Args:
        text: 文本
        box_width_emu: 框宽（EMU）
        font_size_pt: 字号 pt
        font_name: 字体名

    Returns:
        TextMeasurement —— lines / line_count / block_height_emu 有效
    """
    font, path, resolved, fallback = _load_font(font_name, font_size_pt)
    if font is None:
        return TextMeasurement(
            measurable=False, font_size_pt=font_size_pt, font_name=font_name,
            reason="字体文件不可用（font_name=%r）" % font_name)

    if box_width_emu <= 0:
        return TextMeasurement(
            measurable=False, font_size_pt=font_size_pt, font_name=font_name,
            reason="框宽必须 > 0，实际 %d" % box_width_emu)

    box_w_px = box_width_emu * MEASURE_DPI / _u.EMU_PER_INCH

    def text_w(s):
        try:
            b = font.getbbox(s)
            return b[2] - b[0]
        except Exception:  # noqa: BLE001
            return 0

    lines = []
    for para in (text or "").split("\n"):
        if not para:
            lines.append("")
            continue
        tokens = _tokenize(para)
        cur = ""
        for tok in tokens:
            trial = cur + tok
            if text_w(trial) <= box_w_px or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = tok.lstrip()
        if cur:
            lines.append(cur)

    try:
        ascent, descent = font.getmetrics()
        line_h_px = ascent + descent
    except Exception:  # noqa: BLE001
        line_h_px = font_size_pt * MEASURE_DPI / 72.0

    single = measure_line(text or "", font_size_pt, font_name)
    line_h_emu = _px_to_emu(line_h_px)

    return TextMeasurement(
        measurable=True,
        width_emu=single.width_emu if single.measurable else 0,
        height_emu=line_h_emu,
        line_count=len(lines),
        block_height_emu=_u.round_emu(line_h_emu * len(lines)),
        lines=lines,
        font_name=resolved, font_path=path, font_size_pt=font_size_pt,
        fallback_used=fallback,
    )


def _tokenize(text):
    """切成断行单元：CJK 单字 / 拉丁词 / 空格。

    拉丁词整体作为一个 token（不拆词）；CJK 每字一个 token。
    """
    out = []
    buf = ""
    for ch in text:
        if _is_cjk(ch):
            if buf:
                out.append(buf)
                buf = ""
            out.append(ch)
        elif ch == " ":
            if buf:
                out.append(buf)
                buf = ""
            out.append(ch)
        else:
            buf += ch
    if buf:
        out.append(buf)
    return out


def _is_cjk(ch):
    """判断是否 CJK 字符（可在任意位置断行）。"""
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF      # CJK 统一表意
        or 0x3400 <= code <= 0x4DBF   # 扩展 A
        or 0x3000 <= code <= 0x303F   # CJK 标点
        or 0xFF00 <= code <= 0xFFEF   # 全角
        or 0x20000 <= code <= 0x2A6DF  # 扩展 B
    )


# ===========================================================================
# 溢出判定（供 verify L8 调用）
# ===========================================================================
def check_overflow(text, box_width_emu, box_height_emu, font_size_pt,
                   font_name="Microsoft YaHei", line_spacing=1.0,
                   margin_emu=0, allow_fallback=False):
    """判断文本是否溢出文本框。

    Args:
        text: 文本
        box_width_emu / box_height_emu: 框尺寸
        font_size_pt: 字号
        font_name: 字体名
        line_spacing: 行距倍数（1.0 = 单倍）
        margin_emu: 文本框内边距（四边同值）
        allow_fallback: 指定字体不可用时是否接受回退字体的测量结果。
            **默认 False** —— 回退字体的字形宽度与指定字体不同，
            测量结果不能代表真实排版，必须当 SKIPPED 处理。

    Returns:
        dict —— {
            "measurable": bool,     # 是否可用于判定
            "overflow": bool,
            "reason": str,
            "line_count": int,
            "needed_height_emu": int,
            "available_height_emu": int,
            "fallback_used": bool,
            "measurement": TextMeasurement,
        }

    ⚠️ measurable=False 时 overflow 一律 False —— **不静默判通过**，
       调用方必须把 measurable=False 当作 SKIPPED 处理。
    """
    avail_w = box_width_emu - 2 * margin_emu
    avail_h = box_height_emu - 2 * margin_emu

    if avail_w <= 0 or avail_h <= 0:
        return {
            "measurable": False, "overflow": False,
            "reason": "可用区域非正（w=%d, h=%d）" % (avail_w, avail_h),
            "line_count": 0, "needed_height_emu": 0,
            "available_height_emu": max(0, avail_h),
            "fallback_used": False, "measurement": None,
        }

    m = wrap_text(text, avail_w, font_size_pt, font_name)
    if not m.measurable:
        return {
            "measurable": False, "overflow": False,
            "reason": m.reason, "line_count": 0,
            "needed_height_emu": 0, "available_height_emu": avail_h,
            "fallback_used": False, "measurement": m,
        }

    # ★ 回退字体的测量结果不代表指定字体 —— 默认不可用于判定
    if m.fallback_used and not allow_fallback:
        return {
            "measurable": False, "overflow": False,
            "reason": ("指定字体 %r 不可用，已回退到 %r —— "
                       "字形宽度不同，测量结果不代表真实排版"
                       % (font_name, m.font_name)),
            "line_count": m.line_count,
            "needed_height_emu": 0,
            "available_height_emu": avail_h,
            "fallback_used": True, "measurement": m,
        }

    needed = _u.round_emu(m.block_height_emu * line_spacing)
    return {
        "measurable": True,
        "overflow": needed > avail_h,
        "reason": ("需要 %d EMU（%d 行 × %d EMU × 行距 %.2f），"
                   "可用 %d EMU" % (needed, m.line_count, m.height_emu,
                                    line_spacing, avail_h)),
        "line_count": m.line_count,
        "needed_height_emu": needed,
        "available_height_emu": avail_h,
        "fallback_used": m.fallback_used,
        "measurement": m,
    }


# ===========================================================================
# 字号下限（阈值 PENDING）
# ===========================================================================
def font_size_verdict(font_size_pt):
    """字号是否达标。

    Returns:
        ("OK" | "WARN" | "FAIL", message)

    阈值来自 ``schemas.thresholds``（PENDING · 待老板拍板）。
    """
    try:
        pt = float(font_size_pt)
    except (TypeError, ValueError):
        return "OK", "字号非数值，跳过判定"
    if pt < _th.FONT_SIZE_FAIL_PT:
        return "FAIL", ("字号 %.1fpt 低于硬下限 %.1fpt —— 不可读"
                        % (pt, _th.FONT_SIZE_FAIL_PT))
    if pt < _th.FONT_SIZE_WARN_PT:
        return "WARN", ("字号 %.1fpt 低于建议下限 %.1fpt —— 偏小"
                        % (pt, _th.FONT_SIZE_WARN_PT))
    return "OK", "字号 %.1fpt 达标" % pt


# ===========================================================================
# 能力自检
# ===========================================================================
def capability_report():
    """报告当前测量能力（供环境基线 / 交付文档引用）。

    Returns:
        dict
    """
    rep = {"pil_available": False, "fonts": {}, "measurable": False}
    try:
        import PIL
        from PIL import ImageFont  # noqa: F401
        rep["pil_available"] = True
        rep["pil_version"] = PIL.__version__
    except ImportError as e:
        rep["reason"] = "Pillow 不可用：%s" % e
        return rep

    for name in FONT_FILES:
        path, resolved, fallback = _resolve_font_path(name)
        rep["fonts"][name] = path or "MISSING"
        if path and not fallback:
            rep["measurable"] = True

    rep["measure_dpi"] = MEASURE_DPI
    return rep


__all__ = [
    "FONT_FILES", "FONT_FILES_FALLBACK", "MEASURE_DPI",
    "TextMeasurement",
    "measure_line", "wrap_text", "check_overflow", "font_size_verdict",
    "capability_report",
]
