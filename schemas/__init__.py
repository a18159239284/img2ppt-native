# -*- coding: utf-8 -*-
"""schemas —— V4.0 页面结构数据模型层。

职责边界（docs/07 §2.1）
------------------------
**负责**：Page Schema 定义、JSON 校验、单位三档约束、relations 关系层
**不负责**：渲染、布局求解（那是 core/layout 的事）

依赖方向：schemas 只依赖本包内的 thresholds / units，**不依赖** core / components。
"""

from . import thresholds
from . import units
from . import model
from . import validator
from . import extract

__all__ = ["thresholds", "units", "model", "validator", "extract"]
