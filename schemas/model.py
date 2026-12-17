# -*- coding: utf-8 -*-
"""V4.0 Page Schema 数据模型。

★ 依据 ``docs/02_PageSchema单位规范.md`` §三/§五/§六/§七/§八

本模块只做**数据模型定义 + 构造 + 序列化**，不做校验（校验在 validator.py）
也不做布局求解（那是 core/layout）。

设计取舍
--------
用 ``dataclass`` 而非 pydantic：
  - 环境基线明确「零新增依赖」（docs/06），pydantic 未安装且不得安装
  - 校验逻辑需要**精确控制错误消息格式**（必须带字段路径），自己写更可控

Schema 顶层结构
---------------
::

    {
      "schema_version": "v4.0",
      "unit": "emu",
      "canvas":  {"width_emu", "height_emu", "mode", "fit_mode"?},
      "source":  {"width_px", "height_px", "dpi", "dpi_basis", "path"},
      "theme":   {...}?,
      "elements":   [Element, ...],
      "relations":  [Relation, ...]
    }
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import thresholds as _th
from . import units as _u

# ===========================================================================
# 枚举定义（docs/02 §四/§六/§七/§八）
# ===========================================================================
SCHEMA_VERSION = "v4.0"
UNIT = "emu"

# canvas.mode（docs/02 §四）
CANVAS_MODES = ("source_ratio", "standard_16_9", "custom")
# canvas.fit_mode —— 仅 standard_16_9 需要（docs/02 §四 模式B）
FIT_MODES = ("stretch", "letterbox")
# source.dpi_basis
DPI_BASES = ("not_applicable", "explicit", "inferred_from_exif")

# element.type（docs/02 §六 · 12 类）
ELEMENT_TYPES = (
    "text", "rich_text", "rect", "round_rect", "circle", "line",
    "arrow", "picture", "table", "chart", "group", "composite",
)

# element.layout（docs/02 §七 · 6 类）
LAYOUT_TYPES = (
    "absolute", "horizontal", "vertical", "grid", "flow", "stack",
)

# relation.type（docs/02 §八 · 6 类）
RELATION_TYPES = (
    "contains", "connects", "aligns", "branches", "contrasts", "same_level",
)

# relation 额外字段（除 from/to 外，按 type 可选）
RELATION_EXTRA_FIELDS = {
    "contains": (),
    "connects": ("via",),
    "aligns": ("axis",),
    "branches": (),      # to 是数组
    "contrasts": (),
    "same_level": (),
}

# 需要 font_size_pt 的元素类型（docs/02 §五：文本类必填）
TEXT_TYPES = ("text", "rich_text")

# 容器类元素（有 children）
CONTAINER_TYPES = ("group", "composite")


# ===========================================================================
# 数据模型
# ===========================================================================
@dataclass
class Canvas:
    """画布定义（docs/02 §三/§四）。"""
    width_emu: int
    height_emu: int
    mode: str = "standard_16_9"
    fit_mode: str = None          # 仅 standard_16_9 时有意义
    padding_emu: dict = None      # letterbox 留白记录（议题5 建议记录）

    def as_emu_pair(self):
        return (self.width_emu, self.height_emu)


@dataclass
class Source:
    """原图信息（docs/02 §三）。"""
    width_px: int
    height_px: int
    dpi: int = None
    dpi_basis: str = "not_applicable"
    path: str = None

    def as_px_pair(self):
        return (self.width_px, self.height_px)


@dataclass
class Element:
    """页面元素（docs/02 §五）。

    必填：id / type / bbox_emu / z_index / parent_id / confidence
    条件：font_size_pt（文本类必填）
    容器：children（group/composite）
    布局：layout / gap_emu / padding_emu / flex / min_height_emu 等
    """
    id: str
    type: str
    bbox_emu: list                       # [x, y, w, h] 整数 EMU
    z_index: int = 0
    parent_id: str = None
    confidence: float = 1.0

    # 文本类
    content: str = None
    font_size_pt: int = None
    font_color: str = None
    bold: bool = None
    align: str = None

    # ★ 字体名（2026-12-14 新增）
    #   根因：render 硬编码 "Microsoft YaHei"，但原图字体各不相同
    #   （实测 G10 是 Microsoft YaHei **Bold**，硬编码常规体导致文字区
    #   像素差异 48%）。字体由 vision.fontmatch 渲染比对识别。
    #   为 None 时 render 退回默认字体。
    font_name: str = None

    # ★ 开发包B · B-0a（2026-12-13 · 复审 P1-N）：run 级样式
    #   原实现用 `font_pt = max(sizes)` 把多字号压平成单字号 ——
    #   实测 G02 有 6/57 个文本元素是多字号（"大数字 + 小单位"），
    #   压平后「China Mobile」被撑大折三行压住图形，8 行 PDF 文本差异。
    #   rich_runs 保留每个 run 的 text / size_pt / bold / color。
    #   为 None 时退化为 content + font_size_pt 单字号。
    rich_runs: list = None

    # ★ 开发包B · B-0a 延伸（2026-12-13）：文本框排版属性
    #   根因：组件 render_textbox 强制 margin=0.04in / line_spacing=1.20，
    #   而原件实测 margin=0 / line_spacing=1.18 —— 窄框（如 TextBox 65 宽 0.487in）
    #   被吃掉 0.08in 宽度就折行（`+8.7GB` → `+8.7G` + `B`）。
    #   不带这些字段，多字号还原了也白搭。
    margin_emu: dict = None        # {left,right,top,bottom}
    line_spacing: float = None
    vertical_anchor: str = None    # top / middle / bottom

    # 样式
    fill: str = None
    line: str = None
    line_width_pt: float = None
    radius_emu: int = None
    name: str = None                     # shape.name（供 verify 登记表匹配）

    # 图片 / 表格 / 图表
    image_path: str = None
    # ★ 开发包B · B-0b（2026-12-13 · docs/11 品牌资产规范）：
    #   logo / icon / photo / decoration 语义角色。
    #   logo 例外规则：**一律图片嵌入，禁止用文字或形状重建**。
    #   老板拍板：「企业的 logo，应该不要再去编辑，所有可以是原图抠图过来，
    #   或者网络上搜一个 png 格式的图片直接贴上就好。」
    role: str = None
    # logo 裁切来源（docs/11 §二 取图优先级）
    #   crop_from_source / project_asset / web_png
    logo_source: str = None
    table_data: list = None
    table_col_widths_emu: list = None
    # ★ 阶段2 补（2026-12-13）：表格样式 —— 实测 G03 表头是 1A5B8C（蓝），
    #   组件默认 9B0A10（深红），不携带样式则重建必然变色。
    table_style: dict = None
    # ★ 阶段2 补：行高 —— 实测 G03 表头行 307238、其余 980236，
    #   组件按总高均分（847099×5）会把表头撑高一倍盖住首行内容。
    table_row_heights_emu: list = None

    # ★ 返工 R1-1（2026-12-13）：文字实际占位区
    #   文本框 bbox 通常比实际文字大（含留白 / 居中对齐），直接用 bbox 判重叠
    #   会误报 —— 实测 G02 的「数值标签 vs 蓝条」视觉上不重叠，但 bbox 相交。
    #   提取时用 core.textmeasure 算实际占位存这里；validator 优先用它。
    #   为 None 时回退到 bbox_emu（保守，可能误报）。
    content_bbox_emu: list = None

    # 容器
    children: list = None                # list[str] 子元素 id
    layout: str = None
    gap_emu: int = None
    padding_emu: dict = None
    flex: float = None
    min_height_emu: int = None
    max_height_emu: int = None

    # 质量标记
    needs_human_confirm: bool = None     # None = 由校验器按阈值推导

    # 扩展（不参与校验的透传字段）
    extra: dict = field(default_factory=dict)

    def is_text(self):
        return self.type in TEXT_TYPES

    def is_container(self):
        return self.type in CONTAINER_TYPES

    def area_emu(self):
        """bbox 面积（EMU²）。"""
        return self.bbox_emu[2] * self.bbox_emu[3]


@dataclass
class Relation:
    """关系层（docs/02 §八）。

    ``branches`` 的 ``to`` 是数组，其余为单值。
    """
    type: str
    from_id: str
    to_id: object                       # str 或 list[str]（branches）
    via: str = None                     # connects 专用
    axis: str = None                    # aligns 专用

    def to_ids(self):
        """统一返回 id 列表。"""
        if isinstance(self.to_id, (list, tuple)):
            return list(self.to_id)
        return [self.to_id]


@dataclass
class PageSchema:
    """Page Schema 顶层（docs/02 §三）。"""
    canvas: Canvas
    source: Source
    elements: list = field(default_factory=list)
    relations: list = field(default_factory=list)
    theme: dict = None
    schema_version: str = SCHEMA_VERSION
    unit: str = UNIT
    page_id: str = None

    # ---- 查询 ----
    def element_by_id(self, eid):
        for e in self.elements:
            if e.id == eid:
                return e
        return None

    def element_ids(self):
        return [e.id for e in self.elements]

    def children_of(self, eid):
        """返回某元素的直接子元素（按 parent_id 归集）。"""
        return [e for e in self.elements if e.parent_id == eid]

    def roots(self):
        """返回无父级的元素。"""
        return [e for e in self.elements if e.parent_id is None]

    # ---- 序列化 ----
    def to_dict(self):
        """转 dict（字段名与 docs/02 规范一致）。

        注意：``Relation.from_id`` / ``to_id`` 在 JSON 里是 ``from`` / ``to``
        （``from`` 是 Python 关键字，故内部改名）。
        """
        d = {
            "schema_version": self.schema_version,
            "unit": self.unit,
            "canvas": asdict(self.canvas),
            "source": asdict(self.source),
            "elements": [self._element_dict(e) for e in self.elements],
            "relations": [self._relation_dict(r) for r in self.relations],
        }
        if self.page_id is not None:
            d["page_id"] = self.page_id
        if self.theme is not None:
            d["theme"] = self.theme
        return d

    @staticmethod
    def _element_dict(e):
        d = asdict(e)
        # 去掉 None 与空 extra，保持 JSON 干净
        out = {}
        for k, v in d.items():
            if v is None:
                continue
            if k == "extra" and not v:
                continue
            out[k] = v
        return out

    @staticmethod
    def _relation_dict(r):
        d = {"type": r.type, "from": r.from_id, "to": r.to_id}
        if r.via is not None:
            d["via"] = r.via
        if r.axis is not None:
            d["axis"] = r.axis
        return d

    def to_json(self, indent=2):
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def save(self, path):
        Path(path).write_text(self.to_json(), encoding="utf-8")
        return Path(path)

    # ---- 反序列化 ----
    @classmethod
    def from_dict(cls, d):
        """从 dict 构造（不做校验，校验在 validator）。

        Raises:
            KeyError / TypeError —— 结构缺失时直接抛，由调用方包成校验错误
        """
        canvas = Canvas(**_filter_keys(d.get("canvas", {}), Canvas))
        source = Source(**_filter_keys(d.get("source", {}), Source))
        elements = []
        for raw in d.get("elements", []) or []:
            raw = dict(raw)
            # 未知字段收进 extra，不丢弃
            known = {f for f in Element.__dataclass_fields__}
            extra = raw.pop("extra", None) or {}
            for k in list(raw.keys()):
                if k not in known:
                    extra[k] = raw.pop(k)
            elements.append(Element(extra=extra, **raw))
        relations = []
        for raw in d.get("relations", []) or []:
            raw = dict(raw)
            # ★ type 必须在 pop from/to 之前取，否则会被漏掉
            rtype = raw.get("type")
            from_id = raw.pop("from", None)
            to_id = raw.pop("to", None)
            relations.append(Relation(type=rtype, from_id=from_id, to_id=to_id,
                                      via=raw.get("via"), axis=raw.get("axis")))
        return cls(
            canvas=canvas, source=source,
            elements=elements, relations=relations,
            theme=d.get("theme"),
            schema_version=d.get("schema_version", SCHEMA_VERSION),
            unit=d.get("unit", UNIT),
            page_id=d.get("page_id"),
        )

    @classmethod
    def load(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _filter_keys(raw, klass):
    """只保留 dataclass 已声明的字段。"""
    known = {f for f in klass.__dataclass_fields__}
    return {k: v for k, v in raw.items() if k in known}


# ===========================================================================
# 构造辅助
# ===========================================================================
def make_canvas(mode="standard_16_9", width_emu=None, height_emu=None,
                src_size=None, fit_mode=None):
    """按模式构造画布。

    Args:
        mode: source_ratio / standard_16_9 / custom
        width_emu / height_emu: custom 模式必填；standard_16_9 忽略
        src_size: (w_px, h_px)，source_ratio 模式必填
        fit_mode: standard_16_9 时可选 stretch / letterbox

    Returns:
        Canvas

    Raises:
        ValueError: 参数缺失
    """
    if mode == "standard_16_9":
        w, h = _th.CANVAS_16_9_EMU
        return Canvas(width_emu=w, height_emu=h, mode=mode, fit_mode=fit_mode)

    if mode == "source_ratio":
        if not src_size:
            raise ValueError("source_ratio 模式必须提供 src_size=(w_px, h_px)")
        # 高度取标准 16:9 的高，宽度按原图比例算 —— 保证整数 EMU
        h = height_emu or _th.CANVAS_16_9_EMU[1]
        w = width_emu or _u.round_emu(src_size[0] * h / src_size[1])
        return Canvas(width_emu=w, height_emu=h, mode=mode)

    if mode == "custom":
        if width_emu is None or height_emu is None:
            raise ValueError("custom 模式必须显式给出 width_emu / height_emu"
                             "（docs/02 §四 模式C：不允许隐式推导）")
        return Canvas(width_emu=width_emu, height_emu=height_emu, mode=mode)

    raise ValueError("非法 canvas.mode %r，可选 %s" % (mode, CANVAS_MODES))


def make_element(eid, etype, bbox_emu, **kwargs):
    """构造元素（便捷入口）。"""
    return Element(id=eid, type=etype, bbox_emu=list(bbox_emu), **kwargs)


def make_relation(rtype, from_id, to_id, **kwargs):
    """构造关系（便捷入口）。"""
    if rtype not in RELATION_TYPES:
        raise ValueError("非法 relation.type %r，可选 %s" % (rtype, RELATION_TYPES))
    return Relation(type=rtype, from_id=from_id, to_id=to_id, **kwargs)


__all__ = [
    "SCHEMA_VERSION", "UNIT",
    "CANVAS_MODES", "FIT_MODES", "DPI_BASES",
    "ELEMENT_TYPES", "LAYOUT_TYPES", "RELATION_TYPES",
    "RELATION_EXTRA_FIELDS", "TEXT_TYPES", "CONTAINER_TYPES",
    "Canvas", "Source", "Element", "Relation", "PageSchema",
    "make_canvas", "make_element", "make_relation",
]
