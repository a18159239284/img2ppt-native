# 架构与 Schema 规范

> **何时读**：写/改 PageSchema、调组件工厂、查 L1-L12 校验明细、用场景模板。
> 执行入口和红线见 `SKILL.md`，这里只放规范细节。

---

## 1. PageSchema 规范

**格式：统一用 `.json`**（旧版 `page-schema.yaml` 表述已淘汰，不要再写）。

### 1.1 顶层结构

```json
{
  "schema_version": "4.0",
  "unit": "EMU",
  "canvas": { "width_emu": 12192000, "height_emu": 6858000, "mode": "standard_16_9" },
  "source": { "width_px": 1920, "height_px": 1080, "dpi": null, "dpi_basis": "not_applicable" },
  "theme": { "primary": "AE0101", "primary_dark": "8C0000", "primary_light": "F5D6D6" },
  "elements": [ ... ],
  "relations": [ ... ],
  "page_id": "page_1"
}
```

### 1.2 单位铁律

| 单位 | 允许用途 | 禁止 |
|---|---|---|
| **EMU** | Schema 内全部坐标/bbox/宽高/间距/边距/圆角 | — |
| **PX** | 仅作图片输入单位，进入 Schema 时立即转换 | 禁止出现在 Schema 内部字段 |
| **INCH** | 仅兼容旧接口 / 调试展示 | 禁止作为 Schema 内部单位 |

**EMU 整数铁律**：所有 EMU 字段必须是整数。python-pptx 严格模式拒绝非整数 EMU，
会导致包含该 shape 的**整个 group 不可见**。写法：`emu // 2` 而非 `emu / 2`，或最终 `int()` 兜底。
LibreOffice 宽松会掩盖问题 —— **必须用 PowerPoint 复核**。

### 1.3 元素类型

| type | 说明 | 关键字段 |
|---|---|---|
| `rect` / `round_rect` / `circle` / `line` | 几何体 | `fill` `line` `line_width_pt` `radius_emu` |
| `text` | 文本框 | `content` `font_size_pt` `font_color` `font_name` `bold` `margin_emu` `rich_runs` |
| `picture` | 裁切图 | `image_path` `role` |
| `table` | 原生表格 | `table_data` `table_col_widths_emu` |
| `composite` / `group` | 容器 | `children`（子元素 id 列表） |

**文本框必须显式给 `margin_emu: {left:0, right:0, top:0, bottom:0}`** ——
不设时 `core.render` 用默认 0.04in，窄框（如页码「10」）会折行。

**`font_name`** 由 `vision.fontmatch` 渲染比对识别；为 None 时 render 退回默认字体。

### 1.4 坐标换算（禁止硬编码英寸）

```python
from ppt_styles import px_to_inch, inch_to_emu

img_size = Image.open(path).size          # (1920, 1080)
x_in, y_in = px_to_inch(640, 360, img_size)
x_emu = inch_to_emu(x_in)                 # 喂给 add_shape
```

| 比例 | 画布英寸 | 场景 |
|---|---|---|
| **16:9** | `(13.33, 7.5)` | 默认 |
| 4:3 | `(10.0, 7.5)` | 旧投影仪 |

**易错点**：
- ❌ 像素值直接除 96 → 必错（PPT 用 EMU 不是像素）
- ❌ 硬编码 `Inches(2.5)` 这种「差不多」的值 → 偏移肉眼可见
- ❌ 混用 `Inches()` 和 `Pt()`：`Inches()` 是几何尺寸，`Pt()` 是字号

---

## 2. 组件渲染工厂

### 2.1 10 类业务组件（`COMPONENT_REGISTRY`）

| 组件 | 用途 |
|---|---|
| `BORDER_HEADER` | 描边标题框 |
| `FILL_HEADER` | 填充标题横条 |
| `OUTER_RING` | 外环 |
| `CONCENTRIC_RINGS` | 同心环 |
| `CARD_BORDER` | 卡片边框 |
| `CHAIN_ARROW` | 链条箭头 |
| `PILL_BADGE` | 胶囊徽章 |
| `CIRCLE_NUM` | 圆形编号 |
| `CORNER_ICON` | 角标图标 |
| `LINE_TEXT` | 单行文本 |

**另有 3 个通用入口**：`NATIVE_TABLE`（原生表格）、`TEXTBOX`（文本框）、`GROUP`（分组）。

统一入口：`render_component(slide, comp_type, **kwargs)`。
加新图形前先确认 `comp_type` 在 `COMPONENT_REGISTRY` 里。

### 2.2 NATIVE_TABLE（高密度区块强制）

| 区块类型 | render_type | 实现 | 禁用 |
|---|---|---|---|
| 表格（>2行且>2列） | `NATIVE_TABLE` | `add_table()` 逐格重建 | ❌ Pillow 截图贴图 |
| 长段落（>30字） | `TEXTBOX` | 原生文本框 + `line_spacing` | ❌ 截图 |
| 纯照片/复杂插画 | `picture` | 独立 PNG | ❌ 用作背景 |
| 色块/标题框/图标 | 10 类组件 | 组件工厂 | ❌ 一刀切 PICTURE |

### 2.3 分组（**只用 `group_elements_xml`**）

```python
elements = []
for s in shapes:
    elements.append(s._element)        # ✅ 传 _element
g = group_elements_xml(slide, elements, "Group_Page1_Full")
```

**为什么不能用 `group_elements(slide, shape_ids, ...)`**（已废弃）：

- `slide.shapes[sid]` 按 **spTree 位置**索引，不是 Shape ID
- spTree 位置 ≠ Shape ID（ID 按 `add_shape` 顺序递增，spTree 按 XML 写入顺序）
- 实测症状：顶层只有 1 个 group，内层 N-2 个 shape，**前 2 个永远漏在 group 外**
- 嵌套 group 时索引还会二次错位

**不要嵌套 group**：只在最外层 group 一次。

---

## 3. L1-L12 校验

```bash
python verify_pptx.py outputs/<file>.pptx --strict
```

| 层 | 检查项 | 级别 |
|---|---|---|
| L1 | 结构（slides/shapes/text/pictures 数） | 报告 |
| **L2** | 色值是否落在本页色板内 | **fail** |
| **L3** | 容器样式（填充 / 边框） | **fail** |
| L4 | 文本排版（margin/行距/对齐） | 报告 |
| **L5** | 组件白名单（禁用 CALLOUT/CHART/BENT/LEFT_ARROW） | **fail** |
| **L6** | 原生覆盖率（Picture 宽 > 页宽 30% 视为截图作弊） | **fail**（除非标 `role: Photo`） |
| **L7** | 表格结构（标了 `NATIVE_TABLE` 必须有 Table shape） | **fail** |
| L8 | 文字溢出 | Warning（V4.1 计划升 `--strict` 硬卡） |
| L9 | 组层级（页面是否含 GroupShape） | Warning（升级前需先验证散装元素分组行为） |
| **L10** | 照片独立性（标注区域必须为独立 PICTURE） | **fail**（被吞进大图） |
| L11 | 元素重叠 | **fail**（阈值 30%，分母 = min_area） |
| L12 | 视觉 QA（需 `--ref` 基准图） | **fail**（差异率超阈值） |

### ⚠️ L2/L3 仍是旧项目口径（V4.1 待重构）

当前实现的问题：

- **L2** 曾用写死的 41 色白名单，而 `vision/palette.py` 已改成 k-means 动态取色 ——
  两套逻辑割裂，换客户的图就误报
- **L3** 还有针对 `FILL_HEADER` / `PILL_BADGE` / `Banner_Icon` 的**红色填充硬编码豁免**
  （`L3_RED_FILL_EXEMPT_NAME_SUBSTR`），只对联通红白模板成立

**V4.1 目标**：L2/L3 改由 `PageSchema.theme` 驱动 —— 页面色板里有啥就允许啥，
废除写死的红色系规则与名称子串豁免。**改之前不要扩大豁免名单。**

---

## 4. 场景模板

`templates/` 下五类模板，职责是**参数 → Schema 装配**，不重复实现组件。

```python
from templates import render_template
render_template(slide, "capability_cards", params)
```

**什么时候用哪条路**：

| 场景 | 入口 |
|---|---|
| 有参考图，要复刻 | `img2ppt.py analyze` → 校对 → `build` |
| 已有 Schema | `build.py --schema` |
| 内容明确、版式标准 | `templates/` 装配 |

**注意**：`vision/` 输出的散装元素**不会**自动映射到模板 ——
模板有固定结构，图是任意版式，硬套模板反而丢还原度。

---

## 5. 字体回退（跨平台）

```python
from ppt_styles import detect_font
TEXT_FONT_NAME = detect_font()   # 覆盖全局常量
```

回退顺序：Microsoft YaHei → SimHei → PingFang SC → Hiragino Sans GB →
Noto Sans CJK SC → WenQuanYi Micro Hei

- ✅ 脚本顶部显式调 `detect_font()`
- ❌ 硬编码 `font_name="Microsoft YaHei"`（Linux/macOS 会 fallback 到 Calibri，排版全乱）
- ❌ 依赖系统 `fc-list`（跨平台依赖）

---

## 6. 视觉 QA

```bash
python build.py --schema page.json --out x.pptx --verify --render --ref 原图.png
```

**无基准图不出结论**：不传 `--ref` 时不产出视觉还原度评分，只做结构层校验。

`qa/visual_qa.py` **只报告不改产物**，不被任何模块依赖。
