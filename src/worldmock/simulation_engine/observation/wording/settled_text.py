"""@brief 本人可见真实购买、送达、收货、内容消费与活动终局的确定性句子。"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any

from worldmock.exchange_engine.definitions.types import FOOD_GOODS_CATEGORIES
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.projections.presentation.display_wording import (
    activity_phrase,
    display_names,
    title_list,
)
from worldmock.recording_engine.events.models import Event
from worldmock.simulation_engine.activities.lifecycle import activity_control
from worldmock.recording_engine.projections.commerce.action_orders import placed_orders
from worldmock.state.observation.labels import CRAVING_TAILS, PALATE_TAILS, palate_words
from worldmock.state.world.kinds import ActivityKind
from worldmock.state.world.activity import ActivityState, KitUse
from worldmock.foundation.time.readable import (
    clock_phrase,
    duration_phrase,
    iso_time,
    money_phrase,
    month_day_phrase,
    portion_phrase,
)
from worldmock.simulation_engine.observation.targets.tool_layer import LayerContext
from worldmock.resource_engine.catalog.travel_methods import travel_method

#: 成功的结果状态：只有这些结果写 settled 句。
SETTLED_STATUSES = frozenset({"completed", "in_progress"})
#: 活动的暂停区间：活动身份 → [(暂停时刻, 恢复时刻)]（只含已恢复的区间）。
PauseIntervals = Mapping[str, Sequence[tuple[int, int]]]
#: 活动的终态（快照 status 的取值）。
_ENDED_STATUSES = frozenset({"completed", "cancelled", "failed", "truncated"})


@dataclass(frozen=True, slots=True)
class ActivityFacts:
    """@brief 结束活动的句子所需的事实：已恢复的暂停区间、各活动的结束事件（带其终态快照的最早事件）与内容 app 的
    部分消费。"""

    pauses: PauseIntervals
    endings: Mapping[str, Event]
    #: 本活动当前尚未看完但确有正向消费的内容，完全由活动进度事件派生。
    app_progress: Mapping[str, str]


def record_lines(context: LayerContext, record: dict, sources: list[Event]) -> list[str]:
    """@brief 一条进度层记录的 settled 句（没有可写的事实时为 []）；结束活动的句子按结束提交另写（ending_lines）。

    :param record: 进度层记录（occurred_at 为带时区 ISO）。
    :param sources: 记录的来源事件（tool_call 为 action_requested 与 action_result；派生记录为空）。
    """
    kind = record["type"]
    if kind == "tool_call":
        return _tool_lines(context, sources)
    if kind == "delivery":
        return [f"{_clock(context, record['occurred_at'])} {record['order']}：{record['message']}"]
    if kind == "receipt":
        return [f"{_clock(context, record['occurred_at'])} {receipt_phrase(record)}"]
    if kind == "craving_expired":
        return [f"{_clock(context, record['occurred_at'])} {record['message']}"]
    if kind == "errand_completed":
        return [f"{_clock(context, record['occurred_at'])} 办成「{record['errand']}」"]
    return []


def activity_sentence(context: LayerContext, activity: ActivityState, pauses: Sequence[tuple[int, int]] = (),
                      app_progress: Mapping[str, str] | None = None) -> str:
    """@brief 一项已结束活动的句子：名称、起止（含暂停区间）、终局，终局与收尾结果 details.outcome 同一结算事实；
    存着所用的食材包（activity.kit 不为空）的 interact 活动末尾接完整式食材包句。

    例：「工作：会议纪要（1月5日 09:10 起）：09:10–11:50（暂停 10:43–11:16），提前结束」。

    :param app_progress: interact 活动必填：内容 app 的部分消费（app_progress 的结果）。
    """
    now, zone = context.state.current_time, context.config.timezone
    name = context.names["activities"].get(activity.activity_id, activity.name)
    start = clock_phrase(activity.started_at, now, zone)
    end = clock_phrase(activity.ended_at or activity.last_settled_at, now, zone)
    paused = "、".join(f"{clock_phrase(begin, now, zone)}–{clock_phrase(until, now, zone)}" for begin, until in pauses)
    sentence = f"{name}：{start}–{end}{f'（暂停 {paused}）' if paused else ''}，{activity_control.ending_phrase(activity)}"
    if activity.kind == ActivityKind.INTERACT:
        if app_progress is None:
            logging.error("Action activity sentence has no authenticated progress evidence")
            raise IntegrityError("Action activity sentence has no authenticated progress evidence")
        content = _content_sentence(context, activity, app_progress.get(activity.activity_id))
        sentence += f"，{content}" if content else ""
        if activity.kit is not None:
            sentence += "，" + kit_phrase(activity.kit, context.catalog, zone, False)
    return sentence


def _content_sentence(context: LayerContext, activity: ActivityState, advanced_content_id: str | None) -> str:
    """@brief 只写真正完成的内容，用内容 app 时再写确有推进的未完内容，活动名已包含动作和应用。

    放完的各条标题（不去重）交给 title_list：多于三条时只写前三条再接「等 K 条」，K 是放完的条数。「（《某某》未完）」
    半句紧跟在截断后的列表之后，不计入 K。在地点做的事（app_id 为空）不写这半句：被结束即记为做完一轮，截断之后也
    没有提示再读它。
    """
    titles = title_list([context.catalog.contents[row["content_id"]].title for row in activity.data["played"]])
    current = context.catalog.contents[activity.data["content_id"]]
    partial = activity.data["app_id"] is not None and advanced_content_id == current.content_id
    return titles + (f"（《{current.title}》未完）" if partial else "")


def kit_phrase(kit: KitUse, catalog: Any, timezone: str, short: bool) -> str:
    """@brief 所用食材包的短语（不带前导逗号与句末标点）：完整式「用的是M月D日收到的〈商品名〉」「用的是家里原有的食材」；
    short 为真时为短式「用M月D日收到的〈商品名〉」「用家里原有的食材」。"""
    verb = "用" if short else "用的是"
    if kit.goods_id is None:
        return f"{verb}家里原有的食材"
    return f"{verb}{month_day_phrase(kit.received_at, timezone)}收到的{catalog.goods[kit.goods_id].name}"


def app_progress(events: Iterable[Event], previous: Mapping[str, str]) -> dict[str, str]:
    """@brief 从认证的本活动消费区间派生当前部分消费；完成时清除，自动抽出的下一项不算消费。"""
    progress = dict(previous)
    for event in events:
        if (event.event_type != "activity_progress" or event.source_kind != "environment"
                or event.visibility != "agent" or event.data["activity"]["kind"] != "interact"
                or "content" not in event.data):
            continue
        content = event.data["content"]
        if content["completed"]:
            progress.pop(event.activity_id, None)
        elif content["position_after_seconds"] > content["position_before_seconds"]:
            progress[event.activity_id] = content["content_id"]
    return progress


def meal_palates(events: Iterable[Event],
                 previous: Mapping[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """@brief 从本人 activity_progress 读做完供餐的事时登记的胃口结论：活动身份 → 结论序列（按完成先后，不含空结论）；
    分批读与一次读完结果相同。"""
    meals = dict(previous)
    for event in events:
        if event.event_type != "activity_progress" or "content" not in event.data:
            continue
        effects = event.data["content"]["completion_effects"]
        if effects is not None and effects["palate"] is not None:
            meals[event.activity_id] = (*meals.get(event.activity_id, ()), effects["palate"]["verdict"])
    return meals


def purchase_sentence(context: LayerContext, order: dict[str, Any]) -> str:
    """@brief 实际付款后的购买只写商品、份数、价款与冻结的预计送达。"""
    now, zone = context.state.current_time, context.config.timezone
    product = context.catalog.goods[order["goods_id"]].name
    sentence = (f"{clock_phrase(order['paid_at'], now, zone)} 买了{product} "
                f"{portion_phrase(order['quantity'])}，付 {money_phrase(order['total_price_fen'])}")
    if order["fulfillment"] in {"delivery", "station_pickup"}:
        place = context.catalog.locations[order["destination_id"]].display_name
        sentence += f"，预计 {clock_phrase(order['expected_at'], now, zone)} 送到{place}"
    return sentence






def receipt_fields(catalog: Any, data: Mapping[str, Any]) -> dict[str, str]:
    """@brief 以已收货记录与冻结目录给出这一份实际卖出的商铺、商品与品质。"""
    return {"store": catalog.locations[data["store_id"]].display_name,
            "product": catalog.goods[data["goods_id"]].name, "quality": data["quality"]}


def receipt_palate(data: Mapping[str, Any]) -> dict[str, str]:
    """@brief 一条收货事件的胃口半句：食品、零食、饮料的收货结论不为空时为 {"palate": 半句}（饮料把「吃」换成「喝」），
    其余为空字典；读的是收货事件上登记的结论，不读口味表。"""
    if data["category"] not in FOOD_GOODS_CATEGORIES or data["palate"] is None:
        return {}
    return {"palate": palate_words(PALATE_TAILS[data["palate"]["verdict"]], data["category"])}


def receipt_craving(data: Mapping[str, Any]) -> dict[str, str]:
    """@brief 一条收货事件的圆梦执念半句：商品类收货结论不为空时为 {"craving": 半句}，其余为空字典。"""
    craving = data.get("craving")
    if data["category"] in FOOD_GOODS_CATEGORIES or craving is None:
        return {}
    return {"craving": CRAVING_TAILS[craving["verdict"]]}


def craving_expired_message(product: str) -> str:
    """@brief 错过限时商品售卖截止窗口的统一中文遗憾短句。"""
    return f"错过了{product}的购买窗口，心里有些遗憾"


def receipt_phrase(fields: Mapping[str, str]) -> str:
    """@brief 从同一份公开收货事实生成核验文字：带品质时接胃口或圆梦半句，无品质时写收到与圆梦半句。"""
    if "quality" not in fields:
        return f"收到{fields['product']}：{fields['craving']}"
    extra = fields.get("palate") or fields.get("craving")
    tail = f"，{extra}" if extra else ""
    return f"{fields['store']} · {fields['product']}：这份品质{fields['quality']}{tail}"


def experience_sentence(context: LayerContext, fact: dict[str, Any]) -> str:
    """@brief 已核验经历只写实际到达、本人收货或内容消费；到达句用所走出行方式的名称。

    内容经历句的写法与一天时间线相同（docs/design/05-recording-engine.md「显示写法与检查工具」）：名称取引擎内存里的
    目录，交给写法的快照只有种类、这项活动的地点和经历的 app，内容只有经历的这一条。
    """
    now, zone = context.state.current_time, context.config.timezone
    if fact["kind"] == "arrived":
        travel = context.state.activities[fact["activity_id"]]
        mode = travel_method(context.catalog, travel.travel_method_id).name
        place = context.catalog.locations[fact["location_id"]].display_name
        denied = "，但没能进去" if fact["access_status"] == "denied" else ""
        return f"{clock_phrase(fact['occurred_at'], now, zone)} {mode}到了{place}{denied}"
    if fact["kind"] == "received":
        if "quality" in fact:
            detail = receipt_phrase(receipt_fields(context.catalog, fact))
            return f"{clock_phrase(fact['occurred_at'], now, zone)} {detail}"
        goods = context.catalog.goods[fact["goods_id"]]
        return f"{clock_phrase(fact['occurred_at'], now, zone)} 收到{goods.name} {portion_phrase(fact['quantity'])}"
    if fact["kind"] != "played":
        logging.error("Unsupported verified experience kind")
        raise IntegrityError("Unsupported verified experience kind")
    span = f"{clock_phrase(fact['interval_start'], now, zone)}–{clock_phrase(fact['interval_end'], now, zone)}"
    catalog = context.catalog
    names = display_names(catalog.apps.values(), catalog.contents.values(), catalog.locations.values(),
                          catalog.goods.values(), catalog.travel_methods.values())
    snapshot = {"kind": "interact", "location_id": context.state.activities[fact["activity_id"]].location_id,
                "data": {"app_id": fact["app_id"]}}
    return f"{span} {activity_phrase(names, snapshot, [fact['content_id']], {})}"


def activity_endings(events: Iterable[Event]) -> dict[str, Event]:
    """@brief 本人活动的结束事件：带该活动终态快照（status 为 completed、cancelled、failed 或 truncated）的最早事件；
    activity_progress、生命周期与截断 environment_event 带 data.activity，终态 action_result 另可带 data.data.activities。"""
    endings: dict[str, Event] = {}
    for event in events:
        payload = event.data.get("data")
        rows = payload.get("activities", []) if isinstance(payload, dict) else []
        nested = payload.get("activity") if isinstance(payload, dict) else None
        for snapshot in (event.data.get("activity"), nested, *rows):
            if not isinstance(snapshot, dict) or snapshot.get("status") not in _ENDED_STATUSES:
                continue
            known = endings.get(snapshot["activity_id"])
            if known is None or event.event_seq < known.event_seq:
                endings[snapshot["activity_id"]] = event
    return endings


def ending_lines(context: LayerContext, facts: ActivityFacts,
                 keep: Callable[[Event], bool]) -> list[tuple[Event, str]]:
    """@brief 结束事件满足 keep 的本人活动各一句（activity_sentence，起止含已恢复的暂停区间，带活动里存着的所用食材包），
    按结束事件的序号排列。"""
    rows = [(event, activity_sentence(context, context.state.activities[activity_id],
                                      facts.pauses.get(activity_id, ()), facts.app_progress))
            for activity_id, event in facts.endings.items() if keep(event)]
    return sorted(rows, key=lambda row: row[0].event_seq)


def pause_intervals(events: Iterable[Event]) -> dict[str, list[tuple[int, int]]]:
    """@brief 本人 environment_event 中的暂停与恢复（activity_paused、activity_resumed）配成已恢复的暂停区间。"""
    opened: dict[str, int] = {}
    intervals: dict[str, list[tuple[int, int]]] = {}
    for event in events:
        kind, activity_id = event.data.get("kind"), event.data.get("activity_id")
        if kind == "activity_paused":
            opened[activity_id] = event.occurred_at
        elif kind == "activity_resumed" and activity_id in opened:
            intervals.setdefault(activity_id, []).append((opened.pop(activity_id), event.occurred_at))
    return intervals


def tool_record(context: LayerContext, request: Event) -> dict:
    """@brief 由 action_requested 事件得到 record_lines 所读的 tool_call 记录字段（发生时刻、工具与参数原文）。"""
    return {"occurred_at": iso_time(request.occurred_at, context.config.timezone), "type": "tool_call",
            "tool": request.data["tool_name"], "arguments": request.data["request"]}


def _tool_lines(context: LayerContext, sources: list[Event]) -> list[str]:
    """@brief 实际付款后写购买事实；其余结果（收尾、被拒的请求）不写事实句。"""
    result = next((event.data for event in reversed(sources) if event.event_type == "action_result"), None)
    if result is None or result["status"] not in SETTLED_STATUSES:
        return []
    payload = result.get("data") or {}
    return [purchase_sentence(context, order) for order in placed_orders(payload) if order.get("paid_at") is not None]


def _clock(context: LayerContext, moment: str) -> str:
    """@brief 记录时刻（带时区 ISO）写成短语里的钟点。"""
    epoch = int(datetime.fromisoformat(moment).timestamp())
    return clock_phrase(epoch, context.state.current_time, context.config.timezone)
