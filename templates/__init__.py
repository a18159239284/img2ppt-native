# -*- coding: utf-8 -*-
"""templates —— V4.0 场景模板层（阶段6）。

职责（docs/07 §2.1）
--------------------
``templates → components → core``：模板**只做参数到 Schema 的装配**，
不重复实现 components，也不直接调渲染。

五类场景模板
------------
| 键 | 模块 | 形态 | 对标样本 |
|---|---|---|---|
| ``capability_cards`` | ``capability_cards`` | 标题 + 卡片网格 | G01-2 |
| ``process_linear`` | ``process_flow.build_linear`` | 横向流程 + 箭头 | 常见流程页 |
| ``process_wheel`` | ``process_flow.build_wheel`` | 中心圆环 + 卫星 | G04 |
| ``data_dashboard`` | ``data_dashboard`` | 指标卡 + 柱图 | G02 |
| ``table_compare`` | ``table_compare`` | 原生表格 | G03 |
| ``dense_text`` | ``dense_text`` | 分级正文 | 方案说明页 |

⚠️ 「五类」的范围
------------------
docs/07 §2.1 只举例「培训方案页 / 能力卡片页 / 流程页等」，
docs/08 阶段6 写「五类场景模板」但**未枚举**。
上表是 **M4 按 Golden Set 实际形态提的方案，待老板确认**。

用法
----
::

    from templates import TEMPLATE_REGISTRY, render_template
    schema = render_template("capability_cards", title="…", cards=[…])
"""

from __future__ import annotations

from . import _common
from . import capability_cards
from . import data_dashboard
from . import dense_text
from . import process_flow
from . import table_compare

TEMPLATE_REGISTRY = {
    "capability_cards": capability_cards.build,
    "process_linear": process_flow.build_linear,
    "process_wheel": process_flow.build_wheel,
    "data_dashboard": data_dashboard.build,
    "table_compare": table_compare.build,
    "dense_text": dense_text.build,
}


def render_template(name, **kwargs):
    """按名字调用模板，返回 PageSchema。

    Args:
        name: 模板键（见 ``TEMPLATE_REGISTRY``）
        **kwargs: 模板参数

    Returns:
        PageSchema

    Raises:
        KeyError: 未知模板名
    """
    if name not in TEMPLATE_REGISTRY:
        raise KeyError(
            "未知模板 %r。可用：%s"
            % (name, "、".join(sorted(TEMPLATE_REGISTRY))))
    return TEMPLATE_REGISTRY[name](**kwargs)


__all__ = [
    "TEMPLATE_REGISTRY", "render_template",
    "_common", "capability_cards", "data_dashboard",
    "dense_text", "process_flow", "table_compare",
]
