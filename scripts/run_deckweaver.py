#!/usr/bin/env python
"""Wrapper: 自动注入 shim + 强制 CPU 模式 + 调 DeckWeaver convert.py。

用法：
  python shim/run_deckweaver.py --source <img> --work-dir <out>

关键点：用 PYTHONPATH 环境变量（subprocess 会继承），不能只用 sys.path。
"""

import sys
import os
from pathlib import Path

# 1. shim 目录（用 PYTHONPATH 而不是 sys.path，让 subprocess 也能继承）
SHIM_DIR = Path(__file__).resolve().parent
DW_DIR = SHIM_DIR.parent / "dw2"
SCRIPTS_DIR = DW_DIR / "scripts"

existing_pp = os.environ.get("PYTHONPATH", "")
new_pp = str(SHIM_DIR) + (os.pathsep + existing_pp if existing_pp else "")
os.environ["PYTHONPATH"] = new_pp

# 2. 强制 CPU
os.environ["DECKWEAVER_DEVICE"] = "cpu"
os.environ.setdefault("GLOG_minloglevel", "3")
os.environ.setdefault("FLAGS_print_log", "0")

# 3. 本进程也要能 import DeckWeaver 的 convert.py
sys.path.insert(0, str(SHIM_DIR))
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(DW_DIR))

print(f"[shim] PYTHONPATH 已注入: {SHIM_DIR}", file=sys.stderr)
print(f"[shim] DeckWeaver 路径: {DW_DIR}", file=sys.stderr)
print(f"[shim] DECKWEAVER_DEVICE={os.environ.get('DECKWEAVER_DEVICE')}", file=sys.stderr)

# 4. 调 DeckWeaver 的 convert.py main
sys.argv[0] = str(SCRIPTS_DIR / "convert.py")
import convert  # noqa: E402

sys.exit(convert.main())