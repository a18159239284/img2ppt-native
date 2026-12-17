# -*- coding: utf-8 -*-
"""V4.0 单位体系（schemas 层）。

★ 依据 ``docs/02_PageSchema单位规范.md``
------------------------------------
| 单位 | 允许用途 | 禁止 |
|---|---|---|
| EMU  | Schema 内全部坐标/bbox/宽高/间距/边距/圆角；内部计算；组件接口 | — |
| PX   | 仅作图片输入单位，进入 Schema 时立即转换 | 禁止出现在 Schema 内部字段 |
| INCH | 仅用于兼容旧接口 / 调试展示 / 外部参数转换 | 禁止作为 Schema 内部单位 |

**铁律：禁止在同一个 Schema 中混用不同单位。**
**EMU 整数铁律：所有 EMU 字段必须是整数**（python-pptx 严格模式拒绝非整数 EMU，
会导致包含该 shape 的整个 group 不可见）。

本模块职责
----------
1. 提供唯一权威的换算常数（禁止业务代码硬编码 96 DPI）
2. 提供**显式取整方向**的 EMU 转换（取整策略由 thresholds 决定）
3. 提供单位混用检测（供 Schema 校验器调用）

⚠️ 与 ``ppt_styles`` 的关系
---------------------------
``ppt_styles.px_to_inch`` / ``inch_to_emu`` / ``px_to_emu`` 是**兼容接口**
（V3.x 遗留，英寸口径）。本模块是 **Schema 层的权威实现**（EMU 口径）。
两者不互相依赖；阶段4 组件迁移时 components 改用本模块。
"""

from __future__ import annotations

from . import thresholds as _th

# ===========================================================================
# 换算常数（docs/02 §二）
# ===========================================================================
EMU_PER_INCH = 914400      # 精确整数，python-pptx 内置
EMU_PER_PT = 12700         # 1 pt = 1/72 inch
EMU_PER_CM = 360000        # 1 cm = 360000 EMU（调试展示用）

# ⚠️ 禁止硬编码 96 DPI —— DPI 必须显式声明
#   docs/02 §二：「EMU_PER_PX 取决于 DPI，必须显式声明，禁止隐式默认」
#   scripts/05_split_background.py:39 的 PX_PER_INCH = 96.0 属待废弃写法
DEFAULT_DPI = None         # 刻意为 None：强制调用方显式传


class UnitError(ValueError):
    """单位相关错误（混用 / 非法值 / 缺 DPI）。"""


# ===========================================================================
# 取整（方向由 thresholds.EMU_ROUNDING 决定，PENDING）
# ===========================================================================
def round_emu(value, mode=None):
    """把任意数值取整为整数 EMU。

    Args:
        value: 数值（float / int）
        mode: 取整模式，None 时用 ``thresholds.EMU_ROUNDING``
              可选 half_up / half_even / floor / ceil

    Returns:
        int —— 整数 EMU

    Raises:
        UnitError: mode 非法

    说明：
        ``half_up`` 显式实现「.5 进位」，**不依赖** Python 内置 round 的
        banker's rounding（.5 取偶），保证坐标可预测。
    """
    if mode is None:
        mode = _th.EMU_ROUNDING
    if mode not in _th.EMU_ROUNDING_MODES:
        raise UnitError("非法取整模式 %r，可选 %s"
                        % (mode, _th.EMU_ROUNDING_MODES))

    if isinstance(value, bool):          # bool 是 int 子类，显式排除
        raise UnitError("EMU 值不能是 bool：%r" % (value,))
    if isinstance(value, int):
        return value

    try:
        f = float(value)
    except (TypeError, ValueError):
        raise UnitError("EMU 值必须是数值，实际 %r" % (value,))

    if f != f or f in (float("inf"), float("-inf")):   # NaN / inf
        raise UnitError("EMU 值不能是 NaN/inf：%r" % (value,))

    if mode == "half_up":
        # 显式 .5 进位：floor(f + 0.5) 对正负数行为需分别处理
        if f >= 0:
            return int(f + 0.5) if (f + 0.5) % 1 >= 0 else int(f)
        return -int(-f + 0.5) if (-f + 0.5) % 1 >= 0 else -int(-f)
    if mode == "half_even":
        return int(round(f))
    if mode == "floor":
        import math
        return int(math.floor(f))
    # ceil
    import math
    return int(math.ceil(f))


def is_int_emu(value):
    """严格判断是否为合法整数 EMU。

    **拒绝 float，即使值等价于整数**（如 1234.0）——
    docs/02 §三：「拒绝 float 类型（即使值等价于整数）」。

    Returns:
        bool
    """
    if isinstance(value, bool):
        return False
    return isinstance(value, int)


# ===========================================================================
# PX → EMU（显式 DPI 或画布映射）
# ===========================================================================
def px_to_emu_by_dpi(px, dpi):
    """按显式 DPI 把像素转 EMU。

    Args:
        px: 像素值
        dpi: 每英寸像素数（**必须显式传**，无默认值）

    Returns:
        int EMU

    Raises:
        UnitError: dpi 缺失或非法
    """
    if dpi is None:
        raise UnitError("DPI 必须显式声明（docs/02 §二禁止隐式默认 96）")
    try:
        dpi_f = float(dpi)
    except (TypeError, ValueError):
        raise UnitError("DPI 必须是数值，实际 %r" % (dpi,))
    if dpi_f <= 0:
        raise UnitError("DPI 必须 > 0，实际 %r" % (dpi,))
    return round_emu(px * EMU_PER_INCH / dpi_f)


def px_to_emu_by_canvas(px, src_size, canvas_emu, axis):
    """按画布映射把像素转 EMU（docs/02 §四 模式 A/B 换算公式）。

    ``emu = px / src_size[axis] * canvas_emu[axis]``

    Args:
        px: 像素值
        src_size: (width_px, height_px)
        canvas_emu: (width_emu, height_emu)
        axis: "x" / "y" / "w" / "h"（w 与 x 同源，h 与 y 同源）

    Returns:
        int EMU
    """
    if axis in ("x", "w"):
        idx = 0
    elif axis in ("y", "h"):
        idx = 1
    else:
        raise UnitError("axis 必须是 x/y/w/h，实际 %r" % (axis,))

    src = src_size[idx]
    dst = canvas_emu[idx]
    if not src:
        raise UnitError("原图尺寸为 0，无法换算：%r" % (src_size,))
    return round_emu(px * dst / src)


def canvas_ratio_factors(src_size, canvas_emu):
    """算 x/y 映射系数（docs/02 §四 模式A 强制校验用）。

    Returns:
        (kx, ky) —— 两个 float
    """
    kx = canvas_emu[0] / src_size[0]
    ky = canvas_emu[1] / src_size[1]
    return kx, ky


def ratio_deviation(kx, ky):
    """算 |kx - ky| / kx —— 模式A 的偏差量化值。

    Returns:
        float
    """
    if not kx:
        raise UnitError("kx 为 0，无法算偏差")
    return abs(kx - ky) / kx


# ===========================================================================
# INCH / PT（仅兼容与调试）
# ===========================================================================
def inch_to_emu(inches):
    """英寸 → EMU（兼容旧接口 / 调试展示）。"""
    return round_emu(inches * EMU_PER_INCH)


def emu_to_inch(emu):
    """EMU → 英寸（调试展示用，返回 float）。"""
    return emu / EMU_PER_INCH


def pt_to_emu(pt):
    """pt → EMU（仅用于算文本物理尺寸）。"""
    return round_emu(pt * EMU_PER_PT)


def emu_to_pt(emu):
    """EMU → pt（调试展示用，返回 float）。"""
    return emu / EMU_PER_PT


# ===========================================================================
# 单位混用检测（供 Schema 校验器调用）
# ===========================================================================
# 允许的带单位后缀
ALLOWED_SUFFIX = "_emu"
# 字号例外（docs/02 §五：「字号使用 pt，不使用 EMU」）
PT_EXCEPTION_SUFFIX = "_pt"
# 明确禁止出现在 Schema 内部的单位后缀
FORBIDDEN_SUFFIXES = ("_px", "_inch", "_in", "_cm", "_mm")

# 坐标/尺寸语义的字段名（不带后缀即为可疑）
COORD_FIELD_HINTS = (
    "x", "y", "w", "h", "width", "height", "left", "top", "right", "bottom",
    "bbox", "gap", "padding", "margin", "radius", "offset", "size",
)


def detect_unit_violation(field_name, value):
    """检测单个字段是否违反单位规范。

    Args:
        field_name: 字段名（含可能的单位后缀）
        value: 字段值

    Returns:
        None（合法） 或 str（违规原因）

    规则：
      1. 带 ``_px`` / ``_inch`` / ``_in`` / ``_cm`` / ``_mm`` 后缀 → 违规
      2. 坐标语义字段但无 ``_emu`` 后缀 → 违规
      3. 带 ``_emu`` 后缀但值不是整数 → 违规
      4. 带 ``_pt`` 后缀 → 合法（字号例外）
    """
    name = str(field_name)

    # 规则 1：明确禁止的单位
    for bad in FORBIDDEN_SUFFIXES:
        if name.endswith(bad):
            return ("字段 %s 使用了禁止的单位后缀 %r —— "
                    "Schema 内部只允许 EMU（字号例外 _pt）" % (name, bad))

    # 规则 4：字号例外，先放行
    if name.endswith(PT_EXCEPTION_SUFFIX):
        return None

    # 规则 3：带 _emu 但非整数
    if name.endswith(ALLOWED_SUFFIX):
        if isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                if not is_int_emu(v):
                    return ("字段 %s[%d] 必须是整数 EMU，实际 %r（%s）"
                            % (name, i, v, type(v).__name__))
            return None
        if not is_int_emu(value):
            return ("字段 %s 必须是整数 EMU，实际 %r（%s）"
                    % (name, value, type(value).__name__))
        return None

    # 规则 2：坐标语义字段无 _emu 后缀
    base = name.split("_")[0].lower()
    if base in COORD_FIELD_HINTS or name.lower() in COORD_FIELD_HINTS:
        return ("坐标/尺寸字段 %s 缺少 _emu 后缀 —— "
                "Schema 禁止隐式单位（docs/02 §五）" % name)

    return None


__all__ = [
    "EMU_PER_INCH", "EMU_PER_PT", "EMU_PER_CM", "DEFAULT_DPI",
    "UnitError",
    "round_emu", "is_int_emu",
    "px_to_emu_by_dpi", "px_to_emu_by_canvas",
    "canvas_ratio_factors", "ratio_deviation",
    "inch_to_emu", "emu_to_inch", "pt_to_emu", "emu_to_pt",
    "ALLOWED_SUFFIX", "PT_EXCEPTION_SUFFIX", "FORBIDDEN_SUFFIXES",
    "COORD_FIELD_HINTS", "detect_unit_violation",
]
