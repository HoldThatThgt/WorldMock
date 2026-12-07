"""@brief 把个人助手活动快照投影为人物可见的 details.assistant 与记忆全文核验卡片行。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from worldmock.configuration.inputs.environment import EnvironmentInputs
from worldmock.foundation.time.readable import compact_money_phrase
from worldmock.simulation_engine.observation.layers.search_projection import public_goods_row, public_place_row

#: 个人助手活动被取消或截断未生成答案时的公开状态文字。
ASSISTANT_UNFINISHED = "没有答完"


def assistant_details(snapshot: Mapping[str, Any], inputs: EnvironmentInputs) -> dict[str, Any]:
    """@brief 把个人助手活动快照投影成符合 PROGRESS_LAYER_SCHEMA 的完成态或未答完对象。"""
    data = snapshot["data"]
    app_name = inputs.catalog.apps[data["app_id"]].name
    if snapshot["status"] != "completed" or "answer" not in data:
        return {"app": app_name, "state": ASSISTANT_UNFINISHED}
    answer = data["answer"]
    goods_rows = [public_goods_row(row) for row in answer.get("goods_rows", ())]
    place_rows = [public_place_row(row) for row in answer.get("place_rows", ())]
    return {
        "app": app_name,
        "thread_turn": int(data["thread_turn"]),
        "new_chat": bool(data["new_chat"]),
        "reply": str(answer["reply"]),
        "goods_rows": goods_rows,
        "place_rows": place_rows,
    }


def format_card_lines(goods_rows: Sequence[Mapping[str, Any]], place_rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """@brief 将商品与地点 Fact Guard 行格式化为供当时查到与当时咨询共用的紧凑摘要行列表。"""
    lines: list[str] = []
    for row in goods_rows:
        summary = f"（{row['summary']}）" if row.get("summary") else ""
        price = row.get("price", compact_money_phrase(row["price_fen"]))
        unavail = "" if row.get("available", True) else "，当时不可买"
        lines.append(f"{row['name']}{summary} {price}{unavail}")
    for row in place_rows:
        hours = row.get("today_hours", "")
        joined = "、".join(hours) if isinstance(hours, list) else str(hours)
        lines.append(f"{row['name']}（{row['kind']}，{joined}）")
    return lines
