# -*- coding: utf-8 -*-
"""build.py —— V4.0 统一构建入口（阶段6）。

用法
----
::

    python build.py --schema page.json --out result.pptx
    python build.py --schema page.json --out result.pptx --verify
    python build.py --schema page.json --out result.pptx --verify --render --ref source.png

职责边界（docs/07 §4.3）
------------------------
**负责**：读 Schema → 调 core 建画布 → 调 components 渲染 → 调 qa 校验 → 落盘

**不负责**：
  - 视觉识别（原图 → Schema）—— 那是 ``vision`` 的事
  - 布局求解 —— 那是 ``core.layout`` 的事，本入口只负责调用
  - 修改 Schema 内容 —— 校验失败就停，不自动改（改产物是 qa 的禁区）

⚠️ 硬纪律
---------
  - Schema 有 ERROR 时**默认拒绝渲染**（与 ``core.render`` 门禁一致），
    要强行渲染必须显式 ``--force``，且产物会被标记。
  - 视觉 QA **无基准图不出结论**（阶段1 纪律）：``--ref`` 不传时
    不产出视觉还原度评分，只做结构层校验。

退出码
------
| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | Schema 校验未通过（门禁拒绝，未产出 PPTX） |
| 2 | 产物 verify 未通过 |
| 3 | 视觉 QA 未通过（差异率超阈值） |
| 4 | 参数 / 环境错误 |

实现归属：阶段6（docs/07 §4.2）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# 保证从任意目录调用都能 import 本工程模块
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

EXIT_OK = 0
EXIT_SCHEMA_FAIL = 1
EXIT_VERIFY_FAIL = 2
EXIT_VISUAL_FAIL = 3
EXIT_USAGE = 4

# 视觉 QA 差异率阈值（PENDING · 待老板拍板）
# 与 schemas/thresholds.py 的 PENDING 项同口径，暂用审计方建议值。
VISUAL_DIFF_THRESHOLD = 0.10


# ===========================================================================
# 报告
# ===========================================================================
class BuildReport:
    """构建过程报告（落盘 JSON + 终端渲染）。"""

    def __init__(self, schema_path, out_path):
        self.schema_path = str(schema_path)
        self.out_path = str(out_path)
        self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.steps = []
        self.schema_validation = None
        self.render = None
        self.verify = None
        self.visual_qa = None
        self.forced = False
        self.tolerated = []
        self.exit_code = EXIT_OK

    def step(self, name, ok, detail=None):
        self.steps.append({"name": name, "ok": bool(ok), "detail": detail})
        return ok

    def to_dict(self):
        def _safe(obj):
            if obj is None:
                return None
            if hasattr(obj, "to_dict"):
                try:
                    return obj.to_dict()
                except Exception:  # noqa: BLE001
                    pass
            if hasattr(obj, "__dict__"):
                return {k: _safe(v) for k, v in vars(obj).items()
                        if not k.startswith("_")}
            if isinstance(obj, (list, tuple)):
                return [_safe(x) for x in obj]
            if isinstance(obj, dict):
                return {k: _safe(v) for k, v in obj.items()}
            return obj

        return {
            "tool": "build.py (V4.0 阶段6 统一构建入口)",
            "started_at": self.started_at,
            "schema": self.schema_path,
            "out": self.out_path,
            "forced": self.forced,
            "tolerated": self.tolerated,
            "exit_code": self.exit_code,
            "steps": self.steps,
            "schema_validation": _safe(self.schema_validation),
            "render": _safe(self.render),
            "verify": _safe(self.verify),
            "visual_qa": _safe(self.visual_qa),
        }

    def render_text(self):
        lines = []
        lines.append("=" * 66)
        lines.append("V4.0 统一构建入口")
        lines.append("=" * 66)
        lines.append("Schema : %s" % self.schema_path)
        lines.append("输出   : %s" % self.out_path)
        if self.forced:
            lines.append("⚠️ 强制渲染（--force）：Schema ERROR 未清零")
        lines.append("")

        for s in self.steps:
            mark = "✅" if s["ok"] else "❌"
            lines.append("%s %s" % (mark, s["name"]))
            if s["detail"]:
                for d in str(s["detail"]).splitlines():
                    lines.append("     " + d)
        lines.append("")

        if self.schema_validation is not None:
            lines.append("--- Schema 校验 ---")
            lines.append(self.schema_validation.render())
            lines.append("")

        if self.render is not None:
            lines.append("--- 渲染 ---")
            lines.append(self.render.render())
            lines.append("")

        if self.verify is not None:
            lines.append("--- 产物校验（verify_pptx L1-L12）---")
            lines.append(self.verify_summary())
            lines.append("")

        if self.visual_qa is not None:
            lines.append("--- 视觉 QA ---")
            lines.append(self.visual_qa.render())
            lines.append("")

        lines.append("=" * 66)
        lines.append("退出码 %d" % self.exit_code)
        lines.append("=" * 66)
        return "\n".join(lines)

    def verify_summary(self):
        """verify 报告摘要。"""
        if self.verify is None:
            return "未执行"
        results = getattr(self.verify, "results", None)
        if not results:
            return "无结果"
        from collections import Counter
        cnt = Counter(str(getattr(r, "status", "?")).split(".")[-1] for r in results)
        lines = ["L1-L12 共 %d 项：%s" % (
            len(results), " / ".join("%s %d" % (k, v) for k, v in sorted(cnt.items())))]
        for r in results:
            st = str(getattr(r, "status", "")).split(".")[-1]
            if st in ("FAIL", "WARNING"):
                lv = getattr(r, "level", "?")
                tag = "（已容忍·不影响退出码）" if (
                    st == "FAIL" and lv in (self.tolerated or [])) else ""
                lines.append("  [%s] %s %s%s：%s" % (
                    st, lv, getattr(r, "name", "?"), tag,
                    str(getattr(r, "message", ""))[:90]))
        return "\n".join(lines)


# ===========================================================================
# 主流程
# ===========================================================================
def build(schema_path, out_path, canvas_mode=None, verify_after=False,
          render_after=False, ref_image=None, force=False, use_layout=True,
          autofit=False, photos_bbox=None, visual_threshold=None,
          corrected=False,
          strict=False, tolerate=None):
    """执行一次构建。

    Args:
        schema_path: Page Schema JSON 路径
        out_path: 输出 PPTX 路径
        canvas_mode: 覆盖 Schema 的画布模式（None = 用 Schema 自带）
        verify_after: 构建后跑 verify_pptx
        render_after: 构建后渲染 PNG（需要 LibreOffice）
        ref_image: 视觉 QA 基准图（None = 不做视觉结论）
        force: Schema 有 ERROR 时仍强行渲染
        use_layout: 是否先跑布局引擎
        autofit: 文本溢出是否撑高框（默认 False，保坐标保真）
        photos_bbox: 照片 bbox 声明 JSON（L10 用）
        visual_threshold: 视觉差异率阈值（默认 VISUAL_DIFF_THRESHOLD）
        strict: verify 严格模式
        tolerate: ★ 可容忍的校验级别集合（如 ``{"L12"}``）。
            **不改变 verify 的判定**，只影响退出码 —— 被容忍的 FAIL
            仍会在报告里完整列出。缺省 None = 任何 FAIL 都 exit 2。

    Returns:
        BuildReport

    Raises:
        FileNotFoundError / ValueError: 输入问题
    """
    tolerate = set(tolerate or ())
    from schemas import model as M, validator as V
    from core import render as R

    from pathlib import Path
    from schemas import model as M, validator as V
    from core import render as R

    sp = Path(schema_path)
    if not sp.exists():
        raise FileNotFoundError("Schema 不存在：%s" % sp)

    rep = BuildReport(sp, out_path)
    rep.forced = bool(force)
    if visual_threshold is None:
        visual_threshold = VISUAL_DIFF_THRESHOLD

    # ---- 1. 读 Schema ----
    try:
        schema = M.PageSchema.load(sp)
    except Exception as e:  # noqa: BLE001
        rep.step("读取 Schema", False, "%s: %s" % (type(e).__name__, e))
        rep.exit_code = EXIT_USAGE
        return rep
    rep.step("读取 Schema", True,
             "元素 %d / 关系 %d / 画布 %dx%d"
             % (len(schema.elements), len(schema.relations),
                schema.canvas.width_emu, schema.canvas.height_emu))

    # ---- 2. 画布模式覆盖（可选）----
    if canvas_mode:
        try:
            src = (schema.source.width_px, schema.source.height_px)
            if canvas_mode == "source_ratio":
                new_canvas = M.make_canvas("source_ratio", src_size=src)
            elif canvas_mode == "standard_16_9":
                new_canvas = M.make_canvas("standard_16_9")
            elif canvas_mode == "custom":
                new_canvas = M.make_canvas(
                    "custom",
                    width_emu=schema.canvas.width_emu,
                    height_emu=schema.canvas.height_emu)
            else:
                raise ValueError("未知画布模式 %r" % canvas_mode)
            old = (schema.canvas.width_emu, schema.canvas.height_emu)
            schema.canvas = new_canvas
            rep.step("画布模式覆盖 → %s" % canvas_mode, True,
                     "%dx%d → %dx%d" % (old[0], old[1],
                                        new_canvas.width_emu, new_canvas.height_emu))
        except Exception as e:  # noqa: BLE001
            rep.step("画布模式覆盖", False, "%s: %s" % (type(e).__name__, e))
            rep.exit_code = EXIT_USAGE
            return rep

    # ---- 3. Schema 校验（门禁）----
    vrep = V.validate(schema)
    rep.schema_validation = vrep
    rep.step("Schema 校验", vrep.ok,
             "ERROR %d / WARNING %d%s"
             % (vrep.counts["ERROR"], vrep.counts["WARNING"],
                "" if vrep.ok else " —— 门禁拒绝渲染"))

    if not vrep.ok and not force:
        rep.exit_code = EXIT_SCHEMA_FAIL
        return rep

    # ---- 4. 渲染 ----
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    try:
        rres = R.render_schema(schema, out_p, use_layout=use_layout,
                               force=True if force else False,
                               autofit=autofit)
    except Exception as e:  # noqa: BLE001
        rep.step("渲染 PPTX", False, "%s: %s" % (type(e).__name__, e))
        rep.exit_code = EXIT_SCHEMA_FAIL
        return rep
    rep.render = rres
    if not rres.ok or not out_p.exists():
        rep.step("渲染 PPTX", False, rres.render())
        rep.exit_code = EXIT_SCHEMA_FAIL
        return rep
    rep.step("渲染 PPTX", True,
             "成功 %d / 跳过 %d / 分组 %d / 警告 %d"
             % (len(rres.rendered), len(rres.skipped),
                len(rres.groups), len(rres.warnings)))

    # ---- 5. 产物校验（可选）----
    if verify_after:
        try:
            import io
            import contextlib
            import verify_pptx as VP
            vreport = VP.VerifyReport()
            # verify() 内部会直接 print 结果 —— 捕获掉，统一由本报告呈现
            with contextlib.redirect_stdout(io.StringIO()):
                VP.verify(str(out_p), report=vreport, quiet=True,
                          strict=strict, photos_bbox=photos_bbox)
            rep.verify = vreport
            failed = [r for r in vreport.results
                      if str(getattr(r, "status", "")).split(".")[-1] == "FAIL"]
            blocking = [r for r in failed
                        if getattr(r, "level", "") not in tolerate]
            tolerated = [r for r in failed
                         if getattr(r, "level", "") in tolerate]
            detail = "FAIL %d 项" % len(failed)
            if tolerated:
                detail += "（其中 %d 项已声明容忍：%s）" % (
                    len(tolerated), "、".join(
                        getattr(r, "level", "?") for r in tolerated))
            if blocking:
                detail += " —— 阻断：%s" % "、".join(
                    getattr(r, "level", "?") for r in blocking)
            rep.tolerated = [getattr(r, "level", "?") for r in tolerated]
            rep.step("产物校验 verify", not blocking, detail)
            if blocking:
                rep.exit_code = EXIT_VERIFY_FAIL
        except Exception as e:  # noqa: BLE001
            rep.step("产物校验 verify", False, "%s: %s" % (type(e).__name__, e))
            rep.exit_code = EXIT_VERIFY_FAIL

    # ---- 6. 渲染 PNG + 视觉 QA（可选）----
    if render_after or ref_image:
        try:
            from qa import visual_qa as VQ
            qa_dir = out_p.parent / (out_p.stem + "_qa")
            qa_dir.mkdir(parents=True, exist_ok=True)
            if ref_image:
                qrep = VQ.visual_qa(out_p, Path(ref_image), qa_dir)
                rep.visual_qa = qrep
                if qrep.ok:
                    passed = qrep.diff_ratio <= visual_threshold
                    rep.step("视觉 QA", passed,
                             "差异率 %.3f%%（阈值 %.1f%%）评分 %.1f"
                             % (qrep.diff_ratio * 100,
                                visual_threshold * 100, qrep.score))
                    if not passed:
                        rep.exit_code = max(rep.exit_code, EXIT_VISUAL_FAIL)
                else:
                    rep.step("视觉 QA", False, "无基准图 —— 不出具视觉结论")

                # ★ V4.1 双指标门禁：整体 SSIM/差异率对可编辑 PPT 不适用
                #   （实测物理上限 0.55–0.57，建议阈值 0.88 自相矛盾）。
                #   改卡两个各自可控的指标：结构还原度 + 文本准确率。
                try:
                    from vision.gate import evaluate_gate
                    from vision.probe import probe_image, _imread_safe

                    probe = probe_image(str(ref_image))
                    ref_img = _imread_safe(probe.path)
                    # pptx_to_png 返回 (list[Path], err) 元组
                    pngs, _png_err = VQ.pptx_to_png(out_p, qa_dir)
                    if pngs:
                        ren_img = _imread_safe(str(pngs[0]))
                        if ref_img is not None and ren_img is not None:
                            import json as _json
                            with open(schema_path, encoding="utf-8") as _f:
                                _sch = _json.load(_f)

                            # ★ 找 OCR 基准（同目录 <stem>.ocr.json，由 analyze 落盘）
                            _ocr_texts = None
                            try:
                                _ocr_p = Path(schema_path).parent / (
                                    Path(schema_path).name.split(".")[0] + ".ocr.json")
                                if _ocr_p.is_file():
                                    from vision.ocr import TextBlock
                                    with open(_ocr_p, encoding="utf-8") as _f:
                                        _raw = _json.load(_f)
                                    _ocr_texts = [
                                        TextBlock(text=r.get("text", ""),
                                                  bbox_px=r.get("bbox_px", [0, 0, 0, 0]),
                                                  conf=r.get("conf", 1.0))
                                        for r in _raw
                                    ]
                            except Exception:  # noqa: BLE001
                                _ocr_texts = None

                            gate = evaluate_gate(
                                ref_img, ren_img, _sch, probe.px_per_inch,
                                ocr_texts=_ocr_texts,
                                corrected=corrected,
                            )
                            rep.step("双指标门禁", gate.passed, gate.render())
                            if not gate.passed:
                                rep.exit_code = max(rep.exit_code, EXIT_VISUAL_FAIL)
                except Exception as e:  # noqa: BLE001
                    rep.step("双指标门禁", False, "%s: %s" % (type(e).__name__, e))
            else:
                pngs = VQ.pptx_to_png(out_p, qa_dir)
                rep.step("渲染 PNG", bool(pngs),
                         "%d 张 → %s" % (len(pngs), qa_dir))
        except Exception as e:  # noqa: BLE001
            rep.step("渲染/视觉 QA", False, "%s: %s" % (type(e).__name__, e))

    return rep


# ===========================================================================
# CLI
# ===========================================================================
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="build.py",
        description="V4.0 统一构建入口：Page Schema JSON → PPTX",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)

    ap.add_argument("--schema", required=True, help="Page Schema JSON 路径")
    ap.add_argument("--out", required=True, help="输出 PPTX 路径")

    ap.add_argument("--canvas-mode", default=None,
                    choices=["source_ratio", "standard_16_9", "custom"],
                    help="覆盖 Schema 的画布模式（缺省用 Schema 自带）")
    ap.add_argument("--verify", action="store_true",
                    help="构建后跑 verify_pptx（L1-L12）")
    ap.add_argument("--strict", action="store_true",
                    help="verify 严格模式（WARNING 升 FAIL）")
    ap.add_argument("--render", action="store_true",
                    help="构建后渲染 PNG（需 LibreOffice）")
    ap.add_argument("--corrected", action="store_true",
                    help="Schema 已过人工/AI 校对：双指标门禁按校对后标准卡 CER=0")
    ap.add_argument("--ref", default=None,
                    help="视觉 QA 基准图（原图）；不传则不出具视觉结论")
    ap.add_argument("--visual-threshold", type=float, default=None,
                    help="视觉差异率阈值（默认 %.2f，PENDING）"
                         % VISUAL_DIFF_THRESHOLD)
    ap.add_argument("--photos-bbox", default=None,
                    help="照片 bbox 声明 JSON（L10 用）")
    ap.add_argument("--tolerate", default=None,
                    help="可容忍的校验级别，逗号分隔（如 L12,L11）。"
                         "不改变判定，只影响退出码；被容忍的 FAIL 仍在报告里列出。"
                         "典型用途：历史页面的原版固有瑕疵（如 G02 的 6.0pt 字号，"
                         "L12 报警是路线图阶段3 明文要求的行为）")

    ap.add_argument("--force", action="store_true",
                    help="Schema 有 ERROR 时仍强行渲染（产物会被标记）")
    ap.add_argument("--no-layout", action="store_true",
                    help="不跑布局引擎，直接用 Schema 的 bbox")
    ap.add_argument("--autofit", action="store_true",
                    help="文本溢出按实测高度撑高框（默认关，保坐标保真）")

    ap.add_argument("--report", default=None, help="报告 JSON 落盘路径")
    ap.add_argument("--quiet", action="store_true", help="只输出最终退出码")

    args = ap.parse_args(argv)

    tolerate = None
    if args.tolerate:
        tolerate = {x.strip().upper() for x in args.tolerate.split(",")
                    if x.strip()}

    try:
        rep = build(
            args.schema, args.out,
            canvas_mode=args.canvas_mode,
            verify_after=args.verify,
            render_after=args.render,
            ref_image=args.ref,
            force=args.force,
            use_layout=not args.no_layout,
            autofit=args.autofit,
            photos_bbox=args.photos_bbox,
            visual_threshold=args.visual_threshold,
            corrected=args.corrected,
            strict=args.strict,
            tolerate=tolerate,
        )
    except FileNotFoundError as e:
        print("❌ %s" % e, file=sys.stderr)
        return EXIT_USAGE
    except Exception as e:  # noqa: BLE001
        print("❌ 构建异常：%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return EXIT_USAGE

    if not args.quiet:
        print(rep.render_text())
    else:
        print("exit=%d" % rep.exit_code)

    if args.report:
        from pathlib import Path
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2),
                      encoding="utf-8")
        if not args.quiet:
            print("报告已落盘：%s" % rp)

    return rep.exit_code


if __name__ == "__main__":
    sys.exit(main())
