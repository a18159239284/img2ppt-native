# -*- coding: utf-8 -*-
"""templates/capability_cards —— 场景模板 ①：能力卡片页。

形态
----
标题 + N 张卡片网格（每张：底板 + 可选图标 + 小标题 + 正文）。
中文培训 PPT 最高频的形态之一（对标 G01-2「五位一体能力体系」）。

用法
----
::

    from templates import capability_cards as tpl
    schema = tpl.build(
        title="商企客户经理六大关键能力",
        subtitle="从经验型走向方法型",
        cards=[
            {"title": "资源盘点及市场洞察", "body": "建立客户台账，月度更新"},
            {"title": "客户拜访及客情深耕", "body": "拜访规范率 ≥85%"},
            ...
        ],
        cols=3,
    )
    # 然后走统一入口：python build.py --schema page.json --out out.pptx
"""

from __future__ import annotations

from schemas import model as M
from . import _common as C


def build(title, cards, subtitle=None, cols=3, page_id="capability_cards",
          src_size=(1920, 1080), icon_dir=None):
    """生成能力卡片页 Schema。

    Args:
        title: 页面标题
        cards: 卡片列表，每项 dict：
            ``{"title": str, "body": str, "icon": str(可选), "accent": bool}``
        subtitle: 副标题（可选）
        cols: 列数（默认 3）
        page_id: 页面 id
        src_size: 源图尺寸
        icon_dir: 图标目录（cards[i]["icon"] 为相对名时拼上）

    Returns:
        PageSchema

    Raises:
        ValueError: cards 为空 / cols < 1
    """
    if not cards:
        raise ValueError("cards 不能为空")
    if cols < 1:
        raise ValueError("cols 必须 >= 1，实际 %r" % cols)

    s = C.new_schema(page_id, src_size)
    C.add_title(s, title, subtitle)

    rows = (len(cards) + cols - 1) // cols
    box = C.body_box(s)
    cells = C.grid_cells(box, cols, rows, gap_in=0.22)

    for i, card in enumerate(cards):
        cell = cells[i]
        icon = card.get("icon")
        if icon and icon_dir:
            import os
            icon = os.path.join(icon_dir, icon)
        C.add_card(
            s, "card%d" % (i + 1), cell,
            title=card.get("title"),
            body=card.get("body"),
            icon_path=icon,
            accent=bool(card.get("accent")))

    return s


__all__ = ["build"]
