"""@brief 商品品类的完整计数与例名、可写进 prefer 的下单 app 全名，以及可选个人助手应用会话状态。"""

from collections import defaultdict

from worldmock.exchange_engine.definitions.types import GOODS_CATEGORY_LABELS
from worldmock.simulation_engine.commerce.purchase.order_apps import order_app_ids
from worldmock.simulation_engine.observation.targets.discovery import product_bindings

MAX_EXAMPLES = 3


def callable_index(context) -> dict:
    """@brief 统计当前所在城市门店商品、线上 app 货架摘要与下单 app；启用个人助手时附带各应用会话轮数状态。"""
    groups = defaultdict(list)
    for row in product_bindings(context):
        category = GOODS_CATEGORY_LABELS[context.catalog.goods[row["goods_id"]].category]
        groups[category].append(row["object"])
    rows = [{"category": category, "count": f"{len(names)} 个", "examples": sorted(names)[:MAX_EXAMPLES]}
            for category, names in sorted(groups.items())]
    index = {
        "goods": rows,
        "online_goods": _online_goods_rows(context.catalog),
        "prefer_apps": [context.catalog.apps[key].name for key in order_app_ids(context.catalog)],
    }
    if not context.catalog.assistant_app_ids:
        return index
    index["assistant_apps"] = [_assistant_app_row(context, key) for key in context.catalog.assistant_app_ids]
    return index


def _online_goods_rows(catalog) -> list[dict]:
    """@brief 按 app_id 升序汇总直接绑定线上商品的内容 app 货架计数、中文品类与例名。"""
    rows = []
    for app_id in sorted(catalog.apps):
        goods_ids = catalog.goods_by_app[app_id]
        if not goods_ids:
            continue
        items = [catalog.goods[gid] for gid in goods_ids]
        rows.append({
            "app": catalog.apps[app_id].name,
            "count": f"{len(items)} 个",
            "categories": sorted({GOODS_CATEGORY_LABELS[item.category] for item in items}),
            "examples": sorted(item.name for item in items)[:MAX_EXAMPLES],
        })
    return rows


def _assistant_app_row(context, app_id: str) -> dict[str, str]:
    """@brief 生成单个已安装个人助手应用的显示名与当前多轮对话状态摘要。"""
    thread = context.agent.assistant_threads.get(app_id)
    session = f"已聊 {thread.turn_count} 轮" if thread is not None and thread.turn_count > 0 else "未开启对话"
    return {"app": context.catalog.apps[app_id].name, "session": session}
