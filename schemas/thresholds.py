# -*- coding: utf-8 -*-
"""V4.0 阈值集中配置点。

★ 设计意图（阶段2 · 2026-12-13）
--------------------------------
`docs/02` §十一 与 `review/07_交接单_M4.md` §8 列出 5 项待老板拍板的阈值。
交接单明文「M4 不得自行取值」，但阶段2 开工必须有可运行的值。

本模块的处置方式：
  1. **所有阈值集中在此一处**，不在业务代码里散落魔法数字；
  2. 暂用**审计方建议值**（不是 M4 自创）；
  3. 每一项都带 ``PENDING`` 标记与来源说明，**未拍板前不得当作已定**；
  4. 老板拍板后只改本文件，业务代码零改动。

⚠️ 使用纪律
-----------
- 业务代码**必须**从本模块 import 阈值，禁止硬编码字面量
- 任何报告/文档引用阈值时，必须同时说明其 ``PENDING`` 状态
- 老板拍板后，把对应 ``PENDING_*`` 改为 ``CONFIRMED_*`` 并填拍板日期

参见
----
- ``docs/02_PageSchema单位规范.md`` §十一
- ``phases/phase_1/review/07_交接单_M4.md`` §8
- ``phases/phase_1/rework/04_已知问题.md`` §三
"""

from __future__ import annotations

# ===========================================================================
# 状态标记
# ===========================================================================
PENDING = "PENDING"        # 待老板拍板（当前多为审计方建议值）
CONFIRMED = "CONFIRMED"    # 已拍板


# ===========================================================================
# 1. EMU 取整方向（交接单 §8 议题 2）
# ===========================================================================
# 审计方建议：int(round()) —— 最近整数
# 争议：round 是「四舍五入」，Python 的 round 是 banker's rounding（.5 取偶），
#       对坐标而言 .5 恰好居中的情况极少，但为可预测性本模块显式实现
#       「.5 进位」而非依赖内置 round 的银行家舍入。
#
# 影响：全部坐标/尺寸的最终 EMU 值
EMU_ROUNDING = "half_up"          # PENDING · 建议值
EMU_ROUNDING_STATUS = PENDING
EMU_ROUNDING_SOURCE = "review/07_交接单_M4.md §8 议题2（审计方建议 int(round())）"

# 允许的取整模式（供 units.py 分派）
EMU_ROUNDING_MODES = ("half_up", "half_even", "floor", "ceil")


# ===========================================================================
# 2. confidence 阈值（交接单 §8 议题 3）
# ===========================================================================
# 审计方建议：0.85，低于则进「待人工确认」
# 影响：Schema 质量性校验 —— 低于此值的元素必须标记 needs_human_confirm
CONFIDENCE_THRESHOLD = 0.85       # PENDING · 建议值
CONFIDENCE_THRESHOLD_STATUS = PENDING
CONFIDENCE_THRESHOLD_SOURCE = "review/07_交接单_M4.md §8 议题3（审计方建议 0.85）"


# ===========================================================================
# 3. 元素重叠面积阈值（交接单 §8 议题 4）
# ===========================================================================
# 审计方建议：30%（与 L3 遮挡判据统一）
# ⚠️ 注意：L3 遮挡判据的 30% 已由交接单 §2.2 明文写进判据（不是 M4 自定），
#          见 verify_pptx.L3_OCCLUDE_RATIO。本项是「通用元素重叠检测」的阈值，
#          用于阶段3 的重叠检测规则，两者口径需保持一致。
OVERLAP_RATIO_THRESHOLD = 0.30    # PENDING · 建议值
OVERLAP_RATIO_STATUS = PENDING
OVERLAP_RATIO_SOURCE = "review/07_交接单_M4.md §8 议题4（审计方建议 30%）"

# 重叠率分母口径 —— 交接单未明确，M4 选「被遮挡方（面积较小者）面积」
# 语义：重叠占小元素的比例（"小元素被压了多少"）
# ⚠️ 这是 M4 的口径选择，登记为已知局限（对应 rework L-01）
OVERLAP_DENOMINATOR = "min_area"   # 可选：min_area / first / second / union
OVERLAP_DENOMINATOR_STATUS = PENDING
OVERLAP_DENOMINATOR_SOURCE = "M4 口径选择（交接单未明确），与 L3 遮挡分母口径同源"


# ===========================================================================
# 3.1 「容器承载小元素」豁免判据（★ 返工 R2-1 · 2026-12-14 新增）
# ===========================================================================
# 问题（DeepSeek 审查 P1-3）
# ------------------------
# 原豁免条件要求「完全包覆」（_fully_contains），导致 G02 的
# 「白卡片 + 柱状图柱子」被判成重叠违规 —— 柱子底部超出卡片下沿 0.194 in
# （实测），不满足完全包覆。
#
# 看图确认：这是**原版真实设计**（图表元素立在背景框上并延伸出去，
# 第二排柱子底部还被蓝色横条压住），不是提取错误。
#
# ⚠️ 审查方建议的「小元素 ≥90% 面积落在容器内」**不可行** ——
#    实测 G02 三根柱子落在卡片内只有 46.6% / 63.8% / 64.3%，
#    按 90% 改则三个 ERROR 一个都消不掉。
#
# M4 的判据（实测验证）
# ---------------------
# 两个条件同时满足才算「容器承载小元素」：
#   1. **面积比** ≥ NESTED_AREA_RATIO_MIN —— 区分「容器 vs 小元素」
#      与「同级元素错位」的关键
#   2. **在内比例** ≥ NESTED_INSIDE_RATIO_MIN —— 排除「只是轻微擦边」
#
# 实测验证（面积比 4 / 在内 40%）：
#   | 场景                     | 面积比 | 在内% | 判定   |
#   | G02 卡片+柱子 ×3         | 37-55x | 47-64 | 豁免 ✅ |
#   | 两等大卡片错位 0.72in    | 1.0x   | 32    | 判重叠 ✅ |
#   | 两等大卡片完全重叠       | 1.0x   | 100   | 判重叠 ✅ |
#   | 大卡片压小卡片 10:1      | 100x   | 100   | 豁免 ✅ |
#   | 小图标在卡片边缘外       | 96x    | 4     | 判重叠 ✅ |
#
# ⚠️ 面积比是本判据的核心 —— 只看「在内比例」会让两个等大卡片
#    错位一半（50% 在内）被误豁免。
NESTED_AREA_RATIO_MIN = 4.0      # PENDING · M4 实测建议值
NESTED_AREA_RATIO_STATUS = PENDING
NESTED_AREA_RATIO_SOURCE = ("M4 实测（2026-12-14）：G02 卡片/柱子面积比 37-55x，"
                            "等大卡片错位为 1.0x，取 4.0 分界")

NESTED_INSIDE_RATIO_MIN = 0.40   # PENDING · M4 实测建议值
NESTED_INSIDE_RATIO_STATUS = PENDING
NESTED_INSIDE_RATIO_SOURCE = ("M4 实测（2026-12-14）：G02 柱子在内 46.6-64.3%，"
                              "取 0.40 覆盖；低于此值属「轻微擦边」应判重叠")


# ===========================================================================
# 4. letterbox 填充（交接单 §8 议题 5）
# ===========================================================================
# 审计方建议：填白 FFFFFF + 记录 padding
# 影响：canvas.mode=standard_16_9 且 fit_mode=letterbox 时的留白处理
LETTERBOX_FILL = "FFFFFF"          # PENDING · 建议值
LETTERBOX_FILL_STATUS = PENDING
LETTERBOX_FILL_SOURCE = "review/07_交接单_M4.md §8 议题5（审计方建议填白）"

# 是否必须记录 padding 区域（建议 True）
LETTERBOX_RECORD_PADDING = True    # PENDING · 建议值
LETTERBOX_RECORD_PADDING_STATUS = PENDING


# ===========================================================================
# 5. 字号下限（docs/02 §十一 #1 / docs/03 §6.5 #1）
# ===========================================================================
# 现状冲突（docs/02 §十）：ppt_styles.BODY_MIN_PT = 7 / BODY_TINY_PT = 7.5
#                          与「<8pt 严重警告」冲突
# 审计方/路线图要求：阶段3 必须拦 6-7pt
#
# 分两档：
#   - FONT_SIZE_WARN_PT：低于此值给 WARNING（提示偏小）
#   - FONT_SIZE_FAIL_PT：低于此值给 FAIL（严重不可读）
FONT_SIZE_WARN_PT = 8.0            # PENDING · 建议值（<8pt 严重警告）
FONT_SIZE_WARN_STATUS = PENDING
FONT_SIZE_WARN_SOURCE = "docs/02 §十「<8pt 严重警告」+ docs/03 §6.5 #1"

FONT_SIZE_FAIL_PT = 7.0            # PENDING · 建议值（<7pt 判 FAIL）
FONT_SIZE_FAIL_STATUS = PENDING
FONT_SIZE_FAIL_SOURCE = "docs/03 §6.5 #1「拦 6-7pt」+ 路线图阶段3 验收条件"


# ===========================================================================
# 6. 已拍板项（无需再议）
# ===========================================================================
# 标准 16:9 画布取值 —— 老板 D-5 已决（2026-12-13）
# 「有标准值肯定用标准值」
CANVAS_16_9_EMU = (12192000, 6858000)
CANVAS_16_9_STATUS = CONFIRMED
CANVAS_16_9_SOURCE = "老板 D-5（2026-12-13）· docs/02 §四 模式B"

# 历史遗留画布（判 WARNING 不得 FAIL）
LEGACY_16_9_EMU = (12188952, 6858000)
LEGACY_16_9_SOURCE = "docs/02 §四 模式B · 历史样本 G02/案例B"


# ===========================================================================
# 7. source_ratio 模式的系数一致性容差（docs/02 §四 模式A）
# ===========================================================================
# 规范明文：|kx - ky| / kx < 1e-6，否则报 ERROR
# 这是**规范已定**的值，不是待决项。
SOURCE_RATIO_TOLERANCE = 1e-6
SOURCE_RATIO_TOLERANCE_STATUS = CONFIRMED
SOURCE_RATIO_TOLERANCE_SOURCE = "docs/02 §四 模式A（规范明文）"


# ===========================================================================
# 自检：导出清单
# ===========================================================================
PENDING_ITEMS = {
    "EMU_ROUNDING": (EMU_ROUNDING, EMU_ROUNDING_STATUS, EMU_ROUNDING_SOURCE),
    "CONFIDENCE_THRESHOLD": (CONFIDENCE_THRESHOLD, CONFIDENCE_THRESHOLD_STATUS,
                             CONFIDENCE_THRESHOLD_SOURCE),
    "OVERLAP_RATIO_THRESHOLD": (OVERLAP_RATIO_THRESHOLD, OVERLAP_RATIO_STATUS,
                                OVERLAP_RATIO_SOURCE),
    "OVERLAP_DENOMINATOR": (OVERLAP_DENOMINATOR, OVERLAP_DENOMINATOR_STATUS,
                            OVERLAP_DENOMINATOR_SOURCE),
    "LETTERBOX_FILL": (LETTERBOX_FILL, LETTERBOX_FILL_STATUS, LETTERBOX_FILL_SOURCE),
    "LETTERBOX_RECORD_PADDING": (LETTERBOX_RECORD_PADDING,
                                 LETTERBOX_RECORD_PADDING_STATUS,
                                 "跟随议题5"),
    "FONT_SIZE_WARN_PT": (FONT_SIZE_WARN_PT, FONT_SIZE_WARN_STATUS,
                          FONT_SIZE_WARN_SOURCE),
    "FONT_SIZE_FAIL_PT": (FONT_SIZE_FAIL_PT, FONT_SIZE_FAIL_STATUS,
                          FONT_SIZE_FAIL_SOURCE),
}

CONFIRMED_ITEMS = {
    "CANVAS_16_9_EMU": (CANVAS_16_9_EMU, CANVAS_16_9_STATUS, CANVAS_16_9_SOURCE),
    "SOURCE_RATIO_TOLERANCE": (SOURCE_RATIO_TOLERANCE,
                               SOURCE_RATIO_TOLERANCE_STATUS,
                               SOURCE_RATIO_TOLERANCE_SOURCE),
}


def pending_report():
    """返回待拍板项的可读清单（供报告/日志引用）。

    Returns:
        list[dict] —— 每项含 name / value / status / source
    """
    out = []
    for name, (value, status, source) in sorted(PENDING_ITEMS.items()):
        out.append({"name": name, "value": value, "status": status,
                    "source": source})
    return out


def is_pending(name):
    """判断某阈值是否仍待拍板。"""
    return name in PENDING_ITEMS and PENDING_ITEMS[name][1] == PENDING


__all__ = [
    "PENDING", "CONFIRMED",
    "EMU_ROUNDING", "EMU_ROUNDING_MODES", "EMU_ROUNDING_STATUS",
    "EMU_ROUNDING_SOURCE",
    "CONFIDENCE_THRESHOLD", "CONFIDENCE_THRESHOLD_STATUS",
    "CONFIDENCE_THRESHOLD_SOURCE",
    "OVERLAP_RATIO_THRESHOLD", "OVERLAP_RATIO_STATUS",
    "OVERLAP_RATIO_SOURCE", "OVERLAP_DENOMINATOR",
    "OVERLAP_DENOMINATOR_STATUS", "OVERLAP_DENOMINATOR_SOURCE",
    "LETTERBOX_FILL", "LETTERBOX_FILL_STATUS", "LETTERBOX_FILL_SOURCE",
    "LETTERBOX_RECORD_PADDING", "LETTERBOX_RECORD_PADDING_STATUS",
    "FONT_SIZE_WARN_PT", "FONT_SIZE_WARN_STATUS", "FONT_SIZE_WARN_SOURCE",
    "FONT_SIZE_FAIL_PT", "FONT_SIZE_FAIL_STATUS", "FONT_SIZE_FAIL_SOURCE",
    "CANVAS_16_9_EMU", "CANVAS_16_9_STATUS", "CANVAS_16_9_SOURCE",
    "LEGACY_16_9_EMU", "LEGACY_16_9_SOURCE",
    "SOURCE_RATIO_TOLERANCE", "SOURCE_RATIO_TOLERANCE_STATUS",
    "SOURCE_RATIO_TOLERANCE_SOURCE",
    "PENDING_ITEMS", "CONFIRMED_ITEMS",
    "pending_report", "is_pending",
]
