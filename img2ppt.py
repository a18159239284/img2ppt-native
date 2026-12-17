# -*- coding: utf-8 -*-
"""img2ppt.py —— 图 → 可编辑原生 PPT 的统一入口。

    python img2ppt.py analyze <图片> [--out 目录]      # 图 → Schema 草稿 + 标注图 + 待补清单
    python img2ppt.py build   <草稿.json> --out x.pptx  # Schema → PPTX
    python img2ppt.py auto    <图片> --out x.pptx       # analyze + build 一条龙

★ 三段式是设计出来的，不是凑的
------------------------------
``analyze`` 产出**草稿 + gaps 清单**，不直接出 PPTX。原因：
自动层能可靠给位置/尺寸/颜色/文字，但**给不出语义**，也**保证不了 OCR 不错字**。
直接出 PPTX 会得到一个"看着像、细看错"的产物。

正确用法：``analyze`` → AI 或人按 gaps 补 Schema → ``build``。
赶时间或图很简单时用 ``auto``，但产物必须标记为"未经校对"。

与 build.py 的关系
------------------
``build.py`` 是 Schema → PPTX 的入口（含校验门禁、verify、视觉 QA）。
本文件只负责**上游**：图 → Schema，然后调 ``build.py``。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import cv2

from vision.probe import probe_image, _imread_safe, _imwrite_safe
from vision.palette import extract_palette
from vision.detect import detect_shapes
from vision.ocr import run_ocr
from vision.segment import segment_graphics
from vision.compose import compose_schema, save_draft


def _print(msg):
    print(msg, flush=True)


def _annotate(img, shapes, texts, graphics, out_path):
    """画标注预览图：色块用绿框，文字用蓝框，图形用红框。"""
    canvas = img.copy()

    for s in shapes:
        x, y, w, h = s.bbox_px
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 200, 0), 2)
        cv2.putText(canvas, s.kind[:9], (x + 3, max(12, y + 14)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 150, 0), 1)

    for t in texts:
        x, y, w, h = t.bbox_px
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (255, 120, 0), 1)

    for g in graphics:
        x, y, w, h = g.bbox_px
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 0, 230), 2)
        cv2.putText(canvas, g.role_guess, (x + 3, max(12, y + 14)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 200), 1)

    _imwrite_safe(out_path, canvas)
    return out_path


def cmd_analyze(args) -> int:
    img_path = args.image
    out_dir = args.out or os.path.join(_ROOT, "output", _stem(img_path))
    os.makedirs(out_dir, exist_ok=True)

    _print(f"[1/6] 探测画布 … {img_path}")
    probe = probe_image(img_path, canvas_mode=args.canvas)
    _print(f"      {probe.width_px}x{probe.height_px}px → {probe.canvas_mode} "
           f"({probe.canvas_width_emu}x{probe.canvas_height_emu} EMU)")
    _print(f"      背景 {probe.background_hex} · 密度 {probe.px_per_inch} px/in")

    img = _imread_safe(probe.path)

    _print("[2/6] 取色板 …")
    pal = extract_palette(img, k=args.palette_k, background_hex=probe.background_hex)
    _print(f"      {pal.k} 个主色: " + ", ".join(
        f"{c.hex}({c.ratio * 100:.1f}%)" for c in pal.colors[:6]))

    # ★ 渐变/照片背景：**跳过色块检测**（2026-12-14 实测教训）
    #   渐变的每个色阶都会被 inRange 收成色块（实测 220 个），这些碎片盖在
    #   背景图上会挡住 3D 图标和底部波浪（渲染出来图标位置变成浅色块）。
    #   色块留在背景图里视觉 1:1，代价是它们不能单独编辑 —— 渐变图优先保真。
    if probe.background_is_gradient:
        _print("[3/6] 检测色块 … 跳过（渐变背景，色块留在背景层）")
        shapes = []
    else:
        _print("[3/6] 检测色块 …")
        shapes = detect_shapes(
            img, [(c.hex, c.ratio) for c in pal.colors], probe.background_hex,
            background_is_gradient=False,
        )
        _print(f"      {len(shapes)} 个几何体")
        for s in shapes[:6]:
            _print(f"        {s.kind:11s} {s.bbox_px} fill={s.fill_hex} "
                   f"stroke={s.stroke_hex} conf={s.confidence}")

    _print("[4/6] OCR 文字 …")
    texts = run_ocr(img, probe.path)
    _print(f"      {len(texts)} 个文字块")

    _print("[4.5/6] 识别字体 …")
    from vision.fontmatch import match_font
    font_match = match_font(img, texts)
    if font_match.font_name:
        _print(f"      {font_match.font_name}"
               f"{' Bold' if font_match.bold else ''}"
               f" · 得分 {font_match.score}"
               f" · 用 {font_match.blocks_used} 块投票")
        for n in font_match.notes:
            _print(f"      {n}")
    else:
        _print("      候选列表里没有靠谱的字体，render 将用默认字体")

    # ★ 字号校准：estimate_font_size 系统性低估 6~10%（实测估 31px，最佳 34px）
    #   用已识别字体逐块渲染比对，取 IoU 最高的字号，写回 TextBlock。
    #   必须在 compose 之前做 —— compose 会合并同行文字块，index 会变。
    if font_match.font_name and font_match.font_file and texts:
        from vision.fontmatch import calibrate_sizes
        cal = calibrate_sizes(img, texts, font_match.font_file)
        if cal:
            ratios = []
            for idx, (cal_px, cal_iou, est_px) in cal.items():
                if est_px > 0:
                    ratios.append(cal_px / est_px)
                if cal_iou >= 0.20:
                    # 记下校准前的值，compose 靠它算框宽放大系数
                    texts[idx].orig_font_size_px = est_px
                    texts[idx].font_size_px = cal_px
                    texts[idx].notes = (texts[idx].notes or []) + [
                        f"字号校准 {est_px}→{cal_px}px (IoU {cal_iou})"
                    ]
            if ratios:
                med = sorted(ratios)[len(ratios) // 2]
                _print(f"      字号校准 {len(cal)} 块 · 校准/估算比中位数 {med:.3f}")

    gfx_dir = os.path.join(out_dir, "graphics")
    if probe.background_is_gradient:
        _print("[5/6] 检测图形区 … 跳过（图形留在背景层）")
        graphics = []
    else:
        _print("[5/6] 检测图形区 …")
        graphics = segment_graphics(
            img,
            probe.background_hex,
            [s.bbox_px for s in shapes],
            [t.bbox_px for t in texts],
            gfx_dir,
            shape_confidences=[s.confidence for s in shapes],
        )
        _print(f"      {len(graphics)} 个图形（已裁切到 {gfx_dir}）")

    # ★ 渐变/照片背景：整页贴图铺底（先抹掉前景，避免与可编辑元素重影）
    background_elem = None
    if probe.background_is_gradient:
        from vision.background import build_background_element
        # ★ 只抹文字，不抹色块/图形（2026-12-14 实测教训）：
        #   抹 92 个前景区域后，背景糊成一片蓝，城市剪影照片整个没了。
        #   文字必须可编辑 → 必须抹（否则与文本框重影）；
        #   色块/图标/照片留在背景里 → 视觉 1:1，代价是它们不能单独编辑。
        #   这是「视觉保真」与「逐元素可编辑」的取舍，渐变图优先保真。
        fg_boxes = [t.bbox_px for t in texts]
        background_elem = build_background_element(
            img, fg_boxes, gfx_dir, _stem(img_path), probe)
        _print(f"[5.5/6] 渐变背景 → 整页贴图铺底（抹掉 {len(fg_boxes)} 个前景区域）")

    _print("[6/6] 融合成 Schema 草稿 …")
    schema, gaps = compose_schema(
        probe, shapes, texts, graphics, page_id=_stem(img_path),
        img=img, out_dir=out_dir, font_match=font_match, palette=pal,
        background_elem=background_elem,
    )
    paths = save_draft(schema, gaps, out_dir, page_id=_stem(img_path))

    annotate_path = os.path.join(out_dir, f"{_stem(img_path)}.annotate.png")
    _annotate(img, shapes, texts, graphics, annotate_path)

    # ★ OCR 基准落盘：双指标门禁的 CER 要拿它算文本准确率
    ocr_path = os.path.join(out_dir, f"{_stem(img_path)}.ocr.json")
    with open(ocr_path, "w", encoding="utf-8") as f:
        json.dump([{
            "text": t.text,
            "bbox_px": t.bbox_px,
            "conf": t.conf,
            "font_size_px": t.font_size_px,
        } for t in texts], f, ensure_ascii=False, indent=2)

    # 色板也落盘，供校验器做"本页色板"检查
    with open(os.path.join(out_dir, f"{_stem(img_path)}.palette.json"), "w",
              encoding="utf-8") as f:
        json.dump(pal.to_dict(), f, ensure_ascii=False, indent=2)

    _print("")
    _print("=" * 68)
    _print("草稿已生成（**未经校对，不可直接交付**）")
    _print("=" * 68)
    _print(f"  Schema   : {paths['schema']}")
    _print(f"  待补清单 : {paths['gaps']}  ({len(gaps)} 项)")
    _print(f"  标注预览 : {annotate_path}")
    _print(f"  裁切图形 : {gfx_dir}")
    _print("")
    _print("下一步：")
    _print("  1. 打开 gaps.json，逐项补 Schema（OCR 错字、形状类型、Logo 判定）")
    _print("  2. 对照 annotate.png 核对有没有漏元素")
    _print(f"  3. python img2ppt.py build {paths['schema']} --out result.pptx")

    return 0


def cmd_build(args) -> int:
    build_py = os.path.join(_ROOT, "build.py")
    cmd = [sys.executable, build_py, "--schema", args.schema, "--out", args.out]
    if args.verify:
        cmd.append("--verify")
    if args.render:
        cmd.append("--render")
    if args.ref:
        cmd += ["--ref", args.ref]
    if args.force:
        cmd.append("--force")

    _print("调用 build.py: " + " ".join(cmd))
    return subprocess.call(cmd)


def cmd_auto(args) -> int:
    """analyze + build 一条龙。产物标记为未经校对。"""
    out_dir = args.out_dir or os.path.join(_ROOT, "output", _stem(args.image))
    os.makedirs(out_dir, exist_ok=True)

    rc = cmd_analyze(argparse.Namespace(
        image=args.image,
        out=out_dir,
        canvas=args.canvas,
        palette_k=args.palette_k,
    ))
    if rc != 0:
        return rc

    schema_path = os.path.join(out_dir, f"{_stem(args.image)}.schema.json")
    _print("")
    _print("⚠️ auto 模式：跳过人工校对，直接渲染。")
    _print("   产物**未经校对**，OCR 错字与语义错误会带进 PPTX。")

    return cmd_build(argparse.Namespace(
        schema=schema_path,
        out=args.out,
        verify=True,
        render=args.render,
        ref=args.image,
        force=True,
    ))


def cmd_refine(args) -> int:
    """自动闭环：渲染 → 逐块校准字号/位置 → 重渲染，迭代到收敛。"""
    import json as _json
    from vision.refine import refine_schema

    with open(args.schema, encoding="utf-8") as f:
        schema = _json.load(f)

    probe = probe_image(args.ref)
    img = _imread_safe(probe.path)

    work_dir = args.work or os.path.join(_ROOT, "output", "refine", _stem(args.ref))

    def build_fn(sch, out_pptx):
        tmp = out_pptx + ".schema.json"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump(sch, f, ensure_ascii=False)
        build_py = os.path.join(_ROOT, "build.py")
        rc = subprocess.call([sys.executable, build_py, "--schema", tmp,
                              "--out", out_pptx, "--force"],
                             stdout=subprocess.DEVNULL)
        os.remove(tmp)
        if rc != 0:
            raise RuntimeError("build.py 失败")

    _print("启动自动校准闭环 …")
    best, history = refine_schema(
        schema, img, build_fn, probe.px_per_inch, work_dir,
        rounds=args.rounds, verbose=True,
    )

    out_schema = args.out or os.path.join(work_dir, "refined.schema.json")
    with open(out_schema, "w", encoding="utf-8") as f:
        _json.dump(best, f, ensure_ascii=False, indent=2)

    _print("")
    _print("=" * 68)
    _print("校准完成")
    _print("=" * 68)
    for h in history:
        _print(f"  round {h['round']}: SSIM {h['ssim']}")
    _print(f"  最佳 Schema: {out_schema}")
    _print(f"  下一步: python img2ppt.py build {out_schema} --out result.pptx")
    return 0


def _stem(path: str) -> str:
    base = os.path.splitext(os.path.basename(path))[0]
    return "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in base)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="img2ppt",
        description="图 / 截图 → 可编辑原生 PPT",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="图 → Schema 草稿 + 标注图 + 待补清单")
    p.add_argument("image")
    p.add_argument("--out", help="输出目录")
    p.add_argument("--canvas", choices=["standard_16_9", "standard_4_3", "custom"])
    p.add_argument("--palette-k", type=int, default=12)
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("build", help="Schema → PPTX")
    p.add_argument("schema")
    p.add_argument("--out", required=True)
    p.add_argument("--verify", action="store_true")
    p.add_argument("--render", action="store_true")
    p.add_argument("--ref")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("auto", help="analyze + build（产物未经校对）")
    p.add_argument("image")
    p.add_argument("--out", required=True)
    p.add_argument("--out-dir")
    p.add_argument("--canvas", choices=["standard_16_9", "standard_4_3", "custom"])
    p.add_argument("--palette-k", type=int, default=12)
    p.add_argument("--render", action="store_true")
    p.set_defaults(func=cmd_auto)

    p = sub.add_parser("refine", help="自动闭环：渲染→校准字号/位置→重渲染")
    p.add_argument("schema")
    p.add_argument("--ref", required=True, help="原图路径")
    p.add_argument("--out", help="校准后 Schema 输出路径")
    p.add_argument("--work", help="中间产物目录")
    p.add_argument("--rounds", type=int, default=4)
    p.set_defaults(func=cmd_refine)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
