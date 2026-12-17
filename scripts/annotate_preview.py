#!/usr/bin/env python
"""annotate_preview.py —— V3.2 红网格标注器（老板不用手写 JSON 的输入辅助）

输入：--image 原图路径
输出：
  - bbox_template.json：N 个 photo 占位 bbox（老板只需编辑 x0/y0/x1/y1 + type + desc）
  - annotate_preview.jpg：红网格编号预览图（老板肉眼定位）

工作流（替代"老板手写 bbox JSON"）：
  1. 跑这个脚本 → 生成 bbox_template.json + annotate_preview.jpg
  2. 老板用图片查看器打开 annotate_preview.jpg，按编号肉眼估算每张照片位置
  3. 老板直接编辑 bbox_template.json 填入真实坐标 + type + desc
  4. 跑 06_extract_photos.py --image ... --bbox bbox_template.json --pptx ... --out ...

V3.2 评审加固：解决"老板手写 bbox JSON 不现实"的 UX 痛点。
- 老板不用估算像素坐标（误差几像素就是几毫米错位）
- 用图片查看器 + 红网格 = 直观看到坐标位置
- bbox_template.json 是占位，老板只需填数字，不用学 JSON schema

用法示例：
    python annotate_preview.py --image input/客户拜访拍摄建议.jpg
    # 生成：
    #   input/客户拜访拍摄建议_annotate.json
    #   input/客户拜访拍摄建议_annotate.jpg
"""

import argparse
import json
import sys
from pathlib import Path

import cv2


def make_grid_overlay(img, grid_step=100):
    """在 img 上画红色网格（每 grid_step 像素一格，500px 主网格粗线）。

    返回带网格的 overlay（不修改原图）。
    """
    h, w = img.shape[:2]
    overlay = img.copy()
    # 细网格线（每 grid_step）
    for y in range(0, h, grid_step):
        cv2.line(overlay, (0, y), (w, y), (0, 0, 220), 1)
    for x in range(0, w, grid_step):
        cv2.line(overlay, (x, 0), (x, h), (0, 0, 220), 1)
    # 主网格（每 500px 粗线）
    for y in range(0, h, 500):
        cv2.line(overlay, (0, y), (w, y), (0, 0, 180), 2)
    for x in range(0, w, 500):
        cv2.line(overlay, (x, 0), (x, h), (0, 0, 180), 2)
    return overlay


def make_numbered_overlay(img, n_photos=9):
    """在 img 上画 1..n 编号（按 9 宫格分布，提示老板位置）。

    返回带编号的 overlay。
    """
    h, w = img.shape[:2]
    overlay = img.copy()
    rows, cols = 3, 3
    n_visible = min(n_photos, rows * cols)
    for i in range(n_visible):
        row = i // cols
        col = i % cols
        cx = int((col + 0.5) / cols * w)
        cy = int((row + 0.5) / rows * h)
        # 红色圆圈 + 数字
        cv2.circle(overlay, (cx, cy), 30, (0, 0, 220), 3)
        cv2.putText(overlay, str(i + 1), (cx - 12, cy + 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0, 0, 220), 3)
    # 如果 n_photos > 9，加提示
    if n_photos > 9:
        cv2.putText(overlay, f"... p10-p{n_photos} 用红色框标注（手动）",
                    (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 220), 2)
    return overlay


def make_bbox_template(img_size, n_photos=9):
    """生成 bbox_template.json（占位坐标，老板后续填真实值）。

    返回 dict 结构：
      {
        "image_size": [w, h],
        "photos": [
          {"id": "p01", "bbox": [0,0,0,0], "type": "", "desc": ""},
          ...
        ]
      }

    bbox 是基于 image_size 的像素坐标 [x0, y0, x1, y1]，
    老板填完后跑 06_extract_photos.py 即可。
    """
    h, w = img_size[:2]
    return {
        "image_size": [w, h],
        "photos": [
            {
                "id": f"p{i+1:02d}",
                "bbox": [0, 0, 0, 0],
                "type": "",
                "desc": "",
            }
            for i in range(n_photos)
        ],
    }


def main():
    ap = argparse.ArgumentParser(
        description="V3.2 红网格标注器：生成 bbox_template.json + annotate_preview.jpg"
    )
    ap.add_argument("--image", required=True, help="原图路径")
    ap.add_argument("--out-prefix", default=None,
                    help="输出文件前缀（默认 <image_basename>_annotate）")
    ap.add_argument("--n-photos", type=int, default=9,
                    help="默认生成几个 photo 占位（默认 9）")
    ap.add_argument("--grid-step", type=int, default=100,
                    help="网格步长（默认 100px）")
    ap.add_argument("--max-preview-side", type=int, default=1920,
                    help="预览图最长边（默认 1920px，避免保存文件巨大）")
    args = ap.parse_args()

    print(f"[INFO] 读原图: {args.image}", file=sys.stderr)
    img = cv2.imread(args.image)
    if img is None:
        print(f"[ERROR] 读图失败: {args.image}", file=sys.stderr)
        sys.exit(1)
    img_h, img_w = img.shape[:2]
    print(f"[INFO] 原图尺寸: {img_w}x{img_h}", file=sys.stderr)

    # 1. 网格 + 编号 overlay
    print(f"[INFO] 画红网格（步长 {args.grid_step}px） + {args.n_photos} 编号...", file=sys.stderr)
    overlay = make_grid_overlay(img, args.grid_step)
    overlay = make_numbered_overlay(overlay, args.n_photos)

    # 2. 缩放到合理显示尺寸（避免保存文件巨大）
    if max(img_h, img_w) > args.max_preview_side:
        scale = args.max_preview_side / max(img_h, img_w)
        new_w = int(img_w * scale)
        new_h = int(img_h * scale)
        overlay_small = cv2.resize(overlay, (new_w, new_h), interpolation=cv2.INTER_AREA)
        print(f"[INFO] 缩放预览 {img_w}x{img_h} → {new_w}x{new_h}", file=sys.stderr)
    else:
        overlay_small = overlay

    # 3. 输出文件路径
    img_path = Path(args.image)
    prefix = args.out_prefix or f"{img_path.stem}_annotate"
    out_json = img_path.parent / f"{prefix}.json"
    out_jpg = img_path.parent / f"{prefix}.jpg"

    # 4. 写 bbox_template.json（坐标按原图尺寸，老板填写后跑 06）
    template = make_bbox_template((img_h, img_w), args.n_photos)
    out_json.write_text(
        json.dumps(template, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )
    print(f"[OK] bbox 模板: {out_json}", file=sys.stderr)

    # 5. 写 annotate_preview.jpg
    cv2.imwrite(str(out_jpg), overlay_small)
    print(f"[OK] 红网格预览: {out_jpg}", file=sys.stderr)

    # 6. NEXT STEP 提示
    print(f"\n[NEXT STEP] 老板请：", file=sys.stderr)
    print(f"  1. 用图片查看器打开 {out_jpg}", file=sys.stderr)
    print(f"  2. 肉眼估算每张照片的 (x0, y0, x1, y1) 像素坐标", file=sys.stderr)
    print(f"  3. 编辑 {out_json} 填入 bbox + type + desc", file=sys.stderr)
    print(f"  4. 跑 06_extract_photos.py --image {args.image} \\", file=sys.stderr)
    print(f"                            --bbox {out_json} \\", file=sys.stderr)
    print(f"                            --pptx <your>.pptx --out <your>_extract.pptx", file=sys.stderr)


if __name__ == "__main__":
    main()