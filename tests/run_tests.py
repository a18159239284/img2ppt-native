# -*- coding: utf-8 -*-
"""阶段1 测试总入口 —— 跑全部测试并把完整输出落盘。

用法：
  python tests/run_tests.py                 # 跑全部，输出到 phases/phase_1/test_logs/
  python tests/run_tests.py --verbose       # 逐条显示
"""

import argparse
import io
import sys
import time
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
DEV_ROOT = TESTS_DIR.parent
LOG_DIR = DEV_ROOT / "phases" / "phase_1" / "test_logs"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--pattern", default="test_*.py")
    args = ap.parse_args()

    sys.path.insert(0, str(TESTS_DIR))
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(TESTS_DIR), pattern=args.pattern)

    buf = io.StringIO()
    runner = unittest.TextTestRunner(stream=buf, verbosity=2 if args.verbose else 1)
    t0 = time.time()
    result = runner.run(suite)
    dur = time.time() - t0

    header = [
        "=" * 78,
        "img2ppt-native V4.0 阶段1 · 自动化测试运行记录",
        "=" * 78,
        "运行时间   : %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
        "解释器     : %s" % sys.executable,
        "Python     : %s" % sys.version.replace("\n", " "),
        "测试目录   : %s" % TESTS_DIR,
        "匹配模式   : %s" % args.pattern,
        "耗时       : %.3f s" % dur,
        "-" * 78,
        "",
    ]
    tail = [
        "",
        "=" * 78,
        "汇总",
        "=" * 78,
        "用例总数   : %d" % result.testsRun,
        "失败       : %d" % len(result.failures),
        "错误       : %d" % len(result.errors),
        "跳过       : %d" % len(result.skipped),
        "结果       : %s" % ("全部通过" if result.wasSuccessful() else "存在失败"),
        "退出码     : %d" % (0 if result.wasSuccessful() else 1),
        "=" * 78,
    ]

    text = "\n".join(header) + buf.getvalue() + "\n".join(tail)

    log_path = LOG_DIR / ("test_run_%s.log" % time.strftime("%Y%m%d_%H%M%S"))
    log_path.write_text(text, encoding="utf-8")

    # 同时写一份固定名的最新日志，便于引用
    (LOG_DIR / "test_run_latest.log").write_text(text, encoding="utf-8")

    print(text)
    print("\n日志已落盘: %s" % log_path)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
