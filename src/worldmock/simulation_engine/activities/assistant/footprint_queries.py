"""@brief 个人助手子会话对客观数字足迹的只读统计、脱敏投影与时间倒序分页查询。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from worldmock.exchange_engine.definitions.types import GOODS_CATEGORY_LABELS
from worldmock.foundation.time.readable import (
    duration_phrase,
    iso_time,
    local_date,
    money_phrase,
    portion_phrase,
)
from worldmock.recording_engine.events.models import Event
from worldmock.recording_engine.export.export import reconstruct_activities
from worldmock.recording_engine.projections.activities.app_usage import project_app_usage
from worldmock.recording_engine.projections.activities.location_stays import project_location_stays
from worldmock.recording_engine.projections.commerce.purchases import project_purchase_facts
from worldmock.simulation_engine.world.context import EngineContext
from worldmock.state.interaction.assistant_requests import QueryFootprintsRequest
from worldmock.state.observation.labels import ACTIVITY_KIND_LABELS
from worldmock.state.world.kinds import ROUTE_NAMES


def query_footprints(
    context: EngineContext,
    agent_id: int,
    cutoff_seq: int,
    now: int,
    request: QueryFootprintsRequest,
) -> dict[str, Any]:
    """@brief 按截止事件序号、本地日期区间与关键词只读统计并分页返回指定领域的脱敏数字足迹。"""
    events = list(context.store.iter_events(cutoff_seq)) if cutoff_seq > 0 else []
    if request.domain == "purchases":
        summary, items = _purchase_footprints(context, events, agent_id, request)
    elif request.domain == "stays":
        summary, items = _stay_footprints(context, events, agent_id, now, request)
    elif request.domain == "app_usage":
        summary, items = _app_usage_footprints(context, events, agent_id, request)
    else:
        summary, items = _activity_footprints(context, events, agent_id, request)
    page = items[request.offset:request.offset + request.limit]
    return {
        "domain": request.domain,
        "total": len(items),
        "offset": request.offset,
        "limit": request.limit,
        "has_more": request.offset + len(page) < len(items),
        "summary": summary,
        "items": page,
    }


def _in_date_window(epoch: int, timezone_name: str, request: QueryFootprintsRequest) -> bool:
    """@brief 判定事件时间戳落在场景本地时区的可选起止日期闭区间之内。"""
    day = local_date(epoch, timezone_name)
    if request.start_date is not None and day < request.start_date:
        return False
    if request.end_date is not None and day > request.end_date:
        return False
    return True


def _matches_keyword(texts: Sequence[str | None], keyword: str | None) -> bool:
    """@brief 关键词为空时恒通过，否则检查任一公开文本包含忽略大小写的关键词子串。"""
    if keyword is None:
        return True
    needle = keyword.casefold()
    return any(text is not None and needle in text.casefold() for text in texts)


def _money_groups(pairs: Sequence[tuple[str, int]]) -> dict[str, dict[str, Any]]:
    """@brief 汇总各分组的订单笔数与可读消费金额。"""
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for key, fen in pairs:
        counts[key][0] += 1
        counts[key][1] += fen
    return {key: {"orders": vals[0], "spent": money_phrase(vals[1])} for key, vals in counts.items()}


def _purchase_footprints(
    context: EngineContext,
    events: Sequence[Event],
    agent_id: int,
    request: QueryFootprintsRequest,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """@brief 投影本人消费账单明细与渠道、店铺、品类汇总，剥离订单号与支付应用标识。"""
    catalog, tz = context.catalog, context.config.timezone
    facts = project_purchase_facts([ev.model_dump(mode="json") for ev in events])
    receipts = {row["order_id"]: row for row in facts if row["fact_kind"] == "receipt" and row["agent_id"] == agent_id}
    matched: list[tuple[tuple[int, int], int, tuple[str, str | None, str], dict[str, Any]]] = []
    for idx, row in enumerate(facts):
        if row["fact_kind"] != "purchase" or row["agent_id"] != agent_id:
            continue
        if not _in_date_window(row["created_at"], tz, request):
            continue
        item, labels = _build_purchase_item(catalog, tz, row, receipts.get(row["order_id"]))
        if _matches_keyword((item["product"], *labels, item["fulfillment"]), request.keyword):
            matched.append(((-row["created_at"], -idx), row["total_price_fen"], labels, item))
    matched.sort(key=lambda entry: entry[0])
    total_fen = sum(entry[1] for entry in matched)
    summary = {
        "total_orders": len(matched),
        "total_spent": money_phrase(total_fen),
        "by_channel": _money_groups([(entry[2][0], entry[1]) for entry in matched]),
        "by_store": _money_groups([(entry[2][1], entry[1]) for entry in matched if entry[2][1] is not None]),
        "by_category": _money_groups([(entry[2][2], entry[1]) for entry in matched]),
    }
    return summary, [entry[3] for entry in matched]


def _build_purchase_item(
    catalog: Any,
    tz: str,
    row: dict[str, Any],
    receipt: dict[str, Any] | None,
) -> tuple[dict[str, Any], tuple[str, str | None, str]]:
    """@brief 构造单笔消费的公开行字典及分组标签元组。"""
    channel = "到店" if row["app_id"] is None else catalog.apps[row["app_id"]].name
    store = None if row["store_id"] is None else catalog.locations[row["store_id"]].display_name
    cat_label = GOODS_CATEGORY_LABELS.get(row["category"], row["category"])
    item = {
        "purchased_at": iso_time(row["created_at"], tz),
        "product": catalog.goods[row["goods_id"]].name,
        "category": cat_label,
        "quantity": portion_phrase(row["quantity"]),
        "unit_price": money_phrase(row["unit_price_fen"]),
        "delivery_fee": money_phrase(row["delivery_fee_fen"]),
        "total_price": money_phrase(row["total_price_fen"]),
        "channel": channel,
        "store": store,
        "fulfillment": ROUTE_NAMES.get(row["fulfillment"], row["fulfillment"]),
        "received_at": None if receipt is None else iso_time(receipt["received_at"], tz),
        "quality": None if receipt is None else receipt.get("quality"),
    }
    return item, (channel, store, cat_label)


def _stay_footprints(
    context: EngineContext,
    events: Sequence[Event],
    agent_id: int,
    now: int,
    request: QueryFootprintsRequest,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """@brief 投影本人地点停留记录与累计停留时长统计，剥离会话与内部地点标识。"""
    catalog, tz = context.catalog, context.config.timezone
    stays = project_location_stays([ev.model_dump(mode="json") for ev in events])
    matched: list[tuple[tuple[int, int], str, int, dict[str, Any]]] = []
    for idx, row in enumerate(stays):
        if row["agent_id"] != agent_id or not _in_date_window(row["entered_at"], tz, request):
            continue
        loc = catalog.locations[row["location_id"]]
        if not _matches_keyword((loc.display_name, loc.kind), request.keyword):
            continue
        ongoing = row["left_at"] is None
        sec = max(0, (now if ongoing else row["left_at"]) - row["entered_at"])
        item = {
            "location": loc.display_name,
            "kind": loc.kind,
            "entered_at": iso_time(row["entered_at"], tz),
            "left_at": None if ongoing else iso_time(row["left_at"], tz),
            "duration": duration_phrase(sec),
            "ongoing": ongoing,
        }
        matched.append(((-row["entered_at"], -idx), loc.display_name, sec, item))
    matched.sort(key=lambda entry: entry[0])
    by_loc: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for _, name, sec, _ in matched:
        by_loc[name][0] += 1
        by_loc[name][1] += sec
    summary = {
        "total_stays": len(matched),
        "total_duration": duration_phrase(sum(entry[2] for entry in matched)),
        "by_location": {k: {"stays": v[0], "duration": duration_phrase(v[1])} for k, v in by_loc.items()},
    }
    return summary, [entry[3] for entry in matched]


def _app_usage_footprints(
    context: EngineContext,
    events: Sequence[Event],
    agent_id: int,
    request: QueryFootprintsRequest,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """@brief 投影本人应用屏幕使用区间与消费内容标题，剥离活动、推送与内容内部标识。"""
    catalog, tz = context.catalog, context.config.timezone
    facts = project_app_usage([ev.model_dump(mode="json") for ev in events])
    titles_map = _consumed_titles_by_use(catalog, facts, agent_id)
    matched: list[tuple[tuple[int, int], str, int, int, dict[str, Any]]] = []
    for idx, row in enumerate(facts):
        if row["fact_kind"] != "app_use" or row["agent_id"] != agent_id:
            continue
        if row["app_id"] is None or not row["segments"]:
            continue
        segs = row["segments"]
        started_at, ended_at = segs[0]["started_at"], segs[-1]["ended_at"]
        if not _in_date_window(started_at, tz, request):
            continue
        app_name = catalog.apps[row["app_id"]].name
        titles = titles_map.get((row["activity_id"], row["app_id"]), [])
        if not _matches_keyword((app_name, *titles), request.keyword):
            continue
        sec = sum(seg["ended_at"] - seg["started_at"] for seg in segs)
        item = {
            "app": app_name,
            "started_at": iso_time(started_at, tz),
            "ended_at": iso_time(ended_at, tz),
            "duration": duration_phrase(sec),
            "status": row["status"],
            "consumed_titles": list(titles),
        }
        matched.append(((-started_at, -idx), app_name, sec, len(segs), item))
    matched.sort(key=lambda entry: entry[0])
    return _app_usage_summary(matched), [entry[4] for entry in matched]


def _consumed_titles_by_use(
    catalog: Any,
    facts: Sequence[dict[str, Any]],
    agent_id: int,
) -> dict[tuple[str | None, str], list[str]]:
    """@brief 按活动与应用键归并已推进或已完成的内容标题列表并保持首次出现次序。"""
    mapping: dict[tuple[str | None, str], list[str]] = defaultdict(list)
    for row in facts:
        if row["fact_kind"] != "content_consumed" or row["agent_id"] != agent_id or row["app_id"] is None:
            continue
        if row["position_after"] <= row["position_before"] and not row["completed"]:
            continue
        title = catalog.contents[row["content_id"]].title
        bucket = mapping[(row["activity_id"], row["app_id"])]
        if title not in bucket:
            bucket.append(title)
    return mapping


def _app_usage_summary(
    matched: Sequence[tuple[tuple[int, int], str, int, int, dict[str, Any]]],
) -> dict[str, Any]:
    """@brief 汇总屏幕总秒数与各应用累计时长、分段次数及已看内容标题。"""
    by_app: dict[str, dict[str, Any]] = {}
    total_sec = 0
    for _, app_name, sec, seg_count, item in matched:
        total_sec += sec
        entry = by_app.setdefault(app_name, {"sec": 0, "sessions": 0, "titles": []})
        entry["sec"] += sec
        entry["sessions"] += seg_count
        for title in item["consumed_titles"]:
            if title not in entry["titles"]:
                entry["titles"].append(title)
    formatted = {
        name: {"duration": duration_phrase(val["sec"]), "sessions": val["sessions"], "consumed_titles": val["titles"]}
        for name, val in by_app.items()
    }
    return {
        "total_screen_seconds": total_sec,
        "total_screen_duration": duration_phrase(total_sec),
        "by_app": formatted,
    }


def _activity_footprints(
    context: EngineContext,
    events: Sequence[Event],
    agent_id: int,
    request: QueryFootprintsRequest,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """@brief 投影本人历史与进行中活动的脱敏记录，剥离活动标识、睡过头暗骰与回调隐藏值。"""
    catalog, tz = context.catalog, context.config.timezone
    agent_events = [ev for ev in events if ev.agent_id == agent_id]
    rows = reconstruct_activities(agent_events) if agent_events else []
    matched: list[tuple[tuple[int, int], str, int, dict[str, Any]]] = []
    for idx, row in enumerate(rows):
        if not _in_date_window(row["started_at"], tz, request):
            continue
        kind_label = ACTIVITY_KIND_LABELS.get(row["activity_type"], row["activity_type"])
        origin = catalog.locations[row["location_id"]].display_name
        dest_id = row.get("destination_id")
        place = origin if dest_id is None else f"{origin} -> {catalog.locations[dest_id].display_name}"
        if not _matches_keyword((row["name"], kind_label, place), request.keyword):
            continue
        sec = int(row["elapsed_seconds"])
        item = {
            "name": row["name"],
            "kind": kind_label,
            "place": place,
            "started_at": iso_time(row["started_at"], tz),
            "ended_at": None if row.get("ended_at") is None else iso_time(row["ended_at"], tz),
            "duration": duration_phrase(sec),
            "status": row["status"],
        }
        matched.append(((-row["started_at"], -idx), kind_label, sec, item))
    matched.sort(key=lambda entry: entry[0])
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for _, kind_label, sec, _ in matched:
        by_kind[kind_label][0] += 1
        by_kind[kind_label][1] += sec
    summary = {
        "total_activities": len(matched),
        "by_kind": {k: {"count": v[0], "duration": duration_phrase(v[1])} for k, v in by_kind.items()},
    }
    return summary, [entry[3] for entry in matched]
