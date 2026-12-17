#!/usr/bin/env python
"""
图片内实拍照片提取 → PPTX 嵌入

按老板方案（2026-08-09）：
  - 阶段 1：模型视觉识别 → bbox JSON（牛马自己看图输出）
  - 阶段 2：图像处理工具链执行裁切 → 独立 PNG → 嵌入 PPTX

输入：
  --image    原图路径
  --bbox     bbox JSON 路径（含 9 张照片坐标）
  --pptx     DeckWeaver 输出的 PPTX
  --out      输出 PPTX 路径

输出：
  - 输出 PPTX（独立可选中的照片 PICTURE）
  - assets/extracted/*.png（裁出的照片 PNG，老板可手动精调）
"""

import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


EMU_PER_INCH = 914400


def load_bbox(bbox_path: str) -> list:
    """读 bbox JSON。"""
    data = json.loads(Path(bbox_path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "photos" in data:
        return data["photos"]
    if isinstance(data, list):
        return data
    raise ValueError(f"bbox JSON 格式不对: {bbox_path}")


def crop_photos(image_path: str, photos: list, out_dir: Path) -> dict:
    """按 bbox 裁切原图，存为独立 PNG。返回 {photo_id: (png_path, crop_array)}。"""
    img = cv2.imread(image_path)
    if img is None:
        raise ValueError(f"读图失败: {image_path}")
    img_h, img_w = img.shape[:2]

    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    for p in photos:
        if "bbox" not in p or "id" not in p:
            raise ValueError(f"bbox 条目缺少 id 或 bbox 字段: {p}")
        bbox = p["bbox"]
        if len(bbox) != 4:
            raise ValueError(f"bbox 必须是 [x0,y0,x1,y1] 四元组: {p}")
        x0, y0, x1, y1 = bbox
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"bbox 宽高必须为正: {p}")
        # 加 2px padding（防止边切到内容）
        x0p = max(0, x0 - 2)
        y0p = max(0, y0 - 2)
        x1p = min(img_w, x1 + 2)
        y1p = min(img_h, y1 + 2)
        if x1p <= x0p or y1p <= y0p:
            raise ValueError(f"bbox 超出原图范围 ({img_w}x{img_h}): {p}")
        crop = img[y0p:y1p, x0p:x1p]
        png_path = out_dir / f"{p['id']}.png"
        if not cv2.imwrite(str(png_path), crop):
            raise IOError(f"写入裁切图失败: {png_path}")
        result[p["id"]] = (png_path, crop)
        print(f"  [crop] {p['id']} ({x1p-x0p}x{y1p-y0p}px) → {png_path.name}", file=sys.stderr)
    return result


def find_big_background(slide, page_area_emu: int):
    """找 PPTX 里覆盖 >50% 页面的 PICTURE（v005 这种整张大背景）。"""
    for s in slide.shapes:
        try:
            if s.shape_type != MSO_SHAPE_TYPE.PICTURE:
                continue
        except Exception:
            continue
        area = (s.width or 0) * (s.height or 0)
        if area > page_area_emu * 0.5:
            try:
                blob = s.image.blob
            except Exception as e:  # noqa: BLE001
                print(f"[WARN] 读取大背景图 blob 失败：{e}", file=sys.stderr)
                continue
            big_img = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR)
            if big_img is None:
                print(f"[WARN] 大背景图解码失败：{getattr(s, 'name', '?')}", file=sys.stderr)
                continue
            return s, big_img
    return None, None


def add_photo_pictures(slide, big_shape, big_img_shape: tuple,
                       cropped: dict, photos: list[dict], img_w: int, img_h: int):
    """在 PPTX 里把照片 bbox（基于原图）映射到 PPTX 坐标，添加独立 PICTURE。

    关键映射逻辑：
      - bbox 是基于原图（input/*.jpg）的像素坐标
      - 大图（v005）是 DeckWeaver 渲染的"擦字后的图"，尺寸 = big_img_shape
      - v005 在 PPTX 里占 (left, top, width, height) inch
      - 比例映射：bbox / 原图 → 大图 → PPTX
    """
    big_w_emu = big_shape.width or 0
    big_h_emu = big_shape.height or 0
    big_left_emu = big_shape.left or 0
    big_top_emu = big_shape.top or 0
    big_px_w, big_px_h = big_img_shape

    added = []
    for p in photos:
        bbox = p["bbox"]
        x0, y0, x1, y1 = bbox

        # bbox 相对原图的比例（用实际原图尺寸，不再硬编码）
        ratio_x0 = x0 / img_w
        ratio_y0 = y0 / img_h
        ratio_w = (x1 - x0) / img_w
        ratio_h = (y1 - y0) / img_h

        # 映射到 PPTX 坐标（基于 v005 占 PPTX 的位置）
        pic_left_emu = big_left_emu + int(ratio_x0 * big_w_emu)
        pic_top_emu = big_top_emu + int(ratio_y0 * big_h_emu)
        pic_w_emu = int(ratio_w * big_w_emu)
        pic_h_emu = int(ratio_h * big_h_emu)

        png_path, _ = cropped[p["id"]]
        pic = slide.shapes.add_picture(
            str(png_path), pic_left_emu, pic_top_emu,
            width=pic_w_emu, height=pic_h_emu)
        # z-order：插入到 v005 之后（即叠在大图上面，但仍在文字下方）
        sp_tree = big_shape._element.getparent()
        pic_elem = pic._element
        sp_tree.remove(pic_elem)
        sp_tree.insert(list(sp_tree).index(big_shape._element) + 1, pic_elem)

        in_left = pic_left_emu / EMU_PER_INCH
        in_top = pic_top_emu / EMU_PER_INCH
        in_w = pic_w_emu / EMU_PER_INCH
        in_h = pic_h_emu / EMU_PER_INCH
        added.append(p["id"])
        print(f"  [pptx] {p['id']} ({in_left:.2f},{in_top:.2f}) {in_w:.2f}x{in_h:.2f} in", file=sys.stderr)
    return added


def inpaint_big_background(big_shape, big_img: np.ndarray, photos: list[dict],
                           img_w: int, img_h: int):
    """把 v005 大图里所有照片 bbox 区域 cv2.inpaint 抹白（消除大图作弊）。

    思路：v005 是 DeckWeaver 输出的"擦字后"整张图，里面把所有"容器"内容
    （含照片）保留为像素。如果直接叠加照片 PICTURE，v005 仍然保留照片
    像素——点选 v005 时会选中整张大图（违反 L6 硬卡）。
    解决：用 cv2.inpaint 把 v005 里照片 bbox 区域抹成周围色，照片 PICTURE
    浮在上面，v005 变成"版式背景"（标题/装饰/边框保留，照片区域清空）。
    """
    h, w = big_img.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)
    for p in photos:
        bbox = p["bbox"]
        x0, y0, x1, y1 = bbox
        # bbox 是基于原图 (img_w × img_h) 的，按比例缩放到 big_img 尺寸
        rx0 = int(x0 * w / img_w)
        ry0 = int(y0 * h / img_h)
        rx1 = int(x1 * w / img_w)
        ry1 = int(y1 * h / img_h)
        # 加 4px padding 确保完全覆盖
        rx0 = max(0, rx0 - 4)
        ry0 = max(0, ry0 - 4)
        rx1 = min(w, rx1 + 4)
        ry1 = min(h, ry1 + 4)
        mask[ry0:ry1, rx0:rx1] = 255

    if mask.sum() == 0:
        return None

    # inpaint 抹白（半径 5px，平衡速度和效果）
    inpainted = cv2.inpaint(big_img, mask, 5, cv2.INPAINT_TELEA)
    return inpainted


def replace_big_background_blob(slide, big_shape, new_img: np.ndarray):
    """把大图 shape 的 blob 替换为新图（inpaint 后的）。

    多策略尝试，适配 python-pptx 不同版本的 API：
    - 策略 A：shape.image 直接赋值（python-pptx 1.0+）
    - 策略 B：通过 lxml 找 r:embed 属性，找 image part 替换 _blob
    """
    import io
    ok, buf = cv2.imencode(".png", new_img)
    if not ok:
        print("[WARN] 编码失败，大图未替换", file=sys.stderr)
        return False
    new_bytes = buf.tobytes()

    # 策略 A：通过 blipFill 的 r:embed 找到 image part，替换其 _blob
    try:
        blip_elem = big_shape._element.blipFill.blip
        rId = None
        for k, v in blip_elem.attrib.items():
            if k.endswith("}embed") or k == "r:embed":
                rId = v
                break
        if rId:
            part = big_shape.part.related_part(rId)
            # V4.0 阶段1：原实现 if hasattr(part,'_blob') / else 两个分支做同样的赋值，
            # else 分支在属性不存在时必然 AttributeError —— 死代码，已清理。
            part._blob = new_bytes
            print(f"[INFO] 大图 blob 已替换（{len(new_bytes)} bytes，策略 A）", file=sys.stderr)
            return True
        print("[DEBUG] 策略 A：blip 元素上未找到 r:embed 属性", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[DEBUG] 策略 A 失败: {type(e).__name__}: {e}", file=sys.stderr)

    # 策略 B：通过 shape.part 直接遍历关系找 image
    try:
        for rel in big_shape.part.rels.values():
            if "image" in rel.reltype.lower():
                rel.target_part._blob = new_bytes
                print(f"[INFO] 大图 blob 已替换（{len(new_bytes)} bytes，策略 B）", file=sys.stderr)
                return True
        print("[DEBUG] 策略 B：未找到 image 关系", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[DEBUG] 策略 B 失败: {type(e).__name__}: {e}", file=sys.stderr)

    print("[WARN] 所有策略都失败，大图未替换", file=sys.stderr)
    return False


def main():
    import argparse
    ap = argparse.ArgumentParser(description="按 bbox 提取原图内实拍照片，嵌入 PPTX")
    ap.add_argument("--image", required=True, help="原图路径")
    ap.add_argument("--bbox", required=True, help="bbox JSON 路径")
    ap.add_argument("--pptx", required=True, help="DeckWeaver 输出的 PPTX")
    ap.add_argument("--out", required=True, help="输出 PPTX 路径")
    ap.add_argument("--no-inpaint", action="store_true",
                    help="跳过 inpaint 抹白 v005 大图（默认开启 inpaint 解决 L6 硬卡违规）")
    args = ap.parse_args()

    # ---- V4.0 阶段1：输入存在性前置校验（原来直接读文件，失败信息不明确）----
    missing = [p for p in (args.image, args.bbox, args.pptx)
               if not Path(p).is_file()]
    if missing:
        for p in missing:
            print(f"[ERROR] 输入文件不存在: {p}", file=sys.stderr)
        sys.exit(2)

    out_path = Path(args.out)
    if out_path.parent and not out_path.parent.exists():
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            print(f"[INFO] 已创建输出目录: {out_path.parent}", file=sys.stderr)
        except OSError as e:
            print(f"[ERROR] 无法创建输出目录 {out_path.parent}: {e}", file=sys.stderr)
            sys.exit(2)

    print(f"[INFO] 读 bbox: {args.bbox}", file=sys.stderr)
    try:
        photos = load_bbox(args.bbox)
    except Exception as e:  # noqa: BLE001
        print(f"[ERROR] 读取 bbox 失败: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
    if not photos:
        print("[ERROR] bbox JSON 里没有任何照片条目", file=sys.stderr)
        sys.exit(2)

    print(f"[INFO] 裁切 {len(photos)} 张照片...", file=sys.stderr)
    out_dir = Path(args.out).parent / "assets" / "extracted"
    cropped = crop_photos(args.image, photos, out_dir)

    print(f"[INFO] 打开 PPTX: {args.pptx}", file=sys.stderr)
    prs = Presentation(args.pptx)
    slide = prs.slides[0]
    page_area = prs.slide_width * prs.slide_height

    print(f"[INFO] 找大背景 PICTURE...", file=sys.stderr)
    big_shape, big_img = find_big_background(slide, page_area)
    if big_shape is None:
        print("[ERROR] 没有大背景图，PICTURE 数 < 50% 页面", file=sys.stderr)
        sys.exit(1)
    print(f"[INFO] 大背景: name={big_shape.name}, "
          f"({big_shape.left/EMU_PER_INCH:.2f},{big_shape.top/EMU_PER_INCH:.2f}) "
          f"{big_shape.width/EMU_PER_INCH:.2f}x{big_shape.height/EMU_PER_INCH:.2f} in",
          file=sys.stderr)

    # ---- 读原图尺寸（V4.0 阶段1 修复：必须先于缩放计算）----
    # 原实现把这段放在缩放分支之后，而缩放分支里的 scale_x = new_w / orig_w
    # 已经引用了 orig_w → 大图 >1920px 时必抛 UnboundLocalError。
    orig_img = cv2.imread(args.image)
    if orig_img is None:
        print(f"[ERROR] 读原图失败: {args.image}", file=sys.stderr)
        sys.exit(1)
    orig_h, orig_w = orig_img.shape[:2]
    print(f"[INFO] 原图尺寸: {orig_w} x {orig_h} px", file=sys.stderr)

    # V3.2 评审加固：内存管理 —— cv2.inpaint 处理 4K 图极耗内存（OOM 风险）
    # 缩放 big_img 到 max_inpaint_side（默认 1920），inpaint 完成后 resize 回原图大小
    try:
        max_inpaint_side = int(os.environ.get("IMG2PPT_MAX_INPAINT_SIDE", "1920"))
    except (TypeError, ValueError):
        print("[WARN] IMG2PPT_MAX_INPAINT_SIDE 不是合法整数，回退 1920", file=sys.stderr)
        max_inpaint_side = 1920
    if max_inpaint_side <= 0:
        print("[WARN] IMG2PPT_MAX_INPAINT_SIDE 必须为正，回退 1920", file=sys.stderr)
        max_inpaint_side = 1920

    big_h, big_w = big_img.shape[:2]
    big_img_small = big_img
    photos_for_inpaint = photos
    orig_big_size = None

    if max(big_h, big_w) > max_inpaint_side:
        scale = max_inpaint_side / max(big_h, big_w)
        new_w = max(1, int(big_w * scale))
        new_h = max(1, int(big_h * scale))
        print(f"[INFO] inpaint 预处理：缩放大图 {big_w}x{big_h} → {new_w}x{new_h}（防4K OOM）",
              file=sys.stderr)
        big_img_small = cv2.resize(big_img, (new_w, new_h), interpolation=cv2.INTER_AREA)
        orig_big_size = (big_w, big_h)

        # bbox 按比例缩放到 big_img_small 坐标系（保持坐标系一致）
        # 映射链：原图 bbox → 大图 → 小图，合并后 = new_w / orig_w
        scale_x = new_w / orig_w
        scale_y = new_h / orig_h
        photos_for_inpaint = []
        for p in photos:
            p_new = dict(p)
            x0, y0, x1, y1 = p["bbox"]
            p_new["bbox"] = [
                int(x0 * scale_x), int(y0 * scale_y),
                int(x1 * scale_x), int(y1 * scale_y),
            ]
            photos_for_inpaint.append(p_new)

    # Step 1: inpaint 大图（抹白照片区域）→ 解决 L6 硬卡违规
    if not args.no_inpaint and big_img is not None:
        print(f"[INFO] inpaint 抹白大图里照片区域（L6 硬卡修复）...", file=sys.stderr)
        # V3.2 评审加固：缩放后的大图 + 等比缩放的 bbox 一起传进 inpaint_big_background
        inpainted = inpaint_big_background(
            big_shape, big_img_small, photos_for_inpaint,
            int(big_img_small.shape[1]), int(big_img_small.shape[0])
        )
        if inpainted is not None:
            # resize 回原图大小（保留 PPTX 大图清晰度，避免 inpaint 缩放导致画质损失）
            if orig_big_size is not None and inpainted.shape[:2][::-1] != orig_big_size:
                print(f"[INFO] resize inpaint 结果回原图大小 {orig_big_size}（保留清晰度）...",
                      file=sys.stderr)
                inpainted = cv2.resize(inpainted, orig_big_size, interpolation=cv2.INTER_CUBIC)
            if not replace_big_background_blob(slide, big_shape, inpainted):
                print("[WARN] 大图未替换，照片区域仍留在背景图里（L6 可能仍违规）",
                      file=sys.stderr)

    # Step 2: 添加独立照片 PICTURE
    print(f"[INFO] 添加照片 PICTURE...", file=sys.stderr)
    added = add_photo_pictures(slide, big_shape, big_img.shape[:2][::-1],
                               cropped, photos, orig_w, orig_h)
    print(f"[INFO] 共添加 {len(added)} 张: {added}", file=sys.stderr)

    print(f"[INFO] 保存: {args.out}", file=sys.stderr)
    prs.save(args.out)
    print(f"[DONE] 提取完成（含 L6 修复）", file=sys.stderr)


if __name__ == "__main__":
    main()