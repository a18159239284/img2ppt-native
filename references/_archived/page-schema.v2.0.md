# 全原生 PPT 复刻 - PptPage Schema V2.0（看图取要素模板）

老板每发一张参考图，先填这份 schema，再写代码。
**V2.0 新增：theme 区 + NATIVE 标签系统（NATIVE_TABLE / NATIVE_TEXTBOX / STATIC_IMAGE）**

---

## 0. 主题提取（2.1 协议必填）

```yaml
theme:
  primary:      "#D91820"          # 提取的主色
  primary_dark: "#9B0A10"          # 深一档（表头/标题）
  primary_light:"#FFF2F2"          # 浅一档（卡片边框/浅背景）
  accent:       "#0F4696"          # 强调色（如有）
  font_body:    "Microsoft YaHei"  # 强制统一字体
```

**色值归一化**：取色器提取的杂色（如 #1A5B8D）必须吸附到标准色板（`normalize_hex` 或手动吸附到 #1A5B8C 级别）。

---

## 0.5 高密度区块 NATIVE 标签（2.2 协议必填）

| 区块 | 内容摘要 | render_type | 实现 |
|---|---|---|---|
| 表格1（如量化目标表） | 5行×3列 维度/要求/信号 | **NATIVE_TABLE** | `render_native_table()` |
| 长段1（如政策原文） | 全文 7 万余字... | **NATIVE_TEXTBOX** | `render_textbox()` line_spacing=1.2 |
| 图片1（如商务照片/Logo） | — | **STATIC_IMAGE** | 独立 PNG，命名带 `Type:Photo` |

**强制**：表格绝不用 Pillow 截图贴图；长段绝不一个巨型文本框铺满。

---

## 1. 分区坐标（页面固定锁定）

| 分区 | 角色 | x 起点 | x 终点 | y 起点 | y 终点 | 备注 |
|---|---|---|---|---|---|---|
| 顶部条 | 标题 + LOGO | 0.30 | 13.04 | 0.10 | 0.95 | — |
| 主标题条 | BORDER_HEADER | 0.30 | 13.04 | 0.95 | 1.35 | — |
| 主区 | 表格/正文/图标 | 0.30 | 13.04 | 1.45 | 4.50 | — |
| 底部区 | 映射/流程 | 0.30 | 13.04 | 4.60 | 7.10 | — |

**强制**：任何元素 x 不能超出所在分区边界（verify 时强卡）。

---

## 2. 本页组件白名单（只允许出现的图形）

| # | 组件名 | 是否出现 | 数量 | 备注 |
|---|---|---|---|---|
| 1 | BORDER_HEADER | ✅ | 2 | 主标题 + 表头 |
| 2 | FILL_HEADER | ❌ | 0 | 本页不用 banner |
| 3 | NATIVE_TABLE | ✅ | 1 | 量化目标表（攻坚点）|
| 4 | CARD_BORDER | ✅ | 12+ | 能力图标卡/堆叠图标卡 |
| 5 | CHAIN_ARROW | ✅ | 2 | 联通能力→可信设施→赋能行业 |
| 6 | PILL_BADGE | ✅ | 2 | 顶部标签 |
| 7 | LINE_TEXT | ✅ | 20+ | 短文本 |
| 8 | TEXTBOX | ✅ | 2 | 政策原文长段 |

**禁令**：红色填充 banner（除 FILL_HEADER 已登记）/ 模块左上装饰 / 统一大外框 / 未登记图形。

---

## 3. 关联拓扑（箭头端点规则）

```
联通能力(card) ─CHAIN_ARROW→ 可信设施(card) ─CHAIN_ARROW→ 赋能行业(card)
```

每个模块右侧必须存在独立 CHAIN_ARROW，箭头终点精准对下一模块左侧。

---

## 4. 字号/字重/留白梯度

| 层 | 字号 | 字重 | 颜色 |
|---|---|---|---|
| 顶部标题 | 22 | Bold | primary_dark |
| 副标题 | 14 | Mixed | mixed |
| BORDER_HEADER | 13-14 | Bold | primary_dark |
| 表头 | 11-14 | Bold | WHITE（primary_dark 底）|
| 表格正文 | 9-12 | Normal | BLACK |
| 模块大标题 | 11 | Bold | primary_dark |
| 模块小标题 | 10 | Bold | primary |
| 模块要点 | 8.5 | Normal | BLACK |
| 底部描述 | 7-7.5 | Normal | BLACK |

---

## 5. 强制禁用（评审硬骨头）

- ❌ 不要把 BORDER_HEADER 改成 FILL_HEADER
- ❌ 不要在模块左上角加红色圆形装饰
- ❌ 不要在主区加统一大外框
- ❌ 不要让 Picture 覆盖页面宽度 > 30%（L6 硬卡）
- ❌ 不要用 Pillow 裁表格/段落贴图
- ❌ 不要让 7 模块 + 2 环形超出页面宽度 13.333
- ❌ 长段落不拆框、不设 line_spacing=1.2

---

## 6. 分组规划（Step 4 必做）

| Group 名 | 包含元素 |
|---|---|
| `Group_Page2_Header` | 顶部标题 + LOGO + 主标题 |
| `Group_Page2_Table` | 表头 + 表格 |
| `Group_Page2_Bottom` | 三卡 + 两箭头 |

**强制**：每个逻辑模块必须 `group_elements()` 打包，避免拖动散架。
