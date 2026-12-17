# img2ppt-native V4.1 · 快速上手

把**截图 / 方案图 / 设计稿**转成**可编辑的原生 PPT**。

## 1. 装依赖

```bash
pip install -r requirements.txt
```

⚠️ OCR 必须分两步装（直接装会卡依赖解析，实测 14 分钟无结果）：

```bash
pip install rapidocr-onnxruntime --no-deps
pip install pyclipper shapely
```

另需 **LibreOffice**（渲染校验用）：
`C:\Program Files\LibreOffice\program\soffice.exe`

## 2. 三段式用法

```bash
# ① 自动分析 → Schema 草稿 + 标注图 + 待补清单
python img2ppt.py analyze 图.jpg

# ② 按 gaps.json 补 Schema（AI 或人工）
#    - OCR 错字逐条核对
#    - 低置信形状确认类型
#    - Logo 判定（自动层认不出艺术字，会当普通文字）
#    仓库自带示范：_correct_g10.py（工程根目录），照它的模式写你的校对脚本

# ③ 渲染（--ref 传原图才跑双指标门禁；--corrected 声明已校对）
python img2ppt.py build output/图/schema.json --out result.pptx \
    --ref 图.jpg --corrected

# ④（可选）自动校准闭环
python img2ppt.py refine output/图/schema.json --ref 图.jpg --rounds 4
```

**第②步不能跳**：自动层保证不了 OCR 不错字
（实测「优势」识别成「新劳」、序号「4、」整个漏掉）。

赶时间可用 `python img2ppt.py auto 图.jpg --out x.pptx`，
但产物会标记为**未经校对**。

## 3. 产物说明

| 文件 | 内容 |
|---|---|
| `*.schema.json` | 结构化描述（元素、坐标、颜色、文字） |
| `*.gaps.json` | **必须人工处理**的清单 |
| `*.annotate.png` | 标注预览图（绿框=色块，蓝框=文字，红框=图形） |
| `graphics/` | 从原图裁切的插画 / Logo |
| `*.palette.json` | 页面色板 |

## 4. 能力边界与验收标准（先看这个再提需求）

| 指标 | 实测值 | 门禁 |
|---|---|---|
| 结构还原度（非文字区差异率） | **9.63%** | ✅ 卡，阈值 < 10% |
| 文本待确认项 | 0/17（校对后） | ✅ 卡，必须清零 |
| 文字区差异率 | 52.7% | ℹ️ 不卡（物理上限） |
| SSIM | 0.554 | ℹ️ 不卡（仅参考） |

**文字区差异是「可编辑」这个前提的物理上限，不是 bug**：

- 可编辑文本框的字距由排版引擎决定，无法逐字定位
- 实测字体识别正确、字号也对时，逐块 IoU 上限仅 **0.29–0.35**

所以准确的能力表述是：
**「结构 1:1 复刻 + 文字内容 1:1（校对后）+ 文字排版接近但非像素级」**。

要像素级完全一致只能整页贴图 —— 那就不可编辑了。

**别拿整体 SSIM 当验收标准**：0.88 的阈值与 0.55 的物理上限自相矛盾，
卡它要么永远报错、要么放水。V4.1 起改双指标，见 `vision/gate.py`。

## 5. 验证

```bash
python -m pytest tests/ -q      # 590 项
```

## 6. 已知局限

- 字体只从候选列表识别，列表外的识别不出来（需人工指定 `font_name`）
- PowerPoint COM 校验不可用（`pywin32` 装不上），视觉校验用 LibreOffice
- L2/L3/L5/L6 规则仍冻结旧项目口径，待去项目化重构
