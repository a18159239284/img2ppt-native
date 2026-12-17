---
name: img2ppt-native
description: 把截图、方案图、设计稿转成可编辑的原生 PPT。Shape 路线为王（每个元素独立可选可改）+ vision 层自动识别（色块/文字/字体/图形）+ 双指标验收门禁。色块/图标/标题框密集稿必选。输入是图片（截图/方案图/设计稿），或需要整页拆解复刻的已有 PPTX。
---

# img2ppt-native V4.1

把图片转成**可编辑的原生 PPTX**：每个文字能双击改，每个色块能右键改。

> 版本口径：底座是 V4.0（vision 层补齐），V4.1 在其上做了文档瘦身、
> L2/L3 去项目化、双指标门禁。功能面以本文件为准。

## 触发

**「图转 PPT」+ 一张图** → 必命中。

变体：`图片转 PPT` / `截图做 PPT` / `方案图复刻成 PPT` / `1:1 复刻这张图` / `image2ppt` / `用 img2ppt-native 做这个`。

### 输入边界（别在边界情况犹豫）

| 情况 | 走不走本技能 |
|---|---|
| 图片（截图 / 方案图 / 设计稿 / AI 生成图）→ 可编辑 PPT | ✅ 走 |
| 已有 PPTX 要**整页拆解、逐元素复刻、回归校验** | ✅ 走（先抽 Schema 再重建） |
| 已有 PPTX 只**改几个字、挪一个色块、局部微调** | ❌ 不走，直接用 python-pptx 编辑原文件 |
| 缺图的「做个 PPT」 | ❌ 不走（没有参考图） |
| 只讨论 PPT 内容，不产出文件 | ❌ 不走 |

一句话：**要「从参考物重建结构」就走；要「在原文件上改几处」就别走。**

## 标准命令（四步，第②步不能跳）

```bash
# ① 自动识别 → Schema 草稿 + 标注图 + 待补清单
python img2ppt.py analyze 图.jpg

# ② 按 gaps.json 校对 Schema   ← 不能跳
#    OCR 错字逐条核对 / 低置信形状确认类型 / Logo 判定
#    仓库自带校对示范：_correct_g10.py（工程根目录）
#      跑它看效果：python _correct_g10.py
#      它做的事：读 output/G10_.../*.schema.json，按内置修正表改错字、
#      补漏掉的序号，把校对过的块标 needs_human_confirm=False，
#      输出 *.corrected.schema.json —— 照这个模式写你自己的校对脚本

# ③ 渲染
python img2ppt.py build output/图/图.schema.json --out result.pptx

# ④（可选）自动校准闭环
python img2ppt.py refine output/图/图.schema.json --ref 图.jpg --rounds 4
```

**为什么第②步不能跳**：自动层保证不了 OCR 不错字
（实测「优势」识别成「新劳」、序号「4、」整个漏掉）。直接渲染会得到「看着像、细看错」的产物。

赶时间可用 `python img2ppt.py auto 图.jpg --out x.pptx`，产物会标记**未经校对**。

已有 Schema 时直接用 `build.py`：
```bash
python build.py --schema page.json --out result.pptx --ref 原图.png --corrected
```
`--ref` 传原图才跑双指标门禁；`--corrected` 声明 Schema 已校对（门禁按校对后标准卡）。

## 核心铁律

1. **原生至上**：PPTX 不允许大面积截图。截图只用于无法矢量化的照片/插画/Logo/艺术字。
   Logo 与非标装饰**不算**「大面积截图」，它们本来就该贴图 —— 别为了「原生」去拿文本框硬凑。
2. **可编辑为王**：每个文字可双击改，每个色块可右键改。
3. **主题自适应**：不写死配色。从 `theme` 读，全局统一。
4. **照片必独立**：每张实拍照片是独立 PICTURE，不许吞进大图。
5. **分组封装**：逻辑模块（标题+卡片+箭头）组合成 Group，防拖散架。
   ⚠️ **必须用 `group_elements_xml(slide, elements, name)`**，传 `_element` list。
   `group_elements(slide, shape_ids, ...)` 已废弃，会丢 shape（spTree 位置 ≠ Shape ID）。

## 能力边界与验收标准（**交付前必须如实告知**）

实测（联通政企四挑战图 1920×1080）：

| 指标 | 数值 | 门禁 |
|---|---|---|
| 结构还原度（非文字区差异率） | **9.63%** | ✅ 卡，阈值 < 10% |
| 文本待确认项 | 0/17（校对后） | ✅ 卡，必须清零 |
| 文字区差异率 | 52.7% | ℹ️ 不卡（物理上限） |
| SSIM | 0.554 | ℹ️ 不卡（仅参考） |

**文字区差异是「可编辑」的物理上限，不是 bug**：可编辑文本框的字距由排版引擎决定，
无法逐字定位。实测字体识别正确、字号也对时，逐块 IoU 上限仅 **0.29–0.35**。

准确表述：**结构 1:1 复刻 + 文字内容 1:1（校对后）+ 文字排版接近但非像素级**。
要像素级一致只能整页贴图 —— 那就不叫可编辑了。

**不要用整体 SSIM 当验收标准**（双指标门禁见 `vision/gate.py`）：
SSIM 0.88 的阈值与实测 0.55 的物理上限自相矛盾，卡它要么永远报错、要么放水。

## 模式选择

| 图的特征 | 路线 |
|---|---|
| 色块 + 图标 + 标题框 + 边框密集（**80% 场景**） | shape 路线：10 类组件 + NATIVE_TABLE + group_elements_xml |
| 实拍照片 / 复杂插画为主 | image 路线：cv2 抠图 + 独立 PICTURE |
| 混排 | shape 主结构 + cv2 兜底照片 |

**判断一句话**：色块/图标/标题框多 → shape；实拍照片多 → image。

## 模块地图

| 层 | 目录 | 职责 |
|---|---|---|
| **vision** | `vision/` | 图片 → 结构化 Schema（探测/取色/色块/OCR/图形/字体/校准） |
| **Schema** | `schemas/` | PageSchema 模型 + 四类校验器 + 单位体系 + 品牌资产 |
| **core** | `core/` | 布局引擎、文本测量、几何计算、Schema→PPTX 渲染 |
| **qa** | `qa/` | 渲染后视觉 QA（**只报告不改产物**） |
| **templates** | `templates/` | 五类场景模板（参数 → Schema 装配） |

入口：`img2ppt.py`（图入）/ `build.py`（Schema 入）。
新页面不要各写 `build_*.py`。

## 详细规范（按需读，不 preload）

| 文件 | 何时读 |
|---|---|
| `INSTALL.md` | **刚拿到这个技能包时** —— 解压位置、依赖装法、验证步骤 |
| `references/architecture_and_schema.md` | 写/改 Schema、调组件工厂、查 L1-L12 校验明细、用场景模板 |
| `references/troubleshooting_and_changelog.md` | 改 `vision/` 代码、排查渲染异常、查版本历史 |
| `README.md` | 首次上手、装依赖 |

## 红线

- ❌ 用 Pillow 把原图的表格/段落裁下来贴上去
- ❌ 硬编码英寸坐标（必须经 `px_to_inch()`）——「差不多 0.5 吧」会偏移肉眼可见
- ❌ 硬编码 `font_name="Microsoft YaHei"`（跨平台会乱，用 `detect_font()`）
- ❌ 嵌套 group（外层 group 一次就够）
- ❌ 跳过 gaps.json 校对直接交付
- ❌ 承诺像素级 1:1
- ❌ **拿通用文本框硬凑 Logo / 非标装饰** —— 企业 Logo、艺术字、非标徽章必须按规范处理：
  裁切原图作 PICTURE（`vision/segment.py`），或走 `schemas/brand.py` 精细裁切 + 透明化。
  用文字重建 Logo 会被 L2 判 `brand_name_in_non_picture` 警告，且神韵全失。
  **第②步校对时必须逐个确认 Logo 判定** —— 自动层认不出艺术字，会把它当普通文字。

## 依赖

`pip install -r requirements.txt`

⚠️ OCR 必须分两步装（直接装会卡依赖解析，实测 14 分钟无结果）：
```bash
pip install rapidocr-onnxruntime --no-deps
pip install pyclipper shapely
```

另需 LibreOffice（渲染校验）：`C:\Program Files\LibreOffice\program\soffice.exe`

## 校验命令

```bash
python verify_pptx.py result.pptx --strict --schema page.json
python verify_pptx.py result.pptx --strict --tolerate L8    # 接受已知溢出
```

- `--schema`：L2/L3 改由 `theme` 驱动，不传则用内置项目基线（向后兼容）
- `--strict`：L4/L8/L9 由 WARNING 升为 FAIL
- `--tolerate L8,L9`：strict 下也放行指定项

## 验证

`python -m pytest tests/ -q`（590 项）
