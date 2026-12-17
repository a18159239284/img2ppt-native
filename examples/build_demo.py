"""全原生 PPT 复刻 V4.0 - Demo 模板（主题自适应 + NATIVE_TABLE + 单次分组）。

演示 V4.0 全套能力：
  1. THEME dict（不写死配色，可换蓝/红主题）
  2. render_native_table()  原生表格（攻坚点，禁 Pillow 截图）
  3. render_textbox()       长文本段落（line_spacing=1.2）
  4. group_elements_xml()   单次逻辑分组（V4.0：不再用已弃用的 group_elements）
  5. verify_pptx.py         L1-L10 校验

V4.0 阶段1 修复（相对 V2.0 原版）：

  ★ 修复 1 · 分组错乱
     原版同页调用 4 次 group_elements(shape_ids)（line 119-122）。
     slide.shapes[sid] 按 spTree **位置**索引，分组后位置变化导致后续调用装错内容。
     阶段0 实测：4 个 Group 全部装错（Header 装了表格+长文本、Table 装了卡片正文、
     Text 装了卡片框），且前 3 个 Group 被嵌套吞入第 4 个。

  ★ 修复 2 · 文字被 z-order 遮挡
     第 2 张卡片「可信流通基础设施」的标题与正文被 Group_Page2_Text 内的
     白色圆角矩形（z-order 更高、坐标完全重叠）盖住，渲染图上完全不可见。
     根因同上 —— 分组错乱导致 z-order 错乱。

  ★ 修复 3 · 输出路径写死
     原版 out = Path(__file__).parent / "outputs_demo" / ...，无 --out 参数，
     在生产目录运行会直接覆写生产文件。V4.0 改为 --out 可配置，
     并增加「输出路径不得落在生产技能目录」的运行前断言。

用法：
  python build_demo.py                        # 默认输出到 ./outputs_demo/
  python build_demo.py --out /path/to/x.pptx  # 指定输出
  python build_demo.py --no-verify            # 跳过末尾校验
  python build_demo.py --strict               # 校验用严格模式
"""

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pptx import Presentation
from pptx.util import Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

from ppt_styles import (
    RED, DARK_RED, LIGHT_RED, BLACK, WHITE, GRAY,
    LW_THIN, LW_BOLD, RAD_CARD, TEXT_FONT_NAME,
    render_component, render_native_table, render_textbox,
    group_elements_xml, THEME_RED_WHITE,
    CANVAS_16_9_EMU,
)

# 生产技能目录（运行前断言用：输出绝不能落在这里）
PRODUCTION_SKILL_DIR = Path(r"C:\Users\a1815\.workbuddy\skills\img2ppt-native")


# ====================== Step 1: 主题（不写死配色）======================
THEME = THEME_RED_WHITE

# ====================== 业务数据（按页面修改）======================
DATA = {
    "top_title": "Demo 页：政策环境研判（模板）",
    "sub_title": "2.1 示例小节：主题自适应 + 原生表格 + 分组",
    "long_text": "2026 年 3 月，十四届全国人大四次会议表决通过《十五五规划纲要》。"
                 "数字中国建设首次以独立篇章进行系统部署，核心表述为："
                 "以算力—算法—数据三位一体高效协同为主线，推进数字中国建设整体布局。",
    "table": [
        ["维度", "摘要要求", "商机信号"],
        ["算力", "构建全国一体算力网", "算力中心、边缘节点需求"],
        ["算法", "发展通用大模型与行业模型", "政务/行业大模型落地窗口"],
        ["数据", "完善数据产权制度", "数据要素流通平台需求激增"],
        ["安全", "构筑网络与安全屏障", "国密云、安全合规刚性门槛"],
    ],
}


def _assert_out_not_production(out: Path):
    """运行前断言：输出路径不得落在生产技能目录内。

    V4.0 阶段1 新增。原版输出路径写死在脚本同目录，在生产目录运行
    等于直接覆写生产基线文件。
    """
    try:
        resolved = out.resolve()
        prod = PRODUCTION_SKILL_DIR.resolve()
    except Exception:  # noqa: BLE001
        return
    if resolved == prod or prod in resolved.parents:
        raise RuntimeError(
            "❌ 输出路径落在生产技能目录内，拒绝运行：\n"
            "   输出：%s\n"
            "   生产：%s\n"
            "请用 --out 指定开发副本内的路径。" % (resolved, prod)
        )


def build(out_path: Path):
    """构建 Demo 页。返回输出路径。

    V4.0：全程收集 shape._element，最后**单次** group_elements_xml。
    """
    prs = Presentation()
    # V4.1 返工 R-04：画布锁标准 EMU 值（禁用「英寸 13.333」写法，会差 305 EMU）
    prs.slide_width = Emu(CANVAS_16_9_EMU[0])
    prs.slide_height = Emu(CANVAS_16_9_EMU[1])
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor(255, 255, 255)

    # V4.0：统一收集 _element 引用（不是 shape_id）
    all_elements = []

    def keep(shape):
        """登记 shape 及其复合组件子元素的 _element，供最终单次分组使用。

        V4.0：复合组件（BORDER_HEADER / OUTER_RING）会在返回值上附加
        ``_children``，必须一并收集，否则子元素会留在顶层未分组。
        """
        if shape is None:
            return shape
        all_elements.append(shape._element)
        for child in getattr(shape, "_children", []):
            all_elements.append(child._element)
        return shape

    # ----- 顶部标题（BORDER_HEADER）-----
    keep(render_component(slide, "BORDER_HEADER",
                          x=0.30, y=0.30, w=12.73, h=0.45,
                          label=DATA["top_title"],
                          font_size=18, font_color=THEME["primary_dark"],
                          line_color=THEME["primary"], line_w=LW_BOLD))

    # ----- 副标题 -----
    keep(render_component(slide, "LINE_TEXT",
                          x=0.30, y=0.85, w=12.73, h=0.30,
                          parts=[(DATA["sub_title"], 13, True, THEME["primary"])],
                          align=PP_ALIGN.LEFT))

    # ----- 原生表格（攻坚点：render_native_table）-----
    keep(render_native_table(slide, 0.80, 1.40, 11.70, 2.80, DATA["table"], THEME))

    # ----- 长文本段落（render_textbox line_spacing=1.2）-----
    keep(render_textbox(slide, 0.80, 4.40, 11.70, 0.90, DATA["long_text"],
                        font_size=10, color=BLACK,
                        align=PP_ALIGN.LEFT, line_spacing=1.20))

    # ----- 底部三段流程卡（联通能力→可信设施→赋能行业）-----
    seg_y, seg_h, seg_w = 5.50, 1.40, 3.60
    labels = ["联通核心能力", "可信流通基础设施", "赋能千行百业"]
    for i, lab in enumerate(labels):
        sx = 0.80 + i * (seg_w + 0.30)
        # 卡片底框先画，文字后画 → z-order 保证文字在框之上，不会被遮
        keep(render_component(slide, "CARD_BORDER",
                              x=sx, y=seg_y, w=seg_w, h=seg_h,
                              fill=WHITE, line=THEME["primary"],
                              rad=RAD_CARD, lw=LW_THIN))
        keep(render_component(slide, "LINE_TEXT",
                              x=sx, y=seg_y + 0.10, w=seg_w, h=0.30,
                              parts=[(lab, 11, True, THEME["primary_dark"])],
                              align=PP_ALIGN.CENTER))
        keep(render_component(slide, "LINE_TEXT",
                              x=sx + 0.15, y=seg_y + 0.45, w=seg_w - 0.30, h=0.80,
                              parts=[("示例要点：原生文本框，可双击编辑", 9, False, BLACK)],
                              align=PP_ALIGN.CENTER))
        if i < len(labels) - 1:
            # V4.0：箭头用 primary_light（浅红）而非 primary（主红）。
            # 箭头是连接符，不是 banner；用主红实心填充会被 L3 判为
            # "未登记的红色实心填充"。红色只做单点 accent，不做连接符主色。
            keep(render_component(slide, "CHAIN_ARROW",
                                  x=sx + seg_w + 0.04, y=seg_y + seg_h / 2 - 0.10,
                                  w=0.22, h=0.20, color=THEME["primary_light"]))

    # ----- 分组封装（V4.0：单次 group，元素按创建顺序保持 z-order）-----
    # 原版分 4 次调用 group_elements(shape_ids)，导致装错内容 + z-order 遮挡。
    # V4.0 改为单次 group_elements_xml(elements)，z-order 与创建顺序一致。
    group_elements_xml(slide, all_elements, "Group_Page_Full")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.core_properties.title = DATA["top_title"]
    prs.save(str(out_path))
    print("✓ 已生成 %s" % out_path)
    return out_path


def build_via_template(out_path: Path, template_name: str, verify: bool = True):
    """★ 阶段6 新增：模板示范路径 —— 走 ``templates`` + ``build.py`` 统一入口。

    docs/07 §4.4 规定：「examples/build_demo.py 阶段6 作为模板示范接入新入口」。

    与手写路径（``build()``）的差别
    --------------------------------
    | | 手写路径 ``build()`` | 模板路径（本函数） |
    |---|---|---|
    | 坐标 | 硬编码英寸 | 模板按参数算 EMU |
    | 组件 | 直接调 render_component | 产出 Schema，渲染统一走 build.py |
    | 分组 | 手动收集 _element 单次 group | 渲染器按 parent_id 自动分组 |
    | 校验 | 另起 subprocess 跑 verify | build.py --verify 内联 |
    | 代码量 | 见 phases/phase_6_7 代码量对比 | 数行参数 |

    Args:
        out_path: 输出 PPTX 路径
        template_name: 模板键（见 ``templates.TEMPLATE_REGISTRY``）
        verify: 是否在 build.py 里内联跑 verify

    Returns:
        输出路径
    """
    # 延迟导入：模板路径是可选模式，不影响手写路径的依赖
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from templates import render_template

    # demo 的 DATA 是「表格 + 长文本」形态 → 用 table_compare 模板示范
    if template_name == "table_compare":
        schema = render_template(
            "table_compare",
            title=DATA["top_title"],
            subtitle=DATA["sub_title"],
            headers=DATA["table"][0],
            rows=DATA["table"][1:],
            note=DATA["long_text"][:60] + "……",
        )
    else:
        raise ValueError(
            "demo 的 DATA 只适配 table_compare 模板（%r 未适配）。"
            "其它模板的样本见 phases/phase_6_7/templates/" % template_name)

    schema_path = out_path.with_suffix(".schema.json")
    schema.save(schema_path)

    import build as B
    rep = B.build(str(schema_path), str(out_path),
                  use_layout=False, verify_after=verify)
    print(rep.render_text())
    if rep.exit_code != 0:
        raise RuntimeError("模板构建失败，退出码 %d" % rep.exit_code)
    return out_path


def main(argv=None):
    ap = argparse.ArgumentParser(description="全原生 PPT Demo 构建（V4.0）")
    ap.add_argument("--out", default=None,
                    help="输出 PPTX 路径（默认 ./outputs_demo/demo_v2_红白版.pptx）")
    ap.add_argument("--no-verify", action="store_true", help="跳过末尾 verify_pptx 校验")
    ap.add_argument("--strict", action="store_true", help="verify 用严格模式")
    ap.add_argument("--via-template", default=None, metavar="TEMPLATE",
                    help="★ 阶段6：走模板 + build.py 统一入口（示范用），"
                         "如 --via-template table_compare。"
                         "不传则走原手写组件路径。")
    args = ap.parse_args(argv)

    if args.out:
        out = Path(args.out)
    else:
        # ★ 默认输出必须避开生产技能目录（2026-12-14 修）：
        #   skill 装到 PRODUCTION_SKILL_DIR 后，脚本同目录的 outputs_demo/
        #   就落在生产目录里，会被 _assert_not_production 拒绝运行
        #   （test_default_output_not_production 实测失败）。
        #   改为：若同目录在生产目录内，默认输出落到系统临时目录。
        _local = Path(__file__).parent / "outputs_demo" / "demo_v2_红白版.pptx"
        try:
            _in_prod = (PRODUCTION_SKILL_DIR.resolve() in _local.resolve().parents)
        except Exception:  # noqa: BLE001
            _in_prod = False
        if _in_prod:
            import tempfile
            out = Path(tempfile.gettempdir()) / "img2ppt_demo" / "demo_v2_红白版.pptx"
            out.parent.mkdir(parents=True, exist_ok=True)
        else:
            out = _local

    # V4.0：运行前断言输出不在生产目录
    _assert_out_not_production(out)

    # ★ 阶段6：模板示范路径
    if args.via_template:
        build_via_template(out, args.via_template,
                           verify=not args.no_verify)
        return 0

    p = build(out)

    if args.no_verify:
        return 0

    print()
    cmd = [sys.executable,
           str(Path(__file__).resolve().parent.parent / "verify_pptx.py"),
           str(p)]
    if args.strict:
        cmd.append("--strict")
    cmd.append("--expect-table")
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
