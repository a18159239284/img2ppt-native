# -*- coding: utf-8 -*-
"""vision.fontmatch —— 字体识别（渲染比对法）。

为什么用渲染比对
----------------
"从图片猜字体名"没有可靠算法（同一字体有多份拷贝、截图里可能是任何字体）。
**最可靠的办法是反向验证**：拿候选字体各渲染一遍同一段文字，
看谁跟原图最像。这跟人眼判断字体是同一个道理，只是量化了。

流程
----
1. 从 OCR 结果里挑若干"干净"的文字块（单行、长度够、置信度高）
2. 每个候选字体按 OCR 估的字号渲染这段文字
3. 二值化后与原图文字块做 IoU（同时允许小范围平移搜索）
4. 汇总各块的得分，取中位数最高者

已知局限
--------
- 只能从**候选列表**里选，列表外字体识别不出来（返回 ``None`` 让人工指定）
- 文字块有压缩噪点时分数会被压低，但排序通常仍稳定
- 无法区分同一字体的不同字重版本（除非两个都在候选里）

用法
----
::

    from vision.fontmatch import match_font
    r = match_font(img, texts)
    print(r.font_name, r.score)      # 如 "Microsoft YaHei" 0.71
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


FONT_DIR = r"C:\Windows\Fonts"

# 候选字体：(显示名, 文件名, 是否粗体, fontconfig 名)
# 顺序无关紧要，得分说话；但把常见的中文黑体放前面，命中时更快
CANDIDATES = [
    ("Microsoft YaHei", "msyh.ttc", False, "Microsoft YaHei"),
    ("Microsoft YaHei", "msyhbd.ttc", True, "Microsoft YaHei"),
    ("Microsoft YaHei Light", "msyhl.ttc", False, "Microsoft YaHei Light"),
    ("DengXian", "Deng.ttf", False, "DengXian"),
    ("DengXian", "Dengb.ttf", True, "DengXian"),
    ("SimHei", "simhei.ttf", False, "SimHei"),
    ("SimSun", "simsun.ttc", False, "SimSun"),
    ("KaiTi", "simkai.ttf", False, "KaiTi"),
    ("FangSong", "simfang.ttf", False, "FangSong"),
    ("Noto Sans SC", "NotoSansSC-VF.ttf", False, "Noto Sans SC"),
]

# 挑块条件
MIN_TEXT_LEN = 4            # 太短的块区分度不够
MAX_TEXT_LEN = 24           # 太长的块对不齐
MIN_CONF = 0.80             # OCR 置信度下限
MAX_BLOCKS = 8              # 最多用几个块投票
SHIFT_RANGE = 3             # 平移搜索范围（px）


@dataclass
class FontMatch:
    """字体匹配结果。"""

    font_name: str = None
    font_file: str = None
    bold: bool = False
    score: float = 0.0
    scores: dict = field(default_factory=dict)     # {候选名: 得分}
    blocks_used: int = 0
    confidence: float = 0.0
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _render_text(text: str, font_path: str, size_px: int) -> np.ndarray:
    """用指定字体渲染一段文字，返回二值化后的灰度图（黑字白底）。"""
    try:
        font = ImageFont.truetype(font_path, size_px)
    except OSError:
        return None

    # 先量尺寸
    bbox = font.getbbox(text)
    if not bbox:
        return None
    w = max(1, bbox[2] - bbox[0] + 4)
    h = max(1, bbox[3] - bbox[1] + 4)

    canvas = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(canvas)
    draw.text((2 - bbox[0], 2 - bbox[1]), text, font=font, fill=0)
    return np.array(canvas)


def _binarize(gray: np.ndarray) -> np.ndarray:
    """二值化为"文字=1"。

    用 Otsu 自动阈值，适配各种背景色（白底黑字、红底白字）。
    """
    if gray.size == 0:
        return None
    _, bw = cv2.threshold(gray, 0, 255,
                          cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return (bw == 0).astype(np.uint8)        # 文字像素 = 1


def _best_iou(a: np.ndarray, b: np.ndarray, shift: int = SHIFT_RANGE) -> float:
    """两个二值掩码在 ±shift 平移下的最佳 IoU。

    文字位置差 1~2px 就足以把 IoU 打到很低，所以必须做平移搜索，
    否则「位置微差」会淹没「字形差异」。
    """
    if a is None or b is None:
        return 0.0

    h = max(a.shape[0], b.shape[0]) + shift * 2
    w = max(a.shape[1], b.shape[1]) + shift * 2
    pa = np.zeros((h, w), np.uint8)
    pb = np.zeros((h, w), np.uint8)
    pa[shift:shift + a.shape[0], shift:shift + a.shape[1]] = a
    pb[shift:shift + b.shape[0], shift:shift + b.shape[1]] = b

    best = 0.0
    for dy in range(-shift, shift + 1):
        for dx in range(-shift, shift + 1):
            moved = np.roll(np.roll(pb, dy, axis=0), dx, axis=1)
            inter = np.logical_and(pa, moved).sum()
            union = np.logical_or(pa, moved).sum()
            if union > 0:
                v = inter / float(union)
                if v > best:
                    best = v
    return best


def _pick_blocks(texts: list) -> list:
    """挑适合比对字体的文字块。"""
    cands = []
    for t in texts:
        txt = (t.text or "").strip()
        if not (MIN_TEXT_LEN <= len(txt) <= MAX_TEXT_LEN):
            continue
        if t.conf < MIN_CONF:
            continue
        # 只要中文占比高的块：西文字形区分度低
        cjk = sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
        if cjk / max(1, len(txt)) < 0.5:
            continue
        cands.append(t)

    # 字号中等、置信度高的优先
    cands.sort(key=lambda t: (-t.conf, abs((t.font_size_px or 0) - 26)))
    return cands[:MAX_BLOCKS]


def calibrate_sizes(img: np.ndarray, texts: list, font_file: str,
                    font_dir: str = FONT_DIR, scale_range=(0.80, 1.35),
                    step: int = 1) -> dict:
    """用已识别字体逐块校准字号。

    ★ 修的问题：``estimate_font_size`` 系统性**低估 6~10%**
      （实测估 31.1px，最佳 34px；32.6px → 34px）。原因有两个：
      1. 标点按 1 个全角单位计，实际占宽更小
      2. ASCII 按 0.55 计，偏大

      估算公式不可能对所有排版都准，所以用**渲染比对**直接搜：
      每个块用候选字号各渲染一遍，取与原图 IoU 最高的那个。

    Args:
        img: BGR 原图
        texts: ``list[TextBlock]``
        font_file: 已识别的字体文件名（如 ``msyhbd.ttc``）
        font_dir: 字体目录
        scale_range: 相对估算字号的搜索范围
        step: 字号步长（px）

    Returns:
        {block_index: (best_size_px, best_iou, estimated_px)}
    """
    fpath = os.path.join(font_dir, font_file)
    if not os.path.isfile(fpath):
        return {}

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = {}

    for i, t in enumerate(texts):
        txt = (t.text or "").strip()
        x, y, w, h = t.bbox_px
        if not txt or w <= 0 or h <= 0:
            continue
        if not (MIN_TEXT_LEN <= len(txt) <= MAX_TEXT_LEN):
            continue

        ref = gray[y:y + h, x:x + w]
        ref_bw = _binarize(ref)
        if ref_bw is None or ref_bw.sum() == 0:
            continue

        est = t.font_size_px or h * 0.95
        lo = max(6, int(est * scale_range[0]))
        hi = int(est * scale_range[1]) + 1

        best = (0.0, None)
        for sz in range(lo, hi + 1, step):
            rendered = _render_text(txt, fpath, sz)
            if rendered is None:
                continue
            ren_bw = _binarize(rendered)
            if ren_bw is None or ren_bw.sum() == 0:
                continue
            # 渲染宽度与原图差太多说明这个字号不可能是它
            if abs(ren_bw.shape[1] - ref_bw.shape[1]) > ref_bw.shape[1] * 0.40:
                continue
            iou = _best_iou(ref_bw, ren_bw, SHIFT_RANGE)
            if iou > best[0]:
                best = (iou, sz)

        if best[1] is not None:
            out[i] = (float(best[1]), round(best[0], 4), round(float(est), 2))

    return out


def match_font(img: np.ndarray, texts: list, candidates: list = None,
              font_dir: str = FONT_DIR) -> FontMatch:
    """识别字体。

    Args:
        img: BGR 原图
        texts: ``list[TextBlock]``（来自 ``vision.ocr``）
        candidates: 候选字体表，默认用内置 ``CANDIDATES``
        font_dir: 字体目录

    Returns:
        FontMatch —— ``font_name`` 为 None 表示候选里没有靠谱的
    """
    cands = candidates or CANDIDATES
    blocks = _pick_blocks(texts)

    result = FontMatch(blocks_used=len(blocks))
    if not blocks:
        result.notes.append("没有适合比对字体的文字块（需中文占比高、长度 4~24、置信度 ≥0.8）")
        return result

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    per_cand = {}

    for (name, fname, bold, cfg_name) in cands:
        fpath = os.path.join(font_dir, fname)
        if not os.path.isfile(fpath):
            continue

        scores = []
        for t in blocks:
            x, y, w, h = t.bbox_px
            if w <= 0 or h <= 0:
                continue
            ref = gray[y:y + h, x:x + w]
            ref_bw = _binarize(ref)
            if ref_bw is None or ref_bw.sum() == 0:
                continue

            size_px = int(round(t.font_size_px or h * 0.95))
            rendered = _render_text(t.text, fpath, size_px)
            if rendered is None:
                continue
            ren_bw = _binarize(rendered)
            if ren_bw is None or ren_bw.sum() == 0:
                continue

            # 尺寸差太多说明字号估错，比对无意义
            if abs(ren_bw.shape[1] - ref_bw.shape[1]) > ref_bw.shape[1] * 0.35:
                continue

            scores.append(_best_iou(ref_bw, ren_bw))

        if scores:
            per_cand[(name, fname, bold, cfg_name)] = scores

    if not per_cand:
        result.notes.append("所有候选字体都渲染失败或尺寸对不上")
        return result

    # 用中位数得分，抗个别块对齐失败
    for key, scores in per_cand.items():
        result.scores[f"{key[0]}{' Bold' if key[2] else ''} ({key[1]})"] = round(
            float(np.median(scores)), 4)

    best_key = max(per_cand, key=lambda k: float(np.median(per_cand[k])))
    best_score = float(np.median(per_cand[best_key]))

    result.font_name = best_key[0]
    result.font_file = best_key[1]
    result.bold = best_key[2]
    result.score = round(best_score, 4)
    result.confidence = round(min(1.0, best_score * 1.4), 3)

    # 与第二名拉开差距才算可信
    sorted_scores = sorted(
        (float(np.median(v)) for v in per_cand.values()), reverse=True)
    if len(sorted_scores) >= 2:
        margin = sorted_scores[0] - sorted_scores[1]
        result.notes.append(
            f"与第二名差距 {margin:.3f}"
            + ("（区分明显）" if margin >= 0.03 else "（差距小，建议人工确认）")
        )
    result.notes.append(f"用 {len(blocks)} 个文字块投票")

    return result
