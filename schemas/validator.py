# -*- coding: utf-8 -*-
"""V4.0 Page Schema 校验器。

★ 依据 ``docs/02_PageSchema单位规范.md`` §九「Schema 校验清单」

四类校验
--------
1. **结构性**：schema_version / unit / 字段后缀 / id 唯一 / 引用存在
2. **数值性**：EMU 整数 / bbox 长度与正数 / 枚举合法 / dpi 必填
3. **几何性**：source_ratio 系数一致 / 不越界 / 重叠阈值 / 字号下限
4. **质量性**：confidence 阈值 → needs_human_confirm / 禁止静默猜测

★ 输出要求（docs/02 §九 末段）
----------------------------
必须准确指出**字段路径**与**失败原因**，例如::

    ❌ elements[3].bbox_emu[1]: 期望整数 EMU，实际 float 1333500.5
    ❌ canvas: source_ratio 模式下 x/y 映射系数不一致（kx=8093.59, ky=8135.23，偏差 0.512%）

**禁止只报「Schema 校验失败」。**

与 verify_pptx 的分工
---------------------
本模块校验 **Schema 层**（构建前）；``verify_pptx`` 校验 **PPTX 产物层**（构建后）。
两者不重叠：Schema 层拦「结构/单位/几何」，PPTX 层拦「渲染/样式」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import thresholds as _th
from . import units as _u
from . import model as _m

# ===========================================================================
# 结果模型
# ===========================================================================
ERROR = "ERROR"        # 必须拦下（对应 docs/02 的 ERROR）
WARNING = "WARNING"    # 提示（对应 docs/02 的 WARNING）
INFO = "INFO"


@dataclass
class Issue:
    """一条校验问题。

    Attributes:
        severity: ERROR / WARNING / INFO
        category: structural / numeric / geometric / quality
        path: 字段路径，如 ``elements[3].bbox_emu[1]``
        message: 失败原因（必须具体，禁止「校验失败」这类笼统表述）
        basis: 判定基准来源 —— ``spec``（规范明文）/ ``threshold``（待拍板阈值）
               / ``none``（无基准）
    """
    severity: str
    category: str
    path: str
    message: str
    basis: str = "spec"

    def render(self):
        icon = {"ERROR": "❌", "WARNING": "⚠️", "INFO": "ℹ️"}[self.severity]
        return "%s %s: %s" % (icon, self.path, self.message)


@dataclass
class ValidationReport:
    """校验报告。"""
    issues: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    # ---- 登记 ----
    def add(self, severity, category, path, message, basis="spec"):
        self.issues.append(Issue(severity, category, path, message, basis))

    def error(self, category, path, message, basis="spec"):
        self.add(ERROR, category, path, message, basis)

    def warning(self, category, path, message, basis="spec"):
        self.add(WARNING, category, path, message, basis)

    def info(self, category, path, message, basis="spec"):
        self.add(INFO, category, path, message, basis)

    # ---- 查询 ----
    @property
    def errors(self):
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self):
        return [i for i in self.issues if i.severity == WARNING]

    @property
    def has_error(self):
        return bool(self.errors)

    @property
    def ok(self):
        """无 ERROR 即通过（WARNING 不阻断）。"""
        return not self.has_error

    def by_category(self, category):
        return [i for i in self.issues if i.category == category]

    def render(self, show_info=False):
        lines = []
        for i in self.issues:
            if i.severity == INFO and not show_info:
                continue
            lines.append(i.render())
        c = self.counts
        lines.append("-" * 68)
        lines.append("汇总: ERROR=%d  WARNING=%d  INFO=%d"
                     % (c["ERROR"], c["WARNING"], c["INFO"]))
        lines.append("结论: %s" % ("❌ 校验未通过" if self.has_error
                                   else "🟢 校验通过"))
        return "\n".join(lines)

    @property
    def counts(self):
        return {
            "ERROR": len(self.errors),
            "WARNING": len(self.warnings),
            "INFO": len([i for i in self.issues if i.severity == INFO]),
        }

    def to_dict(self):
        return {
            "ok": self.ok,
            "counts": self.counts,
            "stats": self.stats,
            "issues": [
                {"severity": i.severity, "category": i.category,
                 "path": i.path, "message": i.message, "basis": i.basis}
                for i in self.issues
            ],
        }


# ===========================================================================
# 校验入口
# ===========================================================================
def validate(schema, strict=False, check_brand=True):
    """校验 Page Schema。

    Args:
        schema: PageSchema 对象
        strict: True 时 WARNING 也视为不通过（仅影响 ``ok`` 的对外语义，
                实际阻断判断用 ``has_error``）
        check_brand: ★ B-0b（docs/11 品牌资产规范）—— 是否跑品牌资产校验

    Returns:
        ValidationReport
    """
    rep = ValidationReport()
    _check_structural(rep, schema)
    _check_numeric(rep, schema)
    _check_geometric(rep, schema)
    _check_quality(rep, schema)
    if check_brand:
        _check_brand(rep, schema)
    return rep


def validate_dict(raw, check_brand=True):
    """校验原始 dict（先尝试构造，构造失败也报结构错误）。

    Returns:
        (ValidationReport, PageSchema | None)
    """
    rep = ValidationReport()
    try:
        schema = _m.PageSchema.from_dict(raw)
    except Exception as e:  # noqa: BLE001
        rep.error("structural", "<root>",
                  "Schema 结构无法解析：%s: %s" % (type(e).__name__, e))
        return rep, None
    _check_structural(rep, schema)
    _check_numeric(rep, schema)
    _check_geometric(rep, schema)
    _check_quality(rep, schema)
    if check_brand:
        _check_brand(rep, schema)
    return rep, schema


# ===========================================================================
# 五、品牌资产校验（docs/11 §五）
# ===========================================================================
def _check_brand(rep, s):
    """品牌资产校验 —— logo 一律图片嵌入，禁止重建。

    ★ B-0b（2026-12-13 · docs/11 老板拍板）新增。

    规范 §五 四条规则：
      | logo 区域被 text 或 rect 重建 | WARNING（brand_asset_rebuilt） |
      | type=picture 且 image_path 为空 | FAIL（图片缺失） |
      | logo 图片宽高比与原件偏差 > 5% | WARNING（拉伸变形） |
      | content 含品牌名但类型不是 picture | WARNING（疑似重建 logo） |

    实现复用 ``schemas.brand.check_brand_assets``，本函数只做结果转译。
    """
    try:
        from . import brand as _brand
    except ImportError:
        return

    try:
        issues = _brand.check_brand_assets(s)
    except Exception as e:  # noqa: BLE001
        rep.warning("brand", "<root>",
                    "品牌资产校验执行失败：%s: %s" % (type(e).__name__, e))
        return

    for i in issues:
        sev = i["severity"]
        path = "elements[%s]" % i["element"]
        msg = "%s（%s）" % (i["message"], i["code"])
        if sev == "FAIL":
            rep.error("brand", path, msg)
        else:
            rep.warning("brand", path, msg)

    rep.stats["brand_issues"] = len(issues)
    try:
        rep.stats["logo_candidates"] = len(_brand.detect_logos(s))
    except Exception:  # noqa: BLE001
        pass


# ===========================================================================
# 一、结构性校验
# ===========================================================================
def _check_structural(rep, s):
    # --- 顶层必需字段 ---
    if s.schema_version != _m.SCHEMA_VERSION:
        rep.error("structural", "schema_version",
                  "期望 %r，实际 %r" % (_m.SCHEMA_VERSION, s.schema_version))

    if s.unit != _m.UNIT:
        rep.error("structural", "unit",
                  "期望 %r，实际 %r —— Schema 内部单位固定为 EMU"
                  % (_m.UNIT, s.unit))

    # --- 元素 id 全局唯一 + 语义化 ---
    seen = {}
    for idx, e in enumerate(s.elements):
        path = "elements[%d].id" % idx
        if not e.id:
            rep.error("structural", path, "id 不能为空")
            continue
        if e.id in seen:
            rep.error("structural", path,
                      "id %r 重复（首次出现于 elements[%d]）" % (e.id, seen[e.id]))
        else:
            seen[e.id] = idx
        # docs/02 §五：禁止 shape_1 这类无语义 ID
        if e.id.startswith("shape_") and e.id[6:].isdigit():
            rep.warning("structural", path,
                        "id %r 是无语义命名（docs/02 §五 禁止 shape_N 形式）"
                        % e.id)

    all_ids = set(seen.keys())

    # --- parent_id 引用存在 ---
    for idx, e in enumerate(s.elements):
        if e.parent_id is None:
            continue
        if e.parent_id not in all_ids:
            rep.error("structural", "elements[%d].parent_id" % idx,
                      "引用不存在的元素 %r（悬空引用）" % e.parent_id)
        elif e.parent_id == e.id:
            rep.error("structural", "elements[%d].parent_id" % idx,
                      "parent_id 指向自身 %r（自引用）" % e.id)

    # --- children 引用存在 + 与 parent_id 一致 ---
    for idx, e in enumerate(s.elements):
        if not e.children:
            continue
        for ci, cid in enumerate(e.children):
            cpath = "elements[%d].children[%d]" % (idx, ci)
            if cid not in all_ids:
                rep.error("structural", cpath,
                          "引用不存在的元素 %r" % cid)
                continue
            child = s.element_by_id(cid)
            if child is not None and child.parent_id != e.id:
                rep.error("structural", cpath,
                          "子元素 %r 的 parent_id=%r 与声明它的容器 %r 不一致"
                          % (cid, child.parent_id, e.id))

    # --- relations 引用存在 ---
    for idx, r in enumerate(s.relations):
        base = "relations[%d]" % idx
        if r.type not in _m.RELATION_TYPES:
            rep.error("structural", base + ".type",
                      "非法关系类型 %r，可选 %s" % (r.type, _m.RELATION_TYPES))
        if r.from_id not in all_ids:
            rep.error("structural", base + ".from",
                      "引用不存在的元素 %r" % r.from_id)
        for ti, tid in enumerate(r.to_ids()):
            suffix = "[%d]" % ti if len(r.to_ids()) > 1 else ""
            if tid not in all_ids:
                rep.error("structural", base + ".to" + suffix,
                          "引用不存在的元素 %r" % tid)
        if r.type == "connects" and r.via is not None and r.via not in all_ids:
            rep.error("structural", base + ".via",
                      "引用不存在的元素 %r" % r.via)

    # --- 单位后缀（docs/02 §五：坐标字段必须带 _emu）---
    # 注：bbox_emu 的整数性由「数值性校验」负责，此处只查单位后缀，
    #     避免同一个 float 被 structural 与 numeric 各报一次。
    for idx, e in enumerate(s.elements):
        for fname in ("radius_emu", "gap_emu",
                      "min_height_emu", "max_height_emu"):
            v = getattr(e, fname, None)
            if v is None:
                continue
            msg = _u.detect_unit_violation(fname, v)
            if msg:
                rep.error("structural", "elements[%d].%s" % (idx, fname), msg)
        if e.padding_emu is not None:
            for k, v in e.padding_emu.items():
                msg = _u.detect_unit_violation("padding_%s_emu" % k, v)
                if msg:
                    rep.error("structural",
                              "elements[%d].padding_emu.%s" % (idx, k), msg)
        if e.table_col_widths_emu is not None:
            msg = _u.detect_unit_violation("table_col_widths_emu",
                                           e.table_col_widths_emu)
            if msg:
                rep.error("structural",
                          "elements[%d].table_col_widths_emu" % idx, msg)
        # 透传字段（extra）同样受单位规范约束 —— 未知字段不豁免
        for k, v in (e.extra or {}).items():
            msg = _u.detect_unit_violation(k, v)
            if msg:
                rep.error("structural", "elements[%d].%s" % (idx, k), msg)

    # 统计
    rep.stats["elements"] = len(s.elements)
    rep.stats["relations"] = len(s.relations)
    rep.stats["roots"] = len(s.roots())


# ===========================================================================
# 二、数值性校验
# ===========================================================================
def _check_numeric(rep, s):
    # --- canvas ---
    for fname in ("width_emu", "height_emu"):
        v = getattr(s.canvas, fname)
        if not _u.is_int_emu(v):
            rep.error("numeric", "canvas.%s" % fname,
                      "期望整数 EMU，实际 %r（%s）" % (v, type(v).__name__))
        elif v <= 0:
            rep.error("numeric", "canvas.%s" % fname,
                      "画布尺寸必须 > 0，实际 %d" % v)

    if s.canvas.mode not in _m.CANVAS_MODES:
        rep.error("numeric", "canvas.mode",
                  "非法枚举 %r，可选 %s" % (s.canvas.mode, _m.CANVAS_MODES))

    if s.canvas.fit_mode is not None and s.canvas.fit_mode not in _m.FIT_MODES:
        rep.error("numeric", "canvas.fit_mode",
                  "非法枚举 %r，可选 %s" % (s.canvas.fit_mode, _m.FIT_MODES))

    # --- source ---
    for fname in ("width_px", "height_px"):
        v = getattr(s.source, fname)
        if not isinstance(v, int) or isinstance(v, bool):
            rep.error("numeric", "source.%s" % fname,
                      "期望整数像素，实际 %r（%s）" % (v, type(v).__name__))
        elif v <= 0:
            rep.error("numeric", "source.%s" % fname,
                      "原图尺寸必须 > 0，实际 %d" % v)

    if s.source.dpi_basis not in _m.DPI_BASES:
        rep.error("numeric", "source.dpi_basis",
                  "非法枚举 %r，可选 %s" % (s.source.dpi_basis, _m.DPI_BASES))

    # docs/02 §九：dpi_basis == explicit 时 dpi 必填
    if s.source.dpi_basis == "explicit":
        if s.source.dpi is None:
            rep.error("numeric", "source.dpi",
                      "dpi_basis=explicit 时 dpi 必填整数")
        elif not isinstance(s.source.dpi, int) or isinstance(s.source.dpi, bool):
            rep.error("numeric", "source.dpi",
                      "dpi 必须是整数，实际 %r（%s）"
                      % (s.source.dpi, type(s.source.dpi).__name__))
        elif s.source.dpi <= 0:
            rep.error("numeric", "source.dpi",
                      "dpi 必须 > 0，实际 %d" % s.source.dpi)
    elif s.source.dpi is not None:
        rep.warning("numeric", "source.dpi",
                    "dpi_basis=%s 时 dpi 应为 null，实际 %r"
                    % (s.source.dpi_basis, s.source.dpi))

    # --- elements ---
    for idx, e in enumerate(s.elements):
        base = "elements[%d]" % idx

        if e.type not in _m.ELEMENT_TYPES:
            rep.error("numeric", base + ".type",
                      "非法元素类型 %r，可选 %s" % (e.type, _m.ELEMENT_TYPES))

        # bbox_emu：长度 4 + w/h > 0 + 整数
        bbox = e.bbox_emu
        if not isinstance(bbox, (list, tuple)):
            rep.error("numeric", base + ".bbox_emu",
                      "期望 int[4]，实际 %s" % type(bbox).__name__)
        elif len(bbox) != 4:
            rep.error("numeric", base + ".bbox_emu",
                      "期望长度 4 的 [x,y,w,h]，实际长度 %d" % len(bbox))
        else:
            for i, v in enumerate(bbox):
                if not _u.is_int_emu(v):
                    rep.error("numeric", "%s.bbox_emu[%d]" % (base, i),
                              "期望整数 EMU，实际 %r（%s）"
                              % (v, type(v).__name__))
            if all(_u.is_int_emu(v) for v in bbox):
                # ★ 直线允许零高/零宽（水平线 h=0、垂直线 w=0 合法）
                if e.type == "line":
                    if bbox[2] < 0 or bbox[3] < 0:
                        rep.error("numeric", base + ".bbox_emu",
                                  "直线 bbox 尺寸不能为负（w=%d, h=%d）"
                                  % (bbox[2], bbox[3]))
                else:
                    if bbox[2] <= 0:
                        rep.error("numeric", base + ".bbox_emu[2]",
                                  "宽度 w 必须 > 0，实际 %d" % bbox[2])
                    if bbox[3] <= 0:
                        rep.error("numeric", base + ".bbox_emu[3]",
                                  "高度 h 必须 > 0，实际 %d" % bbox[3])

        # z_index 整数
        if not isinstance(e.z_index, int) or isinstance(e.z_index, bool):
            rep.error("numeric", base + ".z_index",
                      "期望整数，实际 %r（%s）"
                      % (e.z_index, type(e.z_index).__name__))

        # confidence 范围
        if not isinstance(e.confidence, (int, float)) or isinstance(e.confidence, bool):
            rep.error("numeric", base + ".confidence",
                      "期望 0-1 的数值，实际 %r（%s）"
                      % (e.confidence, type(e.confidence).__name__))
        elif not (0.0 <= float(e.confidence) <= 1.0):
            rep.error("numeric", base + ".confidence",
                      "confidence 必须在 0-1 之间，实际 %r" % e.confidence)

        # 文本类必填 font_size_pt（docs/02 §五）
        if e.is_text():
            if e.font_size_pt is None:
                rep.error("numeric", base + ".font_size_pt",
                          "文本类元素（type=%s）必须提供 font_size_pt" % e.type)
            elif not isinstance(e.font_size_pt, (int, float)) \
                    or isinstance(e.font_size_pt, bool):
                rep.error("numeric", base + ".font_size_pt",
                          "期望数值 pt，实际 %r（%s）"
                          % (e.font_size_pt, type(e.font_size_pt).__name__))
        elif e.font_size_pt is not None:
            rep.info("numeric", base + ".font_size_pt",
                     "非文本类元素（type=%s）的 font_size_pt 不会生效" % e.type)

        # layout 枚举
        if e.layout is not None and e.layout not in _m.LAYOUT_TYPES:
            rep.error("numeric", base + ".layout",
                      "非法布局枚举 %r，可选 %s" % (e.layout, _m.LAYOUT_TYPES))

        # 容器类应有 layout 或 children
        if e.is_container() and not e.children and e.layout is None:
            rep.warning("numeric", base,
                        "容器类元素（type=%s）既无 children 也无 layout，"
                        "布局引擎无法求解" % e.type)

        # table 数据一致性
        if e.type == "table":
            if not e.table_data:
                rep.error("numeric", base + ".table_data",
                          "type=table 必须提供 table_data（二维数组）")
            elif not isinstance(e.table_data, (list, tuple)):
                rep.error("numeric", base + ".table_data",
                          "table_data 必须是二维数组，实际 %s"
                          % type(e.table_data).__name__)
            else:
                widths = {len(r) for r in e.table_data if isinstance(r, (list, tuple))}
                if len(widths) > 1:
                    rep.error("numeric", base + ".table_data",
                              "各行列数不一致：%s" % sorted(widths))
                if e.table_col_widths_emu is not None:
                    ncol = widths.pop() if len(widths) == 1 else None
                    if ncol is not None and len(e.table_col_widths_emu) != ncol:
                        rep.error("numeric", base + ".table_col_widths_emu",
                                  "列宽数 %d 与表格列数 %d 不一致"
                                  % (len(e.table_col_widths_emu), ncol))

        # picture 必须有 image_path
        if e.type == "picture" and not e.image_path:
            rep.error("numeric", base + ".image_path",
                      "type=picture 必须提供 image_path")


# ===========================================================================
# 三、几何性校验
# ===========================================================================
def _check_geometric(rep, s):
    cw, ch = s.canvas.width_emu, s.canvas.height_emu
    src = (s.source.width_px, s.source.height_px)

    # --- source_ratio 模式的系数一致性（docs/02 §四 模式A 强制校验）---
    if s.canvas.mode == "source_ratio":
        try:
            kx, ky = _u.canvas_ratio_factors(src, (cw, ch))
            dev = _u.ratio_deviation(kx, ky)
            rep.stats["kx"] = kx
            rep.stats["ky"] = ky
            rep.stats["ratio_deviation"] = dev
            if dev >= _th.SOURCE_RATIO_TOLERANCE:
                rep.error("geometric", "canvas",
                          "source_ratio 模式下 x/y 映射系数不一致"
                          "（kx=%.2f, ky=%.2f，偏差 %.3f%%）—— "
                          "内容会被非等比压缩（docs/02 §四 模式A）"
                          % (kx, ky, dev * 100))
        except _u.UnitError as e:
            rep.error("geometric", "canvas", str(e))

    # --- standard_16_9 的 fit_mode 提示 ---
    if s.canvas.mode == "standard_16_9" and s.canvas.fit_mode is None:
        rep.info("geometric", "canvas.fit_mode",
                 "standard_16_9 未声明 fit_mode，默认按 stretch 处理"
                 "（非等比拉伸需在 QA 阶段报警）")

    # --- 元素越界（docs/02 §九：越界必须 ERROR）---
    for idx, e in enumerate(s.elements):
        bbox = e.bbox_emu
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4):
            continue
        if not all(_u.is_int_emu(v) for v in bbox):
            continue
        x, y, w, h = bbox
        base = "elements[%d].bbox_emu" % idx
        if x < 0:
            rep.error("geometric", base + "[0]",
                      "x=%d 越出画布左边界（< 0）" % x)
        if y < 0:
            rep.error("geometric", base + "[1]",
                      "y=%d 越出画布上边界（< 0）" % y)
        if x + w > cw:
            rep.error("geometric", base + "[0]+[2]",
                      "x+w=%d 越出画布右边界 %d（超出 %d EMU）"
                      % (x + w, cw, x + w - cw))
        if y + h > ch:
            rep.error("geometric", base + "[1]+[3]",
                      "y+h=%d 越出画布下边界 %d（超出 %d EMU）"
                      % (y + h, ch, y + h - ch))

    # --- 字号下限（阈值 PENDING，见 thresholds）---
    for idx, e in enumerate(s.elements):
        if e.font_size_pt is None:
            continue
        try:
            pt = float(e.font_size_pt)
        except (TypeError, ValueError):
            continue
        base = "elements[%d].font_size_pt" % idx
        if pt < _th.FONT_SIZE_FAIL_PT:
            # ★ 返工 R1-1（2026-12-13）：Schema 层给 WARNING，不给 ERROR
            #   依据 docs/02 §九 原文「字号低于下限必须 WARNING/ERROR」——
            #   WARNING 是合规判定，不是放宽标准。
            #   真正的 FAIL 拦截在产物层 verify_pptx.check_l12，
            #   两层都判 FAIL 属重复惩罚，且会让真实页面无法通过 Schema 校验。
            rep.warning("geometric", base,
                        "字号 %.1fpt 低于硬下限 %.1fpt —— 不可读"
                        "（产物层 L12 会判 FAIL）"
                        % (pt, _th.FONT_SIZE_FAIL_PT),
                        basis="threshold")
        elif pt < _th.FONT_SIZE_WARN_PT:
            rep.warning("geometric", base,
                        "字号 %.1fpt 低于建议下限 %.1fpt —— 偏小"
                        % (pt, _th.FONT_SIZE_WARN_PT),
                        basis="threshold")

    # --- 同层级重叠（阈值 PENDING）---
    _check_overlap(rep, s)


def _rects_overlap(a, b):
    """两 bbox 的交集面积（EMU²）。无交集返回 0。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy


def _element_kind(e):
    """元素粗分类（与 ``verify_pptx.check_l11`` 的 ``_kind`` 口径统一）。

    Returns:
        "fill"      填充底板（rect / round_rect / circle 且有 fill）
        "table"     原生表格（单元格内容必然落在其 bbox 内）
        "container" 显式容器（composite / group）—— 承载 children
        "content"   内容（text / rich_text / picture / chart）
        "thin"      装饰细线（line，或宽高 < 0.05 in）
        "other"     其他

    ★ 返工 R1-1（2026-12-13）：DeepSeek 审查 P1-3 要求 Schema 层与 L11 口径统一。
    ★ 返工 R1-4（2026-12-13）：补 composite / group 为容器型 ——
       流程图样本暴露：composite 容器包连接箭头是正常嵌套，原实现判成重叠。
    """
    t = e.type
    if t == "line":
        return "thin"
    try:
        if e.bbox_emu[2] < _THIN_EMU or e.bbox_emu[3] < _THIN_EMU:
            return "thin"
    except (TypeError, IndexError):
        pass
    if t == "table":
        return "table"
    if t in ("composite", "group"):
        return "container"
    if t in ("rect", "round_rect", "circle"):
        return "fill" if e.fill else "other"
    if t in ("text", "rich_text", "picture", "chart"):
        return "content"
    return "other"


# 装饰细线阈值：宽或高 < 0.05 in
_THIN_EMU = int(0.05 * 914400)

# 可作为「容器/底板」承载其他元素的 kind
_CONTAINER_KINDS = ("fill", "table", "container")


def _fully_contains(outer, inner):
    """outer 的 bbox 是否完全包含 inner 的 bbox。"""
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (ix >= ox and iy >= oy
            and ix + iw <= ox + ow and iy + ih <= oy + oh)


def _judge_bbox(e):
    """取用于重叠判定的 bbox。

    ★ 返工 R1-1（2026-12-13）：text 元素优先用 ``content_bbox_emu``
    （文字实际占位），回退 ``bbox_emu``。

    根因：文本框 bbox 含留白，比实际文字大。实测 G02 的「数值标签 vs 蓝条」
    视觉上不重叠，但两者 bbox 相交 0.036 in → 误报。
    """
    if e.type in ("text", "rich_text") and e.content_bbox_emu:
        cb = e.content_bbox_emu
        if (isinstance(cb, (list, tuple)) and len(cb) == 4
                and all(_u.is_int_emu(v) for v in cb)
                and cb[2] > 0 and cb[3] > 0):
            return list(cb)
    return list(e.bbox_emu) if e.bbox_emu else None


def _check_overlap(rep, s):
    """同层级元素重叠检测（docs/02 §九：重叠超阈值必须 ERROR）。

    「同层级」= parent_id 相同。
    容器与自己的子元素**不判**（子元素本就在容器内）。

    ★ 阶段3 修正（2026-12-13）：跳过「待布局」元素
    ---------------------------------------------
    容器内（parent 有 layout 且非 absolute）的子元素，其 bbox 是
    **占位值**，真实坐标由 ``core.layout`` 求解。此时判重叠是错的 ——
    实测 grid 布局的三个卡片占位都是 ``[0,0,w,h]``，会被误判 100% 重叠。

    ★ 返工 R1-1（2026-12-13 · DeepSeek 审查 P1-3）：加设计语义排除
    ---------------------------------------------------------------
    原实现对真实提取页 100% 报错（G02 57 error / G03 38 error），
    根因是判据缺「背景填充容器承载内容」语义 —— 卡片底板 + 卡片文字
    是中文 PPT 最常见的正常嵌套，不是缺陷。

    排除规则（**与 verify_pptx.check_l11 口径统一**）：
      1. 装饰细线（``_element_kind`` == "thin"）不参与
      2. **完全包覆** 且 包覆方是容器型（fill / table）
         且 包覆方 z_index <= 被包覆方 z_index（底板在下、内容在上）
         → 正常嵌套，不判
      3. text 元素用 ``content_bbox_emu``（文字实际占位）判，
         不用文本框 bbox（含留白会误报）

    ⚠️ 为什么要求「完全包覆」而不是「任意相交」：
       两个卡片横向错位（部分相交）仍是真问题；只有完全包覆才是嵌套语义。
    """
    threshold = _th.OVERLAP_RATIO_THRESHOLD
    denom_mode = _th.OVERLAP_DENOMINATOR

    # 找出「待布局」的元素 id（父容器会重排它们）
    pending_layout = set()
    for e in s.elements:
        if e.layout and e.layout != "absolute":
            for cid in (e.children or []):
                pending_layout.add(cid)

    # 按 parent_id 分组
    groups = {}
    for e in s.elements:
        if not (isinstance(e.bbox_emu, (list, tuple)) and len(e.bbox_emu) == 4):
            continue
        if not all(_u.is_int_emu(v) for v in e.bbox_emu):
            continue
        groups.setdefault(e.parent_id, []).append(e)

    n_over = 0
    n_skipped_pending = 0
    n_skipped_nested = 0
    n_using_content_box = 0
    n_z_reversed = 0
    for parent, members in groups.items():
        if len(members) < 2:
            continue
        # 细线不参与（先过滤）
        active = [e for e in members if _element_kind(e) != "thin"]
        for i in range(len(active)):
            for j in range(i + 1, len(active)):
                a, b = active[i], active[j]
                # ★ 待布局元素不判（占位 bbox 无意义）
                if a.id in pending_layout or b.id in pending_layout:
                    n_skipped_pending += 1
                    continue

                ba, bb = _judge_bbox(a), _judge_bbox(b)
                if ba is None or bb is None:
                    continue
                if a.content_bbox_emu or b.content_bbox_emu:
                    n_using_content_box += 1

                inter = _rects_overlap(ba, bb)
                if inter <= 0:
                    continue

                # ★ 设计语义排除：完全包覆 + 底板承载内容
                nested = _is_nested_pair(a, b)
                if nested is True:
                    n_skipped_nested += 1
                    continue
                if nested == "z_reversed":
                    # ★ B-0c：z-order 反了无法确定是否真遮挡 → WARNING
                    n_z_reversed += 1
                    rep.warning(
                        "geometric",
                        "elements[%s] ∩ elements[%s]" % (a.id, b.id),
                        "完全包覆但 z-order 反了（%s z=%d 在 %s z=%d 之上）"
                        " —— 无法在 Schema 层确定是否真遮挡，"
                        "交产物层 L11 复核（实测 G02 同类情况标签仍可见）"
                        % (a.id, a.z_index, b.id, b.z_index),
                        basis="threshold")
                    continue

                area_a, area_b = ba[2] * ba[3], bb[2] * bb[3]
                if denom_mode == "min_area":
                    denom = min(area_a, area_b)
                elif denom_mode == "union":
                    denom = area_a + area_b - inter
                elif denom_mode == "first":
                    denom = area_a
                else:
                    denom = area_b
                if denom <= 0:
                    continue
                ratio = inter / denom
                if ratio < threshold:
                    continue
                n_over += 1
                rep.error(
                    "geometric",
                    "elements[%s] ∩ elements[%s]"
                    % (a.id, b.id),
                    "同层级重叠 %.1f%%（阈值 %.0f%%，分母=%s）"
                    " —— 重叠 %d EMU²，%s 面积 %d，%s 面积 %d"
                    % (ratio * 100, threshold * 100, denom_mode,
                       inter, a.id, area_a, b.id, area_b),
                    basis="threshold",
                )
    rep.stats["overlaps"] = n_over
    rep.stats["overlap_skipped_pending_layout"] = n_skipped_pending
    rep.stats["overlap_skipped_nested"] = n_skipped_nested
    rep.stats["overlap_pairs_using_content_box"] = n_using_content_box
    rep.stats["overlap_z_reversed"] = n_z_reversed


def _is_nested_pair(a, b):
    """判断两元素是否构成「底板/容器承载内容」的正常嵌套。

    条件（**全部满足**才算嵌套）：
      1. 一方完全包含另一方（``_fully_contains``）
      2. 包覆方是容器型（``fill`` / ``table`` / ``container``）
      3. 包覆方 z_index <= 被包覆方 z_index（底板在下、内容在上）

    典型场景（中文 PPT 高频形态）：
      - 卡片底板（fill） + 卡片文字（content） / 图表柱（fill）
      - 原生表格（table） + 单元格内的文字 / 图片

    ★ B-0c（2026-12-13 · 复审 P2）：z-order 反了不再直接判 ERROR
    ---------------------------------------------------------------
    原实现对「完全包覆但 z-order 反了」判 ERROR，理由是「底板在上会盖住内容」。

    **DeepSeek 复审实测推翻了这个推断**：G02 的 4 个「ARPU(元)」标签
    z_index 低于蓝条、bbox 完全落在蓝条内，但原件与重建件 PDF 里
    **4 个标签都可见**（y=344.7pt 命中 4 次）。

    → **z-order 反了 ≠ 被遮挡**。Schema 层没有渲染信息，无法确定，
      按「无法准确判断的内容应明确标记，而不是虚假通过/虚假失败」的原则，
      返回 ``"z_reversed"`` 由调用方降级为 WARNING。

    Returns:
        True         —— 正常嵌套，不判
        "z_reversed" —— 完全包覆但 z 反了，降级 WARNING
        False        —— 非嵌套，按普通重叠判
    """
    ka, kb = _element_kind(a), _element_kind(b)

    for outer, inner, k_out in ((a, b, ka), (b, a, kb)):
        if k_out not in _CONTAINER_KINDS:
            continue
        # ★ 与重叠判定用同一套 bbox（text 用实际占位），保证口径一致
        bo, bi = _judge_bbox(outer), _judge_bbox(inner)
        if bo is None or bi is None:
            continue

        # ★ R2-1（2026-12-14 · DeepSeek 审查 P1-3）：豁免条件从「完全包覆」
        #   放宽为「容器承载小元素」——
        #   ① 面积比 ≥ NESTED_AREA_RATIO_MIN（默认 4.0）
        #   ② 被包覆方 ≥ NESTED_INSIDE_RATIO_MIN（默认 0.40）面积落在容器内
        #
        #   根因：原「完全包覆」要求让 G02「白卡片 + 柱状图柱子」被判重叠违规
        #   （柱子底部超出卡片下沿 0.194in）。看图确认这是原版真实设计。
        #
        #   ⚠️ 面积比是核心：只看「在内比例」会让两个等大卡片错位一半
        #   （50% 在内、面积比 1.0）被误豁免。
        area_o = bo[2] * bo[3]
        area_i = bi[2] * bi[3]
        if area_i <= 0 or area_o <= 0:
            continue

        fully_inside = _fully_contains(bo, bi)
        if not fully_inside:
            area_ratio = area_o / area_i
            ix0 = max(bo[0], bi[0])
            iy0 = max(bo[1], bi[1])
            ix1 = min(bo[0] + bo[2], bi[0] + bi[2])
            iy1 = min(bo[1] + bo[3], bi[1] + bi[3])
            inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
            inside_ratio = inter / area_i
            if (area_ratio < _th.NESTED_AREA_RATIO_MIN
                    or inside_ratio < _th.NESTED_INSIDE_RATIO_MIN):
                continue

        if outer.z_index > inner.z_index:
            # ★ B-0c：z 反了但不能确定是否真遮挡 → 降级
            return "z_reversed"
        return True
    return False


# ===========================================================================
# 四、质量性校验
# ===========================================================================
def _check_quality(rep, s):
    """confidence 阈值 + 禁止静默猜测（docs/02 §九 质量性）。"""
    threshold = _th.CONFIDENCE_THRESHOLD
    n_low = 0

    for idx, e in enumerate(s.elements):
        base = "elements[%d]" % idx
        try:
            conf = float(e.confidence)
        except (TypeError, ValueError):
            continue

        if conf < threshold:
            n_low += 1
            # docs/02 §九：低于阈值必须标记 needs_human_confirm
            if e.needs_human_confirm is True:
                rep.info("quality", base + ".needs_human_confirm",
                         "confidence %.2f < %.2f，已标记待人工确认（合规）"
                         % (conf, threshold),
                         basis="threshold")
            elif e.needs_human_confirm is False:
                rep.error("quality", base + ".needs_human_confirm",
                          "confidence %.2f 低于阈值 %.2f，"
                          "但 needs_human_confirm=false —— 禁止把不确定元素当确定"
                          % (conf, threshold),
                          basis="threshold")
            else:
                # None = 未显式声明 → 校验器推导为必须标记
                rep.error("quality", base + ".needs_human_confirm",
                          "confidence %.2f 低于阈值 %.2f，必须显式标记 "
                          "needs_human_confirm=true（docs/02 §九 质量性）"
                          % (conf, threshold),
                          basis="threshold")
        else:
            if e.needs_human_confirm is True:
                rep.warning("quality", base + ".needs_human_confirm",
                            "confidence %.2f 不低于阈值 %.2f，"
                            "但标记了待人工确认 —— 请确认是否刻意"
                            % (conf, threshold),
                            basis="threshold")

    rep.stats["low_confidence"] = n_low

    # --- 禁止静默猜测：必填内容缺失 ---
    for idx, e in enumerate(s.elements):
        if e.is_text() and not e.content:
            rep.error("quality", "elements[%d].content" % idx,
                      "文本类元素（type=%s）content 为空 —— "
                      "不允许用空内容蒙混（docs/02 §九「不允许默默猜测」）"
                      % e.type)


__all__ = [
    "ERROR", "WARNING", "INFO",
    "Issue", "ValidationReport",
    "validate", "validate_dict",
]
