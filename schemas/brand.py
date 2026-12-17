# -*- coding: utf-8 -*-
"""品牌资产（Logo）识别与裁切。

★ 依据 ``docs/11_品牌资产与Logo处理规范.md``（老板 2026-12-13 23:31 拍板）

核心规则
--------
**Logo / 品牌标识一律作为图片嵌入（``type=picture``），禁止用文字或形状重建。**

理由（规范原文）：
1. 品牌字体是定制的，用系统字体重建**必定走样**
2. Logo 是品牌资产，**错一个字/一个比例都是对外事故**
3. 重建省不了多少工作量，却引入不可控风险

本模块职责
----------
1. **识别**：哪些元素算 logo（规范 §三 三条规则）
2. **裁切**：从原图按坐标裁切（规范 §四 三条硬参数）
3. **校验**：品牌资产相关检查（规范 §五 四条规则）

⚠️ 与 vision 的边界
-------------------
本模块**不做 OCR / 语义识别**，只按规范 §三 的**几何与命名规则**判定。
真正的「这是不是 logo」语义判断属 vision 层（开发包 B/C）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from schemas import units as _u

# ===========================================================================
# 规范 §三 识别规则常量
# ===========================================================================
# 规则 1：shape.name 命中即算 logo
LOGO_NAME_KEYWORDS = ("logo", "brand", "标识", "徽标", "商标")

# 规则 2：位于页面四角 + 宽高比区间 + 高度占比
LOGO_CORNER_ZONE = 0.25          # 距边缘 25% 画布内算「角区」
LOGO_ASPECT_MIN = 1.2
LOGO_ASPECT_MAX = 6.0
LOGO_MAX_HEIGHT_RATIO = 0.12     # 高度 < 页面 12%

# 规则 3：紧凑组合（2~4 个 shape）
LOGO_GROUP_MIN = 2
LOGO_GROUP_MAX = 4

# ===========================================================================
# 规范 §四 裁切硬参数（实测得出）
# ===========================================================================
CROP_PADDING_PX = 6              # 外扩 4~8 px，取中值 6
# ★ R2-2：自动裁边前的大幅外扩量 ——
#   实测 G02 的 M 标志比 shape bbox 左边界还左 34px，6px padding 补不上。
AUTO_TRIM_MARGIN_PX = 48
CROP_MIN_DPI = 150               # 目标宽度 ≥ 150 px/inch
ASPECT_TOLERANCE = 0.05          # 宽高比偏差 > 5% 判变形

# ===========================================================================
# 规范 §五 品牌名关键词（疑似重建 logo 检测）
# ===========================================================================
# ★ R2-2：规则 4 的文本长度上限 —— 真 logo 中英文合计不超过十几个字，
#   超过 24 字基本是正文/页脚（含品牌名的数据来源说明等）
BRAND_TEXT_MAX_LEN = 24

BRAND_NAMES = ("中国移动", "中国联通", "中国电信", "China Mobile",
               "China unicom", "China Telecom")


@dataclass
class LogoCandidate:
    """识别出的 logo 候选。

    Attributes:
        element_ids: 组成 logo 的元素 id（可能是 1 个或多个）
        reason: 命中哪条规则（name / corner / group）
        bbox_emu: 整体包围盒
        detail: 判定依据明细
    """
    element_ids: list
    reason: str
    bbox_emu: list
    detail: dict = field(default_factory=dict)

    def render(self):
        return ("logo 候选 %s（%s）：bbox=%s %s"
                % (self.element_ids, self.reason, self.bbox_emu, self.detail))


# ===========================================================================
# 识别
# ===========================================================================
def is_logo_by_name(name):
    """规则 1：shape.name 含品牌关键词。"""
    if not name:
        return False
    low = str(name).lower()
    return any(k in low for k in LOGO_NAME_KEYWORDS)


def is_logo_by_position(bbox_emu, canvas_emu):
    """规则 2：位于四角 + 宽高比区间 + 高度占比。

    Args:
        bbox_emu: [x, y, w, h]
        canvas_emu: (w, h)

    Returns:
        (bool, dict) —— 是否命中 + 判定明细
    """
    x, y, w, h = bbox_emu
    cw, ch = canvas_emu
    if w <= 0 or h <= 0 or cw <= 0 or ch <= 0:
        return False, {}

    aspect = w / h
    height_ratio = h / ch

    # 四个角区
    zone_w = cw * LOGO_CORNER_ZONE
    zone_h = ch * LOGO_CORNER_ZONE
    in_corner = (
        (x < zone_w or x + w > cw - zone_w)      # 贴左或贴右
        and (y < zone_h or y + h > ch - zone_h)  # 贴上或贴下
    )

    detail = {
        "aspect": round(aspect, 3),
        "height_ratio": round(height_ratio, 4),
        "in_corner": in_corner,
        "aspect_ok": LOGO_ASPECT_MIN <= aspect <= LOGO_ASPECT_MAX,
        "height_ok": height_ratio < LOGO_MAX_HEIGHT_RATIO,
    }
    ok = (in_corner
          and detail["aspect_ok"]
          and detail["height_ok"])
    return ok, detail


def detect_logos(schema):
    """在 PageSchema 里识别 logo 候选。

    按规范 §三 三条规则判定。

    Args:
        schema: PageSchema

    Returns:
        list[LogoCandidate]
    """
    canvas = (schema.canvas.width_emu, schema.canvas.height_emu)
    out = []
    seen = set()

    for e in schema.elements:
        if e.id in seen:
            continue
        # ---- 规则 1：名字命中 ----
        if is_logo_by_name(e.name):
            seen.add(e.id)
            out.append(LogoCandidate(
                element_ids=[e.id], reason="name",
                bbox_emu=list(e.bbox_emu),
                detail={"name": e.name, "type": e.type}))
            continue

        # ---- 规则 2：四角 + 比例 + 高度 ----
        # ⚠️ 实施修正（2026-12-13）：规范 §三 规则 2 字面未限定元素类型，
        #   实测按字面实现会**大量误报** —— G02 左下/右下角的 6 个普通页脚文字
        #   （text_031/034/080/082/083/085）全部满足几何条件但不是 logo。
        #   「角上的纯文字」大概率是页脚/注释，判成 logo 会让 §五 校验满屏误报。
        #
        #   修正：规则 2 **只对 picture 生效**。文字类由 §五 规则 4 覆盖
        #   （content 含品牌名但类型不是 picture → WARNING 疑似重建 logo）。
        #   这是对规范字面的收紧，不是放宽 —— 收紧只会少报，不会漏掉真 logo
        #   （真 logo 要么是图片，要么用形状拼且 name 命中规则 1）。
        if e.type != "picture":
            continue
        ok, detail = is_logo_by_position(e.bbox_emu, canvas)
        if ok:
            seen.add(e.id)
            out.append(LogoCandidate(
                element_ids=[e.id], reason="corner",
                bbox_emu=list(e.bbox_emu), detail=detail))

    # ---- 规则 3：紧凑组合（2~4 个 shape 贴角）----
    # ★ R2-2 修正（2026-12-14）：name 命中的独立候选若与当前候选**包围盒真重叠**，
    #   必须并入 —— 否则一个 logo 会被拆成两个候选。
    #   实测 G02：Logo_Box（白底框）+ text_005（'M'）+ text_006（中国移动中英文）
    #   + Logo_Mark（蓝圆，与 text_005 bbox 完全相同）。
    #   Logo_Mark 自身 name 命中规则 1 → 提前进 seen → 规则 3 跳过它
    #   → 拆成 logo_01 / logo_02 两个候选，各自裁切。
    for c in out:
        if c.reason != "name":
            continue
        # 找与该 logo 相邻的小 shape（同一角区内）
        x, y, w, h = c.bbox_emu
        near = []
        for e in schema.elements:
            if e.id == c.element_ids[0]:
                continue
            ex, ey, ew, eh = e.bbox_emu
            # ★ 是否已作为独立候选（name 命中）
            own_cand = next((o for o in out
                             if o is not c and e.id in o.element_ids), None)
            if own_cand is not None:
                # 只在**包围盒真重叠**时并入（不是紧邻）——
                # 避免把两个真 logo 合并
                ix0 = max(x, ex)
                iy0 = max(y, ey)
                ix1 = min(x + w, ex + ew)
                iy1 = min(y + h, ey + eh)
                if (ix1 - ix0) <= 0 or (iy1 - iy0) <= 0:
                    continue                      # 不重叠 → 保持独立候选
                if (ew * eh) > (w * h) * 2:
                    continue
                near.append(e)
                continue
            if e.id in seen:
                continue
            # 包围盒相交或紧邻（间距 < logo 高度）
            gap = max(h, 1)
            if (ex < x + w + gap and ex + ew > x - gap
                    and ey < y + h + gap and ey + eh > y - gap):
                if (ew * eh) <= (w * h) * 2:      # 不能比 logo 本身大太多
                    near.append(e)
        if LOGO_GROUP_MIN <= len(near) + 1 <= LOGO_GROUP_MAX:
            for e in near:
                seen.add(e.id)
                # 从它自己的独立候选里摘掉
                for o in out:
                    if o is not c and e.id in o.element_ids:
                        o.element_ids = [i for i in o.element_ids if i != e.id]
            out[:] = [o for o in out if o.element_ids]   # 清掉空候选
            c.element_ids.extend(e.id for e in near)
            c.detail["group_members"] = [e.id for e in near]
            # 合并后重算包围盒
            xs = [schema.element_by_id(i).bbox_emu for i in c.element_ids
                  if schema.element_by_id(i)]
            if xs:
                x0 = min(b[0] for b in xs)
                y0 = min(b[1] for b in xs)
                x1 = max(b[0] + b[2] for b in xs)
                y1 = max(b[1] + b[3] for b in xs)
                c.bbox_emu = [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]

    return out


# ===========================================================================
# 裁切
# ===========================================================================
def bbox_emu_to_px(bbox_emu, src_size, canvas_emu):
    """Schema 的 EMU bbox → 原图像素坐标。

    依据 docs/11 §四 的换算：
    ``kx = canvas_w / src_w``，``px = emu / kx``

    Args:
        bbox_emu: [x, y, w, h] EMU
        src_size: (w_px, h_px) 原图尺寸
        canvas_emu: (w_emu, h_emu) 画布尺寸

    Returns:
        [x0, y0, x1, y1] 像素坐标（整数，已外扩 padding）
    """
    kx = canvas_emu[0] / src_size[0]
    ky = canvas_emu[1] / src_size[1]
    x, y, w, h = bbox_emu
    x0 = int(x / kx) - CROP_PADDING_PX
    y0 = int(y / ky) - CROP_PADDING_PX
    x1 = int((x + w) / kx) + CROP_PADDING_PX
    y1 = int((y + h) / ky) + CROP_PADDING_PX
    # 夹到图内
    x0 = max(0, x0)
    y0 = max(0, y0)
    x1 = min(src_size[0], x1)
    y1 = min(src_size[1], y1)
    return [x0, y0, x1, y1]


def _expand_to_graphic(img, bbox_px, margin, tol=12):
    """找与 bbox 相交的前景连通域，取其并集包围盒 = 图形真实边界。

    ★ R2-2（2026-12-14）

    两次失败的前车之鉴
    --------------------
    1. 「外扩后裁掉纯背景边」—— 外扩 48px 会抓到 logo 之外的无关内容
       （G02 上方蓝色横条、下方「限量/提价」文字），四角背景色不一致 → 失效。
    2. 「从 bbox 边界向外逐列扩展」—— **bbox 左边界 1331 已经落在 M 标志
       内部**（标志左边缘在 1304），第一列就判非背景 → 向左扩 0px。
       根因：原 PPTX 的 Logo_Box 形状比 logo 图形窄，图形伸在框外。

    本做法
    ------
    在外扩区域内二值化 → flood fill 找连通域 → **只保留与 bbox 相交的
    连通域** → 取并集包围盒。bbox 外的无关内容因为不与 bbox 相交被排除。

    Args:
        img: PIL Image
        bbox_px: [x0, y0, x1, y1] 原始 bbox 像素范围
        margin: 最大外扩像素
        tol: 通道差容差

    Returns:
        [gx0, gy0, gx1, gy1] 图形真实边界（像素）
    """
    try:
        import numpy as np
    except ImportError:
        return [int(v) for v in bbox_px]

    arr = np.asarray(img.convert("RGB"), dtype=int)
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in bbox_px]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return [x0, y0, x1, y1]

    # 背景色：bbox 内部四角（bbox 内一定是 logo 区域）
    inner = arr[y0:y1, x0:x1]
    ih, iw = inner.shape[:2]
    corners = np.array([inner[0, 0], inner[0, iw - 1],
                        inner[ih - 1, 0], inner[ih - 1, iw - 1]])
    bg = np.median(corners, axis=0)

    # 外扩区域
    mx0 = max(0, x0 - margin)
    my0 = max(0, y0 - margin)
    mx1 = min(W, x1 + margin)
    my1 = min(H, y1 + margin)
    region = arr[my0:my1, mx0:mx1]
    fg = (np.abs(region - bg).max(axis=2) > tol)   # 前景掩码
    rh, rw = fg.shape

    # flood fill 找连通域（8 邻域）
    labels = np.zeros((rh, rw), dtype=np.int32)
    cur = 0
    boxes = []
    for sy in range(rh):
        for sx in range(rw):
            if not fg[sy, sx] or labels[sy, sx]:
                continue
            cur += 1
            stack = [(sy, sx)]
            labels[sy, sx] = cur
            bx0 = bx1 = sx
            by0 = by1 = sy
            while stack:
                cy, cx = stack.pop()
                bx0, bx1 = min(bx0, cx), max(bx1, cx)
                by0, by1 = min(by0, cy), max(by1, cy)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < rh and 0 <= nx < rw \
                                and fg[ny, nx] and not labels[ny, nx]:
                            labels[ny, nx] = cur
                            stack.append((ny, nx))
            boxes.append((bx0, by0, bx1 + 1, by1 + 1))

    if not boxes:
        return [x0, y0, x1, y1]

    # bbox 在外扩区域内的相对坐标
    rx0, ry0 = x0 - mx0, y0 - my0
    rx1, ry1 = x1 - mx0, y1 - my0

    # 只保留与 bbox 相交的连通域
    hit = []
    for bx0, by0, bx1, by1 in boxes:
        if bx0 < rx1 and bx1 > rx0 and by0 < ry1 and by1 > ry0:
            hit.append((bx0, by0, bx1, by1))
    if not hit:
        return [x0, y0, x1, y1]

    gx0 = min(b[0] for b in hit) + mx0
    gy0 = min(b[1] for b in hit) + my0
    gx1 = max(b[2] for b in hit) + mx0
    gy1 = max(b[3] for b in hit) + my0
    return [int(gx0), int(gy0), int(gx1), int(gy1)]


def crop_logo(source_path, bbox_emu, src_size, canvas_emu, out_path,
              make_transparent=False, bg_tolerance=18):
    """从原图按 bbox 裁切 logo。

    ★ 规范 §四 三条硬参数
    ---------------------
    1. **外扩 padding 4~8 px**（本实现取 6）—— 实测不外扩会切掉 M 标志左边缘
    2. **分辨率下限 150 px/inch** —— 低于则记 warning（印刷偏软）
    3. **底色处理** —— ``make_transparent=True`` 时把背景转透明

    ⚠️ 规范未覆盖的情况（实测发现，2026-12-13）
    ------------------------------------------
    规范 §四 只写「原图白底 → 扣白/透明化」。但 G02 原图 logo 区域底色是
    **灰蓝渐变**（截图背景），不是纯白 —— 固定白阈值（>245）会失效，
    贴到白底页上会留一圈灰蓝块。

    本实现改为**采样四角像素作为背景色**，按 ``bg_tolerance`` 容差转透明，
    对白底/灰底/纯色底都适用。

    Args:
        source_path: 原图路径
        bbox_emu: logo 的 EMU bbox
        src_size: 原图像素尺寸
        canvas_emu: 画布 EMU 尺寸
        out_path: 输出 PNG 路径
        make_transparent: 是否把背景转透明（目标页底色与原图不同时需要）
        bg_tolerance: 背景色容差（0-255），默认 18

    Returns:
        dict —— {
            "ok": bool, "path": str, "crop_px": [x0,y0,x1,y1],
            "size_px": [w, h], "dpi_estimate": float, "dpi_ok": bool,
            "bg_color": [r,g,b] 采样到的背景色,
            "transparent_px": int 透明化的像素数,
            "warnings": [str]
        }
    """
    result = {"ok": False, "path": None, "warnings": [],
              "bg_color": None, "transparent_px": 0}

    try:
        from PIL import Image
    except ImportError as e:
        result["warnings"].append("Pillow 不可用：%s" % e)
        return result

    try:
        im = Image.open(str(source_path))
    except Exception as e:  # noqa: BLE001
        result["warnings"].append("读原图失败：%s: %s" % (type(e).__name__, e))
        return result

    if im.size != tuple(src_size):
        result["warnings"].append(
            "原图尺寸不符：实际 %s vs 声明 %s"
            % (im.size, tuple(src_size)))

    x0, y0, x1, y1 = bbox_emu_to_px(bbox_emu, src_size, canvas_emu)
    if x1 <= x0 or y1 <= y0:
        result["warnings"].append("裁切区域非法：%s" % [x0, y0, x1, y1])
        return result

    # ★ R2-2 修正（2026-12-14）：先大幅外扩，再自动裁掉纯背景边 ——
    #   根因：原 PPTX 的 Logo_Box 形状**比实际 logo 图形窄**（实测 G02 的
    #   M 标志左边缘在原图 x≈1304px，而所有 shape bbox 左边界是 1338px，
    #   图形有 34px 伸在框外）。6px padding 补不上这个缺口。
    #
    #   做法：外扩 AUTO_TRIM_MARGIN_PX 抓全图形 → 检测并裁掉与背景色一致的
    #   连续边缘 → 再加回 CROP_PADDING_PX 留白。
    #   这样不依赖 shape bbox 是否精确。
    # ★ R2-2：从 bbox 边界向外扩展到图形真实边界（见 _expand_to_graphic 注释）
    gx0, gy0, gx1, gy1 = _expand_to_graphic(
        im, [x0, y0, x1, y1], AUTO_TRIM_MARGIN_PX)
    if [gx0, gy0, gx1, gy1] != [x0, y0, x1, y1]:
        result["warnings"].append(
            "图形边界扩展：bbox x%d-%d y%d-%d → 图形 x%d-%d y%d-%d"
            "（外扩 左%d 右%d 上%d 下%d px）"
            % (x0, x1, y0, y1, gx0, gx1, gy0, gy1,
               x0 - gx0, gx1 - x1, y0 - gy0, gy1 - y1))
    # 加回 CROP_PADDING_PX 留白（从**原图**取，不是拉伸）
    x0 = max(0, gx0 - CROP_PADDING_PX)
    y0 = max(0, gy0 - CROP_PADDING_PX)
    x1 = min(im.size[0], gx1 + CROP_PADDING_PX)
    y1 = min(im.size[1], gy1 + CROP_PADDING_PX)
    crop = im.crop((x0, y0, x1, y1))
    result["graphic_box_px"] = [gx0, gy0, gx1, gy1]
    cw, ch = crop.size

    # 分辨率估算：裁切像素宽 / 显示英寸宽
    disp_w_inch = bbox_emu[2] / _u.EMU_PER_INCH
    dpi = cw / disp_w_inch if disp_w_inch > 0 else 0
    result["dpi_estimate"] = round(dpi, 1)
    result["dpi_ok"] = dpi >= CROP_MIN_DPI
    if not result["dpi_ok"]:
        result["warnings"].append(
            "分辨率 %.0f DPI 低于建议 %d DPI —— 屏幕够用、印刷偏软，"
            "印刷场景应换原始 PNG" % (dpi, CROP_MIN_DPI))

    # ---- 背景转透明 ----
    if make_transparent:
        try:
            crop = crop.convert("RGBA")
            px = crop.load()
            # 采样四角作为背景色（四角最可能是背景而非 logo 主体）
            corners = [(0, 0), (cw - 1, 0), (0, ch - 1), (cw - 1, ch - 1)]
            samples = [px[cx, cy][:3] for cx, cy in corners]
            bg = tuple(int(sum(s[i] for s in samples) / len(samples))
                       for i in range(3))
            result["bg_color"] = list(bg)
            n_tr = 0
            for i in range(cw):
                for j in range(ch):
                    r, g, b, a = px[i, j]
                    if (abs(r - bg[0]) <= bg_tolerance
                            and abs(g - bg[1]) <= bg_tolerance
                            and abs(b - bg[2]) <= bg_tolerance):
                        px[i, j] = (r, g, b, 0)
                        n_tr += 1
            result["transparent_px"] = n_tr
            result["warnings"].append(
                "背景已转透明：采样背景色 RGB%s，容差 %d，"
                "透明化 %d/%d 像素（%.1f%%）"
                % (list(bg), bg_tolerance, n_tr, cw * ch,
                   n_tr / (cw * ch) * 100))
        except Exception as e:  # noqa: BLE001
            result["warnings"].append("透明化失败：%s" % e)

    try:
        crop.save(str(out_path))
    except Exception as e:  # noqa: BLE001
        result["warnings"].append("保存失败：%s: %s" % (type(e).__name__, e))
        return result

    result["ok"] = True
    result["path"] = str(out_path)
    result["crop_px"] = [x0, y0, x1, y1]
    result["size_px"] = [cw, ch]
    result.setdefault("graphic_box_px", [x0, y0, x1, y1])
    return result


# ===========================================================================
# 校验（规范 §五）
# ===========================================================================
def check_brand_assets(schema, logo_candidates=None):
    """品牌资产校验。

    规范 §五 四条规则：

    | 检查 | 判定 |
    |---|---|
    | logo 区域被 text 或 rect 重建 | WARNING（brand_asset_rebuilt） |
    | type=picture 且 image_path 为空 | FAIL（图片缺失） |
    | logo 图片宽高比与原件偏差 > 5% | WARNING（拉伸变形） |
    | content 含品牌名但类型不是 picture | WARNING（疑似重建 logo） |

    Args:
        schema: PageSchema
        logo_candidates: 已识别的 logo（不传则自动识别）

    Returns:
        list[dict] —— 每项 {severity, code, element, message}
    """
    issues = []
    cands = logo_candidates if logo_candidates is not None else detect_logos(schema)
    logo_ids = {eid for c in cands for eid in c.element_ids}

    # 规则 1：logo 区域被 text / rect 重建
    for c in cands:
        for eid in c.element_ids:
            e = schema.element_by_id(eid)
            if e is None:
                continue
            if e.type in ("text", "rich_text", "rect", "round_rect",
                          "circle", "group", "composite"):
                issues.append({
                    "severity": "WARNING",
                    "code": "brand_asset_rebuilt",
                    "element": eid,
                    "message": ("元素 %s 被识别为品牌资产（%s）但类型是 %s —— "
                                "该位置应贴图，logo 禁止用文字或形状重建"
                                % (eid, c.reason, e.type)),
                })

    # 规则 2：picture 无 image_path
    for e in schema.elements:
        if e.type == "picture" and not e.image_path:
            sev = "FAIL" if e.id in logo_ids else "WARNING"
            issues.append({
                "severity": sev,
                "code": "picture_missing_image",
                "element": e.id,
                "message": ("图片元素 %s 缺 image_path%s"
                            % (e.id, "（logo 缺失等于品牌资产丢了）"
                               if e.id in logo_ids else "")),
            })

    # 规则 3：宽高比偏差（拉伸变形）
    for e in schema.elements:
        if e.type != "picture" or not e.image_path:
            continue
        try:
            from PIL import Image
            im = Image.open(e.image_path)
            iw, ih = im.size
        except Exception:  # noqa: BLE001
            continue
        if iw <= 0 or ih <= 0:
            continue
        bx, by, bw, bh = e.bbox_emu
        if bw <= 0 or bh <= 0:
            continue
        src_aspect = iw / ih
        box_aspect = bw / bh
        dev = abs(src_aspect - box_aspect) / src_aspect
        if dev > ASPECT_TOLERANCE:
            issues.append({
                "severity": "WARNING",
                "code": "aspect_distorted",
                "element": e.id,
                "message": ("图片 %s 宽高比被拉伸：原图 %.3f vs bbox %.3f"
                            "（偏差 %.1f%% > %.0f%%）—— 品牌资产变形"
                            % (e.id, src_aspect, box_aspect,
                               dev * 100, ASPECT_TOLERANCE * 100)),
            })

    # 规则 4：content 含品牌名但类型不是 picture
    # ★ R2-2 修正（2026-12-14）：加**尺寸约束** ——
    #   实测 G02 的 text_087 是页脚「数据来源：中国移动经营分析系统；全球通高危
    #   客户定义为…」—— 含品牌名但**是数据来源说明，不是 logo**。
    #   规范字面「含品牌名但非 picture」会把所有页脚/正文误报。
    #
    #   收紧：只有「高度 < 页面 12%」且「文本长度 ≤ 24 字」才算疑似重建 logo
    #   （真 logo 的中英文加起来不超过十几个字）。
    page_h = schema.canvas.height_emu or 1
    for e in schema.elements:
        if e.type == "picture":
            continue
        txt = (e.content or "")
        if len(txt) > BRAND_TEXT_MAX_LEN:
            continue                      # 长文本 = 正文/页脚，不是 logo
        try:
            if e.bbox_emu[3] > page_h * LOGO_MAX_HEIGHT_RATIO:
                continue                  # 太高 = 正文块，不是 logo
        except (TypeError, IndexError):
            continue
        for brand in BRAND_NAMES:
            if brand in txt:
                issues.append({
                    "severity": "WARNING",
                    "code": "brand_name_in_non_picture",
                    "element": e.id,
                    "message": ("元素 %s（type=%s）的 content 含品牌名 %r —— "
                                "疑似用文字重建 logo，应改为贴图"
                                % (e.id, e.type, brand)),
                })
                break

    return issues


__all__ = [
    "LOGO_NAME_KEYWORDS", "LOGO_CORNER_ZONE", "LOGO_ASPECT_MIN",
    "LOGO_ASPECT_MAX", "LOGO_MAX_HEIGHT_RATIO", "LOGO_GROUP_MIN",
    "LOGO_GROUP_MAX", "CROP_PADDING_PX", "CROP_MIN_DPI",
    "ASPECT_TOLERANCE", "BRAND_NAMES",
    "LogoCandidate",
    "is_logo_by_name", "is_logo_by_position", "detect_logos",
    "bbox_emu_to_px", "crop_logo", "check_brand_assets",
]
