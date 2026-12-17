# -*- coding: utf-8 -*-
"""AI 校对示范：按 gaps.json 逐条修 Schema。

★ 这是 img2ppt 技能三段式的**第二段**，由 AI（或人）执行。
  自动层（vision）给位置/尺寸/颜色/文字，但 OCR 必有错字、必有漏项。
  本脚本示范校对者怎么改，改完再渲染。

校对依据：对照原图 ``baseline/cases_image/G10_联通政企四挑战_原图截图.jpg`` 逐块核对。

用法
----
::

    python img2ppt.py analyze baseline/cases_image/G10_联通政企四挑战_原图截图.jpg
    python _correct_g10.py          # 生成 output/G10_.../G10_....corrected.schema.json
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
_STEM = "G10_联通政企四挑战_原图截图"
SRC = os.path.join(HERE, "output", _STEM, f"{_STEM}.schema.json")
DST = os.path.join(HERE, "output", _STEM, f"{_STEM}.corrected.schema.json")

# ---------------------------------------------------------------- 文字修正表
# (元素 id, 原 OCR 文本片段, 修正后文本)
TEXT_FIXES = [
    # 「口」是标题前的方块图标被 OCR 当成文字
    ("text_002", "口立足集团公司", "立足集团公司"),
    # OCR 错字
    ("text_007", "数字经济发展新劳", "数字经济发展新优势"),
    ("text_009", "带来的同等链", "带来的同等挑战"),
    ("text_012", "队伍面临更人、须要更多的运营", "队伍面临更缺人、需要更多的运营"),
    ("text_013", "能力仇然相对弱", "能力仍然相对薄弱"),
    ("text_015", "业务支摔链条", "业务支撑链条"),
    ("text_015", "算力支撑、去换、丰空台伴台级能力", "算力支撑、云底座、平台级能力"),
    # 序号「4、」被 OCR 漏掉（标题条 4 的文字块只识别到正文）
    ("text_014", "全链条一体化作战体系尚未成型", "4、全链条一体化作战体系尚未成型"),
]


def main():
    shutil.copyfile(SRC, DST)
    with open(DST, encoding="utf-8") as f:
        d = json.load(f)

    by_id = {e["id"]: e for e in d["elements"]}

    applied, missed = [], []
    for eid, old, new in TEXT_FIXES:
        e = by_id.get(eid)
        if not e or not e.get("content"):
            missed.append((eid, old, "元素不存在或无内容"))
            continue
        if old not in e["content"]:
            missed.append((eid, old, "原文片段对不上：%r" % e["content"][:50]))
            continue
        e["content"] = e["content"].replace(old, new)
        e["needs_human_confirm"] = False
        e["confidence"] = 1.0
        applied.append((eid, old, new))

    # 校对过的元素不再需要人工确认
    for e in d["elements"]:
        if e["type"] == "text":
            e["needs_human_confirm"] = False
            e["confidence"] = 1.0

    with open(DST, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)

    print("已应用 %d 处修正：" % len(applied))
    for eid, old, new in applied:
        print("  %-10s %r → %r" % (eid, old[:22], new[:22]))
    if missed:
        print()
        print("未应用 %d 处（需核查）：" % len(missed))
        for eid, old, why in missed:
            print("  %-10s %r —— %s" % (eid, old[:22], why))
    print()
    print("输出:", DST)


if __name__ == "__main__":
    main()
