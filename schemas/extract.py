# -*- coding: utf-8 -*-
"""PPTX → PageSchema 反向提取器（schemas 层）。

★ 用途：阶段2 验收条件「G02 / G03 用 Schema 描述后能重建出结构等价的 PPTX」

为什么需要反向提取
------------------
G02 有 87 个 shape、G03 有 64 个。**手写 Schema 不现实**，而且手写的
Schema 无法证明「Schema 能力真实描述现有页面」——只有从真实 PPTX 提取，
再用提取结果重建并比对，才能验证 Schema 的表达力。

⚠️ 边界
-------
- 本模块是**验证工具**，不是生产链路的一环（生产链路是 vision → Schema）
- 提取的是**结构**（元素 / 坐标 / 层级 / 关系），不是**语义**
  （`layout` 推断是启发式，`relations` 只产出 contains）
- 提取不出：图片内容语义、图标语义、confidence（无法从 PPTX 反推）
  → 这些字段留空或标 1.0，**不伪造**

提取规则
--------
1. 画布：直接读 slide_width / slide_height
2. source：PPTX 无原图信息 → width_px/height_px 用画布 EMU 等比换算，
   ``dpi_basis="not_applicable"``，``path=None``
3. 元素：递归遍历 shape，Group → composite 容器
4. 坐标：整数 EMU 原样保留
5. 文本：取 text_frame.text + 最大字号 + 首 run 的字体名/颜色/粗细
6. 表格：读 table 数据
7. 关系：Group → children 产出 ``contains``
"""

from __future__ import annotations

from pathlib import Path

from schemas import model as _m
from schemas import units as _u


def _rgb_to_hex(color_obj):
    """RGBColor → 'D91820'；取不到返回 None。"""
    try:
        rgb = color_obj.rgb
        return str(rgb).upper()
    except Exception:  # noqa: BLE001
        return None


def extract_schema(pptx_path, page_index=0, image_out_dir=None,
                   logo_source=None, logo_out_dir=None):
    """从 PPTX 提取 PageSchema。

    Args:
        pptx_path: PPTX 路径
        page_index: 页序号（0 起）
        image_out_dir: 图片导出目录。**传了就真把图片导出成 PNG** 并写
            ``image_path``；不传则 ``image_path=None``（不伪造路径）。
            G03 有 17 张图，不导出则重建必然缺元素。
        logo_source: ★ R2-2（2026-12-14）—— 原图路径。传了就按
            ``docs/11 品牌资产规范`` 把识别出的 logo **从原图裁切并转成
            ``type=picture``**，实现「logo 一律贴图，禁止用文字/形状重建」。
        logo_out_dir: logo 裁切输出目录（``logo_source`` 存在时必填）

    Returns:
        PageSchema

    ⚠️ 不伪造原则
    --------------
    ``logo_source`` 缺失或裁切失败时，logo **保持原样**（仍是 rect/text），
    校验器会继续报 ``brand_asset_rebuilt`` WARNING —— 不假装已贴图。

    Raises:
        ImportError: python-pptx 不可用
        IndexError: 页序号越界
    """
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(str(pptx_path))
    if page_index >= len(prs.slides):
        raise IndexError("页序号 %d 越界（共 %d 页）"
                         % (page_index, len(prs.slides)))
    slide = prs.slides[page_index]

    cw, ch = int(prs.slide_width), int(prs.slide_height)

    if image_out_dir is not None:
        from pathlib import Path as _P
        _P(image_out_dir).mkdir(parents=True, exist_ok=True)

    elements = []
    relations = []
    counter = {"n": 0, "img": 0}

    def next_id(prefix):
        counter["n"] += 1
        return "%s_%03d" % (prefix, counter["n"])

    def walk(shapes, parent_id):
        """递归遍历。"""
        for sh in shapes:
            try:
                st = sh.shape_type
            except Exception:  # noqa: BLE001
                continue

            # ---- Group → composite 容器 ----
            if st == MSO_SHAPE_TYPE.GROUP:
                gid = next_id("group")
                try:
                    bbox = [int(sh.left), int(sh.top),
                            int(sh.width), int(sh.height)]
                except Exception:  # noqa: BLE001
                    bbox = [0, 0, 0, 0]
                elements.append(_m.Element(
                    id=gid, type="composite", bbox_emu=bbox,
                    z_index=len(elements), parent_id=parent_id,
                    confidence=1.0, name=sh.name,
                    layout="absolute",
                ))
                child_ids = []
                before = len(elements)
                walk(sh.shapes, gid)
                for e in elements[before:]:
                    if e.parent_id == gid:
                        child_ids.append(e.id)
                        relations.append(_m.Relation(
                            type="contains", from_id=gid, to_id=e.id))
                elements[before - 1].children = child_ids or None
                continue

            e = _shape_to_element(sh, next_id, parent_id, len(elements),
                                  MSO_SHAPE_TYPE, image_out_dir, counter)
            if e is None:
                continue
            elements.append(e)

    walk(slide.shapes, None)

    schema = _m.PageSchema(
        canvas=_m.Canvas(width_emu=cw, height_emu=ch, mode="custom"),
        source=_m.Source(width_px=cw, height_px=ch, dpi=None,
                         dpi_basis="not_applicable", path=None),
        elements=elements,
        relations=relations,
        page_id="p%d" % (page_index + 1),
    )

    # ★ R2-2：logo 转贴图（docs/11 品牌资产规范）
    if logo_source:
        schema = _convert_logos_to_pictures(
            schema, logo_source, logo_out_dir,
            src_size=(cw, ch))

    return schema


def _convert_logos_to_pictures(schema, logo_source, logo_out_dir, src_size):
    """把识别出的 logo 从原图裁切，转成 ``type=picture``。

    ★ R2-2（2026-12-14 · DeepSeek 审查 P1-2）

    背景：老板 2026-12-13 23:31 拍板「logo 不要重建，抠图或贴 PNG」。
    原实现只做到「校验器报 WARNING」，没做到「贴上去」。

    做法
    ----
    1. ``brand.detect_logos(schema)`` 识别候选
    2. 对每个候选：按 docs/11 §四 裁切（外扩 4-8px、分辨率 ≥150px/inch）
    3. 裁切成功 → 移除候选包含的原元素，新增一个 picture 元素
    4. 裁切失败 → **保持原样**，不伪造

    ⚠️ z_index 取被合并元素的**最大值** —— 保证新 picture 与其他元素的
       遮挡关系不变。
    ⚠️ 关系（relations）里引用被移除元素的，一并清掉 —— 否则校验器
       会报「关系指向不存在的元素」。

    Returns:
        PageSchema（原地修改后返回）
    """
    try:
        from . import brand as _brand
    except ImportError:
        return schema

    # ★ src_size 必须是**原图真实像素尺寸**，不是画布 EMU ——
    #   实测传错会让 PIL 算出天文数字坐标并抛 DecompressionBombError。
    #   从原图实际读，不假设（提取器无法从 PPTX 反推原图尺寸）。
    try:
        from PIL import Image
        with Image.open(str(logo_source)) as _im:
            src_size = tuple(_im.size)
    except Exception:  # noqa: BLE001
        return schema

    try:
        cands = _brand.detect_logos(schema)
    except Exception:  # noqa: BLE001
        return schema
    if not cands:
        return schema

    canvas = (schema.canvas.width_emu, schema.canvas.height_emu)
    converted = []

    for i, c in enumerate(cands):
        out_dir = Path(logo_out_dir) if logo_out_dir else None
        if out_dir is None:
            break
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / ("logo_%02d.png" % (i + 1))

        r = _brand.crop_logo(logo_source, c.bbox_emu, src_size, canvas,
                             out_path)
        if not r.get("ok") or not r.get("path"):
            continue

        # 被合并的元素
        merged_ids = set(c.element_ids)
        merged = [e for e in schema.elements if e.id in merged_ids]
        if not merged:
            continue
        z_max = max(e.z_index for e in merged)

        # 新 picture 元素
        # ★ bbox 按**实际裁切范围**换算（crop_px → EMU），不用固定 padding 估 ——
        #   自动裁边后裁切范围是动态的（图形边界 + CROP_PADDING_PX 留白）。
        #   早先按固定 padding 算 bbox，导致比例偏差 6.8% > 5% 阈值，
        #   校验器报 aspect_distorted。
        cx0, cy0, cx1, cy1 = r.get("crop_px") or [0, 0, 0, 0]
        if cx1 > cx0 and cy1 > cy0 and src_size[0] and src_size[1]:
            kx = canvas[0] / src_size[0]
            ky = canvas[1] / src_size[1]
            bbox = [int(round(cx0 * kx)), int(round(cy0 * ky)),
                    int(round((cx1 - cx0) * kx)), int(round((cy1 - cy0) * ky))]
        else:
            bbox = [int(v) for v in c.bbox_emu]

        pid = "logo_%02d" % (i + 1)
        pic = _m.Element(
            id=pid, type="picture",
            bbox_emu=bbox,
            z_index=z_max, parent_id=merged[0].parent_id,
            confidence=1.0,
            name="Logo_%02d" % (i + 1),
            image_path=str(r["path"]),
            role="logo",
            logo_source=str(logo_source),
        )
        schema.elements = [e for e in schema.elements
                           if e.id not in merged_ids] + [pic]

        # 清掉指向被移除元素的关系
        schema.relations = [
            rel for rel in schema.relations
            if rel.from_id not in merged_ids
            and not (isinstance(rel.to_id, str) and rel.to_id in merged_ids)
            and not (isinstance(rel.to_id, list)
                     and any(t in merged_ids for t in rel.to_id))
        ]

        # 父容器的 children 列表也要替换
        for e in schema.elements:
            if e.children and any(cid in merged_ids for cid in e.children):
                e.children = [cid for cid in e.children
                              if cid not in merged_ids] + [pid]

        converted.append({"id": pid, "from": sorted(merged_ids),
                          "path": str(r["path"]),
                          "dpi": r.get("dpi_estimate"),
                          "warnings": r.get("warnings", [])})

    # ⚠️ 转换记录不挂 schema —— PageSchema 无 extra 字段，不擅自扩。
    #    调用方通过元素的 role="logo" + logo_source 识别已转换的 logo。
    return schema


def _shape_to_element(sh, next_id, parent_id, z, MSO_SHAPE_TYPE,
                      image_out_dir=None, counter=None):
    """单个 shape → Element。"""
    try:
        bbox = [int(sh.left), int(sh.top), int(sh.width), int(sh.height)]
    except Exception:  # noqa: BLE001
        return None
    # ★ 直线允许零高/零宽（水平线 h=0、垂直线 w=0），其他类型必须正尺寸
    try:
        st0 = sh.shape_type
    except Exception:  # noqa: BLE001
        st0 = None
    if st0 == MSO_SHAPE_TYPE.LINE:
        if bbox[2] < 0 or bbox[3] < 0:
            return None
    elif bbox[2] <= 0 or bbox[3] <= 0:
        return None

    name = None
    try:
        name = sh.name
    except Exception:  # noqa: BLE001
        pass

    try:
        st = sh.shape_type
    except Exception:  # noqa: BLE001
        st = None

    # ---- 表格 ----
    if st == MSO_SHAPE_TYPE.TABLE:
        data = []
        try:
            for row in sh.table.rows:
                data.append([c.text for c in row.cells])
        except Exception:  # noqa: BLE001
            data = [[""]]
        # ★ 提取表头/正文样式（阶段2 补：G03 表头是蓝 1A5B8C，
        #   组件默认深红 9B0A10，不携带则重建必然变色）
        tstyle = _extract_table_style(sh)
        col_widths = None
        try:
            col_widths = [int(c.width) for c in sh.table.columns]
        except Exception:  # noqa: BLE001
            pass
        row_heights = None
        try:
            row_heights = [int(r.height) for r in sh.table.rows]
        except Exception:  # noqa: BLE001
            pass
        return _m.Element(
            id=next_id("table"), type="table", bbox_emu=bbox, z_index=z,
            parent_id=parent_id, confidence=1.0, name=name,
            table_data=data or [[""]],
            table_style=tstyle,
            table_col_widths_emu=col_widths,
            table_row_heights_emu=row_heights,
        )

    # ---- 图片 ----
    if st == MSO_SHAPE_TYPE.PICTURE:
        img_path = None
        if image_out_dir is not None:
            img_path = _dump_picture(sh, image_out_dir, counter, name)
        return _m.Element(
            id=next_id("picture"), type="picture", bbox_emu=bbox, z_index=z,
            parent_id=parent_id, confidence=1.0, name=name,
            image_path=img_path,      # ★ 不导出则留空，绝不伪造路径
        )

    # ---- 文本 ----
    text = ""
    font_pt = None
    font_color = None
    bold = None
    font_name = None
    rich_runs = None       # ★ B-0a：run 级样式
    margin_emu = None      # ★ B-0a 延伸：文本框排版属性
    line_spacing = None
    vertical_anchor = None
    try:
        if hasattr(sh, "has_text_frame") and sh.has_text_frame:
            tf = sh.text_frame
            text = tf.text or ""
            # ★ B-0a 延伸：采集排版属性（原件实测 margin=0 / ls=1.18，
            #   组件默认 0.04in / 1.20，窄框会因此折行）
            margin_emu = {
                "left": int(tf.margin_left or 0),
                "right": int(tf.margin_right or 0),
                "top": int(tf.margin_top or 0),
                "bottom": int(tf.margin_bottom or 0),
            }
            try:
                ls = tf.paragraphs[0].line_spacing
                if isinstance(ls, (int, float)):
                    line_spacing = float(ls)
            except Exception:  # noqa: BLE001
                pass
            try:
                from pptx.enum.text import MSO_ANCHOR
                an = tf.vertical_anchor
                if an == MSO_ANCHOR.TOP:
                    vertical_anchor = "top"
                elif an == MSO_ANCHOR.MIDDLE:
                    vertical_anchor = "middle"
                elif an == MSO_ANCHOR.BOTTOM:
                    vertical_anchor = "bottom"
            except Exception:  # noqa: BLE001
                pass
            sizes = []
            runs = []
            for para in tf.paragraphs:
                for run in para.runs:
                    try:
                        sz = run.font.size.pt if run.font.size is not None else None
                    except Exception:  # noqa: BLE001
                        sz = None
                    if sz is not None:
                        sizes.append(sz)
                    rc = _rgb_to_hex(run.font.color)
                    rb = None
                    try:
                        rb = bool(run.font.bold)
                    except Exception:  # noqa: BLE001
                        pass
                    rn = None
                    try:
                        rn = run.font.name
                    except Exception:  # noqa: BLE001
                        pass
                    if font_color is None:
                        font_color = rc
                    if bold is None:
                        bold = rb
                    if font_name is None:
                        font_name = rn
                    runs.append({
                        "text": run.text or "",
                        "size_pt": sz,
                        "bold": rb,
                        "color": rc,
                        "font_name": rn,
                    })
            if sizes:
                font_pt = max(sizes)
            # ★ B-0a（复审 P1-N）：多字号时保留 run 级样式
            #   只有 1 档字号时不存 rich_runs（避免冗余，走单字号路径）
            if len(set(sizes)) > 1 and runs:
                rich_runs = runs
    except Exception:  # noqa: BLE001
        pass

    # ---- 形状类型与样式（★ 返工 R1-2：必须先算，不能被文本分支吞掉）----
    # DeepSeek 审查 P1-1：原实现文本分支直接 return，导致「带文字的色块」
    # （中文 PPT 最常见的标题条/色带）丢 fill/line/形状类型。
    # 实测 G02 有 5 处：红横幅 D91820 ×1 + 蓝条 1A5B8C ×4，
    # 白字贴白底后文字在渲染图上完全隐形。
    etype = "rect"
    if st == MSO_SHAPE_TYPE.AUTO_SHAPE:
        try:
            from pptx.enum.shapes import MSO_SHAPE
            if sh.auto_shape_type == MSO_SHAPE.OVAL:
                etype = "circle"
            elif sh.auto_shape_type in (MSO_SHAPE.ROUNDED_RECTANGLE,):
                etype = "round_rect"
            elif sh.auto_shape_type in (MSO_SHAPE.RIGHT_ARROW,
                                        MSO_SHAPE.LEFT_ARROW,
                                        MSO_SHAPE.UP_ARROW,
                                        MSO_SHAPE.DOWN_ARROW):
                etype = "arrow"
        except Exception:  # noqa: BLE001
            pass
    elif st == MSO_SHAPE_TYPE.LINE:
        etype = "line"

    fill = None
    try:
        if sh.fill.type == 1:
            fill = _rgb_to_hex(sh.fill.fore_color)
    except Exception:  # noqa: BLE001
        pass
    line = None
    try:
        line = _rgb_to_hex(sh.line.color)
    except Exception:  # noqa: BLE001
        pass
    line_w = None
    try:
        if sh.line.width is not None:
            line_w = sh.line.width.pt
    except Exception:  # noqa: BLE001
        pass

    # ---- 文本（可能与形状并存）----
    if text.strip():
        content_box = _compute_content_bbox(
            text, bbox, font_pt or 12, font_name,
            _text_align(sh), _text_margins(sh))
        # ★ 纯文本框（无填充无边框）→ text；色块带文字 → 保留形状类型
        is_plain_textbox = (st == MSO_SHAPE_TYPE.TEXT_BOX
                            or (fill is None and line is None))
        if is_plain_textbox:
            return _m.Element(
                id=next_id("text"), type="text", bbox_emu=bbox, z_index=z,
                parent_id=parent_id, confidence=1.0, name=name,
                content=text, font_size_pt=(int(font_pt) if font_pt else 12),
                font_color=font_color, bold=bold,
                content_bbox_emu=content_box,
                rich_runs=rich_runs,
                margin_emu=margin_emu, line_spacing=line_spacing,
                vertical_anchor=vertical_anchor,
            )
        # ★ 色块 + 文字：形状属性与文字属性合并输出
        return _m.Element(
            id=next_id(etype), type=etype, bbox_emu=bbox, z_index=z,
            parent_id=parent_id, confidence=1.0, name=name,
            fill=fill, line=line, line_width_pt=line_w,
            content=text, font_size_pt=(int(font_pt) if font_pt else 12),
            font_color=font_color, bold=bold,
            content_bbox_emu=content_box,
            rich_runs=rich_runs,
            margin_emu=margin_emu, line_spacing=line_spacing,
            vertical_anchor=vertical_anchor,
        )

    # ---- 形状（无文字）----
    return _m.Element(
        id=next_id(etype), type=etype, bbox_emu=bbox, z_index=z,
        parent_id=parent_id, confidence=1.0, name=name,
        fill=fill, line=line,
    )


def _extract_table_style(sh):
    """从表格提取样式（对齐 ``ppt_styles.render_native_table`` 的 style 契约）。

    提取项：
      - ``primary_dark``  表头底色
      - ``primary_light`` 边框色（取首条边框，取不到则不设）
      - ``head_font_size`` / ``body_font_size``
      - ``head_text_color`` / ``body_text_color``

    取不到的项目**不填**（让组件走默认），不伪造。

    Returns:
        dict 或 None
    """
    style = {}
    try:
        t = sh.table
        if len(t.rows) == 0 or len(t.columns) == 0:
            return None

        # 表头（第 0 行第 0 格）
        head = t.cell(0, 0)
        try:
            if head.fill.type == 1:
                style["primary_dark"] = _rgb_to_hex(head.fill.fore_color)
        except Exception:  # noqa: BLE001
            pass

        # 表头字号 / 字色
        try:
            for para in head.text_frame.paragraphs:
                for run in para.runs:
                    if run.font.size is not None:
                        style["head_font_size"] = run.font.size.pt
                    c = _rgb_to_hex(run.font.color)
                    if c:
                        style["head_text_color"] = c
                    break
                break
        except Exception:  # noqa: BLE001
            pass

        # 正文（最后一行，取有文字的格）
        try:
            body = t.cell(len(t.rows) - 1, 0)
            for para in body.text_frame.paragraphs:
                for run in para.runs:
                    if run.font.size is not None:
                        style["body_font_size"] = run.font.size.pt
                    c = _rgb_to_hex(run.font.color)
                    if c:
                        style["body_text_color"] = c
                    break
                break
        except Exception:  # noqa: BLE001
            pass

        # 边框色（从 XML 找 a:ln 的 solidFill）
        try:
            from pptx.oxml.ns import qn
            tcPr = head._tc.find(qn("a:tcPr"))
            if tcPr is not None:
                ln = tcPr.find(qn("a:lnL"))
                if ln is not None:
                    fill = ln.find(qn("a:solidFill"))
                    if fill is not None:
                        clr = fill.find(qn("a:srgbClr"))
                        if clr is not None and clr.get("val"):
                            style["primary_light"] = clr.get("val").upper()
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        return None

    return style or None


def _text_align(sh):
    """取文本框首段对齐方式（left / center / right / justify）。"""
    try:
        from pptx.enum.text import PP_ALIGN
        al = sh.text_frame.paragraphs[0].alignment
        if al == PP_ALIGN.CENTER:
            return "center"
        if al == PP_ALIGN.RIGHT:
            return "right"
        if al == PP_ALIGN.JUSTIFY:
            return "justify"
    except Exception:  # noqa: BLE001
        pass
    return "left"


def _text_margins(sh):
    """取文本框四边内边距（EMU）。取不到按 0。"""
    try:
        tf = sh.text_frame
        return (int(tf.margin_left or 0), int(tf.margin_right or 0),
                int(tf.margin_top or 0), int(tf.margin_bottom or 0))
    except Exception:  # noqa: BLE001
        return (0, 0, 0, 0)


def _compute_content_bbox(text, bbox, font_pt, font_name, align, margins):
    """算文字**实际占位区**（扣掉留白），供重叠判定用。

    ★ 返工 R1-1（2026-12-13 · DeepSeek 审查 P1-3）
    ----------------------------------------------
    根因：文本框 bbox 通常比实际文字大（含留白 / 居中对齐 / 上下留白），
    直接用 bbox 判重叠会误报。实测 G02 的「数值标签 vs 蓝条」视觉上不重叠，
    但两者 bbox 相交 0.036 in。

    算法
    ----
    1. 用 ``core.textmeasure`` 真实测量文字宽高（测不了则回退 bbox）
    2. 横向：按 align 在可用宽度内定位（left 靠左 / center 居中 / right 靠右）
    3. 纵向：单行文字按行高居中（不超框）
    4. 宽度取「实际文字宽」与「可用宽」的较小值

    Returns:
        [x, y, w, h] 整数 EMU，或 None（测量不可用）
    """
    try:
        from core import textmeasure as _tm
    except ImportError:
        return None

    x, y, w, h = bbox
    ml, mr, mt, mb = margins
    avail_w = w - ml - mr
    avail_h = h - mt - mb
    if avail_w <= 0 or avail_h <= 0:
        return None

    m = _tm.wrap_text(text, avail_w, font_pt, font_name or "Microsoft YaHei")
    if not m.measurable or m.fallback_used:
        # 测量不可用 / 字体回退 → 不猜，回退 bbox
        return None

    # 实际文字宽（不超可用宽）
    text_w = min(m.width_emu, avail_w)
    # 实际文字高（行数 × 行高，不超可用高）
    text_h = min(m.block_height_emu, avail_h)

    if align == "center":
        cx = x + ml + (avail_w - text_w) // 2
    elif align == "right":
        cx = x + ml + (avail_w - text_w)
    else:
        cx = x + ml

    # 纵向居中（贴近 LibreOffice 默认 anchor=middle 的观感）
    cy = y + mt + max(0, (avail_h - text_h) // 2)

    return [int(cx), int(cy), int(text_w), int(text_h)]


def _dump_picture(sh, out_dir, counter, name):
    """把 PICTURE 的图片导出成 PNG，返回路径。

    Returns:
        str 路径 或 None（导出失败）
    """
    try:
        img = sh.image
        blob = img.blob
        ext = (img.ext or "png").lower()
        if ext not in ("png", "jpg", "jpeg", "gif", "bmp", "tiff"):
            ext = "png"
    except Exception:  # noqa: BLE001
        return None

    counter["img"] = counter.get("img", 0) + 1
    safe = "".join(c if (c.isalnum() or c in "-_") else "_"
                   for c in (name or "pic"))[:40]
    fname = "img_%03d_%s.%s" % (counter["img"], safe, ext)
    from pathlib import Path as _P
    path = _P(out_dir) / fname
    try:
        path.write_bytes(blob)
    except Exception:  # noqa: BLE001
        return None
    return str(path)


# ===========================================================================
# 结构等价比对
# ===========================================================================
def compare_structure(pptx_a, pptx_b, page_index=0):
    """比对两个 **PPTX 文件**的结构等价性。

    ★ 返工 R1-3（2026-12-13 · DeepSeek 审查 P1-2）
    ----------------------------------------------
    原实现 ``compare_structure(schema_a, schema_b)`` 只接收两个 Schema 对象，
    **从不读取原始 PPTX** —— 测试里传的是「同一份 Schema 渲染后再提取」，
    属**闭环自我比对**，永远成立。

    实测证据：把同一份 G02 Schema 传两次 → ``equivalent = True``。
    而真实比对（PPTX vs PPTX）发现类型分布 `TB52+AS34 → TB57+AS29`。

    本函数改为**直接读两个 PPTX 文件**，用 python-pptx 独立统计。

    比什么
    ------
      - 画布尺寸
      - 递归 shape 总数
      - **逐类型计数**（MSO_SHAPE_TYPE 分布）
      - 文本形状数与文本集合
      - **填充色分布**（P1-1 的丢填充问题能被抓到）
      - 最大层级深度

    不比什么
    --------
      - 视觉质量（阶段5 的事）
      - 坐标逐个配对（渲染可能有 ≤1 EMU 取整差）

    Args:
        pptx_a, pptx_b: PPTX 文件路径
        page_index: 页序号（0 起）

    Returns:
        dict —— {
            "equivalent": bool,
            "checks": [{"name","a","b","ok"}],
            "detail": {...}
        }

    Raises:
        FileNotFoundError / ImportError
    """
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def stats(path):
        prs = Presentation(str(path))
        if page_index >= len(prs.slides):
            raise IndexError("页序号 %d 越界（%s 共 %d 页）"
                             % (page_index, path, len(prs.slides)))
        slide = prs.slides[page_index]

        type_counter = {}
        texts = []
        fills = {}
        depth = 0

        def walk(shapes, d):
            nonlocal depth
            depth = max(depth, d)
            for sh in shapes:
                try:
                    st = str(sh.shape_type).split()[0]
                except Exception:  # noqa: BLE001
                    st = "UNKNOWN"
                type_counter[st] = type_counter.get(st, 0) + 1

                # 文本
                try:
                    if hasattr(sh, "has_text_frame") and sh.has_text_frame:
                        t = (sh.text_frame.text or "").strip()
                        if t:
                            texts.append(t)
                except Exception:  # noqa: BLE001
                    pass

                # 填充色
                try:
                    if sh.fill.type == 1:
                        c = str(sh.fill.fore_color.rgb).upper()
                        fills[c] = fills.get(c, 0) + 1
                except Exception:  # noqa: BLE001
                    pass

                try:
                    if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                        walk(sh.shapes, d + 1)
                except Exception:  # noqa: BLE001
                    pass

        walk(slide.shapes, 0)
        return {
            "canvas": (int(prs.slide_width), int(prs.slide_height)),
            "total": sum(type_counter.values()),
            "types": type_counter,
            "texts": texts,
            "fills": fills,
            "depth": depth,
        }

    sa, sb = stats(pptx_a), stats(pptx_b)
    checks = []

    def add(name, a, b):
        checks.append({"name": name, "a": a, "b": b, "ok": a == b})

    add("画布宽 EMU", sa["canvas"][0], sb["canvas"][0])
    add("画布高 EMU", sa["canvas"][1], sb["canvas"][1])
    add("递归 shape 总数", sa["total"], sb["total"])
    add("文本形状数（有内容）", len(sa["texts"]), len(sb["texts"]))
    add("文本集合一致", sorted(sa["texts"]) == sorted(sb["texts"]), True)
    add("最大层级深度", sa["depth"], sb["depth"])

    # ★ 逐类型计数（P1-2 的核心：原实现漏了这项）
    for t in sorted(set(sa["types"]) | set(sb["types"])):
        add("shape_type=%s 数量" % t,
            sa["types"].get(t, 0), sb["types"].get(t, 0))

    # ★ 填充色分布（P1-1 的丢填充问题能被抓到）
    for c in sorted(set(sa["fills"]) | set(sb["fills"])):
        add("填充色 #%s 数量" % c, sa["fills"].get(c, 0), sb["fills"].get(c, 0))

    return {
        "equivalent": all(c["ok"] for c in checks),
        "checks": checks,
        "detail": {
            "types_a": sa["types"], "types_b": sb["types"],
            "fills_a": sa["fills"], "fills_b": sb["fills"],
            "total_a": sa["total"], "total_b": sb["total"],
        },
    }


__all__ = ["extract_schema", "compare_structure"]
