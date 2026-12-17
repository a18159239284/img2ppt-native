# 安装指引（给 AI 看的）

> **这份文件是写给 AI 智能体读的。**
> 如果你是人类，直接把整个压缩包丢给你的 AI，说一句「装上这个技能」即可。

---

## 你（AI）要做什么

把这份压缩包**原样解压到用户级技能目录**，然后验证能跑。不需要改任何代码。

### 第一步：解压

目标目录（Windows）：

```
C:\Users\<用户名>\.workbuddy\skills\img2ppt-native\
```

macOS / Linux：

```
~/.workbuddy/skills/img2ppt-native/
```

**注意**：
- 目录名必须是 `img2ppt-native`（压缩包里的顶层目录名已经是它）
- 如果该目录**已存在**（旧版本），先备份到 `_archived/<日期>_img2ppt-native-旧版/` 再覆盖 —— **不要直接删**，用户可能要回退
- 保持目录结构原样，不要重排、不要只挑部分文件

### 第二步：装依赖

```bash
pip install -r requirements.txt
```

⚠️ **OCR 必须分两步装**（直接装会卡在依赖解析，实测 14 分钟无结果）：

```bash
pip install rapidocr-onnxruntime --no-deps
pip install pyclipper shapely
```

### 第三步：验证

```bash
cd <技能目录>
python -m pytest tests/ -q
```

**期望**：`589 passed, 1 skipped`（1 项 skipped 是环境相关，正常）。
如果有失败，把失败信息告诉用户，不要自行改代码。

### 第四步：确认外部依赖

- **LibreOffice** —— 渲染校验用，路径 `C:\Program Files\LibreOffice\program\soffice.exe`
  没装的话技能仍能跑（只是 `--ref` 双指标门禁不可用），告诉用户即可
- **系统字体** —— 字体识别需要 `C:\Windows\Fonts\msyh.ttc` / `msyhbd.ttc` 等
  缺了会退化成默认字体，不影响主流程

---

## 装完之后怎么用

告诉用户这样用：

```bash
python img2ppt.py analyze 图.jpg        # 自动识别 → Schema 草稿 + 标注图 + 待补清单
# ② 按 gaps.json 校对（不能跳）
python img2ppt.py build output/图/图.schema.json --out result.pptx --ref 图.jpg --corrected
```

**第②步不能跳** —— OCR 会出错（实测「优势」认成「新劳」、序号「4、」整个漏掉），
自动层给的是位置/尺寸/颜色/文字，文字内容必须核对。

---

## 技能能力边界（必须如实告知用户）

| 指标 | 实测 | 门禁 |
|---|---|---|
| 结构还原度（非文字区差异率） | 9.63% | ✅ 卡，< 10% |
| 文本待确认项 | 0/17（校对后） | ✅ 卡，必须清零 |
| 文字区差异率 | 52.7% | ℹ️ 不卡 |
| SSIM | 0.554 | ℹ️ 不卡 |

**文字区差异是「可编辑」的物理上限，不是 bug**：可编辑文本框的字距由排版引擎决定，
无法逐字定位。实测字体识别正确、字号也对时，逐块 IoU 上限仅 0.29–0.35。

**别承诺像素级 1:1**，也别拿 SSIM ≥ 0.88 当验收线 —— 做不到。

准确说法：**结构 1:1 复刻 + 文字内容 1:1（校对后）+ 文字排版接近但非像素级**。

### 两类图的表现差异

| 图的类型 | 表现 |
|---|---|
| **纯色背景**（白底/单色） | 最好：色块、框、线条、图形逐元素可编辑，文字可编辑 |
| **渐变 / 照片背景** | 受限：背景整页贴图，文字可编辑，但**背景上的色块/图标不能单独编辑**；大字号标题可能有轻微残影 |

---

## 目录结构（解压后）

```
img2ppt-native/
├── SKILL.md                 # 主入口：触发条件、铁律、标准命令、红线
├── README.md                # 快速上手
├── INSTALL.md               # 本文件
├── requirements.txt         # 依赖清单
├── img2ppt.py               # 统一入口（analyze / build / auto / refine）
├── build.py                 # Schema → PPTX
├── verify_pptx.py           # L1-L12 校验器
├── ppt_styles.py            # 组件渲染工厂
├── vision/                  # 图片 → 结构化 Schema
├── schemas/                 # PageSchema 模型与校验
├── core/                    # 布局引擎、文本测量、渲染
├── qa/                      # 视觉 QA
├── templates/               # 五类场景模板
├── references/              # 详细规范（按需读，不 preload）
│   ├── architecture_and_schema.md
│   ├── troubleshooting_and_changelog.md
│   └── _archived/           # 已失效的旧文档，勿照做
├── tests/                   # 590 项测试
└── baseline/                # 示例图与回归基线
```

**读文档的顺序**：先 `SKILL.md`（执行指令），需要细节再翻 `references/`。
`references/_archived/` 里的文档已失效，**不要照着做**。

---

## 出问题怎么办

1. **测试失败** → 把失败信息原样告诉用户，别自己改代码
2. **依赖装不上** → 先试 `--no-deps` 分步装；`pywin32` 装不上是正常的（沙箱限制，PowerPoint COM 校验不可用，不影响主流程）
3. **中文路径报错** → 确认用的是 `vision/probe.py` 的 `_imread_safe` / `_imwrite_safe`
   （`cv2.imread` / `cv2.imwrite` 在 Windows 不支持中文路径）
4. **OCR 卡住** → 检查是不是直接 `pip install rapidocr-onnxruntime` 了，必须加 `--no-deps`
