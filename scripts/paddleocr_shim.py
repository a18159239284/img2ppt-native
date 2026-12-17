"""
paddleocr shim — 让 DeckWeaver 用 rapidocr-onnxruntime 替代 paddleocr

用法：
  1. 把这个目录加到 sys.path 最前面（wrapper 脚本会做）
  2. DeckWeaver 的 `from paddleocr import PaddleOCR` 自动拿到我们的 shim
  3. shim 内部用 rapidocr-onnxruntime 跑（纯 ONNX，本地推理）

API 适配：
  DeckWeaver 期望: PaddleOCR(...).predict(path) → result list
  result 期望结构: r0.json["res"]["rec_boxes"|"rec_polys"|"rec_texts"|"rec_scores"]
  rapidocr 返回: list of [box_points, text, confidence]
"""

from rapidocr_onnxruntime import RapidOCR
import numpy as np


class _PredictResult:
    """模拟 paddleocr 3.x 的 predict 返回值：有 .json 属性，json["res"] 有目标字段。"""
    def __init__(self, items):
        self.json = {"res": items}


class PaddleOCR:
    """rapidocr-onnxruntime 包装，对外暴露 PaddleOCR API。"""

    def __init__(self, lang="ch", device=None, **kwargs):
        # 忽略 device（DeckWeaver 里写的是 paddle_device()，可能返回 'cpu'/'gpu'）
        # rapidocr-onnxruntime 不需要 device 参数
        self.engine = RapidOCR()

    def predict(self, image_path):
        """
        DeckWeaver 调用: ocr.predict(path) → list（通常只有一个元素 r0）
        r0 有 .json 属性，json["res"] 有 rec_boxes/rec_polys/rec_texts/rec_scores。
        """
        result, elapse = self.engine(image_path)
        # result: list of [box_points, text, confidence] 或 None
        if not result:
            return [_PredictResult({
                "rec_boxes": [],
                "rec_polys": [],
                "rec_texts": [],
                "rec_scores": [],
                "text_word": [],
                "text_word_boxes": [],
            })]

        rec_boxes = []
        rec_polys = []
        rec_texts = []
        rec_scores = []
        text_word = []
        text_word_boxes = []

        for item in result:
            pts, text, conf = item
            pts_arr = np.array(pts)
            xs = pts_arr[:, 0]
            ys = pts_arr[:, 1]
            rec_boxes.append([float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())])
            rec_polys.append([[float(p[0]), float(p[1])] for p in pts])
            rec_texts.append(text)
            rec_scores.append(float(conf))
            # rapidocr 不提供按词分段，整个字符串当一个"词"
            text_word.append([text])
            text_word_boxes.append([rec_boxes[-1]])

        return [_PredictResult({
            "rec_boxes": rec_boxes,
            "rec_polys": rec_polys,
            "rec_texts": rec_texts,
            "rec_scores": rec_scores,
            "text_word": text_word,
            "text_word_boxes": text_word_boxes,
        })]