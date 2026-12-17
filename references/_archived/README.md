# 已归档的 references

> ⚠️ **这里的文档已失效，不要照着做。** 保留仅为历史备查。

| 文件 | 为什么归档 |
|---|---|
| `page-schema.v2.0.md` | V2.0 的 **YAML** 格式 schema 模板。现行规范统一用 **`.json`**，见 `../architecture_and_schema.md` §1 |
| `troubleshooting.deckweaver.md` | DeckWeaver + paddleocr 路线的踩坑。该路线已被 `vision/` 层取代（rapidocr + cv2 + 渲染比对），见 `../troubleshooting_and_changelog.md` |

## 相关但未归档的旧脚本

`scripts/` 下这几个与新 `vision/` 管线职责重叠，V4.1 待归档：

- `05_split_background.py`（后处理工具，vision 已能直接出背景）
- `run_deckweaver.py`（OCR 路线已被 `vision/ocr.py` 取代）
- `paddleocr_shim.py`（shim 层，vision 直接用 rapidocr）
- `06_extract_photos.py`（照片抠图，`vision/segment.py` 已覆盖）
