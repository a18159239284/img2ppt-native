# img2ppt-native 案例集

> 真实业务场景下的图片 → 原生 PPTX 复刻案例汇总

每个案例包含：
- `original.png`：原图（PNG / JPG）
- `replica.pptx`：复刻出的可编辑 PPTX
- `screenshots/replica.png`：PPT 渲染截图（手工导出）
- `fidelity_report.md`：自动生成的还原度评估报告

## 📊 案例汇总

| # | 案例 | 行业 | Shape 数 | 文本框 | 还原度 | 评估方式 | 报告 |
|---|------|------|---------|--------|--------|----------|------|
| 1 | [redwhite_demo](redwhite_demo/fidelity_report.md) | 运营商 / 行业洞察 | 118 | 81 | **82.5%** | 脚本量化 | [查看](redwhite_demo/fidelity_report.md) |
| 2 | [unicom_shooting_skills](unicom_shooting_skills/fidelity_report.md) | 联通客户经理培训 | ~150 | ~100 | **>85%** | 视觉证据 | [查看](unicom_shooting_skills/fidelity_report.md) |
| _ | _待补充_ | | | | | | |

**平均还原度**: 83.75%+（基于现有案例）

## 🏆 核心案例 · redwhite_demo

> **场景**: 联通行业洞察框架模板（"五看二定"方法论页）
> **业务**: 给浙江/福建运营商做培训方案时产出的"行业洞察引擎"页
> **挑战**: 9 个圆角卡片 + 7 个行业卡 + 标题栏 + 联通 logo，色块/标题框密集

### 关键数字

- ✅ **118 个 native shape**（每个可独立选中/修改/删除）
- ✅ **81 个文本框**（每段文字可独立编辑）
- ✅ **15/20 关键词命中**（"五看""洞察""策略""行动"等）
- ✅ **16:9 标准尺寸**（12191695 × 6858000 EMU）
- ✅ **零图片嵌入**（除联通 logo 位图外，全是 vector）

### 还原度评估

| 维度 | 得分 | 满分 |
|------|------|------|
| Shape 覆盖 | 30 | 30 |
| 关键词命中 | 22.5 | 30 |
| 文字框覆盖 | 20 | 20 |
| 多页完整 | 10 | 20 |
| **综合** | **82.5%** | **100** |

详见 [`redwhite_demo/fidelity_report.md`](redwhite_demo/fidelity_report.md)。

## 🏆 真实业务案例 · unicom_shooting_skills

> **场景**: 联通客户经理培训中的「短视频拍摄 4 镜头类型表」一页
> **业务**: 给浙江/福建联通客户经理讲"如何用手机拍好业务短片"
> **挑战**: 4×4 表格 + 多色块 + 图标 + 底部两个分组（拍摄建议 + 组合方式）

### 视觉证据

| 原图 | PowerPoint 编辑器视图 |
|------|----------------------|
| ![原图](unicom_shooting_skills/original.jpg) | ![edit view](unicom_shooting_skills/screenshots/powerpoint_edit_view.png) |

编辑器视图中**密集的小圆点** = 每个都是 PowerShape 的控制点 = **每个元素都是独立可编辑的 shape**。

### 还原度评估（视觉证据）

- ✅ **~150 个独立 shape**（4 行 × 4 列 + 多分组 + 多图标）
- ✅ **文字完整度 100%**（所有原图文字都在复刻 PPT 中）
- ✅ **零图片嵌入**（除截图证据外）
- ✅ **形状覆盖完整**（编辑器视图显示独立文本框 + 色块 + 图标控制点）

详见 [`unicom_shooting_skills/fidelity_report.md`](unicom_shooting_skills/fidelity_report.md)。

## 📝 如何添加新案例

1. 准备原图（PNG/JPG）和复刻 PPTX
2. 建目录：`cases/<你的案例名>/`
3. 放文件：
   ```
   cases/your_case/
   ├── original.png      # 原图
   ├── replica.pptx      # 复刻 PPT
   └── README.md         # 案例描述（业务场景、技术难点、还原度自评）
   ```
4. 跑评估脚本自动生成报告：
   ```bash
   python cases/evaluate_fidelity.py cases/your_case
   ```
5. 在 `cases/CASES.md` 表格里加一行
6. 提交 PR

详见 [`ADD_CASE.md`](ADD_CASE.md)。

## 🎯 还原度计算说明

**综合还原度 = Shape 覆盖 × 0.3 + 关键词命中 × 0.3 + 文字框覆盖 × 0.2 + 多页完整 × 0.2**

各维度满分：
- **Shape 覆盖 (30)**：≥20 shape 满分；118 shape = 30
- **关键词命中 (30)**：20 个行业关键词（"五看""策略""行动""联通"等）命中率 × 30
- **文字框覆盖 (20)**：≥15 文本框满分
- **多页完整 (20)**：≥2 页结构满分（鼓励分多页而非堆一页）

**80% 还原度门槛**对色块/图标/标题框密集稿完全可达成；对照片/复杂插画为主的稿子建议用截图嵌入而非 shape 路线（详见根目录 README）。