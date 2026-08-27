# 如何添加新案例

老板，下面是添加新案例的标准流程。每个新案例 5 分钟搞定。

## 第 1 步：准备素材

你需要：
- **原图**：要复刻的图片（PNG/JPG，建议 ≤5MB）
- **复刻 PPT**：通过 `scripts/run_deckweaver.py` 或 `examples/build_demo.py` 生成的 PPTX

## 第 2 步：建目录

```bash
# 在仓库根目录执行
mkdir -p cases/<你的案例名>/screenshots
```

案例命名建议用**业务场景名**而非日期：
- ✅ `redwhite_demo`、`industry_insight_zj`、`policy_landscape`
- ❌ `2026-08-15-test`、`case1`

## 第 3 步：放文件

把你的素材放到 `cases/<你的案例名>/`：
```
cases/<你的案例名>/
├── original.png       # 你的原图
├── replica.pptx       # skill 生成的复刻 PPT
└── screenshots/       # 截图目录（可选）
    └── replica.png    # 手工导出的 PPT 渲染图
```

## 第 4 步：跑评估脚本

```bash
python cases/evaluate_fidelity.py cases/<你的案例名>
```

会自动生成：
- `fidelity_report.md`：评估报告（含综合还原度、shape 分布、文字内容）
- 控制台打印综合还原度

## 第 5 步：写案例描述

在 `cases/<你的案例名>/README.md` 里描述：
- 业务场景（什么项目、给谁做的、为什么做这页）
- 技术难点（颜色还原 / 字体识别 / 布局推断哪个最难）
- 复刻过程（用了哪些脚本、调了哪些参数、踩了什么坑）
- 还原度数字（自动生成的 82.5% 或自评）

## 第 6 步：在汇总表里登记

编辑 `cases/CASES.md`，在表格里加一行：

```markdown
| 2 | [your_case](your_case/fidelity_report.md) | 培训方案 | XX | XX | **XX%** | [查看](your_case/fidelity_report.md) |
```

## 第 7 步：提交

```bash
git add cases/
git commit -m "docs(cases): add <你的案例名>"
git push
```

## 常见问题

**Q: 还原度低于 80% 怎么办？**
A: 这正常——shape 路线擅长色块/标题框，**不擅长照片/复杂插画**。看你的原图是不是属于"组件工厂"型（色块多）还是"海报/海报型"（照片多）。

**Q: 我的案例图片有版权问题怎么办？**
A: 案例只用来说明技术能力，**不要 push 客户原图**。改成：
- 用 mockup 版本（替换敏感文字/Logo）
- 或者只放复刻 PPT 不放原图
- 评估脚本仍然能跑（用占位 PNG）

**Q: 跑评估脚本需要装什么？**
A: `pip install python-pptx Pillow`（标准依赖）。可选：装 OCR 引擎（Tesseract / PaddleOCR）可以 OCR 原图做更精准的对比。

## 老板实战经验

在联通行业洞察页场景下：
- 红白色系最容易复刻（颜色饱和度高，OCR 识别率好）
- 圆角卡片容易拆（自动识别 Rounded Rectangle 类型）
- 联通 logo 是位图，没法 shape 化（正确，应该保留位图）
- 8 段标题框 / 7 段列表文本框是密集稿的标志，shape 数会爆 50+

经验值：**色块/标题框密集稿还原度 75-85%**，照片稿建议用 image 路线（img2ppt-native README 里有说明）。