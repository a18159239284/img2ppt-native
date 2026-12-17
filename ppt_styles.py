"""红白色系 PPT V2.0 工程版 - 全局样式常量 + 组件工厂 + NATIVE 攻坚。

V2.0 新增（老板 2026-08-06 迭代）：
  - render_native_table：用 slide.shapes.add_table() 重建原图表格
  - group_elements：把同模块的 shape 打包为 Group（防拖散架）
  - normalize_hex：色值归一化吸附（去杂色）
  - theme dict 兼容：业务脚本可传 THEME dict 进 render_native_table

V1.0 沿用：
  - 9 类基础组件（BORDER_HEADER / FILL_HEADER / OUTER_RING / CARD_BORDER /
    CHAIN_ARROW / PILL_BADGE / CIRCLE_NUM / CORNER_ICON / LINE_TEXT）
  - render_component 统一入口
  - 颜色/线宽/圆角/字号档位常量
"""

from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn
from lxml import etree
import platform
import os


# ===================== 配色（V1.0 兼容） =====================
RED         = RGBColor(217, 24, 32)
DARK_RED    = RGBColor(155, 10, 16)
LIGHT_RED   = RGBColor(255, 242, 242)
BLUE_DARK   = RGBColor(15, 70, 150)
BLACK       = RGBColor(35, 35, 35)
GRAY        = RGBColor(95, 95, 95)
WHITE       = RGBColor(255, 255, 255)


# ===================== 框线粗细 =====================
LW_THIN     = 0.8
LW_BASE     = 1.0
LW_BOLD     = 1.4
LW_THICK    = 2.0


# ===================== 圆角半径 =====================
RAD_NONE    = 0.0
RAD_CARD    = 0.10
RAD_PILL    = 0.50
RAD_BIG     = 0.18


# ===================== 文本参数 =====================
TEXT_MARGIN_IN   = 0.04
TEXT_LINE_SP     = 1.18
TEXT_FONT_NAME   = None     # V4.0 阶段1：改为 detect_font() 真实探测后赋值（见 detect_font 定义之后）
TITLE_BASE_PT    = 22
SUBTITLE_BASE_PT = 14
BODY_BASE_PT     = 9
BODY_MIN_PT      = 7
BODY_TINY_PT     = 7.5


# ===================== 画布尺寸常量（V4.1 返工 · R-04）=====================
EMU_PER_INCH         = 914400           # python-pptx 内置，显式声明便于复用

# ★ 画布锁标准 EMU 值（老板 D-5：「有标准值肯定用标准值」）
#   禁用「英寸 13.333」写法 —— 实测产出 12191695，与标准值差 305 EMU。
#   验收项：grep 计数为 0（源码目录，排除 code_before/code_after 归档）
CANVAS_16_9_EMU      = (12192000, 6858000)   # 标准 16:9（13.3333... x 7.5 in）
CANVAS_4_3_EMU       = (9144000, 6858000)    # 标准 4:3（10 x 7.5 in）

# 历史样本的画布值（案例 B / G02）：12188952，与标准差 3048。
# **不视为错误** —— verify 判 WARNING（历史遗留），不得 FAIL。
LEGACY_16_9_EMU      = (12188952, 6858000)

# 英寸 tuple 由标准 EMU 反算，保证 px_to_inch → inch_to_emu 往返精确回到标准值
DEFAULT_16_9_INCHES  = (CANVAS_16_9_EMU[0] / EMU_PER_INCH,
                        CANVAS_16_9_EMU[1] / EMU_PER_INCH)
DEFAULT_4_3_INCHES   = (CANVAS_4_3_EMU[0] / EMU_PER_INCH,
                        CANVAS_4_3_EMU[1] / EMU_PER_INCH)


# ===================== L3 合法红登记表（V4.1 返工 · R-01 / R-05b）=====================
# verify_pptx.py 从这里导入，保证「组件名称与验证器一致」。
#
# 老板 D-2：「那我觉得合法的红才是正确的」
#   → 组件库产出的红是**正确设计**，不是"豁免"。
#
# ★ 精确匹配，**禁止子串匹配**（交接单 §2.2 + 证据 3）：
#   审计方实测：把红块改名为 `Banner_随便乱加` / `PILL_BADGE_垃圾块` /
#   `Group_Card_乱涂的`，原子串匹配实现全部放行 → 等于没有校验。
LEGAL_RED_FILL_NAMES = frozenset({
    # A. COMPONENT_REGISTRY key
    "BORDER_HEADER", "FILL_HEADER", "OUTER_RING", "CONCENTRIC_RINGS",
    "CARD_BORDER",
    "CHAIN_ARROW", "PILL_BADGE", "CIRCLE_NUM", "CORNER_ICON",
    "LINE_TEXT", "NATIVE_TABLE", "TEXTBOX",
    # B. 组件内部固定命名的 shape.name（见本文件 name= 赋值）
    "Header_Title", "Header_Line_Top", "Header_Line_Bottom",
    "OUTER_RING_Icon", "OUTER_RING_Label",
    # C. SKILL.md §4 登记的设计意图 banner
    #    SKILL.md line 734 明文：「调用方 _add_oval 设 name="Banner_Icon"」
    "Banner", "Banner_Icon", "Header_Fill", "Group_Card", "Head_Bar", "Side_Label",
})

# R-05b · 手绘图表组件命名域
# ⚠️ **手绘数据柱，成组使用**（矩形当柱 + 文本框标数字），不是原生 chart。
#    信息图走 shape 是默认选择（交接单 §2.5）；客户要改数据才用 native_chart。
# ⚠️ **只登记已知成组组件，不得把 bar_* 通配成合法**。
#    未登记的新名字仍判"无出处"（WARNING）。
CHART_SHAPES = {
    "bar_0":        "手绘柱（基线柱 / 对照柱）",
    "bar_1":        "手绘柱（主数据柱）",
    "bar_baseline": "手绘柱基线",
    "bar_axis":     "手绘坐标轴",
}
CHART_SHAPE_NAMES = frozenset(CHART_SHAPES)


# ===================== V3.2：字体回退字典 =====================
# 跨平台字体探测顺序：Windows → macOS → Linux
# 调用 detect_font() 自动选择当前平台可用的中文字体

FONT_FALLBACK = [
    "Microsoft YaHei",    # Windows 首选
    "SimHei",            # Windows 备选
    "PingFang SC",       # macOS 首选
    "Hiragino Sans GB",  # macOS 备选
    "Noto Sans CJK SC",  # Linux 首选
    "WenQuanYi Micro Hei",  # Linux 备选
]

# 字体名 → 可能的字体文件名（用于真实探测）
# 覆盖 Windows / macOS / Linux 常见中文字体
FONT_FILE_CANDIDATES = {
    "Microsoft YaHei":      ["msyh.ttc", "msyh.ttf", "msyhbd.ttc"],
    "SimHei":               ["simhei.ttf"],
    "SimSun":               ["simsun.ttc", "simsun.ttf"],
    "DengXian":             ["Deng.ttf", "DengXian.ttf"],
    "KaiTi":                ["simkai.ttf"],
    "FangSong":             ["simfang.ttf"],
    "PingFang SC":          ["PingFang.ttc", "PingFangSC-Regular.otf"],
    "Hiragino Sans GB":     ["Hiragino Sans GB.ttc", "HiraginoSansGB.ttc"],
    "Noto Sans CJK SC":     ["NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf"],
    "WenQuanYi Micro Hei":  ["wqy-microhei.ttc", "wqy-microhei.ttc"],
}

# 各平台字体目录
FONT_DIRS = {
    "nt":    [r"C:\Windows\Fonts"],
    "posix": ["/System/Library/Fonts", "/Library/Fonts",
              "/usr/share/fonts", "/usr/local/share/fonts",
              os.path.expanduser("~/.fonts")],
}


def _font_is_available(font_name):
    """真实探测字体是否可用。

    优先用 PIL.ImageFont.truetype 加载字体文件（能确认字体可解析）；
    PIL 不可用时降级为「文件存在性检查」。

    Returns:
        (bool, str) —— (是否可用, 探测依据说明)
    """
    files = FONT_FILE_CANDIDATES.get(font_name)
    if not files:
        return (False, "未登记字体文件名，无法探测")

    dirs = FONT_DIRS.get(os.name, FONT_DIRS["posix"])
    found_paths = []
    for d in dirs:
        for fn in files:
            p = os.path.join(d, fn)
            if os.path.isfile(p):
                found_paths.append(p)

    if not found_paths:
        return (False, "在 %s 下未找到 %s" % (dirs, "/".join(files)))

    # 优先用 PIL 真实加载验证
    try:
        from PIL import ImageFont
    except ImportError:
        return (True, "文件存在（PIL 不可用，降级为存在性检查）：%s" % found_paths[0])

    for p in found_paths:
        try:
            ImageFont.truetype(p, 20)
            return (True, "PIL 加载成功：%s" % p)
        except Exception:
            continue
    return (False, "文件存在但 PIL 无法加载：%s" % ", ".join(found_paths))


def detect_font(preferred="Microsoft YaHei", strict=False):
    """探测当前平台**确实可用**的中文字体（V4.0 阶段1 修复）。

    V2.0/V3.2 原实现只按 ``os.name`` 取候选首项，**不验证字体是否真的存在**，
    因此在缺字体的机器上会静默返回一个不存在的字体名，产出的 PPTX 在别的
    机器上字体回退，渲染与设计不符且代码无任何提示。

    V4.0 改为真实探测：
      1. 先按平台取候选顺序（preferred 优先）
      2. 逐个用 ``_font_is_available()`` 验证
      3. 返回第一个确实可用的字体

    Args:
        preferred: 首选字体名
        strict:    True 时全部候选不可用则抛 RuntimeError；
                   False（默认）时回退 preferred 并发出 UserWarning —— **不静默**

    Returns:
        str —— 字体名

    Raises:
        RuntimeError: strict=True 且没有任何候选可用
    """
    if os.name == "nt":
        candidates = ["Microsoft YaHei", "SimHei", "SimSun", "DengXian", "KaiTi"]
    elif os.name == "posix":
        system = platform.system()
        if system == "Darwin":
            candidates = ["PingFang SC", "Hiragino Sans GB"]
        else:
            candidates = ["Noto Sans CJK SC", "WenQuanYi Micro Hei"]
    else:
        candidates = list(FONT_FALLBACK)

    # preferred 排到最前（若不在列表里也追加尝试）
    order = [preferred] + [c for c in candidates if c != preferred]

    tried = []
    for name in order:
        ok, why = _font_is_available(name)
        tried.append("%s → %s" % (name, why))
        if ok:
            if name != preferred:
                import warnings
                warnings.warn(
                    "detect_font(): 首选字体 %r 不可用，回退到 %r。%s"
                    % (preferred, name, why),
                    UserWarning, stacklevel=2,
                )
            return name

    msg = ("detect_font(): 所有候选字体均不可用，已尝试：\n  %s"
           % "\n  ".join(tried))
    if strict:
        raise RuntimeError(msg)
    import warnings
    warnings.warn(msg + "\n回退返回 %r（该字体可能不存在，渲染时会回退）" % preferred,
                  UserWarning, stacklevel=2)
    return preferred


# V4.0 阶段1：TEXT_FONT_NAME 接入真实探测（原来硬编码 "Microsoft YaHei"，
# 在缺该字体的机器上会静默产出字体回退的 PPTX）
TEXT_FONT_NAME = detect_font()


# ===================== 图标尺寸档位 =====================
ICON_BIG_IN      = 0.36
ICON_MID_IN      = 0.28
ICON_SML_IN      = 0.22
ICON_TINY_IN     = 0.32


# ===================== V2.0：色值归一化 =====================

# 标准色板（吸附目标）：业务脚本拿取色器取的杂色必须归一到这里
STANDARD_PALETTE = {
    "RED":         "D91820",
    "DARK_RED":    "9B0A10",
    "LIGHT_RED":   "FFF2F2",
    "BLUE_DARK":   "0F4696",
    "BLACK":       "232323",
    "GRAY":        "5F5F5F",
    "WHITE":       "FFFFFF",
}


def normalize_hex(hex_str):
    """色值归一化：把取色器取的杂色（如 #1A5B8D）吸附到标准色板。

    如果 hex_str 与某标准色板值距离 < 阈值（每通道 ±4），返回标准值；否则返回原值。
    """
    if not hex_str:
        return hex_str
    h = hex_str.lstrip("#").upper()
    if len(h) != 6:
        return hex_str
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return hex_str
    # 与 STANDARD_PALETTE 比对，通道差 ≤4 即归一
    for std_hex in STANDARD_PALETTE.values():
        sr, sg, sb = int(std_hex[0:2], 16), int(std_hex[2:4], 16), int(std_hex[4:6], 16)
        if abs(r - sr) <= 4 and abs(g - sg) <= 4 and abs(b - sb) <= 4:
            return std_hex
    return h


# ===================== V3.2：像素 → 英寸 转换（评审加固） =====================

def px_to_inch(px_x, px_y, img_size, slide_size=DEFAULT_16_9_INCHES):
    """把原图像素坐标转换为 PPT 画布英寸坐标。

    用法：
        img_w, img_h = 1920, 1080
        x_in, y_in = px_to_inch(640, 360, (img_w, img_h))
        # x_in ≈ 4.44, y_in ≈ 2.5 → 直接喂给 Inches(x_in)

    参数：
        px_x, px_y:    原图像素坐标（int/float）
        img_size:      (img_w, img_h) 原图尺寸 tuple
        slide_size:    (ppt_w, ppt_h) PPT 画布英寸 tuple，默认 16:9 (13.33 x 7.5)

    返回：(x_inches, y_inches) → 直接喂给 Inches()

    关键约束（V3.2 评审加固）：
      - 所有 shape 的 x/y/w/h **必须**经由本函数计算
      - 禁止硬编码英寸小数（"差不多 0.5 吧"是错的）
      - 16:9 vs 4:3 必须显式声明，不允许隐式默认
      - 像素 → 英寸是**线性映射**（不失真），不是 DPI 比例（96/72）
    """
    img_w, img_h = img_size
    ppt_w, ppt_h = slide_size
    x_in = px_x / img_w * ppt_w
    y_in = px_y / img_h * ppt_h
    return (x_in, y_in)


def inch_to_emu(inches):
    """英寸 → EMU（python-pptx 内部单位，1 inch = 914400 EMU）。

    用法：
        x_emu = inch_to_emu(2.5)  # → 2286000
        # 直接喂给 add_shape(x_emu, y_emu, ...)

    V4.0 阶段1：本函数已接入组件底层调用链（_add_text / _add_rich /
    _add_picture / _add_rect / _add_oval / render_native_table 全部经由
    本函数换算，不再直接用 Inches()）。
    """
    return int(inches * EMU_PER_INCH)


def emu_to_inch(emu):
    """EMU → 英寸（python-pptx 内部单位，1 inch = 914400 EMU）。

    用法：
        x_in = emu_to_inch(shape.left)  # shape.left 是 EMU
    """
    return emu / EMU_PER_INCH


def px_to_emu(px_x, px_y, img_size, slide_size=DEFAULT_16_9_INCHES):
    """原图像素坐标 → PPT 画布 **int EMU**（V4.0 阶段1 新增，推荐入口）。

    为什么不推荐 px_to_inch：
      - 它返回 float 英寸，调用方再喂给 Inches() 时会二次换算
      - python-pptx 所有坐标必须是**整数 EMU**，浮点 EMU 会让包含该 shape 的
        整个 group 在 PowerPoint 严格模式下不可见（不是单个 shape 不可见）
      - 本函数直接返回 int EMU，从根上避免浮点 EMU

    Args:
        px_x, px_y:  原图像素坐标（int/float）
        img_size:    (img_w, img_h) 原图尺寸 tuple
        slide_size:  (ppt_w, ppt_h) PPT 画布英寸 tuple，默认 16:9

    Returns:
        (x_emu, y_emu) —— 均为 **int**，可直接喂给 add_shape / add_textbox

    Example:
        x_emu, y_emu = px_to_emu(640, 360, (1920, 1080))
        slide.shapes.add_textbox(x_emu, y_emu, w_emu, h_emu)
    """
    x_in, y_in = px_to_inch(px_x, px_y, img_size, slide_size)
    return (inch_to_emu(x_in), inch_to_emu(y_in))


# ===================== 通用底层函数（V1.0 兼容） =====================

def setfont(run, size=12, bold=False, color=BLACK, font_name=None):
    """设置 run 的字体。

    Args:
        font_name: 字体名（2026-12-14 新增）。None 时用默认 ``TEXT_FONT_NAME``。
            由 ``vision.fontmatch`` 渲染比对识别后经 Schema 传入 ——
            硬编码单一字体会让不同原图的字形全部走样。
    """
    fname = font_name or TEXT_FONT_NAME
    run.font.name = fname
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    ea = rPr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(rPr, qn("a:ea"))
    ea.set("typeface", fname)


def _add_text(slide, x, y, w, h, s, size=12, bold=False, color=BLACK,
              align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE, margin=TEXT_MARGIN_IN,
              name=None):
    box = slide.shapes.add_textbox(Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                   Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    if name:
        box.name = name
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(margin)
    p = tf.paragraphs[0]; p.alignment = align
    p.space_before = p.space_after = Pt(0); p.line_spacing = TEXT_LINE_SP
    r = p.add_run(); r.text = s
    setfont(r, size, bold, color)
    return box


def _add_rich(slide, x, y, w, h, parts, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE,
              margin=TEXT_MARGIN_IN, name=None):
    box = slide.shapes.add_textbox(Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                   Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    if name:
        box.name = name
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(margin)
    p = tf.paragraphs[0]; p.alignment = align
    p.space_before = p.space_after = Pt(0); p.line_spacing = TEXT_LINE_SP
    for t, sz, b, c in parts:
        r = p.add_run(); r.text = t
        setfont(r, sz, b, c)
    return box


def _add_picture(slide, image_path, x, y, w=None, h=None, name=None):
    """统一加图片。"""
    kw = {}
    if w is not None: kw["width"] = Emu(inch_to_emu(w))
    if h is not None: kw["height"] = Emu(inch_to_emu(h))
    pic = slide.shapes.add_picture(image_path, Emu(inch_to_emu(x)), Emu(inch_to_emu(y)), **kw)
    if name:
        pic.name = name
    return pic


def _add_rect(slide, x, y, w, h, fill, line=None, rad=None, lw=LW_BASE, name=None):
    s = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rad else MSO_SHAPE.RECTANGLE,
                                Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    if name:
        s.name = name
    s.fill.solid(); s.fill.fore_color.rgb = fill
    if line:
        s.line.color.rgb = line; s.line.width = Pt(lw)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    return s


def _add_oval(slide, cx, cy, r, fill=None, line=None, lw=LW_BASE, name=None):
    s = slide.shapes.add_shape(MSO_SHAPE.OVAL, Emu(inch_to_emu(cx - r)), Emu(inch_to_emu(cy - r)),
                                Emu(inch_to_emu(2 * r)), Emu(inch_to_emu(2 * r)))
    if name:
        s.name = name
    if fill is not None:
        s.fill.solid(); s.fill.fore_color.rgb = fill
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = line; s.line.width = Pt(lw)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    return s


# =============================================================================
# 9 类基础组件（V1.0 沿用）
# =============================================================================

def BORDER_HEADER(slide, x, y, w, h, label, font_size=14, font_color=DARK_RED,
                  line_color=RED, line_w=LW_BOLD):
    """BORDER_HEADER：白底+上下细红线+居中红字。

    V4.0 阶段1 修复（与 OUTER_RING 同类缺陷）：
      原实现内部创建 2 条细红线（_add_rect）但**只返回标题文本框**，
      调用方拿不到这两条线 → 整页 group 后它们留在顶层，
      既不受分组保护，也会被 L3 当作"未登记红填充"误判。

      修复：仍 ``return`` 标题文本框（兼容旧调用方），
      但附加 ``_children`` 属性保存两条细线引用。

    用法（推荐）：
        s = BORDER_HEADER(slide, ...)
        elems = [s._element] + [c._element for c in s._children]
        group_elements_xml(slide, elems, "Group_Header")

    注意：上下两条细线用 line_color（默认 RED）填充，属设计意图红条，
    已设 name="Header_Line_*"，命中 L3 豁免白名单。
    """
    top_line = _add_rect(slide, x, y, w, 0.02, fill=line_color, name="Header_Line_Top")
    bottom_line = _add_rect(slide, x, y + h - 0.02, w, 0.02, fill=line_color,
                            name="Header_Line_Bottom")
    title = _add_text(slide, x, y, w, h, label,
                      size=font_size, bold=True, color=font_color,
                      align=PP_ALIGN.CENTER, name="Header_Title")
    title._children = [top_line, bottom_line]
    return title


def FILL_HEADER(slide, x, y, w, h, label, fill=RED, font_color=WHITE,
                font_size=13, rad=RAD_CARD):
    """FILL_HEADER：满幅红底+白字 banner。

    V4.0 阶段1：显式设置 ``shape.name = "FILL_HEADER"``。
    这是 L3 红色填充豁免机制生效的**硬前提** —— verify_pptx.py 的
    ``L3_RED_FILL_EXEMPT_NAME_SUBSTR`` 按 name 子串匹配，
    组件不设 name 则豁免不生效，红底 banner 会被误判为违规。
    """
    s = _add_rect(slide, x, y, w, h, fill=fill, rad=rad, name="FILL_HEADER")
    tf = s.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(TEXT_MARGIN_IN)
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    p.space_before = p.space_after = Pt(0); p.line_spacing = TEXT_LINE_SP
    r = p.add_run(); r.text = label
    setfont(r, font_size, True, font_color)
    return s


def OUTER_RING(slide, cx, cy, r, fill=WHITE, line=RED, lw=LW_BASE,
               icon_path=None, icon_size=None, label=None,
               label_offset_y=-0.05, label_size=10, label_color=DARK_RED):
    """OUTER_RING 空心圆环 + 居中图标 + 标签。

    V4.0 阶段1 修复（SKILL.md §3.2.1 记录的缺陷）：
      原实现只 ``return ring``，内部创建的 icon 与 label 文本框**返回值被丢弃**，
      调用方无法把它们收进 group → 整页 group 后 label 被 group 包围盒遮住看不见。
      实战中所有项目（案例 A / 飞轮）都因此绕开本组件。

    修复方案（兼容旧调用方）：
      仍然 ``return ring``（旧代码 ``ids.append(s.shape_id)`` 不受影响），
      但在 ring 上附加 ``_children`` 属性，保存本组件创建的全部子元素引用。

    用法（推荐）：
        ring = OUTER_RING(slide, 2.0, 2.0, 0.5, label="测试", icon_path="i.png")
        elements = [ring._element] + [c._element for c in ring._children]
        group_elements_xml(slide, elements, "Group_Ring")

    用法（旧，仍可用但会丢 label）：
        ring = OUTER_RING(...)
        group_elements_xml(slide, [ring._element], "Group_Ring")   # label 留在组外
    """
    ring = _add_oval(slide, cx, cy, r, fill=fill, line=line, lw=lw, name="OUTER_RING")
    children = []
    if icon_path is not None:
        sz = icon_size if icon_size is not None else max(r * 0.8, 0.30)
        icon = _add_picture(slide, icon_path, cx - sz / 2, cy - sz / 2,
                            w=sz, h=sz, name="OUTER_RING_Icon")
        children.append(icon)
    if label is not None:
        label_w = r * 2.4
        lbl = _add_text(slide, cx - label_w / 2, cy + label_offset_y, label_w, 0.30,
                        label, size=label_size, bold=True, color=label_color,
                        align=PP_ALIGN.CENTER, name="OUTER_RING_Label")
        children.append(lbl)
    # 附加子元素引用（V4.0 新增）
    ring._children = children
    return ring


def CONCENTRIC_RINGS(slide, cx, cy, rings, center_text=None,
                     center_size=12, center_color=WHITE, name="CONCENTRIC_RINGS"):
    """★ V4.0 阶段4 新增：多层同心圆 + 中心文字。

    实战缺口（2026-12-13 实测 G04 飞轮页）
    ----------------------------------------
    G04「人才管理闭环飞轮」中心是 **6 层同心圆**（半径 1.60 → 0.55 in，
    填充 143D6B / FFFFFF / 2E8B8B 交替）+ 中心文字「双核三阶四环」。
    ``OUTER_RING`` 只能画**单层**空心圆环 + 居中图标 + 标签，
    **无法表达多层同心圆** —— 实战中只能手画。

    本组件补齐该能力。

    Args:
        slide: pptx slide
        cx, cy: 圆心坐标（英寸）
        rings: **由外到内**的层列表，每项 dict：
            ``{"r": 半径英寸, "fill": RGBColor, "line": RGBColor|None,
               "lw": 线宽pt}``
        center_text: 中心文字（可选，支持 \n 多行）
        center_size: 中心文字字号
        center_color: 中心文字颜色
        name: 底层圆 shape.name（供 verify 登记表匹配）

    Returns:
        最内层圆 shape，附 ``_children`` 属性保存中心文字框

    用法::

        rings = [
            {"r": 1.60, "fill": NAVY},
            {"r": 1.10, "fill": WHITE},
            {"r": 1.02, "fill": TEAL},
            {"r": 0.67, "fill": WHITE},
        ]
        c = CONCENTRIC_RINGS(slide, 6.67, 4.25, rings,
                             center_text="双核三阶四环\n实战化人才培养体系")
        elements = [c._element] + [x._element for x in c._children]
        group_elements_xml(slide, elements, "Group_Flywheel_Center")

    ⚠️ 层序：``rings`` 必须**由外到内**（先画大的，后画小的盖在上面）。
    """
    if not rings:
        raise ValueError("rings 不能为空")

    layers = []
    for i, spec in enumerate(rings):
        r = spec.get("r")
        if r is None or r <= 0:
            raise ValueError("rings[%d] 缺有效半径 r：%r" % (i, spec))
        oval = _add_oval(
            slide, cx, cy, r,
            fill=spec.get("fill"),
            line=spec.get("line"),
            lw=spec.get("lw", LW_BASE),
            name=spec.get("name") or ("%s_L%d" % (name, i)))
        layers.append(oval)

    innermost = layers[-1]

    # ★ 全部层 + 中心文字都挂到 _children
    #   最初只挂中心文字，导致外层圆留在顶层未分组（实测顶层 10 个而非 5 个）。
    children = list(layers)
    if center_text:
        # 中心文字框：以最内层圆直径为宽，居中
        inner_r = rings[-1]["r"]
        box_w = inner_r * 2
        box_h = min(inner_r * 1.4, 1.2)
        txt = _add_text(
            slide, cx - box_w / 2, cy - box_h / 2, box_w, box_h,
            center_text, size=center_size, bold=True, color=center_color,
            align=PP_ALIGN.CENTER, name="%s_CenterText" % name)
        children.append(txt)

    innermost._children = children
    return innermost


def CARD_BORDER(slide, x, y, w, h, fill=WHITE, line=RED, rad=RAD_CARD, lw=LW_THIN):
    """CARD_BORDER 白底圆角矩形 + 红色细边框。"""
    return _add_rect(slide, x, y, w, h, fill=fill, line=line, rad=rad, lw=lw,
                     name="CARD_BORDER")


def CHAIN_ARROW(slide, x, y, w, h, color=LIGHT_RED):
    """CHAIN_ARROW 模块间串联箭头。"""
    s = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW,
                                Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    s.name = "CHAIN_ARROW"
    s.fill.solid(); s.fill.fore_color.rgb = color
    s.line.fill.background()
    s.shadow.inherit = False
    return s


def PILL_BADGE(slide, x, y, w, h, label, fill=RED, font_color=WHITE,
               font_size=11, rad=RAD_PILL):
    """PILL_BADGE 红底圆角胶囊 + 白字。

    V4.0 阶段1：显式设置 ``shape.name = "PILL_BADGE"``（L3 豁免前提）。
    """
    s = _add_rect(slide, x, y, w, h, fill=fill, rad=rad, name="PILL_BADGE")
    tf = s.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(TEXT_MARGIN_IN)
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    p.space_before = p.space_after = Pt(0); p.line_spacing = TEXT_LINE_SP
    r = p.add_run(); r.text = label
    setfont(r, font_size, True, font_color)
    return s


def CIRCLE_NUM(slide, cx, cy, r, num, fill=RED, font_color=WHITE, font_size=10):
    """CIRCLE_NUM 红色实心数字徽章。仅行业卡顶部编号使用，禁止作装饰。

    V4.0 阶段1：显式设置 ``shape.name = "CIRCLE_NUM"``（L3 豁免前提）。
    """
    s = _add_oval(slide, cx, cy, r, fill=fill, name="CIRCLE_NUM")
    tf = s.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0)
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    p.space_before = p.space_after = Pt(0); p.line_spacing = 1.0
    r2 = p.add_run(); r2.text = str(num)
    setfont(r2, font_size, True, font_color)
    return s


def CORNER_ICON(slide, x, y, w, h, icon_path, size=None):
    """CORNER_ICON 模块内居中图标槽。

    V4.0 阶段1 修复：原实现**没有 return**（隐式返回 None），
    调用方拿不到图标 shape，无法加入 group。改为返回 picture shape。
    """
    sz = size if size is not None else min(w, h)
    return _add_picture(slide, icon_path, x + (w - sz) / 2, y + (h - sz) / 2,
                        w=sz, h=sz, name="CORNER_ICON")


def LINE_TEXT(slide, x, y, w, h, parts, align=PP_ALIGN.LEFT,
              anchor=MSO_ANCHOR.MIDDLE, margin=TEXT_MARGIN_IN):
    """LINE_TEXT 富文本段（parts = [(text, size_pt, bold_bool, color), ...]）。"""
    return _add_rich(slide, x, y, w, h, parts, align=align, anchor=anchor,
                     margin=margin, name="LINE_TEXT")


# =============================================================================
# V2.0 新增：NATIVE_TABLE 攻坚
# =============================================================================

def render_native_table(slide, x, y, w, h, data_2d, style=None):
    """原生表格：用 slide.shapes.add_table() 逐格重建。

    Args:
        slide: pptx slide 对象
        x, y, w, h: 表格左上角坐标和宽高（inch）
        data_2d: 二维数组，第一行为表头
        style: dict，含以下字段（可缺省，缺省走红白默认）
            - primary_dark: 表头底色（默认 DARK_RED）
            - primary_light: 边框色（默认 RED）
            - font_body: 正文字体（默认 微软雅黑）
            - head_font_size: 表头字号（默认 14）
            - body_font_size: 正文字号（默认 12）
            - body_text_color: 正文颜色（默认 BLACK）
            - head_text_color: 表头颜色（默认 WHITE）
            - align_head: 表头对齐（默认 CENTER）
            - align_body: 正文对齐（默认 LEFT）
            - col_widths: 列宽列表（**英寸**，按比例分配总宽）
            - row_heights: ★ V4.0 阶段4 新增 —— 行高列表（**英寸**，绝对值）

    ★ V4.0 阶段4（2026-12-13）：补 row_heights
    ------------------------------------------
    原实现只支持列宽，**行高按总高均分**。实测 G03 表头行 307238 EMU、
    其余约 980236，均分后表头被撑高一倍盖住首行内容。
    此前由 ``core/render.py`` 绕过组件直接设 ``table.rows[i].height``，
    属架构倒挂 —— 组件能力补齐后渲染器走正规 API。

    Returns:
        pptx shape 对象（GraphicFrame 含 table）

    禁止：用 Pillow 截图贴表格！
    """
    if not data_2d:
        raise ValueError("data_2d 不能为空")

    # 默认 style（红白经典主题）
    s = {
        "primary_dark":    style.get("primary_dark", DARK_RED) if style else DARK_RED,
        "primary_light":   style.get("primary_light", RED) if style else RED,
        "font_body":       style.get("font_body", TEXT_FONT_NAME) if style else TEXT_FONT_NAME,
        "head_font_size":  style.get("head_font_size", 11) if style else 11,
        "body_font_size":  style.get("body_font_size", 9) if style else 9,
        "body_text_color": style.get("body_text_color", BLACK) if style else BLACK,
        "head_text_color": style.get("head_text_color", WHITE) if style else WHITE,
        "align_head":      style.get("align_head", PP_ALIGN.CENTER) if style else PP_ALIGN.CENTER,
        "align_body":      style.get("align_body", PP_ALIGN.LEFT) if style else PP_ALIGN.LEFT,
    }

    rows = len(data_2d)
    cols = len(data_2d[0])
    table_shape = slide.shapes.add_table(rows, cols, Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                         Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    table_shape.name = "NATIVE_TABLE"
    table = table_shape.table

    # 列宽：支持 style["col_widths"] 自定义（英寸列表），缺省等宽
    col_widths = (style or {}).get("col_widths")
    if col_widths and len(col_widths) == cols:
        total = sum(col_widths)
        for i in range(cols):
            # 按给定比例分配总宽，保持总宽不变
            table.columns[i].width = Emu(inch_to_emu(w * col_widths[i] / total))
    else:
        for i in range(cols):
            table.columns[i].width = Emu(inch_to_emu(w / cols))

    # ★ V4.0 阶段4：行高支持（缺省按总高均分）
    row_heights = (style or {}).get("row_heights")
    if row_heights and len(row_heights) == rows:
        for i in range(rows):
            table.rows[i].height = Emu(inch_to_emu(row_heights[i]))
    else:
        for i in range(rows):
            table.rows[i].height = Emu(inch_to_emu(h / rows))

    for ri, row_data in enumerate(data_2d):
        for ci, cell_text in enumerate(row_data):
            cell = table.cell(ri, ci)
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.04)

            # 填充色：第一行 primary_dark，其余白
            cell.fill.solid()
            if ri == 0:
                cell.fill.fore_color.rgb = s["primary_dark"]
            else:
                cell.fill.fore_color.rgb = WHITE

            # 文本 + 字体
            tf = cell.text_frame
            tf.clear()
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = s["align_head"] if ri == 0 else s["align_body"]
            p.space_before = p.space_after = Pt(0)
            p.line_spacing = TEXT_LINE_SP
            r = p.add_run()
            r.text = str(cell_text)
            setfont(r,
                    size=s["head_font_size"] if ri == 0 else s["body_font_size"],
                    bold=(ri == 0),
                    color=s["head_text_color"] if ri == 0 else s["body_text_color"])

    # 边框：全部细实线 primary_light（直接改 XML 比 cell.line 更可控）
    _apply_table_borders(table, s["primary_light"])

    return table_shape


def _apply_table_borders(table, color):
    """给整个表加细实线边框（每边+每格内部线）。"""
    color_hex = "{:02X}{:02X}{:02X}".format(color[0], color[1], color[2])
    tbl = table._tbl
    ns = "http://schemas.openxmlformats.org/drawingml/2006/main"

    # 全局 tblPr 加边框
    tblPr = tbl.find(qn("a:tblPr"))
    if tblPr is None:
        tblPr = etree.SubElement(tbl, qn("a:tblPr"))
    # 移除已有
    for old in tblPr.findall(qn("a:tblBorders")):
        tblPr.remove(old)
    tblBorders = etree.SubElement(tblPr, qn("a:tblBorders"))
    for side in ("left", "right", "top", "bottom", "insideH", "insideV"):
        b = etree.SubElement(tblBorders, qn(f"a:{side}"))
        b.set("w", "6350")  # EMU = 0.5 pt
        b.set("cap", "flat")
        b.set("cmpd", "sng")
        b.set("algn", "ctr")
        solid = etree.SubElement(b, qn("a:solidFill"))
        clr = etree.SubElement(solid, qn("a:srgbClr"))
        clr.set("val", color_hex)


# =============================================================================
# V2.0 新增：group_elements 逻辑分组
# =============================================================================

def _shape_rect(el):
    """从 shape 的 OOXML 元素取 (x, y, cx, cy) EMU 包围盒。

    支持四种元素：
      - p:pic / p:graphicFrame  → xfrm 在元素直接子级
      - p:sp                    → xfrm 在 p:spPr 下
      - p:grpSp（Group）        → xfrm 在 p:grpSpPr 下

    V4.0 阶段1 修复：原实现只查 p:xfrm 与 p:spPr，**不支持 Group 元素**，
    导致对已分组的 shape 再分组时 _shape_rect 返回 None → _group_xml 返回 None。
    """
    xfrm = el.find(qn("p:xfrm"))
    if xfrm is None:
        spPr = el.find(qn("p:spPr"))
        if spPr is not None:
            xfrm = spPr.find(qn("a:xfrm"))
    if xfrm is None:
        # V4.0 新增：Group 元素的 xfrm 在 p:grpSpPr 下
        grpSpPr = el.find(qn("p:grpSpPr"))
        if grpSpPr is not None:
            xfrm = grpSpPr.find(qn("a:xfrm"))
    if xfrm is None:
        return None
    off = xfrm.find(qn("a:off"))
    ext = xfrm.find(qn("a:ext"))
    if off is None or ext is None:
        return None
    try:
        x = int(off.get("x")); y = int(off.get("y"))
        cx = int(ext.get("cx")); cy = int(ext.get("cy"))
    except (TypeError, ValueError):
        return None
    return x, y, cx, cy


def _group_xml(slide, elements, group_name):
    """内部 helper：把 _element list 打包为 group（V3.2 加固核心实现）。

    跳过前置检测/警告，直接操作 OOXML。调用方负责：
    - 确保 elements 是 list[CT_Shape] / CT_Picture / CT_GroupShape 等 _element 引用
    - 确保 elements 非空
    """
    if not elements:
        return None
    rects = [_shape_rect(el) for el in elements]
    rects = [r for r in rects if r]
    if not rects:
        return None
    gx = min(r[0] for r in rects)
    gy = min(r[1] for r in rects)
    gcx = max(r[0] + r[2] for r in rects) - gx
    gcy = max(r[1] + r[3] for r in rects) - gy

    g = slide.shapes.add_group_shape()
    g.name = group_name

    grpSpPr = g._element.find(qn("p:grpSpPr"))
    xfrm = grpSpPr.find(qn("a:xfrm"))
    if xfrm is not None:
        off = xfrm.find(qn("a:off"))
        ext = xfrm.find(qn("a:ext"))
        chOff = xfrm.find(qn("a:chOff"))
        chExt = xfrm.find(qn("a:chExt"))
        if off is not None and chOff is not None:
            off.set("x", str(gx)); off.set("y", str(gy))
            chOff.set("x", str(gx)); chOff.set("y", str(gy))
        if ext is not None and chExt is not None:
            ext.set("cx", str(gcx)); ext.set("cy", str(gcy))
            chExt.set("cx", str(gcx)); chExt.set("cy", str(gcy))

    for el in elements:
        g._element.append(el)
    return g


def group_elements_xml(slide, elements, group_name):
    """V3.2 加固版：把 _element list 打包为 Group（推荐入口）。

    直接传 `shape._element` 列表，绕开 `slide.shapes[sid]` 按 spTree 位置索引的
    陷阱（旧 API Bug 2：传 shape_id 整数列表会丢前几个 shape）。

    Args:
        slide: pptx slide
        elements: list of CT_Shape / CT_Picture / CT_GroupShape 的 _element 引用
        group_name: str，组名

    Returns:
        GroupShape 对象 or None（空列表）

    Example:
        # 收集 _element 而非 shape_id：
        elements = []
        for shape in shapes:
            ...
            elements.append(shape._element)
        group_elements_xml(slide, elements, "Group_Page1_Full")

    See: SKILL.md §3.2 加固警告（2026-08-25 老板实战验证）
    """
    return _group_xml(slide, list(elements), group_name)


def group_elements(slide, shape_ids, group_name):
    """⚠️ DEPRECATED（V3.2）：传 shape_id 整数列表会丢前几个 shape。

    `slide.shapes[sid]` 按 spTree **位置**索引，不是 Shape ID。即使不嵌套 group，
    shape_id 整数列表也可能丢前 2 个 shape（实测：Header_Title 和 Header_Logo 漏掉）。

    老板 2026-08-25 拍板：复杂页面（>20 shape）必须改用 `group_elements_xml` +
    `_element` 列表。这个函数保留仅为向后兼容，单 shape 场景还能用，
    复杂页面不要再用。

    V4.0 阶段1 修正：
      - 警告类别 ``DeprecationWarning`` → ``UserWarning``。
        原版用 DeprecationWarning，Python 默认**静默**该类别（仅 __main__ 触发时显示），
        在真实项目脚本里用户根本看不到，"强制迁移"效果为零。
      - 触发条件从 ``len >= 3`` 放宽为**无条件警告**：
        阶段0 实测证明，即使分组调用本身不嵌套，同页连续多次调用也会因
        spTree 位置变化而装错内容（demo 实测 4 个 Group 全部装错）。

    Args:
        slide: pptx slide
        shape_ids: list of shape_id 整数（DEPRECATED）
        group_name: str，组名

    Returns:
        GroupShape 对象 or None（空列表）
    """
    import warnings
    warnings.warn(
        "group_elements(shape_ids) 已弃用：slide.shapes[sid] 按 spTree 位置索引，"
        "同页多次调用会装错内容（阶段0 实测：demo 的 4 个 Group 全部装错，"
        "且第 2 张卡片文字被 z-order 遮挡不可见）。"
        "请改用 group_elements_xml(elements=[shape._element for shape in ...])。"
        "See SKILL.md §3.2 Bug 2.",
        UserWarning,
        stacklevel=2,
    )

    # 即使 deprecated，也提供最佳努力：通过 sid 找 shape 拿 _element
    # 注意：前面的 shape 被 group 后位置会变，所以这个实现对 >1 次 group 是错的
    elems = []
    for sid in shape_ids:
        try:
            sh = slide.shapes[sid]
            elems.append(sh._element)
        except (KeyError, IndexError):
            continue
    return _group_xml(slide, elems, group_name)


# =============================================================================
# V2.0 新增：长文本段落（L4 文字溢出友好）
# =============================================================================

def render_textbox(slide, x, y, w, h, text, font_size=BODY_BASE_PT,
                   bold=False, color=BLACK, align=PP_ALIGN.LEFT,
                   anchor=MSO_ANCHOR.TOP, line_spacing=1.20, font_name=None):
    """长文本段落（V2.0 推荐用于政策原文等 >30 字内容）。

    特点：
    - 默认 line_spacing=1.20（优于基础 LINE_TEXT 的 1.18）
    - 默认 anchor=TOP（避免长文垂直溢出）
    - 自动 word_wrap
    """
    box = slide.shapes.add_textbox(Emu(inch_to_emu(x)), Emu(inch_to_emu(y)),
                                   Emu(inch_to_emu(w)), Emu(inch_to_emu(h)))
    box.name = "TEXTBOX"
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(TEXT_MARGIN_IN)
    tf.margin_top = tf.margin_bottom = Inches(TEXT_MARGIN_IN)
    p = tf.paragraphs[0]
    p.alignment = align
    p.space_before = p.space_after = Pt(0)
    p.line_spacing = line_spacing
    r = p.add_run()
    r.text = text
    setfont(r, font_size, bold, color, font_name=font_name)
    return box


# =============================================================================
# V2.0 新增：theme dict 标准模板
# =============================================================================

THEME_RED_WHITE = {
    "primary":         RED,
    "primary_dark":    DARK_RED,
    "primary_light":   LIGHT_RED,
    "font_body":       TEXT_FONT_NAME,
}

THEME_BLUE_WHITE = {
    "primary":         RGBColor(0x1A, 0x5B, 0x8C),
    "primary_dark":    RGBColor(0x0C, 0x35, 0x52),
    "primary_light":   RGBColor(0xE6, 0xF0, 0xF8),
    "font_body":       TEXT_FONT_NAME,
}


# =============================================================================
# V1.0 组件注册表（向后兼容）
# =============================================================================

def _group_entry(slide, elements=None, group_name="Group", shape_ids=None, **kwargs):
    """COMPONENT_REGISTRY["GROUP"] 的统一入口（V4.0 阶段1 新增）。

    V3.2 时 registry 的 "GROUP" 直接指向已弃用的 ``group_elements``，
    导致 ``render_component(slide, "GROUP", ...)`` 走的是有缺陷的旧实现。

    V4.0 改为：
      - 优先走 ``elements``（新接口，group_elements_xml）
      - 兼容 ``shape_ids``（旧接口，会发出 UserWarning）
      - 两者都没给 → 明确报错，不静默返回 None

    Args:
        slide: pptx slide
        elements: list of shape._element（新接口，推荐）
        group_name: 组名
        shape_ids: list of shape_id 整数（旧接口，已弃用）
    """
    if elements is not None:
        return group_elements_xml(slide, elements, group_name)
    if shape_ids is not None:
        return group_elements(slide, shape_ids, group_name)
    raise ValueError(
        "GROUP 组件需要 elements（新，推荐：shape._element 列表）"
        " 或 shape_ids（旧，已弃用）"
    )


COMPONENT_REGISTRY = {
    "BORDER_HEADER": BORDER_HEADER,
    "FILL_HEADER":   FILL_HEADER,
    "OUTER_RING":    OUTER_RING,
    "CONCENTRIC_RINGS": CONCENTRIC_RINGS,
    "CARD_BORDER":   CARD_BORDER,
    "CHAIN_ARROW":   CHAIN_ARROW,
    "PILL_BADGE":    PILL_BADGE,
    "CIRCLE_NUM":    CIRCLE_NUM,
    "CORNER_ICON":   CORNER_ICON,
    "LINE_TEXT":     LINE_TEXT,
    # V2.0 新增
    "NATIVE_TABLE":  render_native_table,
    "TEXTBOX":       render_textbox,
    # V4.0 阶段1：改指向兼容入口（优先新接口，不再直接指向弃用函数）
    "GROUP":         _group_entry,
}


def render_component(slide, comp_type, **kwargs):
    """统一渲染入口。任何新加业务图形前先确认 comp_type 在 COMPONENT_REGISTRY 里。"""
    if comp_type not in COMPONENT_REGISTRY:
        raise ValueError(
            f"❌ 组件 {comp_type} 不在白名单。可用：{list(COMPONENT_REGISTRY.keys())}。"
        )
    return COMPONENT_REGISTRY[comp_type](slide, **kwargs)


__all__ = [
    # 配色
    "RED", "DARK_RED", "LIGHT_RED", "BLUE_DARK", "BLACK", "GRAY", "WHITE",
    # 档位
    "LW_THIN", "LW_BASE", "LW_BOLD", "LW_THICK",
    "RAD_NONE", "RAD_CARD", "RAD_PILL", "RAD_BIG",
    "TEXT_MARGIN_IN", "TEXT_LINE_SP", "TEXT_FONT_NAME",
    "TITLE_BASE_PT", "SUBTITLE_BASE_PT", "BODY_BASE_PT", "BODY_MIN_PT", "BODY_TINY_PT",
    "ICON_BIG_IN", "ICON_MID_IN", "ICON_SML_IN", "ICON_TINY_IN",
    # V2.0 色值归一化
    "STANDARD_PALETTE", "normalize_hex",
    # V3.2 画布与字体
    "EMU_PER_INCH", "DEFAULT_16_9_INCHES", "DEFAULT_4_3_INCHES",
    "FONT_FALLBACK", "FONT_FILE_CANDIDATES",
    # V4.1 返工 R-04：画布锁标准 EMU 值
    "CANVAS_16_9_EMU", "CANVAS_4_3_EMU", "LEGACY_16_9_EMU",
    # V4.1 返工 R-01 / R-05b：L3 合法红登记表
    "LEGAL_RED_FILL_NAMES", "CHART_SHAPES", "CHART_SHAPE_NAMES",
    # V4.0 阶段1：字体真实探测
    "detect_font",
    # V4.0 阶段1：单位换算（px_to_emu 为推荐入口）
    "px_to_inch", "px_to_emu", "inch_to_emu", "emu_to_inch",
    # 9 个基础组件 + V4.0 阶段4 新增 CONCENTRIC_RINGS
    "BORDER_HEADER", "FILL_HEADER", "OUTER_RING", "CONCENTRIC_RINGS",
    "CARD_BORDER",
    "CHAIN_ARROW", "PILL_BADGE", "CIRCLE_NUM", "CORNER_ICON", "LINE_TEXT",
    # V2.0 NATIVE 攻坚
    "render_native_table", "render_textbox",
    # 分组：group_elements_xml 为推荐入口，group_elements 保留兼容
    "group_elements_xml", "group_elements",
    # V2.0 theme 模板
    "THEME_RED_WHITE", "THEME_BLUE_WHITE",
    # 工厂
    "COMPONENT_REGISTRY", "render_component", "setfont",
]