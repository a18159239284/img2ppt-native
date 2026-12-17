# -*- coding: utf-8 -*-
"""测试类 9 · Golden Set 结构基线回归测试（V4.0 阶段1）。

★ 硬约束（docs/04 §1 / ADR-004）：
  - G01 / G04 **无原图**，只能做结构回归，**不得用于视觉质量评价**
  - 8 个样本中仅 G02 / G03 可评视觉还原度
  - 本测试只做**结构回归**：shape 数 / 类型分布 / 画布 / 分组
  - 任何"视觉达标"表述在本文件中都是禁止的

与阶段0 基线的关系：
  阶段0 基线用**原版 verify**（L3 漏检），报"红色填充 0 处"。
  阶段1 修复后 L3 应报真实数字（G02 = 7 处）。
  这是**预期的修复效果**，不是回归。
"""

import json
import unittest
from pathlib import Path

from helpers import DEV_ROOT, vp, run_verify, results_of, has_status

GOLDEN_DIR = DEV_ROOT / "baseline" / "golden_set"
BASELINE_JSON = DEV_ROOT / "baseline" / "_golden_set_baseline.json"

# 阶段0 实测的结构基线（来自 docs/04 与 baseline/verify_G0X.txt）
# 格式：样本 -> {递归 shape 总数, 顶层 shape 数, 画布 EMU}
PHASE0_STRUCTURE = {
    "G01-1": {"recursive": 76, "top": 1},
    "G01-2": {"recursive": 65, "top": 1},
    "G01-3": {"recursive": 80, "top": 1},
    "G01-4": {"recursive": 194, "top": 1},
    "G02":   {"recursive": 87, "top": 1},
    "G03":   {"recursive": 64, "top": 64},
    "G04":   {"recursive": 58, "top": 2},
}

# 阶段0 原版 verify 报的 L3 红填充数（全部为 0，因为漏检）
PHASE0_L3_REPORTED = {k: 0 for k in PHASE0_STRUCTURE}

# 独立口径实测的真实红填充数（DeepSeek 与 M4 阶段0 独立统计）
KNOWN_TRUE_RED_FILL = {
    "G02": 7,     # DeepSeek 独立口径实测
}


def _sample_path(sid):
    for p in GOLDEN_DIR.glob("%s__*" % sid):
        return p
    return None


class TestGoldenSetArchived(unittest.TestCase):
    """P2-1 整改验证：原件必须归档在开发副本内。"""

    def test_all_seven_archived(self):
        for sid in PHASE0_STRUCTURE:
            p = _sample_path(sid)
            self.assertIsNotNone(p, "%s 原件未归档到 baseline/golden_set/" % sid)
            self.assertTrue(p.exists())

    def test_archive_manifest_exists(self):
        mf = GOLDEN_DIR / "_archived_golden_set.json"
        self.assertTrue(mf.exists(), "归档清单不存在")

    def test_archive_hashes_match(self):
        """归档件哈希必须与源一致。"""
        import hashlib
        mf = GOLDEN_DIR / "_archived_golden_set.json"
        data = json.loads(mf.read_text(encoding="utf-8"))
        for rec in data["records"]:
            if rec.get("status") != "OK":
                continue
            p = GOLDEN_DIR / rec["archived_as"]
            h = hashlib.md5(p.read_bytes()).hexdigest()
            self.assertEqual(h, rec["md5_source"],
                             "%s 归档件哈希与源不一致" % rec["sample"])
            self.assertTrue(rec["copy_ok"])


class TestGoldenSetStructureRegression(unittest.TestCase):
    """★ 结构回归：shape 数与分组结构必须与阶段0 基线一致。"""

    def _run(self, sid):
        p = _sample_path(sid)
        self.assertIsNotNone(p, "%s 原件缺失" % sid)
        return run_verify(p)

    def test_recursive_shape_counts_unchanged(self):
        for sid, expect in PHASE0_STRUCTURE.items():
            with self.subTest(sample=sid):
                r = self._run(sid)
                msg = results_of(r, "L1")[0].message
                self.assertIn("递归shape=%d" % expect["recursive"], msg,
                              "%s 递归 shape 数应保持 %d，实际：%s"
                              % (sid, expect["recursive"], msg))

    def test_top_level_shape_counts_unchanged(self):
        for sid, expect in PHASE0_STRUCTURE.items():
            with self.subTest(sample=sid):
                r = self._run(sid)
                msg = results_of(r, "L1")[0].message
                self.assertIn("顶层shape=%d" % expect["top"], msg,
                              "%s 顶层 shape 数应保持 %d，实际：%s"
                              % (sid, expect["top"], msg))

    def test_canvas_unchanged(self):
        """画布尺寸不得因阶段1 改动而变化。"""
        expect_canvas = {
            "G02": (12188952, 6858000),
            "G03": (12801600, 5627370),
        }
        for sid, (w, h) in expect_canvas.items():
            with self.subTest(sample=sid):
                r = self._run(sid)
                self.assertIn("%d x %d EMU" % (w, h), r.meta["canvas"],
                              "%s 画布应保持 %dx%d，实际 %s"
                              % (sid, w, h, r.meta["canvas"]))


class TestL3ReworkedJudgement(unittest.TestCase):
    """★ L3 返工后判据（V4.1 · R-01 / R-05b）。

    阶段1 原判据把 G02 的 7 处红全判"违规"→ exit 2。
    返工后按 D-2「合法的红才是正确的」+ 交接单 §7 证据 1：
      - 6 根 bar_1（手绘图表柱）→ 登记后合法
      - 1 处 Header_Left_Red（红横幅，白字在其上）→ 不构成遮挡，但名字未登记 → 无出处 WARNING
      - 遮挡 0 → 无 FAIL → exit 0
    """

    def _l3(self, r):
        return [x for x in r.results if x.level == "L3"]

    def _summary(self, r):
        for x in self._l3(r):
            if x.name == "容器样式·汇总":
                return x
        return None

    def test_g02_l3_no_fail(self):
        """★ R-01 验收：G02 的 L3 不得 FAIL（返工后 0 处遮挡、无出处仅 WARNING）。

        ⚠️ 阶段3 起 G02 的 **整体 exit code 不再是 0** —— L12 字号下限
        报出真实的 6.0pt 文字（「数据来源：中国移动经营分析系统」）判 FAIL。
        这是路线图阶段3 验收条件「G02 的 6-7pt 字号能被自动报警」要求的行为，
        **不是回归**。故本测试只断言 L3 层面无 FAIL。
        """
        p = _sample_path("G02")
        r = run_verify(p)
        l3 = self._l3(r)
        fails = [x for x in l3 if x.status == vp.Status.FAIL]
        self.assertFalse(fails, "G02 的 L3 不得有 FAIL：%s"
                         % [x.message for x in fails])

    def test_g02_l12_reports_small_font(self):
        """★ 阶段3 验收：G02 的 6-7pt 字号必须被自动报警。"""
        p = _sample_path("G02")
        r = run_verify(p)
        l12 = [x for x in r.results if x.level == "L12"]
        self.assertTrue(l12, "L12 字号下限规则必须存在")
        self.assertEqual(l12[0].status, vp.Status.FAIL,
                         "G02 有 6.0pt 文字，L12 必须 FAIL（路线图阶段3 验收条件）")
        self.assertTrue(any("6.0pt" in e for e in l12[0].evidence),
                        "证据必须含具体字号：%s" % l12[0].evidence)

    def test_g02_no_occlusion(self):
        """G02 的 7 处红全是设计/图表元素，0 处压在正文上。"""
        p = _sample_path("G02")
        r = run_verify(p)
        occ = [x for x in self._l3(r) if "遮挡" in x.name]
        self.assertFalse(occ, "G02 不应有遮挡型记录（交接单证据 1：0 处压正文）")

    def test_g02_six_bars_legal(self):
        """6 根 bar_1 经 R-05b 登记后判合法。"""
        p = _sample_path("G02")
        r = run_verify(p)
        msg = self._summary(r).message
        self.assertIn("合法 6", msg, msg)

    def test_g02_one_unsourced(self):
        """Header_Left_Red 未登记 → 无出处 1 处（WARNING，不是 FAIL）。"""
        p = _sample_path("G02")
        r = run_verify(p)
        uns = [x for x in self._l3(r) if "无出处" in x.name]
        self.assertTrue(uns, "应有 1 条无出处记录")
        self.assertEqual(uns[0].status, vp.Status.WARNING)
        self.assertIn("Header_Left_Red", " ".join(uns[0].evidence))

    def test_g02_summary_numbers(self):
        """汇总数字必须与交接单一致：合法 6 / 遮挡 0 / 无出处 1。"""
        p = _sample_path("G02")
        r = run_verify(p)
        msg = self._summary(r).message
        self.assertIn("合法 6", msg)
        self.assertIn("遮挡 0", msg)
        self.assertIn("无出处 1", msg)

    def test_g01_2_thirteen_legal(self):
        """★ G01-2：13 处红全部合法（组件登记表命中），exit 0。"""
        p = _sample_path("G01-2")
        r = run_verify(p)
        msg = self._summary(r).message
        self.assertIn("合法 13", msg, msg)
        self.assertEqual(r.exit_code, 0)

    def test_g01_2_no_unsourced(self):
        p = _sample_path("G01-2")
        r = run_verify(p)
        uns = [x for x in self._l3(r) if "无出处" in x.name]
        self.assertFalse(uns, "G01-2 不应有无出处记录")

    def test_no_sample_reports_violation_word(self):
        """不得再出现"违规红色填充"这种旧表述。"""
        for sid in PHASE0_STRUCTURE:
            with self.subTest(sample=sid):
                r = run_verify(_sample_path(sid))
                all_msg = " ".join(x.message for x in self._l3(r))
                self.assertNotIn("违规红色填充", all_msg)
                self.assertNotIn("豁免", all_msg,
                                 "D-2：不得再叫豁免")


class TestGoldenSetVerifyRuns(unittest.TestCase):
    """每个样本都必须能跑完 verify，不崩溃。"""

    def test_all_samples_verify_without_exception(self):
        for sid in PHASE0_STRUCTURE:
            with self.subTest(sample=sid):
                p = _sample_path(sid)
                r = run_verify(p)
                self.assertIsNotNone(r)
                self.assertEqual(r.meta["slides"], 1)

    def test_g01_l2_still_fails_as_expected_baseline(self):
        """★ G01 的 3 个样本在本体原版 verify 下 L2 FAIL。

        这是**阶段0 记录的预期基线**（案例 A 副本扩展过白名单，本体没有），
        不是阶段1 引入的回归。阶段1 未合并 L2 白名单（属批次2 范围）。
        """
        for sid in ("G01-1", "G01-3", "G01-4"):
            with self.subTest(sample=sid):
                p = _sample_path(sid)
                r = run_verify(p)
                self.assertTrue(has_status(r, "L2", vp.Status.FAIL),
                                "%s 的 L2 FAIL 是预期基线（阶段0 已记录）" % sid)

    def test_g01_2_l2_passes(self):
        p = _sample_path("G01-2")
        r = run_verify(p)
        self.assertTrue(has_status(r, "L2", vp.Status.PASS))

    def test_g03_table_detected(self):
        p = _sample_path("G03")
        r = run_verify(p, expect_table=True)
        self.assertTrue(has_status(r, "L7", vp.Status.PASS))

    def test_g03_l9_warns_ungrouped(self):
        """G03 的 64 元素零分组是已知问题，应 WARNING 不 FAIL。"""
        p = _sample_path("G03")
        r = run_verify(p)
        self.assertTrue(has_status(r, "L9", vp.Status.WARNING),
                        results_of(r, "L9")[0].message)


class TestGoldenSetLevels(unittest.TestCase):
    """分级约束：结构级样本不得出具视觉结论。"""

    NO_ORIGINAL = ("G01-1", "G01-2", "G01-3", "G01-4", "G04")
    HAS_ORIGINAL = ("G02", "G03")

    def test_no_original_samples_marked(self):
        """无原图样本清单必须与 docs/04 一致。"""
        self.assertEqual(len(self.NO_ORIGINAL), 5)
        self.assertEqual(len(self.HAS_ORIGINAL), 2)

    def test_l10_skipped_for_golden_set(self):
        """Golden Set 样本未提供 photos_bbox，L10 必须 SKIPPED 不是 PASS。"""
        for sid in PHASE0_STRUCTURE:
            with self.subTest(sample=sid):
                r = run_verify(_sample_path(sid))
                self.assertTrue(has_status(r, "L10", vp.Status.SKIPPED),
                                "%s 的 L10 必须 SKIPPED（未提供 bbox）" % sid)
                self.assertFalse(has_status(r, "L10", vp.Status.PASS),
                                 "%s 的 L10 不得虚假 PASS" % sid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
