# -*- coding: utf-8 -*-
"""PPTX 校验器 V4.0 —— L1-L10 十项校验（阶段1 重建）

V4.0 相对 V2.0/V3.0 的重建要点：

  1. **结果模型五态**：PASS / INFO / WARNING / FAIL / SKIPPED。
     不再存在「扫描了但只打印、不判定」的情况（修复原 L4 / L8 / L9）。
  2. **strict 真正生效**：软卡项（soft=True）在 strict 模式下由 WARNING 升级为 FAIL。
     原版收 strict 参数但函数体从未读取，加不加输出逐字相同。
  3. **多页支持**：逐页检查；L2 色值扫描全部 ``ppt/slides/slideN.xml``。
     原版强制单页（``len(prs.slides) != 1`` 直接 return False）且 L2 只读 slide1.xml。
  4. **L3 检测正确性修复**：``fill`` 与 ``line`` 拆成两个独立 try。
     原版两者同 try + ``except: continue``，``line.color.rgb`` 抛 ``_NoneColor``
     会把整个 shape 跳过，红色填充一起被吞 → 漏检。
  5. **L3 豁免机制**：基于 ``shape.name`` 的最小白名单（SKILL.md §4 定义）。
     要求 ppt_styles 的 FILL_HEADER / PILL_BADGE 等组件同步设置 shape.name，
     否则豁免不生效 —— 这是「组件名称与验证器一致性」的硬要求。
  6. **L10 照片独立性**：新增。无 photos_bbox 输入时返回 SKIPPED，
     **不虚假 PASS**。
  7. **完整检测日志**：每条结果带 level / status / message / evidence，
     可导出 JSON 供自动化消费。

用法：
  python verify_pptx.py <pptx>                      # 默认模式
  python verify_pptx.py <pptx> --strict             # 严格模式（软卡项升级为 FAIL）
  python verify_pptx.py <pptx> --expect-table       # 声明原图有表格，L7 必过
  python verify_pptx.py <pptx> --photos-bbox b.json # 启用 L10 照片独立性
  python verify_pptx.py <pptx> --json out.json      # 导出结构化报告
  python verify_pptx.py <pptx> --quiet              # 只输出结论行

退出码：
  0 = 无 FAIL
  2 = 存在 FAIL
  3 = 文件不存在或无法读取
"""

import argparse
import json
import re
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import PP_ALIGN

# V4.0 阶段3：文本测量引擎（L8 精确化）
# core 不依赖 qa，但 qa 可以只读调用 core 的测量能力（docs/07 §2.2 允许）
try:
    from core import textmeasure as _tm
    TEXTMEASURE_AVAILABLE = True
except ImportError:  # core 不可导入时降级为估算
    _tm = None
    TEXTMEASURE_AVAILABLE = False


# =============================================================================
# 结果模型
# =============================================================================

class Status(str, Enum):
    """单条检查结果状态。

    PASS    规则检查通过
    INFO    纯统计信息，不参与判定
    WARNING 软卡项命中（strict 下升级为 FAIL）
    FAIL    硬卡项命中，或 strict 下的软卡项命中
    SKIPPED 因输入不足无法判断 —— 明确标记，不当作 PASS
    """
    PASS = "PASS"
    INFO = "INFO"
    WARNING = "WARNING"
    FAIL = "FAIL"
    SKIPPED = "SKIPPED"


_ICON = {
    Status.PASS: "✅",
    Status.INFO: "ℹ️",
    Status.WARNING: "⚠️",
    Status.FAIL: "❌",
    Status.SKIPPED: "⏭️",
}


class Basis(str, Enum):
    """判定基准来源（V4.1 返工 · R-03）。

    老板 D-1 拍板：「遵循原图的逻辑，而不是你定义靠没靠左是错还是对」
    → 验证器**不得自带审美**，所有判定必须声明基准来源。

    | basis           | 含义                                | 允许的最高判定        |
    |-----------------|-------------------------------------|-----------------------|
    | original_image  | 有原图 / OCR / bbox 作为基准        | PASS / FAIL           |
    | spec            | 有文档明文规定（画布标准值、EMU 整数） | PASS / FAIL           |
    | none            | 无任何基准                          | **只能 SKIPPED/INFO** |
    """
    ORIGINAL_IMAGE = "original_image"
    SPEC = "spec"
    NONE = "none"


@dataclass
class CheckResult:
    level: str                      # "L1" .. "L10"
    name: str                       # 规则名
    status: Status
    message: str
    evidence: list = field(default_factory=list)
    soft: bool = False              # True = 软卡项（strict 下 WARNING -> FAIL）
    page: int = 0                   # 0 = 全局；>0 = 具体页码
    basis: str = Basis.NONE.value   # 判定基准来源（默认 none，强制调用方显式声明）


class VerifyReport:
    """校验报告容器。负责收集结果、统一输出、计算退出码。"""

    def __init__(self, strict=False):
        self.strict = strict
        self.results = []
        self.meta = {}
        self.intercepted = []       # 被 basis=none 拦截降级的记录（供审计）

    def add(self, level, name, status, message, evidence=None, soft=False, page=0,
            basis=Basis.NONE.value):
        """登记一条结果。

        两条硬规则：
          1. **basis=none 拦截（R-03）**：无基准时禁止 WARNING/FAIL，
             强制降级为 SKIPPED 并记录到 self.intercepted。
             「无基准就闭嘴」—— 老板 D-1。
          2. **strict 升级**：soft=True 且 strict=True 时 WARNING -> FAIL。
             仅对有基准的规则生效（拦截优先于升级）。
        """
        # ---- 规则 1：basis=none 拦截（优先于 strict 升级）----
        if basis == Basis.NONE.value and status in (Status.WARNING, Status.FAIL):
            self.intercepted.append({
                "level": level, "name": name,
                "original_status": status.value, "message": message,
            })
            message = ("[无基准·禁止判定] " + message
                       + "（basis=none，按 D-1 降级为 SKIPPED）")
            status = Status.SKIPPED

        # ---- 规则 2：strict 升级 ----
        if soft and self.strict and status == Status.WARNING:
            status = Status.FAIL
            message = "[strict 升级] " + message

        self.results.append(CheckResult(
            level=level, name=name, status=status, message=message,
            evidence=list(evidence or []), soft=soft, page=page, basis=basis,
        ))

    # ---------- 汇总 ----------
    @property
    def counts(self):
        c = Counter(r.status for r in self.results)
        return {s.value: c.get(s, 0) for s in Status}

    @property
    def has_fail(self):
        return any(r.status == Status.FAIL for r in self.results)

    @property
    def exit_code(self):
        return 2 if self.has_fail else 0

    # ---------- 输出 ----------
    def render(self, quiet=False):
        lines = []
        m = self.meta
        lines.append("=" * 72)
        lines.append("PPTX 校验报告 V4.0")
        lines.append("=" * 72)
        lines.append("文件      : %s" % m.get("path", "?"))
        lines.append("模式      : %s" % ("strict（软卡项升级为 FAIL）" if self.strict
                                         else "default（软卡项仅 WARNING）"))
        lines.append("页数      : %s" % m.get("slides", "?"))
        lines.append("画布      : %s" % m.get("canvas", "?"))
        lines.append("-" * 72)

        by_level = {}
        for r in self.results:
            by_level.setdefault(r.level, []).append(r)

        for level in sorted(by_level, key=lambda x: int(x[1:])):
            for r in by_level[level]:
                if quiet and r.status in (Status.PASS, Status.INFO):
                    continue
                scope = ("[p%d] " % r.page) if r.page else ""
                lines.append("%s %s %s%s · %s  (basis=%s)" % (
                    _ICON[r.status], r.status.value.ljust(8), scope,
                    r.level, r.name, r.basis))
                lines.append("      %s" % r.message)
                if r.evidence and not quiet:
                    for e in r.evidence[:8]:
                        lines.append("        - %s" % e)
                    if len(r.evidence) > 8:
                        lines.append("        ... 另有 %d 条" % (len(r.evidence) - 8))
        lines.append("-" * 72)
        c = self.counts
        lines.append("汇总      : PASS=%d  INFO=%d  WARNING=%d  FAIL=%d  SKIPPED=%d"
                     % (c["PASS"], c["INFO"], c["WARNING"], c["FAIL"], c["SKIPPED"]))
        if c["SKIPPED"]:
            skipped = sorted({r.level for r in self.results if r.status == Status.SKIPPED})
            lines.append("未判定    : %s（输入不足或无基准，已明确标记，未当作 PASS）"
                         % ", ".join(skipped))
        if self.intercepted:
            lines.append("拦截      : %d 条 basis=none 的判定被降级为 SKIPPED"
                         % len(self.intercepted))
        lines.append("结论      : %s" % ("❌ 存在 FAIL" if self.has_fail else "🟢 无 FAIL"))
        lines.append("退出码    : %d" % self.exit_code)
        lines.append("=" * 72)
        return "\n".join(lines)

    @property
    def basis_violations(self):
        """R-03 验收用：basis=none 却判成 WARNING/FAIL 的记录数。

        正常情况下恒为 0 —— add() 已强制拦截。此属性供测试与审计复核。
        """
        return [r for r in self.results
                if r.basis == Basis.NONE.value
                and r.status in (Status.WARNING, Status.FAIL)]

    def to_dict(self):
        return {
            "meta": self.meta,
            "strict": self.strict,
            "counts": self.counts,
            "exit_code": self.exit_code,
            "intercepted": self.intercepted,
            "basis_violations": len(self.basis_violations),
            "results": [
                {
                    "level": r.level,
                    "name": r.name,
                    "status": r.status.value,
                    "soft": r.soft,
                    "page": r.page,
                    "basis": r.basis,
                    "message": r.message,
                    "evidence": r.evidence,
                }
                for r in self.results
            ],
        }


# =============================================================================
# 规则配置
# =============================================================================

# ---- L2 色值白名单 -------------------------------------------------------
# ★ V4.1 去项目化（2026-12-14）：
#   原来的 41 色白名单是「联通红白政企模板」的项目口径，换个客户的图就全红。
#   现在改为 **theme 驱动**：优先用 PageSchema 的 theme / palette，
#   不传 --schema 时退回内置基线（保持向后兼容，不破坏既有测试）。
#
#   内置基线保留的原因：verify_pptx.py 单独跑（不带 schema）时仍需有判定基准。
#   一旦传了 --schema，内置基线只作为「通用中性色」补充，项目色一律从 schema 读。
ALLOWED_HEX = {
    # 红系
    "D91820", "9B0A10", "DD1818", "FFF2F2", "FCEBEB", "DC0C14",
    # 蓝系（Day2）
    "0F4696", "1F2A56",
    # 橙系（四列卡片模板）
    "F08000", "B05800", "FFEDD5",
    # 蓝系（四列卡片模板）
    "1F6FDC", "E0EEFA",
    # 绿系（四列卡片模板）
    "21A356", "0F6E32", "E5F5EA",
    # 浅粉/浅蓝标签
    "FFC1C1", "E8EFF8",
    # 蓝色主题（镜头类型 PPT）
    "1A5B8C", "0C3552", "E6F0F8", "F5FAFD",
    # 冷色商务蓝（人才管理闭环飞轮）
    "143D6B", "1A6BB5", "2E8B8B", "556B82", "B8DCE6", "F2F5F8", "F8FBFD",
    # 黑白灰
    "232323", "353535", "404040", "5F5F5F", "8B8B8B", "BFBFBF",
    "FFFFFF", "F8F8F8", "EEEEEE", "DDDDDD", "E0E0E0",
    # 透传残留（Iconify 渲染偶尔带出）
    "118000",
}

# 通用中性色：任何页面都允许（黑白灰 + 常见白底）
NEUTRAL_HEX = {
    "000000", "FFFFFF", "FEFEFE", "FDFDFD", "FAFAFA", "F8F8F8", "F5F5F5",
    "EEEEEE", "E0E0E0", "DDDDDD", "CECECE", "BFBFBF", "AEAEAE", "A5A5A5",
    "8B8B8B", "808080", "656565", "5F5F5F", "595959", "404040", "353535",
    "2D2D2D", "232323", "1B1B1B", "1D1D1D", "0A0A0A", "010101", "030303",
}


def load_theme_colors(schema_path):
    """从 PageSchema 读允许色集合。

    读三处（按可靠性排序）：
      1. ``theme`` 字典的全部色值
      2. ``palette``（``img2ppt.py analyze`` 落盘的 k-means 结果）
      3. 元素上出现过的 fill / line / font_color

    Returns:
        (allowed_set, theme_dict) —— 读不到时返回 (None, {})
    """
    if not schema_path:
        return None, {}
    import json
    try:
        with open(schema_path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None, {}

    allowed = set()
    theme = d.get("theme") or {}

    for v in theme.values():
        if isinstance(v, str) and len(v) in (6, 7):
            allowed.add(v.lstrip("#").upper())

    pal = d.get("palette") or {}
    for item in (pal.get("colors") or []):
        h = item.get("hex") if isinstance(item, dict) else item
        if isinstance(h, str):
            allowed.add(h.lstrip("#").upper())

    for e in (d.get("elements") or []):
        for key in ("fill", "line", "font_color"):
            v = e.get(key)
            if isinstance(v, str) and len(v) in (6, 7):
                allowed.add(v.lstrip("#").upper())
        for run in (e.get("rich_runs") or []):
            v = run.get("color")
            if isinstance(v, str):
                allowed.add(v.lstrip("#").upper())

    return (allowed or None), theme

# ---- L3 ------------------------------------------------------------------
# L3 判定用的"红色填充"目标色（主红）
L3_RED_HEX = {"D91820"}

# ---- L3 合法红登记表（V4.1 返工 · R-01 / R-05b）--------------------------
#
# 老板 D-2 拍板：「那我觉得合法的红才是正确的」
#   → 组件库产出的红是**正确设计**，不是"豁免"，不得显示为"放过 / 违规 0 处"。
#
# ★ 精确匹配，**禁止子串匹配**（交接单 §2.2 + 证据 3）：
#   审计方实测：把红块改名为 `Banner_随便乱加` / `PILL_BADGE_垃圾块` /
#   `Group_Card_乱涂的`，原子串匹配实现**全部放行** → 等于没有校验。
#
# 登记表来源：
#   A. ppt_styles.COMPONENT_REGISTRY 的 key
#   B. ppt_styles 组件内部固定命名的 shape.name
#   C. SKILL.md §4 登记的设计意图 banner 名
#   D. R-05b 手绘图表组件命名域（成组使用，**禁止 bar_* 通配**）
#
# 一致性保障：优先从 ppt_styles 导入，import 失败才用内置副本；
# tests/test_verify_rules.py 断言两者完全一致。
try:
    from ppt_styles import (LEGAL_RED_FILL_NAMES, CHART_SHAPE_NAMES,
                            CANVAS_16_9_EMU, LEGACY_16_9_EMU)
except ImportError:  # verify 独立运行且 ppt_styles 不可导入时的兜底
    LEGAL_RED_FILL_NAMES = frozenset({
        # A. COMPONENT_REGISTRY key
        "BORDER_HEADER", "FILL_HEADER", "OUTER_RING", "CARD_BORDER",
        "CHAIN_ARROW", "PILL_BADGE", "CIRCLE_NUM", "CORNER_ICON",
        "LINE_TEXT", "NATIVE_TABLE", "TEXTBOX",
        # B. 组件内部固定命名
        "Header_Title", "Header_Line_Top", "Header_Line_Bottom",
        "OUTER_RING_Icon", "OUTER_RING_Label",
        # C. SKILL.md §4 登记的设计意图 banner
        #    含 line 734 明文的 name="Banner_Icon"
        "Banner", "Banner_Icon", "Header_Fill", "Group_Card", "Head_Bar", "Side_Label",
    })
    CHART_SHAPE_NAMES = frozenset({
        # D. R-05b 手绘图表组件（成组使用，禁止通配）
        "bar_0", "bar_1", "bar_baseline", "bar_axis",
    })
    # R-04 画布标准值（老板 D-5：「有标准值肯定用标准值」）
    CANVAS_16_9_EMU = (12192000, 6858000)
    LEGACY_16_9_EMU = (12188952, 6858000)

# L3 遮挡判定阈值（交接单 §2.2 / §8 议题 4 建议 30%）
L3_OCCLUDE_RATIO = 0.30

# ---- L5 组件白名单 -------------------------------------------------------
def _safe_attr(name):
    """获取 MSO_SHAPE_TYPE.xxx，缺失返回 None。"""
    return getattr(MSO_SHAPE_TYPE, name, None)


ALLOWED_SHAPE_TYPES = {
    MSO_SHAPE_TYPE.AUTO_SHAPE,
    MSO_SHAPE_TYPE.PICTURE,
    MSO_SHAPE_TYPE.TEXT_BOX,
    MSO_SHAPE_TYPE.LINE,
    MSO_SHAPE_TYPE.GROUP,
    MSO_SHAPE_TYPE.PLACEHOLDER,
    MSO_SHAPE_TYPE.TABLE,
    _safe_attr("FREEFORM"),
    _safe_attr("CANVAS"),
    _safe_attr("DIAGRAM"),
}
ALLOWED_SHAPE_TYPES = {t for t in ALLOWED_SHAPE_TYPES if t is not None}

DISALLOWED_SHAPE_NAME_SUBSTR = [
    "CALLOUT", "CHART", "BENT_ARROW", "BLOCK_ARC", "LEFT_ARROW",
]

# ---- L6 / L10 ------------------------------------------------------------
# L6：Picture 宽度超过页面宽度该比例 = 疑似截图作弊
PIC_MAX_RATIO = 0.30

# L10：大背景判定阈值（覆盖页面面积比例）
L10_BIG_BG_AREA_RATIO = 0.50

# L10：bbox 区域被独立 PICTURE 覆盖的最小面积重叠率
L10_MIN_COVER_RATIO = 0.50

# ---- L8 ------------------------------------------------------------------
# EMU per point（1 pt = 12700 EMU）
EMU_PER_PT = 12700
EMU_PER_INCH = 914400
# L8 溢出判定的安全系数（估算值，需留余量）
L8_SAFETY = 0.90


# =============================================================================
# 工具函数
# =============================================================================

def _as_hex(rgb_obj):
    """把 python-pptx 颜色对象转成 6 位大写十六进制，取不到返回 None。"""
    if rgb_obj is None:
        return None
    try:
        v = str(rgb_obj)
    except Exception:
        return None
    m = re.search(r"([0-9A-Fa-f]{6,8})", v)
    return m.group(1)[-6:].upper() if m else None


def _shape_name(sh):
    return getattr(sh, "name", "") or ""


def _shape_has_photo_tag(sh):
    """判断 shape 是否带 Photo 标记（名称含 photo，不区分大小写）。"""
    return "photo" in _shape_name(sh).lower()


def _iter_all_shapes(shapes):
    """递归遍历所有 shape（含 Group 内部元素）。

    python-pptx 分组后 slide.shapes 只迭代顶层，group 内部元素需要用
    GroupShape.shapes 递归。
    """
    for sh in shapes:
        yield sh
        try:
            is_group = sh.shape_type == MSO_SHAPE_TYPE.GROUP
        except Exception:
            is_group = False
        if is_group:
            try:
                yield from _iter_all_shapes(sh.shapes)
            except Exception:
                continue


def _rect_emu(sh):
    """取 shape 的 (left, top, width, height) EMU，取不到返回 None。"""
    try:
        left, top = sh.left, sh.top
        w, h = sh.width, sh.height
    except Exception:
        return None
    if None in (left, top, w, h):
        return None
    return (int(left), int(top), int(w), int(h))


def _overlap_area(a, b):
    """两个 EMU 矩形 (l,t,w,h) 的交集面积。"""
    ax0, ay0 = a[0], a[1]
    ax1, ay1 = a[0] + a[2], a[1] + a[3]
    bx0, by0 = b[0], b[1]
    bx1, by1 = b[0] + b[2], b[1] + b[3]
    ix = max(0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0, min(ay1, by1) - max(ay0, by0))
    return ix * iy


def _slide_xml_names(pptx_path):
    """列出 PPTX 内全部 slide XML 部件名（按页序）。"""
    with zipfile.ZipFile(pptx_path) as z:
        names = [n for n in z.namelist()
                 if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
    names.sort(key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)))
    return names


def _collect_colors(pptx_path):
    """L2：扫描全部 slide XML 的 srgbClr 颜色值。

    返回 {slide_index: set(hex)}，slide_index 从 1 开始。
    """
    out = {}
    with zipfile.ZipFile(pptx_path) as z:
        for name in _slide_xml_names(pptx_path):
            idx = int(re.search(r"slide(\d+)\.xml", name).group(1))
            xml = z.read(name).decode("utf-8")
            found = set(c.upper() for c in
                        re.findall(r'srgbClr val="([0-9A-Fa-f]{6})"', xml))
            out[idx] = found
    return out


# =============================================================================
# L1 结构统计
# =============================================================================

def check_canvas(report, prs):
    """画布检查（V4.1 返工 · R-04）。

    老板 D-5：「有标准值肯定用标准值」→ 画布锁 ``12192000 x 6858000``。

    判定：
      - 标准值                → PASS
      - 历史值 ``12188952``   → **WARNING（历史遗留），不得 FAIL**
      - 其他                  → WARNING

    交接单 §2.4 明确：历史样本的 12188952（差 3048）**不视为错误**，
    ``basis=spec`` 但判定为 WARNING。
    """
    w, h = int(prs.slide_width), int(prs.slide_height)
    std_w, std_h = CANVAS_16_9_EMU

    if (w, h) == (std_w, std_h):
        report.add("L1", "画布", Status.PASS,
                   "标准 16:9（%d x %d EMU）" % (w, h), basis=Basis.SPEC.value)
    elif (w, h) == LEGACY_16_9_EMU:
        report.add("L1", "画布", Status.WARNING,
                   "历史遗留画布 %d x %d EMU（与标准 %d 差 %d）—— 历史遗留，不判 FAIL"
                   % (w, h, std_w, std_w - w),
                   soft=True, basis=Basis.SPEC.value)
    else:
        report.add("L1", "画布", Status.WARNING,
                   "非标准画布 %d x %d EMU（标准 16:9 = %d x %d）"
                   % (w, h, std_w, std_h),
                   soft=True, basis=Basis.SPEC.value)
    return {"width": w, "height": h, "is_standard": (w, h) == (std_w, std_h)}


def check_l1(report, prs, expected=None):
    """L1：结构统计。纯统计不判定；expected 不符时给 WARNING。"""
    n_slides = len(prs.slides)
    top_shapes = 0
    all_shapes = 0
    n_text = 0
    n_pic = 0
    for slide in prs.slides:
        tops = list(slide.shapes)
        top_shapes += len(tops)
        for sh in _iter_all_shapes(slide.shapes):
            all_shapes += 1
            try:
                if hasattr(sh, "has_text_frame") and sh.has_text_frame:
                    n_text += 1
                if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    n_pic += 1
            except Exception:
                continue

    report.meta["slides"] = n_slides
    report.meta["canvas"] = "%d x %d EMU (%.3f x %.3f in)" % (
        prs.slide_width, prs.slide_height,
        prs.slide_width / EMU_PER_INCH, prs.slide_height / EMU_PER_INCH)

    msg = "slides=%d 顶层shape=%d 递归shape=%d text_frame=%d pictures=%d" % (
        n_slides, top_shapes, all_shapes, n_text, n_pic)
    report.add("L1", "结构统计", Status.INFO, msg, basis=Basis.NONE.value)

    if expected:
        actual_map = {"shapes": top_shapes, "text_objects": n_text, "pictures": n_pic}
        bad = []
        for k, v in expected.items():
            if k not in actual_map:
                bad.append("未知期望项 %s" % k)
                continue
            if actual_map[k] != v:
                bad.append("%s 期望 %s 实际 %s" % (k, v, actual_map[k]))
        if bad:
            report.add("L1", "期望值比对", Status.WARNING,
                       "与 expected 不符：%s" % "; ".join(bad), evidence=bad, soft=True,
                       basis=Basis.SPEC.value)
        else:
            report.add("L1", "期望值比对", Status.PASS, "全部期望值命中",
                       basis=Basis.SPEC.value)
    return {"top_shapes": top_shapes, "all_shapes": all_shapes,
            "n_text": n_text, "n_pic": n_pic}


# =============================================================================
# L2 色值白名单
# =============================================================================

def check_l2(report, pptx_path, strict_color=True, schema_path=None):
    """L2：色值是否落在本页允许色集合内。逐页扫描全部 slide XML。

    ★ V4.1 去项目化：传了 ``schema_path`` 时，允许色 = schema 的 theme/palette
      ∪ 通用中性色；不再用写死的 41 色项目白名单。
      不传时退回 ``ALLOWED_HEX``（向后兼容）。
    """
    colors_by_page = _collect_colors(pptx_path)

    theme_colors, _theme = load_theme_colors(schema_path)
    if theme_colors:
        allowed = theme_colors | NEUTRAL_HEX
        basis_note = "theme 驱动（%d 色来自 schema）" % len(theme_colors)
    else:
        allowed = ALLOWED_HEX
        basis_note = "内置基线（未传 --schema）"

    all_used = set()
    bad_all = []
    for idx in sorted(colors_by_page):
        used = colors_by_page[idx]
        all_used |= used
        bad = sorted(c for c in used if c not in allowed)
        if bad:
            bad_all.extend("p%d #%s" % (idx, c) for c in bad)
            report.add("L2", "色值白名单", Status.FAIL if strict_color else Status.WARNING,
                       "第 %d 页出现非允许色值 %d 种（%s）" % (idx, len(bad), basis_note),
                       evidence=["#%s" % c for c in bad], page=idx,
                       basis=Basis.SPEC.value)
        else:
            report.add("L2", "色值白名单", Status.PASS,
                       "第 %d 页 %d 种色值全部允许（%s）" % (idx, len(used), basis_note),
                       page=idx, basis=Basis.SPEC.value)
    report.meta["colors_used"] = sorted(all_used)
    return all_used, bad_all


# =============================================================================
# L3 容器样式
# =============================================================================

def _collect_ordered(shapes, out=None, depth=0):
    """按 spTree 绘制顺序递归收集 shape。

    Returns:
        [(order, depth, shape)] —— order 越大越靠上层（后绘制）。
        spTree 中靠后的元素绘制在上层，这是遮挡判定的依据。
    """
    if out is None:
        out = []
    for sh in shapes:
        out.append((len(out), depth, sh))
        try:
            is_group = sh.shape_type == MSO_SHAPE_TYPE.GROUP
        except Exception:
            is_group = False
        if is_group:
            try:
                _collect_ordered(sh.shapes, out, depth + 1)
            except Exception:
                continue
    return out


def _safe_fill_hex(sh):
    """取 shape 的实心填充色（独立 try，绝不因异常吞掉）。"""
    try:
        if sh.fill.type == 1:  # MSO_FILL.SOLID
            return _as_hex(sh.fill.fore_color.rgb)
    except Exception:
        return None
    return None


def _safe_line_hex(sh):
    """取 shape 的边框色（独立 try）。"""
    try:
        return _as_hex(sh.line.color.rgb)
    except Exception:
        return None


def _has_text(sh):
    """shape 是否有非空文本。"""
    try:
        if hasattr(sh, "has_text_frame") and sh.has_text_frame:
            return bool(sh.text_frame.text.strip())
    except Exception:
        return False
    return False


def _is_native_chart(sh):
    """是否为原生图表对象。

    原生 chart 的内部元素（柱、标签、图例）属于 chart part，
    不会作为独立 shape 出现在 slide.shapes 中，因此天然不会被误判。
    本函数用于显式放行 chart shape 本身。
    """
    try:
        return sh.shape_type == MSO_SHAPE_TYPE.CHART
    except Exception:
        return False


def _rect_inch(rect):
    """EMU 矩形 → 英寸可读串。"""
    if not rect:
        return "坐标未知"
    return "(%.2f,%.2f)in 尺寸=%.2fx%.2fin" % (
        rect[0] / EMU_PER_INCH, rect[1] / EMU_PER_INCH,
        rect[2] / EMU_PER_INCH, rect[3] / EMU_PER_INCH)


def check_l3(report, prs, schema_path=None):
    """L3：主题色填充判据（V4.1 去项目化 · 原「红色填充判据」）。

    ★ V4.1 改动：判定色从写死的 ``L3_RED_HEX = {"D91820"}`` 改为
      **PageSchema 的 ``theme.primary``** —— 红色只是联通模板的主色，
      换个客户的主色是蓝/绿/橙，写死红色会让校验对非红主题完全失效。
      不传 ``schema_path`` 时退回 ``L3_RED_HEX``（向后兼容）。

    老板 D-2：「那我觉得合法的红才是正确的」
      → 组件库产出的主色块是**正确设计**，不是"豁免"。

    合法主色块（不计问题）：
      1. ``shape.name`` **精确等于**登记表中的名字（**禁止子串匹配**）
      2. 属于原生图表对象

    问题主色块（两类，必须分开报告）：
      - **遮挡型**：主色形状与文本形状矩形重叠 ≥ 30%（分母 = 文本面积），
        且主色块在 spTree 中位于文本**之后**（盖在文字上）→ **FAIL**（basis=spec）
      - **无出处型**：名字不在登记表、非图表、不构成遮挡
        → WARNING（default）/ FAIL（strict），evidence 输出 name + 坐标 + 尺寸

    主色横幅（色底 + 白字）判合法：文字在色块之上，不构成遮挡。

    ★ 关键反例（这条判据的由来）：阶段0 demo 的 ``TextBox 12``
      （可信流通基础设施）被同组 ``Rounded Rectangle 11`` 压在下面 → 文字不可见。
      "重叠 + 色块在文字之上"正是那个 bug 的形状。
    """
    _theme_colors, theme = load_theme_colors(schema_path)
    primary = (theme.get("primary") or "").lstrip("#").upper()
    if primary and len(primary) == 6:
        target_hex = {primary}
        target_note = "theme.primary=#%s" % primary
    else:
        target_hex = L3_RED_HEX
        target_note = "内置基线 #%s（未传 --schema 或 theme 无 primary）" % \
            "/".join(sorted(L3_RED_HEX))

    legal, occluding, unsourced = [], [], []
    n_line_red = 0

    for pi, slide in enumerate(prs.slides, 1):
        ordered = _collect_ordered(slide.shapes)
        red_items = []    # (order, shape, rect)
        text_items = []   # (order, shape, rect)

        for order, _depth, sh in ordered:
            if _safe_line_hex(sh) in target_hex:
                n_line_red += 1

            rect = _rect_emu(sh)
            fill_hex = _safe_fill_hex(sh)

            if fill_hex in target_hex:
                red_items.append((order, sh, rect))
                # 主色块自身可能带文字（色底白字），也计入文本形状
                if _has_text(sh) and rect:
                    text_items.append((order, sh, rect))
            elif _has_text(sh) and rect:
                text_items.append((order, sh, rect))

        for order_r, sh_r, rect_r in red_items:
            name = _shape_name(sh_r)
            sid = getattr(sh_r, "shape_id", "?")

            # ---- 1. 原生图表对象 → 合法 ----
            if _is_native_chart(sh_r):
                legal.append("p%d shape_id=%s name=%r（原生图表）" % (pi, sid, name))
                continue

            # ---- 2. 精确匹配登记表 → 合法（禁止子串）----
            if name in LEGAL_RED_FILL_NAMES or name in CHART_SHAPE_NAMES:
                src = "组件登记表" if name in LEGAL_RED_FILL_NAMES else "手绘图表命名域"
                legal.append("p%d shape_id=%s name=%r（%s）" % (pi, sid, name, src))
                continue

            # ---- 3. 遮挡判定 ----
            hit = None
            if rect_r:
                for order_t, sh_t, rect_t in text_items:
                    if sh_t is sh_r:
                        continue                    # 自身文字（红底白字）不算遮挡
                    if order_r <= order_t:
                        continue                    # 红在文字之前（在下层）→ 不遮挡
                    t_area = rect_t[2] * rect_t[3]
                    if t_area <= 0:
                        continue
                    ov = _overlap_area(rect_r, rect_t)
                    ratio = ov / t_area
                    if ratio >= L3_OCCLUDE_RATIO:
                        hit = (sh_t, ratio)
                        break
            if hit:
                sh_t, ratio = hit
                occluding.append(
                    "p%d name=%r %s 压住文本 shape_id=%s name=%r（重叠 %.0f%%）"
                    % (pi, name, _rect_inch(rect_r),
                       getattr(sh_t, "shape_id", "?"), _shape_name(sh_t), ratio * 100))
                continue

            # ---- 4. 无出处 ----
            unsourced.append("p%d shape_id=%s name=%r %s" % (
                pi, sid, name, _rect_inch(rect_r)))

    # ---- 报告 ----
    if occluding:
        report.add("L3", "容器样式·遮挡", Status.FAIL,
                   "红色填充遮挡文字 %d 处（重叠 ≥%d%% 且红在文字之上）—— 文字被压不可见"
                   % (len(occluding), int(L3_OCCLUDE_RATIO * 100)),
                   evidence=occluding, basis=Basis.SPEC.value)

    if unsourced:
        report.add("L3", "容器样式·无出处", Status.WARNING,
                   "红色填充无出处 %d 处（名字不在登记表、非图表、不构成遮挡）"
                   " —— 需人工判：登记为组件，或改色"
                   % len(unsourced),
                   evidence=unsourced, soft=True, basis=Basis.SPEC.value)

    ok = not occluding and not unsourced
    report.add("L3", "容器样式·汇总",
               Status.PASS if ok else Status.INFO,
               "合法 %d | 遮挡 %d | 无出处 %d | 红色边框 %d"
               % (len(legal), len(occluding), len(unsourced), n_line_red),
               evidence=legal[:8] if legal else None,
               basis=Basis.SPEC.value)

    return {"legal": len(legal), "occluding": len(occluding),
            "unsourced": len(unsourced), "red_lines": n_line_red}


# =============================================================================
# L4 文本排版
# =============================================================================

def _classify_para(sh, text):
    """给段落分类（**仅用于统计维度，不构成判定依据**）。

    老板 D-1：验证器不得自带审美。因此本函数只做**角色标注**，
    判定必须来自原图基准（align_baseline），不得由角色推断"应该怎么对齐"。

    Returns:
        "表格单元格" | "数字标签" | "标题" | "正文"
    """
    try:
        if hasattr(sh, "has_table") and sh.has_table:
            return "表格单元格"
    except Exception:
        pass
    t = (text or "").strip()
    if t and re.fullmatch(r"[\d\s.,%+\-—:：/()（）]+", t):
        return "数字标签"
    name = _shape_name(sh)
    if name in ("Header_Title",) or name.startswith("Header"):
        return "标题"
    return "正文"


def check_l4(report, prs, align_baseline=None):
    """L4：对齐判据（V4.1 返工 · R-02）。

    老板 D-1：「遵循原图的逻辑，而不是你定义靠没靠左是错还是对」
      → **删除"设计要求左对齐为主"内置前提**（原实现把它写死在代码里）。
      → 对齐只与"原图基准"比对；无基准 → **SKIPPED**。

    审计方实测依据（交接单 §2.3）：
      G02 共 86 段 —— 居中 79 段（标题、数字、图表标签）、左对齐 5 段、右对齐 2 段。
      原实现报"非左对齐 81 处"，其中 79 处是本来就该居中的标题与数字
      → **误报率 97.5%**。

    Args:
        align_baseline: 对齐基准（来自原图 / OCR）。None = 无基准。
            预留格式：``{段落定位键: 期望对齐}``。阶段1 无原图基准输入，
            因此**一律 SKIPPED**；阶段2 接入 Schema 后启用比对。

    统计仍输出（INFO）供人工参考，但**不参与判定**。
    """
    # ---- 统计（INFO，不判定）----
    n_paras = 0
    margins = set()
    align_dist = Counter()        # 对齐方式分布
    role_dist = Counter()         # 角色分布
    role_align = Counter()        # 角色 × 对齐
    samples = []

    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if not (hasattr(sh, "has_text_frame") and sh.has_text_frame):
                    continue
                tf = sh.text_frame
            except Exception:
                continue
            try:
                margins.add((tf.margin_left, tf.margin_right))
            except Exception:
                pass
            for para in tf.paragraphs:
                n_paras += 1
                try:
                    al = para.alignment
                except Exception:
                    al = None
                al_name = str(al).split(" ")[0] if al is not None else "未显式设置"
                role = _classify_para(sh, para.text)
                align_dist[al_name] += 1
                role_dist[role] += 1
                role_align["%s/%s" % (role, al_name)] += 1
                if len(samples) < 8:
                    samples.append("p%d [%s] %r align=%s"
                                   % (pi, role, (para.text or "")[:20], al_name))

    stat_msg = ("段落 %d 个；margin 档位 %d 种；对齐分布 %s；角色分布 %s"
                % (n_paras, len(margins),
                   dict(align_dist.most_common()), dict(role_dist.most_common())))
    report.add("L4", "文本排版·统计", Status.INFO, stat_msg,
               evidence=samples, basis=Basis.NONE.value)

    # ---- 判定 ----
    if not align_baseline:
        report.add("L4", "文本排版", Status.SKIPPED,
                   "缺原图基准，不判定（对齐是还原度问题，不是绝对审美）"
                   " —— 按 D-1「遵循原图的逻辑」，无基准则不判错",
                   basis=Basis.NONE.value)
        return {"paragraphs": n_paras, "align_dist": dict(align_dist),
                "role_dist": dict(role_dist), "judged": False}

    # ---- 有基准时的比对路径（阶段2 接入 Schema 后启用）----
    mismatches = []
    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if not (hasattr(sh, "has_text_frame") and sh.has_text_frame):
                    continue
                tf = sh.text_frame
            except Exception:
                continue
            key = _shape_name(sh)
            expected = align_baseline.get(key)
            if expected is None:
                continue
            for para in tf.paragraphs:
                try:
                    al = para.alignment
                except Exception:
                    al = None
                actual = str(al).split(" ")[0] if al is not None else "未显式设置"
                if actual != expected:
                    mismatches.append("p%d name=%r 期望=%s 实际=%s"
                                      % (pi, key, expected, actual))

    if mismatches:
        report.add("L4", "文本排版", Status.WARNING,
                   "与原图基准不符 %d 处" % len(mismatches),
                   evidence=mismatches, soft=True, basis=Basis.ORIGINAL_IMAGE.value)
    else:
        report.add("L4", "文本排版", Status.PASS,
                   "全部段落与原图基准一致", basis=Basis.ORIGINAL_IMAGE.value)
    return {"paragraphs": n_paras, "align_dist": dict(align_dist),
            "role_dist": dict(role_dist), "judged": True,
            "mismatches": len(mismatches)}


# =============================================================================
# L5 组件白名单
# =============================================================================

def check_l5(report, prs, fail_on_disallowed=True):
    """L5：shape 类型白名单。"""
    counter = Counter()
    bad = []
    for slide in prs.slides:
        for sh in _iter_all_shapes(slide.shapes):
            try:
                t = sh.shape_type
            except Exception:
                continue
            tname = str(t)
            counter[tname] += 1
            if t not in ALLOWED_SHAPE_TYPES:
                bad.append("类型不在白名单：%s (name=%r)" % (tname, _shape_name(sh)))
            elif any(sub in tname for sub in DISALLOWED_SHAPE_NAME_SUBSTR):
                bad.append("命中禁用子串：%s (name=%r)" % (tname, _shape_name(sh)))

    detail = ["%s: %d" % (k, v) for k, v in counter.most_common()]
    if bad and fail_on_disallowed:
        report.add("L5", "组件白名单", Status.FAIL,
                   "出现 %d 个白名单外图形" % len(bad), evidence=bad,
                   basis=Basis.SPEC.value)
    elif bad:
        report.add("L5", "组件白名单", Status.WARNING,
                   "出现 %d 个白名单外图形（未开 fail_on_disallowed）" % len(bad),
                   evidence=bad, soft=True, basis=Basis.SPEC.value)
    else:
        report.add("L5", "组件白名单", Status.PASS,
                   "检测到 %d 种 shape_type，全部在白名单内" % len(counter),
                   evidence=detail, basis=Basis.SPEC.value)
    return counter, bad


# =============================================================================
# L6 原生覆盖率
# =============================================================================

def check_l6(report, prs):
    """L6：Picture 宽度超过页面 30% 视为截图作弊（硬卡）。

    带 Photo 标记的 PICTURE 豁免（真照片允许大尺寸）。
    """
    slide_w = prs.slide_width
    over = []
    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if sh.shape_type != MSO_SHAPE_TYPE.PICTURE:
                    continue
                w = sh.width or 0
            except Exception:
                continue
            if w > slide_w * PIC_MAX_RATIO and not _shape_has_photo_tag(sh):
                over.append("p%d %r 宽 %.2f in > 页面 %d%%" % (
                    pi, _shape_name(sh), w / EMU_PER_INCH, int(PIC_MAX_RATIO * 100)))

    if over:
        report.add("L6", "原生覆盖率", Status.FAIL,
                   "疑似截图作弊 %d 处（Picture 宽度超页面 %d%% 且未标记 Photo）"
                   % (len(over), int(PIC_MAX_RATIO * 100)), evidence=over,
                   basis=Basis.SPEC.value)
    else:
        report.add("L6", "原生覆盖率", Status.PASS,
                   "无超宽 Picture（阈值 %d%% 页面宽）" % int(PIC_MAX_RATIO * 100),
                   basis=Basis.SPEC.value)
    return over


# =============================================================================
# L7 表格结构
# =============================================================================

def check_l7(report, prs, expect_table=False):
    """L7：声明原图有表格时，PPT 必须有 Table 类型（硬卡）。"""
    tables = []
    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if sh.shape_type == MSO_SHAPE_TYPE.TABLE and sh.has_table:
                    t = sh.table
                    tables.append("p%d %r %d行x%d列" % (
                        pi, _shape_name(sh), len(t.rows), len(t.columns)))
            except Exception:
                continue

    if expect_table:
        if not tables:
            report.add("L7", "表格结构", Status.FAIL,
                       "已声明 --expect-table，但 PPT 内没有任何 Table 类型"
                       " —— 必须用 render_native_table 重建",
                       basis=Basis.SPEC.value)
        else:
            report.add("L7", "表格结构", Status.PASS,
                       "检测到 %d 个 Table" % len(tables), evidence=tables,
                       basis=Basis.SPEC.value)
    else:
        report.add("L7", "表格结构", Status.INFO,
                   "未声明 --expect-table，不强制要求表格（当前 %d 个）" % len(tables),
                   evidence=tables or None, basis=Basis.NONE.value)
    return tables


# =============================================================================
# L8 文字溢出
# =============================================================================

def _estimate_text_overflow(sh):
    """估算文本框是否溢出。返回 (是否溢出, 说明)。取不到信息返回 (None, 原因)。

    估算模型（阶段1 改进版，仍是估算）：
      - 字符宽度：中文/全角按 1.0 em，ASCII 按 0.5 em
      - 可用宽度 = shape 宽 - 左右 margin
      - 需要行数 = ceil(总字符宽度 / 每行容量)
      - 可容纳行数 = (shape 高 - 上下 margin) / (字号 * line_spacing)
    已知局限见 docs「L8 已知局限」：未考虑 CJK 标点挤压、英文单词不拆行、
    实际字形宽度差异。精确判定需阶段3 文本测量引擎。
    """
    try:
        tf = sh.text_frame
        text = tf.text or ""
        if not text.strip():
            return (False, "空文本")
        rect = _rect_emu(sh)
        if rect is None:
            return (None, "取不到 shape 尺寸")
        _l, _t, w, h = rect
        ml = tf.margin_left or 0
        mr = tf.margin_right or 0
        mt = tf.margin_top or 0
        mb = tf.margin_bottom or 0
        avail_w = w - ml - mr
        avail_h = h - mt - mb
        if avail_w <= 0 or avail_h <= 0:
            return (None, "可用区域非正")

        # 取最大字号作为基准
        sizes = []
        for para in tf.paragraphs:
            for run in para.runs:
                try:
                    if run.font.size is not None:
                        sizes.append(run.font.size.pt)
                except Exception:
                    continue
        font_pt = max(sizes) if sizes else 12.0
        em = font_pt * EMU_PER_PT

        # 字符宽度累计（em 为单位）
        total_em = 0.0
        for ch in text:
            total_em += 1.0 if ord(ch) > 0x2E7F else 0.5
        if total_em <= 0:
            return (False, "无可见字符")

        cap_per_line = avail_w / em
        if cap_per_line <= 0:
            return (True, "单行容量为 0")

        # 显式换行符会强制断行
        hard_lines = text.count("\n") + 1
        need_lines = max(hard_lines, int(total_em / cap_per_line) + 1)

        line_spacing = 1.2
        try:
            p0 = tf.paragraphs[0]
            ls = p0.line_spacing
            if isinstance(ls, float) or isinstance(ls, int):
                line_spacing = float(ls)
        except Exception:
            pass
        line_h = em * max(line_spacing, 1.0)
        fit_lines = avail_h / line_h if line_h > 0 else 0

        if need_lines > fit_lines * L8_SAFETY:
            return (True, "估算需 %d 行，框内容纳约 %.1f 行（字号 %.1fpt）"
                    % (need_lines, fit_lines, font_pt))
        return (False, "估算需 %d 行，框内容纳约 %.1f 行" % (need_lines, fit_lines))
    except Exception as e:  # noqa: BLE001
        return (None, "估算异常 %s: %s" % (type(e).__name__, e))


def _measure_text_overflow(sh):
    """★ 阶段3：用文本测量引擎精确判断溢出。返回 (是否溢出, 说明, 引擎标记)。

    引擎标记：
      - "measured"  真实测量，可用于判定
      - "fallback"  指定字体不可用、已回退 → **不可用于判定**
      - "noengine"  测量引擎不可用
      - "n/a"       无需测量（空文本 / 尺寸取不到）

    依据：路线图阶段3「文本测量引擎（真实测量文本宽高，不靠 sh_w/12700 粗估）」
    实测精度：与 LibreOffice 26.2.5.2 渲染断行 5/5 完全一致
            （见 phases/phase_2_3/measure_probe/result.json）
    """
    if not TEXTMEASURE_AVAILABLE:
        return (None, "文本测量引擎不可用", "noengine")

    try:
        tf = sh.text_frame
        text = tf.text or ""
        if not text.strip():
            return (False, "空文本", "n/a")
        rect = _rect_emu(sh)
        if rect is None:
            return (None, "取不到 shape 尺寸", "n/a")
        _l, _t, w, h = rect
        ml = tf.margin_left or 0
        mr = tf.margin_right or 0
        mt = tf.margin_top or 0
        mb = tf.margin_bottom or 0
        avail_w = w - ml - mr
        avail_h = h - mt - mb
        if avail_w <= 0 or avail_h <= 0:
            return (None, "可用区域非正", "n/a")

        # 取最大字号与字体名
        sizes = []
        names = []
        for para in tf.paragraphs:
            for run in para.runs:
                try:
                    if run.font.size is not None:
                        sizes.append(run.font.size.pt)
                except Exception:
                    continue
                try:
                    if run.font.name:
                        names.append(run.font.name)
                except Exception:
                    continue
        font_pt = max(sizes) if sizes else 12.0
        font_name = names[0] if names else "Microsoft YaHei"

        # 行距
        line_spacing = 1.0
        try:
            ls = tf.paragraphs[0].line_spacing
            if isinstance(ls, (int, float)):
                line_spacing = max(float(ls), 1.0)
        except Exception:
            pass

        r = _tm.check_overflow(
            text, avail_w, avail_h, font_pt,
            font_name=font_name, line_spacing=line_spacing, margin_emu=0)
        if not r["measurable"]:
            # 回退字体 / 无法测量 → 不静默判通过
            return (None, r["reason"],
                    "fallback" if r.get("fallback_used") else "n/a")
        return (r["overflow"], r["reason"], "measured")
    except Exception as e:  # noqa: BLE001
        return (None, "测量异常 %s: %s" % (type(e).__name__, e), "n/a")


def check_l8(report, prs, tolerate=False):
    """L8：文字溢出。软卡项（默认 WARNING，strict 下 FAIL）。

    Args:
        tolerate: True 时即使 strict 也不升级为 FAIL（``--tolerate L8``）。
                  用于「已知溢出但接受」的场景，例如宽行文本贴边。

    ★ 阶段3 升级：双引擎
      - 优先用 ``core.textmeasure`` 真实测量（与 LibreOffice 断行 5/5 一致）
      - 测量不可用时降级到 ``_estimate_text_overflow`` 估算，并**明确标注**
      - 两者都不可用 → SKIPPED（不静默判通过）
    """
    overflow = []
    unknown = []
    checked = 0
    n_measured = 0
    n_estimated = 0

    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if not (hasattr(sh, "has_text_frame") and sh.has_text_frame):
                    continue
            except Exception:
                continue
            checked += 1

            # ---- 优先真实测量 ----
            is_over, why, engine = _measure_text_overflow(sh)
            if engine == "measured":
                n_measured += 1
                if is_over is True:
                    overflow.append("p%d %r：[实测] %s" % (pi, _shape_name(sh), why))
                continue

            # ---- 降级估算 ----
            is_over, why = _estimate_text_overflow(sh)
            if is_over is True:
                n_estimated += 1
                overflow.append("p%d %r：[估算] %s" % (pi, _shape_name(sh), why))
            elif is_over is None:
                unknown.append("p%d %r：%s" % (pi, _shape_name(sh), why))

    msg = ("检查文本框 %d 个；实测 %d 个 / 估算 %d 个；"
           "溢出 %d 个；无法判定 %d 个"
           % (checked, n_measured, n_estimated, len(overflow), len(unknown)))

    if overflow:
        engine_note = ("（实测，与 LibreOffice 断行一致）" if n_measured
                       else "（估算值，非精确测量）")
        # tolerate 时 soft=False：strict 下也不升级为 FAIL，但仍是 WARNING
        _soft = not tolerate
        report.add("L8", "文字溢出", Status.WARNING,
                   msg + " —— 建议拆框或开 auto_size" + engine_note
                   + ("（--tolerate L8 已放行）" if tolerate else ""),
                   evidence=overflow, soft=_soft, basis=Basis.SPEC.value)
    else:
        report.add("L8", "文字溢出", Status.PASS, msg + "；未发现溢出",
                   basis=Basis.SPEC.value)
    if unknown:
        report.add("L8", "文字溢出·无法判定", Status.SKIPPED,
                   "%d 个文本框无法判定（字体回退 / 尺寸或字体信息缺失）"
                   % len(unknown),
                   evidence=unknown[:8], basis=Basis.NONE.value)
    return overflow, unknown


# =============================================================================
# L9 分组
# =============================================================================

def check_l9(report, prs):
    """L9：分组检查（V4.1 返工 · R-06 修文案 bug + 补 basis）。

    R-06 修复的 bug：
      原实现写 ``["存在未分组页面"] if no_group_pages else [] + ["存在过度分组"] if over_grouped else []``
      Python 把它解析为 ``A if C1 else (B + D if C2 else E)``，
      导致**两种问题并存时只输出"存在未分组页面"，漏掉"存在过度分组"**。
      现改为显式构建列表。

    判定与 basis：
      - 未分组页面  → basis=spec（SKILL.md 明文「建议 group_elements() 打包」）
      - 过度分组    → **basis=none**：40 这个阈值是经验值，**无文档明文依据**。
        按 D-1「无基准不得判错」，会被 add() 拦截降级为 SKIPPED，
        阈值待老板拍板（登记在 known_issues）。
    """
    MAX_CHILDREN = 40  # 单个 Group 子元素数上限（经验值，无文档依据）

    n_groups = 0
    n_top = 0
    no_group_pages = []
    over_grouped = []

    for pi, slide in enumerate(prs.slides, 1):
        tops = list(slide.shapes)
        n_top += len(tops)
        page_groups = 0
        for sh in tops:
            try:
                if sh.shape_type != MSO_SHAPE_TYPE.GROUP:
                    continue
            except Exception:
                continue
            page_groups += 1
            n_groups += 1
            try:
                children = len(sh.shapes)
            except Exception:
                children = 0
            if children > MAX_CHILDREN:
                over_grouped.append("p%d %r 含 %d 个子元素（>%d）"
                                    % (pi, _shape_name(sh), children, MAX_CHILDREN))
        if page_groups == 0:
            no_group_pages.append("p%d 顶层 %d 个 shape 无任何分组" % (pi, len(tops)))

    msg = "Group %d 个；顶层 shape %d 个" % (n_groups, n_top)

    # ---- R-06：显式构建问题描述列表（修运算符优先级 bug）----
    problem_kinds = []
    if no_group_pages:
        problem_kinds.append("存在未分组页面")
    if over_grouped:
        problem_kinds.append("存在过度分组")
    summary = "；".join(problem_kinds) if problem_kinds else ""

    problems = list(no_group_pages) + list(over_grouped)

    # ---- 未分组：basis=spec（SKILL.md 有明文依据）----
    if no_group_pages:
        report.add("L9", "分组·未分组", Status.WARNING,
                   "%s —— 存在未分组页面（SKILL.md 建议 group_elements() 打包防拖散架）" % msg,
                   evidence=no_group_pages, soft=True, basis=Basis.SPEC.value)

    # ---- 过度分组：basis=none（阈值无文档依据 → 会被拦截为 SKIPPED）----
    if over_grouped:
        report.add("L9", "分组·过度分组", Status.WARNING,
                   "%s —— 存在过度分组（阈值 %d 为经验值，**无文档明文依据**）"
                   % (msg, MAX_CHILDREN),
                   evidence=over_grouped, soft=True, basis=Basis.NONE.value)

    if not problems:
        report.add("L9", "分组·汇总", Status.PASS, msg + "；分组结构正常",
                   basis=Basis.SPEC.value)
    else:
        report.add("L9", "分组·汇总", Status.INFO,
                   msg + (" —— %s" % summary if summary else ""),
                   basis=Basis.SPEC.value)

    return {"groups": n_groups, "top": n_top, "problems": problems,
            "summary": summary}


# =============================================================================
# L10 照片独立性
# =============================================================================

def _load_photos_bbox(path):
    """读 photos_bbox.json。

    支持格式：
      {"photos": [{"id": "...", "bbox": [x0,y0,x1,y1]}, ...],
       "unit": "inch" | "emu" | "px",
       "image_size": [w, h]}      # unit=px 时必需
      或直接是 list（等价于 photos 字段，unit 默认 inch）
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        photos, unit, image_size = data, "inch", None
    elif isinstance(data, dict):
        photos = data.get("photos", [])
        unit = data.get("unit", "inch")
        image_size = data.get("image_size")
    else:
        raise ValueError("photos_bbox JSON 格式不对: %s" % path)
    return photos, unit, image_size


def check_l10(report, prs, photos_bbox_path=None):
    """L10：照片独立性 —— photos_bbox.json 标注区域必须是独立 PICTURE。

    无 photos_bbox 输入时返回 SKIPPED，**不虚假 PASS**。
    """
    if not photos_bbox_path:
        report.add("L10", "照片独立性", Status.SKIPPED,
                   "未提供 --photos-bbox，无法判定照片是否被吞进大图"
                   "（本项不计入 PASS，需提供标注 JSON 才能检查）",
                   basis=Basis.NONE.value)
        return None

    try:
        photos, unit, image_size = _load_photos_bbox(photos_bbox_path)
    except Exception as e:  # noqa: BLE001
        report.add("L10", "照片独立性", Status.FAIL,
                   "photos_bbox 读取失败：%s: %s" % (type(e).__name__, e),
                   basis=Basis.ORIGINAL_IMAGE.value)
        return None

    if not photos:
        report.add("L10", "照片独立性", Status.SKIPPED,
                   "photos_bbox 内没有任何照片标注，无法判定",
                   basis=Basis.NONE.value)
        return None

    # 单位换算到 EMU
    def to_emu(bbox):
        x0, y0, x1, y1 = bbox
        if unit == "emu":
            return (int(x0), int(y0), int(x1 - x0), int(y1 - y0))
        if unit == "px":
            if not image_size:
                raise ValueError("unit=px 时必须提供 image_size")
            iw, ih = image_size
            sw, sh_ = prs.slide_width, prs.slide_height
            return (int(x0 / iw * sw), int(y0 / ih * sh_),
                    int((x1 - x0) / iw * sw), int((y1 - y0) / ih * sh_))
        # inch
        return (int(x0 * EMU_PER_INCH), int(y0 * EMU_PER_INCH),
                int((x1 - x0) * EMU_PER_INCH), int((y1 - y0) * EMU_PER_INCH))

    # 收集每页的 PICTURE 与大背景
    page_pics = {}
    big_bgs = []
    for pi, slide in enumerate(prs.slides, 1):
        pics = []
        page_area = prs.slide_width * prs.slide_height
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if sh.shape_type != MSO_SHAPE_TYPE.PICTURE:
                    continue
            except Exception:
                continue
            rect = _rect_emu(sh)
            if rect is None:
                continue
            pics.append((sh, rect))
            if rect[2] * rect[3] > page_area * L10_BIG_BG_AREA_RATIO:
                big_bgs.append("p%d %r 覆盖页面 %.0f%%" % (
                    pi, _shape_name(sh),
                    rect[2] * rect[3] / page_area * 100))
        page_pics[pi] = pics

    if not page_pics:
        report.add("L10", "照片独立性", Status.FAIL,
                   "PPT 内没有任何 PICTURE，但 photos_bbox 声明了 %d 张照片" % len(photos),
                   basis=Basis.ORIGINAL_IMAGE.value)
        return None

    # 每个 bbox 必须在某一页找到覆盖它的独立 PICTURE
    uncovered = []
    for p in photos:
        pid = p.get("id", "?")
        try:
            target = to_emu(p["bbox"])
        except Exception as e:  # noqa: BLE001
            uncovered.append("%s bbox 无法换算：%s" % (pid, e))
            continue
        t_area = target[2] * target[3]
        if t_area <= 0:
            uncovered.append("%s bbox 面积为 0" % pid)
            continue
        best = 0.0
        for pi, pics in page_pics.items():
            for sh, rect in pics:
                # 大背景本身不算"独立照片"
                if rect[2] * rect[3] > prs.slide_width * prs.slide_height * L10_BIG_BG_AREA_RATIO:
                    continue
                ov = _overlap_area(target, rect)
                ratio = ov / t_area
                if ratio > best:
                    best = ratio
        if best < L10_MIN_COVER_RATIO:
            uncovered.append("%s 未被独立 PICTURE 覆盖（最高覆盖 %.0f%%，需 ≥%d%%）"
                             % (pid, best * 100, int(L10_MIN_COVER_RATIO * 100)))

    if uncovered:
        report.add("L10", "照片独立性", Status.FAIL,
                   "%d/%d 张照片未成为独立 PICTURE（被吞进大图或缺失）"
                   % (len(uncovered), len(photos)),
                   evidence=uncovered + (["大背景：" + b for b in big_bgs] if big_bgs else []),
                   basis=Basis.ORIGINAL_IMAGE.value)
    else:
        report.add("L10", "照片独立性", Status.PASS,
                   "%d 张照片全部为独立 PICTURE" % len(photos),
                   basis=Basis.ORIGINAL_IMAGE.value)
    return uncovered


# =============================================================================
# ★ V4.0 阶段3 新增规则
# =============================================================================

def check_l11(report, prs):
    """L11：元素重叠检测。

    ★ 阶段3 新增（路线图：「元素重叠检测（拦案例 C 的 0.29in 遮挡）」）

    判定逻辑
    --------
    同层级（同一 Group 内或同在顶层）元素两两算重叠率，超阈值判 WARNING
    （strict 下 FAIL）。

    **不算重叠的情况**（阶段3 实测 G02 后补，2026-12-13）：
      - **填充容器 + 其上内容**：rect/round_rect/circle 与 text/picture/other
        属正常嵌套（卡片底板 + 卡片文字）。G02 实测有 56 组这类组合，
        不排除则任何「卡片底板 + 卡片文字」的正常页面都会全量误报。
      - **装饰细线**：宽或高 < 0.05 in 的 shape（如 G02 的 bar_baseline
        1.903×0.010 in 图表基线）压在卡片上属设计意图。
      - 整页背景（覆盖 >50% 画布的 PICTURE）与任何元素
      - Group 自身（其子元素已单独成层）

    ⚠️ 为什么必须排除「容器 + 内容」：
       Schema 层的 container/children 是显式声明的嵌套；但 PPTX 产物层
       **没有父子语义**（group 只是打包），只能靠「填充形状 vs 文本」推断。

    阈值：``schemas.thresholds.OVERLAP_RATIO_THRESHOLD``（PENDING · 30%）
    分母：``schemas.thresholds.OVERLAP_DENOMINATOR``（PENDING · min_area）

    ⚠️ 已知局限（待老板拍板）：
       30% 阈值对「等大元素横向错位」不敏感 —— 实测两个等大卡片错位
       0.72 in 时 min_area 口径仅 18%、union 口径 9.9%，均低于阈值。
       是否为「等大错位」另设规则，需老板决定。

    basis：``threshold``（阈值待老板拍板，不是规范明文）
    """
    try:
        from core import geometry as _geo
    except ImportError:
        report.add("L11", "元素重叠", Status.SKIPPED,
                   "core.geometry 不可用，无法检测",
                   basis=Basis.NONE.value)
        return None

    try:
        from schemas import thresholds as _th
        threshold = _th.OVERLAP_RATIO_THRESHOLD
        denom = _th.OVERLAP_DENOMINATOR
    except ImportError:
        threshold, denom = 0.30, "min_area"

    page_w = prs.slide_width or 0
    page_h = prs.slide_height or 0
    page_area = page_w * page_h

    # 细线阈值：宽或高 < 0.05 in 视为装饰线
    THIN_EMU = int(0.05 * 914400)

    def _kind(sh):
        """粗分类：fill（填充容器）/ text / picture / thin（装饰细线）/ other。"""
        try:
            st = sh.shape_type
        except Exception:
            return "other"
        if st == MSO_SHAPE_TYPE.GROUP:
            return "group"
        # 文本优先：带文字的 shape 归 text（即便它也有填充）
        try:
            if hasattr(sh, "has_text_frame") and sh.has_text_frame \
                    and (sh.text_frame.text or "").strip():
                return "text"
        except Exception:
            pass
        if st == MSO_SHAPE_TYPE.PICTURE:
            return "picture"
        try:
            if (sh.width or 0) < THIN_EMU or (sh.height or 0) < THIN_EMU:
                return "thin"
        except Exception:
            pass
        if st == MSO_SHAPE_TYPE.AUTO_SHAPE:
            return "fill"
        return "other"

    # 「填充容器 + 其上内容」的正常嵌套组合
    NESTED_PAIRS = (
        frozenset(("fill", "text")),
        frozenset(("fill", "picture")),
        frozenset(("fill", "other")),
    )

    hits = []
    checked_pairs = 0
    n_excluded = 0

    for pi, slide in enumerate(prs.slides, 1):
        layers = [("top", list(slide.shapes))]
        for sh in slide.shapes:
            try:
                if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                    layers.append((_shape_name(sh), list(sh.shapes)))
            except Exception:
                continue

        for layer_name, shapes in layers:
            rects = []
            for sh in shapes:
                try:
                    if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                        continue
                except Exception:
                    continue
                r = _rect_emu(sh)
                if r is None:
                    continue
                if page_area and _geo.area(r) > page_area * 0.5:
                    continue          # 整页背景
                k = _kind(sh)
                if k == "thin":
                    continue          # 装饰细线不参与
                rects.append((_shape_name(sh), r, k))

            for i in range(len(rects)):
                for j in range(i + 1, len(rects)):
                    na, ra, ka = rects[i]
                    nb, rb, kb = rects[j]
                    inter = _geo.intersection(ra, rb)
                    if inter <= 0:
                        continue
                    checked_pairs += 1
                    if frozenset((ka, kb)) in NESTED_PAIRS:
                        n_excluded += 1
                        continue
                    ratio = _geo.overlap_ratio(ra, rb, denom)
                    if ratio < threshold:
                        continue
                    w_in, h_in = _geo.overlap_emu_inch(ra, rb)
                    hits.append(
                        "p%d [%s] %r(%s) ∩ %r(%s)：重叠 %.1f%%"
                        "（阈值 %.0f%%，分母 %s），重叠区 %.3f×%.3f in"
                        % (pi, layer_name, na, ka, nb, kb, ratio * 100,
                           threshold * 100, denom, w_in, h_in))

    msg = ("同层级元素对 %d 组（排除容器+内容嵌套 %d 组）；"
           "超阈值重叠 %d 组（阈值 %.0f%%，分母 %s）"
           % (checked_pairs, n_excluded, len(hits), threshold * 100, denom))

    if hits:
        report.add("L11", "元素重叠", Status.WARNING,
                   msg + " —— 疑似遮挡或堆叠（阈值待老板拍板）",
                   evidence=hits, soft=True, basis="threshold")
    else:
        report.add("L11", "元素重叠", Status.PASS, msg, basis="threshold")
    return hits



def check_l12(report, prs):
    """L12：字号下限检测。

    ★ 阶段3 新增（路线图：「字号下限检测（拦 6-7pt）」）

    阈值
    ----
    - ``FONT_SIZE_FAIL_PT``（PENDING · 7.0）：低于此值 → **FAIL**
    - ``FONT_SIZE_WARN_PT``（PENDING · 8.0）：低于此值 → WARNING

    ⚠️ 与 ``ppt_styles.BODY_MIN_PT = 7`` / ``BODY_TINY_PT = 7.5`` 冲突
       （docs/02 §十已登记）—— 阶段4 组件迁移时必须改组件库常量。

    basis：``threshold``（阈值待老板拍板）
    """
    try:
        from schemas import thresholds as _th
        fail_pt = _th.FONT_SIZE_FAIL_PT
        warn_pt = _th.FONT_SIZE_WARN_PT
    except ImportError:
        fail_pt, warn_pt = 7.0, 8.0

    n_runs = 0
    fails = []
    warns = []

    for pi, slide in enumerate(prs.slides, 1):
        for sh in _iter_all_shapes(slide.shapes):
            try:
                if not (hasattr(sh, "has_text_frame") and sh.has_text_frame):
                    continue
                tf = sh.text_frame
            except Exception:
                continue
            for para in tf.paragraphs:
                for run in para.runs:
                    try:
                        if run.font.size is None:
                            continue
                        pt = run.font.size.pt
                    except Exception:
                        continue
                    n_runs += 1
                    txt = (run.text or "")[:16]
                    tag = "p%d %r %r %.1fpt" % (pi, _shape_name(sh), txt, pt)
                    if pt < fail_pt:
                        fails.append(tag + " < 硬下限 %.1fpt" % fail_pt)
                    elif pt < warn_pt:
                        warns.append(tag + " < 建议下限 %.1fpt" % warn_pt)

    msg = ("检查文本 run %d 个；低于硬下限 %.1fpt 的 %d 个；"
           "低于建议下限 %.1fpt 的 %d 个"
           % (n_runs, fail_pt, len(fails), warn_pt, len(warns)))

    if fails:
        report.add("L12", "字号下限", Status.FAIL,
                   msg + " —— 不可读（阈值待老板拍板）",
                   evidence=fails, basis="threshold")
    elif warns:
        report.add("L12", "字号下限", Status.WARNING,
                   msg + " —— 偏小（阈值待老板拍板）",
                   evidence=warns, soft=True, basis="threshold")
    else:
        report.add("L12", "字号下限", Status.PASS, msg, basis="threshold")
    return fails, warns


# =============================================================================
# 主入口
# =============================================================================

def verify(pptx_path, expected=None, strict_color=True, fail_on_disallowed=True,
           expect_table=False, strict=None, photos_bbox=None, quiet=False,
           json_out=None, report=None, align_baseline=None, schema_path=None,
           tolerate_l8=False):
    """对 PPTX 做 L1-L10 校验。

    兼容 V2.0/V3.0 签名（旧调用方传前 6 个参数仍可用），返回 bool。

    Args:
        pptx_path: 目标 pptx 路径
        expected: dict，期望统计值，如 {"shapes": 200, "text_objects": 150}
        strict_color: True 时非白名单色值判 FAIL
        fail_on_disallowed: True 时白名单外图形判 FAIL
        expect_table: True 时声明原图有表格，L7 必过
        strict: True 时软卡项（L4/L8/L9/L1-expected）由 WARNING 升级为 FAIL。
                **None（默认）表示沿用传入 report 已有的 strict 设置**；
                新建 report 时 None 等价于 False。
        photos_bbox: photos_bbox.json 路径，启用 L10
        schema_path: PageSchema .json 路径。**V4.1 新增**：传入后 L2 允许色
                     与 L3 主题色改由 schema 的 theme/palette 驱动，
                     不再用写死的项目口径白名单。不传时行为不变。
        quiet: 只输出非 PASS/INFO 行
        json_out: 导出结构化报告的路径
        report: 传入已有 VerifyReport（用于测试）

    Returns:
        bool —— 无 FAIL 返回 True
    """
    if report is None:
        report = VerifyReport(strict=bool(strict))
    elif strict is not None:
        report.strict = bool(strict)

    p = Path(pptx_path)
    if not p.exists():
        print("❌ 文件不存在：%s" % p, file=sys.stderr)
        return False

    try:
        prs = Presentation(str(p))
    except Exception as e:  # noqa: BLE001
        print("❌ 无法读取 PPTX：%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return False

    report.meta["path"] = str(p)

    check_l1(report, prs, expected=expected)
    check_canvas(report, prs)
    check_l2(report, p, strict_color=strict_color, schema_path=schema_path)
    check_l3(report, prs, schema_path=schema_path)
    check_l4(report, prs, align_baseline=align_baseline)
    check_l5(report, prs, fail_on_disallowed=fail_on_disallowed)
    check_l6(report, prs)
    check_l7(report, prs, expect_table=expect_table)
    check_l8(report, prs, tolerate=tolerate_l8)
    check_l9(report, prs)
    check_l10(report, prs, photos_bbox_path=photos_bbox)
    # ★ V4.0 阶段3 新增
    check_l11(report, prs)
    check_l12(report, prs)

    print(report.render(quiet=quiet))

    if json_out:
        Path(json_out).write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8")

    return not report.has_fail


def main(argv=None):
    ap = argparse.ArgumentParser(description="PPTX 校验器 V4.0（L1-L10）")
    ap.add_argument("pptx", help="目标 pptx 路径")
    ap.add_argument("--strict", action="store_true",
                    help="严格模式：软卡项（L4/L8/L9）由 WARNING 升级为 FAIL")
    ap.add_argument("--expect-table", action="store_true",
                    help="声明原图有表格，L7 强制要求 Table 类型")
    ap.add_argument("--fail-disallowed", action="store_true",
                    help="白名单外图形判 FAIL（默认仅 WARNING）")
    ap.add_argument("--no-strict-color", action="store_true",
                    help="非白名单色值降级为 WARNING")
    ap.add_argument("--photos-bbox", default=None,
                    help="photos_bbox.json 路径，启用 L10 照片独立性")
    ap.add_argument("--json", dest="json_out", default=None,
                    help="导出结构化报告到该路径")
    ap.add_argument("--quiet", action="store_true", help="只输出非 PASS/INFO 行")
    ap.add_argument("--tolerate", default="",
                    help="逗号分隔的放行项，如 L8,L9 —— strict 下也不升级为 FAIL")
    ap.add_argument("--schema", dest="schema_path", default=None,
                    help="PageSchema .json 路径：L2/L3 改由 theme 驱动（V4.1）")
    ap.add_argument("--expect", default=None,
                    help='期望统计值 JSON，如 \'{"shapes": 87, "text_objects": 57}\'')
    args = ap.parse_args(argv)

    expected = None
    if args.expect:
        try:
            expected = json.loads(args.expect)
        except Exception as e:  # noqa: BLE001
            print("❌ --expect 不是合法 JSON：%s" % e, file=sys.stderr)
            return 3

    ok = verify(
        args.pptx,
        expected=expected,
        strict_color=not args.no_strict_color,
        fail_on_disallowed=args.fail_disallowed,
        expect_table=args.expect_table,
        strict=args.strict,
        photos_bbox=args.photos_bbox,
        quiet=args.quiet,
        json_out=args.json_out,
        schema_path=args.schema_path,
        tolerate_l8=("L8" in (args.tolerate or "").upper().split(",")),
    )
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
