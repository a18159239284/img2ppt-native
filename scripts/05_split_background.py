"""
05_split_background.py — A 方案升级版：post-process 拆分大背景图

解决 DeckWeaver 的"container 吸收"问题（照片/图标/装饰被并进一张大图，
导致老板在 PPT 里选中照片时连边框一起选中）。

原理：
  1. 找 PPTX 里覆盖 >50% 页面的大背景图（PICTURE，如 v011/v005）
  2. 用"饱和度 + 边缘密度"检测大图内部的非背景子区域（照片特征：
     S 均值 ~75 vs 背景 ~1.5；边缘密度 0.13 vs 0.00）
  3. 从大图对应区域裁出独立 PNG（存到 work-dir/assets/split/）
  4. 用 cv2.inpaint 把大图里该区域抹成背景（白底）
  5. 重新打包 PPTX：大图换成抹白版 + 叠加独立 PICTURE（可单独选中/替换/移动）

用法：
  python scripts/05_split_background.py \
      --pptx output/dw_runN/slides.pptx \
      --inventory output/dw_runN/inventory/page_01.inventory.json \
      --out output/dw_runN/slides_split.pptx \
      [--min-area-ratio 0.015] [--sat-threshold 25]

坐标系说明：
  - inventory bbox 是原图像素坐标（如 1920x844）
  - PPTX 元素用 EMU（1 inch = 914400 EMU，默认 96 DPI → px × 9525 = EMU）
"""

import argparse
import json
import io
import sys
from pathlib import Path

import cv2
import numpy as np
from pptx import Presentation
from pptx.util import Emu
from pptx.oxml.ns import qn

PX_PER_INCH = 96.0
EMU_PER_INCH = 914400.0


def px_to_emu(px: float) -> int:
    return int(px / PX_PER_INCH * EMU_PER_INCH)


def load_image(blob: bytes) -> np.ndarray:
    """PPTX 图片 blob → cv2 BGR 图。"""
    arr = np.frombuffer(blob, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def image_to_png_bytes(img: np.ndarray) -> bytes:
    """cv2 BGR 图 → PNG bytes。"""
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("PNG 编码失败")
    return buf.tobytes()


def find_big_background(slide, page_area_emu: int) -> list:
    """找覆盖 >50% 页面的大背景 PICTURE 元素。返回 (shape, blob) 列表。"""
    bigs = []
    for shape in slide.shapes:
        if shape.shape_type != 13:  # PICTURE
            continue
        area = (shape.width or 0) * (shape.height or 0)
        if area > page_area_emu * 0.5:
            try:
                blob = shape.image.blob
            except Exception:
                continue
            bigs.append((shape, blob))
    return bigs


def detect_photo_regions(img: np.ndarray,
                         min_area_ratio: float = 0.004,
                         max_aspect: float = 8.0) -> list[tuple]:
    """检测大图内部的照片/非背景子区域。返回 [(x, y, w, h), ...]。

    算法（两步投影法）：
      1. 垂直投影找「照片列」：非白 mask 按列投影，找密度 > 0.5 且
         宽度 > 200px 的连续列段（照片列特征：x 720-1392 密度 0.94）
      2. 列内水平投影分行：在照片列内按行投影，找密度 > 0.6 的
         连续行段，每段 = 一张照片（照片1: y60-204, 照片2: y228-348...）

    为什么可靠：DeckWeaver 的 clean 图里文字/图标/色块已被擦除，
    照片是唯一的大块非白连续区域。
    """
    h, w = img.shape[:2]
    diff = np.abs(img.astype(np.int16) - 255).max(axis=2)
    nonwhite = (diff > 15).astype(np.uint8)

    # ---- 1. 垂直投影找照片列 ----
    col_density = nonwhite.mean(axis=0)
    smooth = np.convolve(col_density, np.ones(12) / 12, mode="same")
    # 阈值 0.5 找宽列（包含密度过渡区，便于后续精确截取）
    col_mask = (smooth > 0.5).astype(np.uint8)
    cols, _ = cv2.findContours(
        col_mask.reshape(1, -1).astype(np.uint8) * 255,
        cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    photo_cols = []
    for c in cols:
        x0, _, cw, _ = cv2.boundingRect(c)
        # 放宽最小宽：从 200 改 100，支持多个并列的小列段
        # （如 sample3 的 3 个市场块，每个块都是独立列段）
        if cw < 100:
            continue
        # 从图像最右端向左找"密度 ≥ 0.3 的位置"作列段右边界
        end_x = x0 + cw
        for xi in range(w - 1, x0, -1):
            if smooth[xi] < 0.3:
                continue
            end_x = xi + 1
            break
        # 留 30px 缓冲（最小宽也对应改 100）
        end_x = max(x0 + 100, end_x - 30)
        if end_x - x0 < 100:
            continue
        photo_cols.append((x0, end_x))

    if not photo_cols:
        return []

    regions = []
    img_area = h * w
    for (col_x0, col_x1) in photo_cols:
        # ---- 2. 列内水平投影分行 ----
        col_region = nonwhite[:, col_x0:col_x1]
        row_density = col_region.mean(axis=1)
        smooth_row = np.convolve(row_density, np.ones(12) / 12, mode="same")
        row_mask = (smooth_row > 0.6).astype(np.uint8)
        rows, _ = cv2.findContours(
            row_mask.reshape(-1, 1).astype(np.uint8) * 255,
            cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for r in rows:
            _, y0, _, rh = cv2.boundingRect(r)
            if rh < 40:  # 太矮的段不拆
                continue
            # 加 padding
            pad = 3
            x0 = max(0, col_x0 - pad)
            y0p = max(0, y0 - pad)
            x1 = min(w, col_x1 + pad)
            y1 = min(h, y0 + rh + pad)
            rw, rh2 = x1 - x0, y1 - y0p
            area = rw * rh2
            if area < img_area * min_area_ratio:
                continue
            aspect = max(rw, rh2) / max(1, min(rw, rh2))
            if aspect > max_aspect:
                continue
            regions.append((x0, y0p, rw, rh2))
    return regions


def inpaint_regions(img: np.ndarray, regions: list[tuple]) -> np.ndarray:
    """把照片区域抹成背景色（白底 + inpaint 平滑边缘）。"""
    result = img.copy()
    mask = np.zeros(img.shape[:2], np.uint8)
    for (x, y, w, h) in regions:
        # 稍微扩大 mask 确保边缘也抹掉
        pad = 6
        x0 = max(0, x - pad)
        y0 = max(0, y - pad)
        x1 = min(img.shape[1], x + w + pad)
        y1 = min(img.shape[0], y + h + pad)
        mask[y0:y1, x0:x1] = 255
    if mask.any():
        result = cv2.inpaint(result, mask, 5, cv2.INPAINT_TELEA)
    return result


def split_background(pptx_path: str, inventory_path: str, out_path: str,
                     min_area_ratio: float) -> dict:
    """主流程：找大图 → 检测子区域 → 裁 PNG → inpaint → 叠加 PICTURE。"""
    prs = Presentation(pptx_path)
    slide = prs.slides[0]
    page_w_emu = prs.slide_width
    page_h_emu = prs.slide_height
    page_area_emu = page_w_emu * page_h_emu

    # inventory：找大背景图对应的像素坐标（用于输出诊断信息）
    inv_data = []
    if Path(inventory_path).exists():
        inv_data = json.loads(Path(inventory_path).read_text(encoding="utf-8"))

    bigs = find_big_background(slide, page_area_emu)
    print(f"[INFO] 找到 {len(bigs)} 个大背景 PICTURE（覆盖 >50% 页面）", file=sys.stderr)
    if not bigs:
        print("[INFO] 没有大背景图，无需拆分", file=sys.stderr)
        prs.save(out_path)
        return {"split_count": 0}

    out_dir = Path(out_path).parent / "assets" / "split"
    out_dir.mkdir(parents=True, exist_ok=True)

    total_split = 0
    for bi, (shape, blob) in enumerate(bigs):
        img = load_image(blob)
        if img is None:
            print(f"[WARN] 大图 {bi} 无法解码，跳过", file=sys.stderr)
            continue
        h, w = img.shape[:2]
        print(f"[INFO] 大图 {bi}: {w}x{h} px", file=sys.stderr)

        # 大图 blob 像素尺寸 vs PPTX shape EMU 尺寸 → scale_x/y
        big_w_emu = shape.width or 0
        big_h_emu = shape.height or 0
        # 用大图实际 EMU 尺寸做 scale（避免 blob 和 PPT 尺寸比例 ≠ 96 DPI 的坑）
        scale_x_emu_per_px = big_w_emu / w if w else 0
        scale_y_emu_per_px = big_h_emu / h if h else 0

        regions = detect_photo_regions(img, min_area_ratio)
        print(f"[INFO] 检测到 {len(regions)} 个非背景子区域", file=sys.stderr)

        if not regions:
            continue

        # 1. 裁出独立 PNG + 叠加独立 PICTURE
        for ri, (x, y, rw, rh) in enumerate(regions):
            crop = img[y:y + rh, x:x + rw]
            crop_bytes = image_to_png_bytes(crop)
            crop_path = out_dir / f"split_{bi}_{ri}.png"
            crop_path.write_bytes(crop_bytes)

            # 像素 → EMU（大图实际 EMU 尺寸，非 96 DPI 假设）
            left_emu = (shape.left or 0) + int(x * scale_x_emu_per_px)
            top_emu = (shape.top or 0) + int(y * scale_y_emu_per_px)
            w_emu = int(rw * scale_x_emu_per_px)
            h_emu = int(rh * scale_y_emu_per_px)
            photo_pic = slide.shapes.add_picture(
                str(crop_path), left_emu, top_emu,
                width=w_emu, height=h_emu)
            # z-order：把照片 PICTURE 移到所有非大图 shape 之前（z-order 下）
            spTree = shape._element.getparent()
            photo_elem = photo_pic._element
            spTree.remove(photo_elem)
            spTree.insert(list(spTree).index(shape._element) + 1, photo_elem)
            print(f"[INFO]   ├ 裁出 {crop_path.name} ({rw}x{rh}px) → 独立 PICTURE @({left_emu/EMU_PER_INCH:.2f},{top_emu/EMU_PER_INCH:.2f})in", file=sys.stderr)
            total_split += 1

        # 2. inpaint 大图（把照片区域抹白）
        new_img = inpaint_regions(img, regions)

        # 3. 替换大图 blob（直接改 part._blob）
        try:
            blip = shape._element.blipFill.blip
            r_id = blip.get(qn("r:embed"))
            if r_id is None:
                raise ValueError("blip 无 r:embed")
            part = shape.part.related_part(r_id)
            part._blob = image_to_png_bytes(new_img)
            print(f"[INFO]   └ 大图已 inpaint 抹白 {len(regions)} 个子区域", file=sys.stderr)
        except Exception as e:
            print(f"[WARN] 大图替换失败（{e}），跳过 inpaint", file=sys.stderr)

    prs.save(out_path)
    print(f"[INFO] 完成 → {out_path}", file=sys.stderr)
    print(f"[INFO] 共拆分 {total_split} 个独立子元素", file=sys.stderr)
    return {"split_count": total_split}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-area-ratio", type=float, default=0.008,
                    help="子区域最小面积占比（相对大图），默认 0.008")
    args = ap.parse_args()

    split_background(args.pptx, args.inventory, args.out,
                     args.min_area_ratio)


if __name__ == "__main__":
    main()