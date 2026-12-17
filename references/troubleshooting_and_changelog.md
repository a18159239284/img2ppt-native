# 排错与变更历史

> **何时读**：改 `vision/` 代码、排查渲染异常、查版本历史。
> 执行入口和红线见 `SKILL.md`，规范细节见 `architecture_and_schema.md`。

---

## 1. vision 层踩坑（改代码前必读）

### 读文件 / 写文件

1. **`cv2.imread` 不支持中文路径**（Windows ANSI）→ 用 `np.fromfile` + `cv2.imdecode`
   （`vision.probe._imread_safe`）
2. **`cv2.imwrite` 同样不支持中文路径，且静默失败**（返回 False 不报错）→
   用 `cv2.imencode` + `tofile`（`vision.probe._imwrite_safe`）。
   **实测输出目录名含中文时，所有裁切图全部没写出来**，schema 记的 `image_path`
   全指向不存在的文件，渲染时整批 picture 报 `FileNotFoundError`。
3. **pip 装 rapidocr-onnxruntime 会卡依赖回溯**（实测 14 分钟无结果）→
   `pip install --no-deps` 先装本体，再补 `pyclipper` `shapely`
4. **`os.remove` 要包 try/except**：split_boxes 可能给出重复 bbox，同一文件删两次会抛异常

### 几何判据

5. **描边框判据**：raw_ratio 阈值 / Canny 通道 / 纯边缘带占比 三个方案都失败，
   最终用**边缘带密度 vs 内部密度对比**才稳
6. **圆角半径**：面积法在边框被文字切断时严重高估（r=79 而实际约 8px）→
   用**对角线几何法**
7. **填洞**：floodFill 与 contourArea 在文字孔洞连通时都失效 → 用 **convexHull**
8. **与背景色过近的 palette 簇**（F6F6F6 vs FEFEFE 仅差 8）会被 inRange 收成
   覆盖 77% 页面的假色块，把图形检测的整页前景挖掉 →
   palette 剔除 + detect 丢整页 bbox
9. **Logo 判据不要卡颜色种类**：85×63 的 Logo 量化后有 134 种颜色，
   卡 16/48/120 全漏检
10. **重叠判定必须用扩展后的文字 bbox**：用 OCR 原始 bbox 会把 95.7% 低估成 37.8%
11. **图形碎片文件名不能复用**：`_merge_graphics` 合并后 base 可能指向已删文件 →
    合并时**重新裁切原图**

### 颜色

12. **文字颜色**：k-means 会把抗锯齿过渡色单独成簇当文字色 →
    改为「先定背景众数，再取离背景足够远的众数」
13. **文字色与父容器对比不足**（红底红字看不见）→ compose 按父容器 fill 重取前景色

### 文本框尺寸

14. **文本框必须显式 `margin_emu=0`**：render 默认留 0.04in，窄框（页码「10」）会折行
15. **OCR bbox 紧贴字面** → 按 `字号×1.45` 扩行高，否则全部报溢出
16. **宽度余量按占比分级**：窄块 15%、中块 8%、宽行 2%。
    一刀切 8% 时窄块折行；一刀切 15% 时宽行伸到 Logo 上触发重叠校验失败
17. **宽度余量只向右加，左端不动**：文字左对齐，向左扩只会让文字整体左移
    （实测标题条序号「1、」被挤出红条 19px）
18. **粗体字宽补偿**（×1.06）但宽行不给：字号校准 × 粗体叠加，不补偿会把序号挤出条外；
    宽行补偿则伸到 Logo 上
19. **字号校准后框宽要等比放大**：`calibrate_sizes` 把字号从 31 调到 34px，
    文字变宽而框不变 → 折行（实测标题条 2/4 折成两行）

### 其他

20. **合并同行文字时字号取「字符数多的那块」**，取 max 会被序号「1、」拉高整行
21. **字号估算系统性低估 6~10%** → 用 `calibrate_sizes` 渲染比对校准
22. **heredoc 里的 `\n` 会被吞成字面量** → 写 Python 补丁用 Edit 工具，别用 heredoc

---

## 2. PPT 交付通用踩坑

### slidep 交付前三件事

1. **剥掉形状替代文字**：slidep 把整段 JSX 源码写进 `<p:cNvPr descr="…">`，
   导致 LibreOffice/WPS 直接拒载。交付前清掉 `descr`（正则 `\sdescr="[^"]*"`）。
2. **拉丁文本丢最后一个字符**：带 `letterSpacing` 的拉丁文本渲染时丢末字符
   （`PART`→`PAR`）。修法：去掉 `letterSpacing`，改用字面空格。
3. **删掉每页最底层的全页白底矩形**：slidep 会在 spTree 最前面垫一个
   `x=0 y=0`、尺寸等于画布、填充 `FFFFFF` 的白底 rect，**盖住版式里的装饰横线、
   页眉色带、logo**。PowerPoint 和 LibreOffice 两边都表现为「版式图形凭空消失」。
   判据：模板页面元素正常、自己生成的页面缺装饰 → 先查这一层白底。

### python-pptx 约束

4. **EMU 整数化**：见 `architecture_and_schema.md` §1.2
5. **渲染双验证**：LibreOffice 转 PNG + PowerPoint 实际打开两步都验。
   LibreOffice 容错高，只验它会漏格式问题
6. **shape 语义以实测为准**：`PENTAGON` 是五边形不是对勾 √；
   `HEART` 旋转 45° 可当叶形。不凭 shape 名字猜语义

### 图标 / SVG

7. **cairosvg 在本机缺 cairo-2.dll**（skill 声称「实测可用」不成立）→
   改走 `resvg-py`（`pip install resvg-py`，无系统 DLL 依赖）
8. **Iconify API**：`urllib.request` 必须设 `User-Agent` 头，否则 403
9. **`svgwrite.shapes.Path` 不存在** → 用 `svgwrite.path.Path`

---

## 3. 能力边界（实测数据）

测试图：联通政企四挑战，1920×1080

| 指标 | 数值 |
|---|---|
| 元素数 | 32，全部渲染成功 |
| 校验 | ERROR=0（无需 `--force`） |
| 非文字区差异率 | **8.03%** |
| 文字区差异率 | 48.24% |
| SSIM | 0.557（平移对齐后 0.589，整体偏下 3px） |

**文字区差异是「可编辑」的物理上限**：

- 逐块对齐诊断：允许 ±6px 平移后 29/30 仍判「形状不符」，平均 IoU 0.33
- 决定性实验：字体识别正确、字号也对时，逐块 IoU 上限仅 **0.29–0.35**
- 原因：可编辑文本框的字距由排版引擎决定，无法逐字定位

**fontmatch 实测**：Microsoft YaHei Bold 得分 0.314，与第二名（DengXian Bold 0.2456）
差距 0.068，区分明显。

**refine 闭环**：SSIM 0.5557 → 0.5679，提升有限（受上述上限约束）。

---

## 4. 版本历史

| 版本 | 范围 |
|---|---|
| **V4.0** | vision 层补齐（图片→Schema）、字体识别、自动校准闭环、`img2ppt.py` 四子命令 |
| V3.2 | 像素坐标加固、字体回退、单次 group、OUTER_RING label 陷阱 |
| V3.0 | 合并版（V2.0 主干 + 图像工具链） |
| V2.0 | 主干：10 类组件 + NATIVE_TABLE + L1-L12 校验 |
| V1.0 | 初始 shape 路线 |

**V4.0 关键补齐**（2026-12-14）：`vision/` 曾长期为空目录，`extract_schema` 只接受 PPTX ——
意味着技能实际只能做「PPTX → PPTX」，截图/方案图根本进不来。
这与技能核心承诺直接矛盾，阶段0 未及时上报属失职。

### V4.1 路线图与实际完成状态（2026-12-14）

**P0 文档与规范收敛** —— ✅ 已完成
- `SKILL.md` 980 → 125 行，拆出 `architecture_and_schema.md`（208 行）
  与 `troubleshooting_and_changelog.md`（158 行）
- 清理废弃 API 示例（`group_elements` / `shape_ids`）—— 现仅作为「已废弃」警告出现
- 统一「10 类组件」（原文档散落 6 处「9 类」）
- 统一 `.json` 格式（淘汰 `page-schema.yaml` 表述）
- 归档冲突的旧 references → `references/_archived/`（附 README 说明为何失效）

**P1 门禁与校验重构** —— ✅ 主体完成
- **L2/L3 去项目化**：`verify_pptx.py` 新增 `--schema` 参数，
  允许色与主题色改由 `PageSchema.theme` 驱动；不传时退回内置基线（向后兼容）
- **theme 生成**：`vision/compose.py` 从 palette 推 `primary` / `primary_dark` /
  `primary_light`。⚠️ 主色按「离背景最远 × 面积占比」取，**不按面积** ——
  按面积会拿到 `F6F6F6`（背景噪声色，与 `FEFEFE` 仅差 8）
- **双指标门禁**：`vision/gate.py` 新增，替代自相矛盾的 SSIM 阈值
  - 结构还原度（非文字区差异率）< 10% —— **实测 9.63%**（余量偏紧，需观察）
  - 文本待确认项清零 —— 不用 CER（见下方「为什么不用 CER」）
  - SSIM 与文字区差异率**只作参考不卡**
- **L8 硬卡**：strict 下已升级为 FAIL（原本就支持），新增 `--tolerate L8` 放行开关

**为什么不用 CER（字符错误率）**
原计划用 CER 衡量文本准确率，实测发现设计缺陷：CER 需要 ground truth，
但我们只有 OCR 结果，而 OCR 本身有错字。拿校对后的 Schema 比原始 OCR，
算出来的是「我改了多少处」——**改得越多 CER 越高**，等于惩罚校对
（实测修了 8 处错字，CER 反而 4.85% 判不通过）。
改用可验证的二值指标：**待确认项是否清零**。

**P1.5 渐变 / 照片背景支持** —— ✅ 2026-12-14 补（新疆强军计划图实测触发）

原 vision 层假设「背景是单一颜色」，遇到渐变/照片背景全线崩溃。实测症状：
- 众数色只占 **15.4%**（纯色图 75.7%）→ 单一背景假设失效
- 色块检测误检 **220 个**（渐变每个色阶被当独立色块）
- `theme.primary` 取到 `DEEFFE`（背景噪声色），真正主色是 `0161DA`
- 3D 图标被切碎、城市剪影照片丢失、底部波浪变成矩形堆

修的内容：
1. `vision/probe.py` 新增 `background_dominant_ratio` / `background_is_gradient`
   （判据：全页众数色占比 < 30%）
2. `vision/background.py` 新建：背景层提取（抹掉文字 → 整页贴图铺底）
3. 渐变模式下 **跳过色块检测与图形裁切** —— 色块/图标/照片留在背景图里保视觉
4. `detect_shapes` 新增 `background_is_gradient` 参数（收紧面积下限）

**背景抹文字的三种方案实测对比**（这是能力边界，不要再重复试）：

| 方案 | 结果 |
|---|---|
| inpaint + 6px 膨胀 | 大字号标题残影重影 |
| inpaint + 22px 膨胀 | 标题栏被抹成深蓝斑（膨胀过度连成片） |
| 逐列渐变插值 | 竖条纹（列间色差不连续） |
| **inpaint + 8px**（最终采用） | 残影最轻，背景结构完整 |

**取舍说明**：渐变图优先**视觉保真**而非逐元素可编辑 ——
背景图保留色块/图标/照片（不可单独编辑），文字提取为可编辑文本框。

**P2 自动化与体验** —— ⏳ 未做
- `refine.py` 加字符间距（`character_spacing`）微调维度
- 宽度余量改为探测右侧最近兄弟元素动态计算（替代 80% 页宽一刀切）
- `img2ppt.py retheme` 一键换肤
- `verify-ocr` 结构化校对清单
- 艺术字低置信时降级为透明背景切图并打标记
- 版式分类器（vision → templates 自动映射）：**降级不做** ——
  模板有固定结构、图是任意版式，硬套模板反而丢还原度

**已知未完成 / 新发现问题**
- **渐变背景文字残影**：inpaint 抹不干净大字号标题（背景图里有淡残影）。
  根治需要更好的背景重建（GAN/分层），当前接受
- **指标块文字错位**：OCR 把「4套」+「行业手册」拆成两块，位置计算偏移，需校对环节合并
- **L8 溢出率偏高**：`verify_pptx.py --strict` 实测 27 个文本框里 **17 个溢出**。
  compose 已按「字号×1.45」扩行高，但 PowerPoint 侧测量更严。
  这是精度问题，应由 refine 闭环校准框高解决，当前未做。
- 结构还原度 9.63% 逼近 10% 阈值，余量偏紧
- PowerPoint COM 校验：`pywin32` 沙箱装不上
- 字体候选表有限：列表外字体识别不出，需人工指定 `font_name`
- 旧脚本 `05_split_background.py` / `run_deckweaver.py` / `paddleocr_shim.py` /
  `06_extract_photos.py` 与新 `vision/` 管线职责重叠，待归档
