"""@brief 开始组的槽位占用、睡眠约束、对象条件与余额核验；工具层的单行可用性与受理共用同一套判定。"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.foundation.errors import BusinessRuleError
from worldmock.simulation_engine.activities.lifecycle import activity_control
from worldmock.simulation_engine.activities.content import location_activities
from worldmock.state.interaction.actions import ASSISTANT_TOOL, START_TOOLS
from worldmock.exchange_engine.conditions.activity_rules import activity_slot
from worldmock.simulation_engine.commerce.purchase.basket import quoted_basket
from worldmock.simulation_engine.observation.wording.content_prerequisite import (
    app_prerequisite_refusal,
    location_prerequisite_refusal,
    time_phrase,
)
from worldmock.simulation_engine.observation.wording.guidance import (
    Refusal,
    default_reason,
    refusal_for_code,
    refusal_from_error,
)
from worldmock.state.world.kinds import ActivityKind, ActivityStatus, FulfillmentKind
from worldmock.state.world.activity import ActivityState
from worldmock.state.world.world import WorldState
from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
from worldmock.simulation_engine.activities.travel.travel import Trip, plan_trip
from worldmock.simulation_engine.body.sleep import (
    AWAKE_NAP_MAX_MINUTES,
    biological_night_onset_clock,
    in_biological_night,
    long_sleep_allowed,
    sleepiness,
)
from worldmock.simulation_engine.observation.layers.projection import hour_of_day
from worldmock.resource_engine.catalog.travel_methods import travel_method, travel_methods
from worldmock.simulation_engine.scheduling.clock.weather import trip_weather_factor

_LOGGER = logging.getLogger(__name__)
_SLEEP_SLOT_REASON = "Sleep requires the second activity slot to be empty."


@dataclass(frozen=True, slots=True)
class Context:
    """@brief 准入直接读取唯一世界与环境输入，不装配旧场景层。"""

    #: 当前世界。
    state: WorldState
    #: 唯一人物身份。
    agent_id: int
    #: 本人在 state 里的未了活动；槽位、睡着与待收尾的判定只读它。
    open_activities: tuple[ActivityState, ...]
    #: 完整地点显示名。
    place_names: Mapping[str, str]
    #: 本轮活动显示名。
    activity_names: Mapping[str, str] = field(default_factory=dict)
    #: 完整环境输入：冻结目录、运行配置与本人住处。
    inputs: Any = None


@dataclass(frozen=True, slots=True)
class Call:
    """@brief 一条名称已解析的开始调用。"""

    #: 开始工具名。
    tool: str
    #: 调用所写的动作。
    action: str
    #: 解析出的绑定行，各带 selected_action：主工具一行，副工具每个名称一行。
    rows: tuple[Mapping[str, Any], ...] = ()
    #: 这条购买或搜索调用从 prefer 认出的意向 app 身份；其余为 None。
    prefer: str | None = None

    @property
    def slot(self) -> str:
        """@brief 这条调用要占的槽位，由动作与所用内容 app 唯一给出。"""
        if self.action == "search":
            return activity_slot("search", None)
        if self.action == "assistant":
            return activity_slot("assistant", None)
        first = self.rows[0]
        return activity_slot(self.action, first["object_id"] if first["kind"] == "app" else None)

    @property
    def goods_ids(self) -> tuple[str, ...]:
        """@brief 购买调用按所写次序的商品身份，同一商品写几次就出现几次。"""
        return tuple(row["object_id"] for row in self.rows)


@dataclass(frozen=True, slots=True)
class Blocked:
    """@brief 整组第一条不成立的核验与负责的调用。"""

    #: 拒绝的码、原因、下一步、改法与未满足条件。
    refusal: Refusal
    #: 负责的开始工具名：业务明细落在这些调用上。
    tools: tuple[str, ...]


def present_location(state: WorldState, agent_id: int) -> str | None:
    """@brief 路上不视为停留在起点或终点。"""
    session = current_session(state, agent_id)
    return session.location_id if session is not None and session.kind == "stay" else None


def group_refusal(context: Context, calls: Sequence[Call]) -> Blocked | None:
    """@brief 整组按固定次序核验同槽位占用、睡眠约束、主调用、副调用、搜索或助手条件及余额；全部成立时为 None。"""
    main = next((call for call in calls if call.tool == START_TOOLS[0]), None)
    side = next((call for call in calls if call.tool == START_TOOLS[1]), None)
    search = next((call for call in calls if call.action == "search"), None)
    assistant = next((call for call in calls if call.action == "assistant"), None)
    slot_block = _slots_refusal(context, calls)
    if slot_block is not None:
        return slot_block
    for check in (_sleep_refusal, _main_refusal, _side_refusal, _funds_refusal):
        blocked = check(context, main, side if check is not _sleep_refusal else (side or search or assistant))
        if blocked is not None:
            return blocked
    return None if search is None else _search_blocked(context, search)


def intrinsic_refusal(context: Context, call: Call) -> Refusal | None:
    """@brief 仅核验单条开始调用自身固有条件与余额，跳过槽位占用与睡眠互斥检查。"""
    main = call if call.tool == START_TOOLS[0] else None
    side = call if call.tool == START_TOOLS[1] else None
    for check in (_main_refusal, _side_refusal, _funds_refusal):
        blocked = check(context, main, side)
        if blocked is not None:
            return blocked.refusal
    return None


def _slots_refusal(context: Context, calls: Sequence[Call]) -> Blocked | None:
    """@brief 同槽位占用：按主调用、副调用与搜索顺序核验槽位占用并点名占用者。"""
    ordered = sorted(calls, key=lambda call: START_TOOLS.index(call.tool) if call.tool in START_TOOLS else 2)
    for call in ordered:
        occupant = _occupant(context, call.slot)
        if occupant is None:
            continue
        name = _name(context, occupant)
        refusal = Refusal("RESOURCE_CONFLICT", f"The {call.slot} activity slot is occupied by {name}.",
                          f"{_release_step(context, occupant)} {name} first.", ("resource_claims",))
        return Blocked(refusal, (call.tool,))
    return None


def search_refusal(context: Context) -> Refusal | None:
    """@brief 搜索世界调用与开始组共享同一套槽位、睡眠和在场准入。"""
    blocked = group_refusal(context, (Call("search_world", "search"),))
    return None if blocked is None else blocked.refusal


def assistant_refusal(context: Context) -> Refusal | None:
    """@brief 个人助手咨询共享副槽位与睡眠互斥准入，在原地停留与出行在途均放行。"""
    blocked = group_refusal(context, (Call(ASSISTANT_TOOL, "assistant"),))
    return None if blocked is None else blocked.refusal


def planned_trip(context: Context, row: Mapping[str, Any]) -> Trip:
    """@brief 出行行按出发前地点、所选出行方式与路径途经全部城市最小天气系数形成同源行程报价。"""
    origin, destination = context.state.agents[context.agent_id].location_id, row["object_id"]
    catalog = context.inputs.catalog
    method = travel_method(catalog, row["selected_action"]["travel_method_id"])
    route = catalog.graph.shortest_route(origin, destination, method.travel_method_id, method.city_wide)
    cities = (
        (catalog.locations[origin].city_id, catalog.locations[destination].city_id)
        if route is None
        else tuple(dict.fromkeys(catalog.locations[node].city_id for node in route[1]))
    )
    factor = trip_weather_factor(catalog, context.state, *cities)
    return plan_trip(catalog.graph, origin, destination, method, factor)


def _occupant(context: Context, slot: str) -> ActivityState | None:
    """@brief 占着这个槽位的本人活动：进行中和待收尾占槽位，暂停的活动让出槽位；只看本人的未了活动，次序同世界。"""
    return next((activity for activity in context.open_activities
                 if slot in activity.resource_claims and activity_control.occupies_slot(activity)), None)


def _name(context: Context, activity: ActivityState) -> str:
    """@brief 活动的本轮可读名称，没有时取活动自身的名称。"""
    return context.activity_names.get(activity.activity_id, activity.name)


def _release_step(context: Context, occupant: ActivityState) -> str:
    """@brief 让占用者让出槽位的做法：此刻能暂停（activity_control.pausable）时写结束或暂停，否则只写结束。"""
    return "Conclude or pause" if activity_control.pausable(context.state, occupant) else "Conclude"


def _sleep_refusal(context: Context, main: Call | None, side: Call | None) -> Blocked | None:
    """@brief 睡眠约束：睡眠要求槽位 2 空着，也不能与副调用同组；睡着时不能开始槽位 2 的活动。

    槽位 2 已被占时，下一步与同槽位占用一样按占用者此刻能否暂停写：能暂停写结束或暂停，否则只写结束。
    """
    if main is not None and main.action == "sleep":
        if side is not None:
            refusal = Refusal("RESOURCE_CONFLICT", _SLEEP_SLOT_REASON, fix="Submit start_main_activity alone to sleep.")
            return Blocked(refusal, (main.tool, side.tool))
        occupant = _occupant(context, "second")
        if occupant is not None:
            step = f"{_release_step(context, occupant)} the second activity first."
            return Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_SLOT_REASON, step), (main.tool,))
    asleep = any(activity.kind == ActivityKind.SLEEP and activity.status == ActivityStatus.ACTIVE
                 for activity in context.open_activities)
    if asleep and side is not None:
        return Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_SLOT_REASON), (side.tool,))
    return None


def _main_refusal(context: Context, main: Call | None, side: Call | None) -> Blocked | None:
    """@brief 主调用的对象条件：出行、在地点做事与睡眠各按自己的次序判定。"""
    if main is None:
        return None
    if main.action == "travel":
        refusal = _travel_refusal(context, main.rows[0])
    elif main.action == "interact":
        refusal = _location_refusal(context, main.rows[0])
    else:
        refusal = _sleep_call_refusal(context, main.rows[0])
    return None if refusal is None else Blocked(refusal, (main.tool,))


def _travel_refusal(context: Context, row: Mapping[str, Any]) -> Refusal | None:
    """@brief 出行准入：先检查原地活动阻塞，再按枢纽直达、方式许可、行程耗时与限定边门禁依次核验。"""
    state = context.state
    local = next((activity for activity in state.activities.values()
                  if activity.agent_id == context.agent_id and activity.status == ActivityStatus.ACTIVE
                  and _keeps_here(state, activity)), None)
    if local is not None:
        name = _name(context, local)
        return Refusal("ACTIVITY_PRECONDITION_UNMET", f"Conclude {name} before departure.", f"Conclude {name}.",
                       ("activities_before_departure",))
    return _route_refusal(context, row)


def _route_refusal(context: Context, row: Mapping[str, Any]) -> Refusal | None:
    """@brief 按方式可达性、跨城枢纽指引、耗时上限、路径途经限定边检票时段与累计票证状态核验行程。"""
    catalog, origin = context.inputs.catalog, context.state.agents[context.agent_id].location_id
    destination = row["object_id"]
    origin_loc, dest_loc = catalog.locations[origin], catalog.locations[destination]
    edge = catalog.graph.declared_edge(origin, destination)
    method = travel_method(catalog, row["selected_action"]["travel_method_id"])
    if catalog.graph.shortest_route(origin, destination, method.travel_method_id, method.city_wide) is None:
        return _missing_route_refusal(catalog, method, (origin_loc, dest_loc), edge)
    try:
        trip = planned_trip(context, row)
    except BusinessRuleError as error:
        _LOGGER.error("Travel route was refused: %s", error)
        return refusal_from_error(error)
    return _gated_path_refusal(context, trip.path, method, dest_loc)


def _missing_route_refusal(catalog, method, endpoints, edge) -> Refusal:
    """@brief 所选方式在起终点间无有效路线时，按直连限定边、其他连续路网可达方式或跨城枢纽依次指引。"""
    origin_loc, dest_loc = endpoints
    if edge is not None and edge.travel_method_ids is not None:
        return _method_unavailable_refusal(catalog, edge, method, endpoints)
    if origin_loc.city_id != dest_loc.city_id:
        reachable = [item for item in travel_methods(catalog)
                     if catalog.graph.shortest_route(
                         origin_loc.location_id, dest_loc.location_id, item.travel_method_id, item.city_wide,
                     ) is not None]
        if method.city_wide and reachable:
            allowed = " or ".join(item.name for item in reachable)
            return Refusal(
                "ACTIVITY_PRECONDITION_UNMET",
                f"{method.name} cannot travel from {origin_loc.display_name} to {dest_loc.display_name}; "
                f"use {allowed}.",
                f"Travel using {allowed}.", ("travel_method",),
            )
        hub_id = catalog.graph.next_hub_toward(origin_loc.location_id, dest_loc.location_id)
        hub = catalog.locations[hub_id].display_name
        return Refusal("ACTIVITY_PRECONDITION_UNMET",
                       f"No direct route connects {origin_loc.display_name} to {dest_loc.display_name}.",
                       f"Travel to {hub} first.", ("travel_route",))
    return _method_unavailable_refusal(catalog, edge, method, endpoints)


def _method_unavailable_refusal(catalog, edge, method, endpoints) -> Refusal:
    """@brief 所选方式在路径或限定边上不可用时返回方式约束拒绝与可用方式指引。"""
    origin_loc, dest_loc = endpoints
    if edge is not None and edge.travel_method_ids is not None:
        allowed = " or ".join(travel_method(catalog, mid).name for mid in edge.travel_method_ids)
        return Refusal(
            "ACTIVITY_PRECONDITION_UNMET",
            f"{method.name} cannot travel from {origin_loc.display_name} to {dest_loc.display_name}; use {allowed}.",
            f"Travel using {allowed}.", ("travel_method",),
        )
    return Refusal(
        "ACTIVITY_PRECONDITION_UNMET",
        f"{method.name} cannot travel directly from {origin_loc.display_name} to {dest_loc.display_name}.",
        unmet=("travel_method",),
    )


def _gated_path_refusal(context: Context, path: Sequence[str], method, dest_loc) -> Refusal | None:
    """@brief 按路径行进顺序逐边核验途经限定边的开放时段，再按累计点数核验全部前置票证状态。"""
    catalog = context.inputs.catalog
    steps = catalog.graph.path_gated_steps(path)
    if not steps:
        return None
    moment = _local_moment(context)
    for left, right, step_edge in steps:
        if step_edge.opens is not None and not step_edge.opens.is_open(moment):
            left_name = catalog.locations[left].display_name
            right_name = catalog.locations[right].display_name
            phrase = time_phrase(step_edge.opens, moment.date())
            return Refusal("LOCATION_CLOSED", f"{method.name} from {left_name} to {right_name} is {phrase}.",
                           unmet=("opening_hours",))
    agent = context.state.agents[context.agent_id]
    needed: Counter[str] = Counter()
    for _, _, step_edge in steps:
        if step_edge.consumes_state is not None:
            needed[step_edge.consumes_state] += 1
            if agent.callback_states[step_edge.consumes_state] < needed[step_edge.consumes_state]:
                return location_activities.state_unavailable_refusal(
                    catalog, step_edge.consumes_state, f"{method.name} to {dest_loc.display_name}",
                )
    return None


def _keeps_here(state: WorldState, activity: ActivityState) -> bool:
    """@brief 这项活动要人留在原地做完：搜索，或含到店购买的购买。"""
    if activity.kind == ActivityKind.SEARCH:
        return True
    return activity.kind == ActivityKind.PURCHASE and any(
        state.deliveries[key].fulfillment == FulfillmentKind.PICKUP for key in activity.data["order_ids"])


def _local_moment(context: Context) -> datetime:
    """@brief 当前时刻换算到运行时区的本地时刻，营业时段按它判定。"""
    return datetime.fromtimestamp(context.state.current_time, ZoneInfo(context.inputs.config.timezone))


def _location_refusal(context: Context, row: Mapping[str, Any]) -> Refusal | None:
    """@brief 在地点做事按营业、取件、单元被占、未开放与内容前提的次序判定，第一条不成立的给出拒绝。

    单元被占排在未开放之前：照写一件已暂停的事得到先恢复的原因，而不是没开放。
    """
    location = context.inputs.catalog.locations[row["object_id"]]
    moment = _local_moment(context)
    if not location.is_open(moment):
        return refusal_for_code("LOCATION_CLOSED")
    ready = any(order.agent_id == context.agent_id and order.destination_id == location.location_id
                and order.status == "ready_for_pickup" for order in context.state.deliveries.values())
    if location.accepts_parcels and not ready:
        return Refusal("PARCEL_NOT_READY", default_reason("PARCEL_NOT_READY"), unmet=("parcel_ready",))
    held = location_activities.held_refusal(context.state, context.agent_id, row["selected_action"],
                                            context.activity_names)
    if held is not None:
        return held
    agent = context.state.agents[context.agent_id]
    locked = location_activities.locked_refusal(context.inputs.catalog, agent, row["selected_action"])
    if locked is not None:
        return locked
    return location_prerequisite_refusal(context.inputs.catalog, row["selected_action"], location, moment, agent)


def _sleep_call_refusal(context: Context, row: Mapping[str, Any]) -> Refusal | None:
    """@brief 睡眠准入：先验地点资格、营业与房晚，再在超过小憩上限时核验困意、欠觉或生物夜迟滞。"""
    place_refusal = _sleep_place_refusal(context)
    if place_refusal is not None:
        return place_refusal
    minutes = row.get("minutes")
    if minutes is None or minutes <= AWAKE_NAP_MAX_MINUTES:
        return None
    hour = hour_of_day(context.state.current_time, context.inputs.config.timezone)
    body = context.state.agents[context.agent_id].body
    current = sleepiness(body.sleep_pressure, hour, body.chronotype_midsleep)
    if long_sleep_allowed(
        current, body.sleep_deficit_hours, body.sleep_need_hours, hour, body.chronotype_midsleep,
    ):
        return None
    if in_biological_night(hour, body.sleep_need_hours, body.chronotype_midsleep):
        return Refusal(
            "ACTIVITY_PRECONDITION_UNMET",
            f"Long sleep over {AWAKE_NAP_MAX_MINUTES} minutes requires remaining sleep pressure; "
            "you recently slept and are already near wakefulness.",
            f"Do other activities to rebuild sleepiness, or take a short nap of at most "
            f"{AWAKE_NAP_MAX_MINUTES} minutes.",
            ("sleepiness",),
        )
    onset = biological_night_onset_clock(body.sleep_need_hours, body.chronotype_midsleep)
    return Refusal(
        "ACTIVITY_PRECONDITION_UNMET",
        f"Long sleep over {AWAKE_NAP_MAX_MINUTES} minutes is not yet available: your nocturnal sleep window "
        f"opens at {onset} (unless feeling tired or having prior-day sleep debt), and the body is currently "
        "wide awake.",
        f"Do other activities until {onset} or until tired, or take a short nap of at most "
        f"{AWAKE_NAP_MAX_MINUTES} minutes.",
        ("sleepiness",),
    )


def _sleep_place_refusal(context: Context) -> Refusal | None:
    """@brief 睡眠地点核验：当前可睡、在营业时段内，且酒店住宿须在有效房晚或持有足够房晚状态。"""
    catalog, state = context.inputs.catalog, context.state
    agent = state.agents[context.agent_id]
    location = catalog.locations[agent.location_id]
    if not location.sleepable:
        reason, step = _sleep_guidance(context, location)
        return Refusal("ACTIVITY_PRECONDITION_UNMET", reason, step, ("sleepable_location",))
    if not location.is_open(_local_moment(context)):
        return refusal_for_code("LOCATION_CLOSED")
    state_name = location.sleep_consumes_state
    if (state_name is not None and state.current_time >= agent.lodging_stays.get(location.location_id, 0)
            and agent.callback_states[state_name] < 1):
        return location_activities.state_unavailable_refusal(
            catalog, state_name, f"Sleeping at {location.display_name}",
        )
    return None


def _nearest_sleep_target(catalog, here_id: str, candidates):
    """@brief 在同优先级的候选住宿中取全图最短距离最近者，等距按地点身份升序。"""
    return min(candidates, key=lambda place: (catalog.shortest_m(here_id, place.location_id), place.location_id))


def _sleep_guidance(context: Context, here) -> tuple[str, str]:
    """@brief 非可睡地点睡眠拒绝的同城优先引导梯队。"""
    catalog, state = context.inputs.catalog, context.state
    agent = state.agents[context.agent_id]
    in_city = [place for place in catalog.locations.values() if place.city_id == here.city_id and place.sleepable]
    checked_in = [place for place in in_city if state.current_time < agent.lodging_stays.get(place.location_id, 0)]
    if checked_in:
        target = _nearest_sleep_target(catalog, here.location_id, checked_in)
        return f"Sleeping is not possible at {here.display_name}.", f"Go to {target.display_name}."
    homes = [place for place in in_city if place.is_home]
    if homes:
        target = _nearest_sleep_target(catalog, here.location_id, homes)
        return f"Sleeping is not possible at {here.display_name}.", f"Go to {target.display_name}."
    hotels = [place for place in in_city if place.sleep_consumes_state is not None]
    ready = [place for place in hotels if agent.callback_states[place.sleep_consumes_state] >= 1]
    if ready:
        target = _nearest_sleep_target(catalog, here.location_id, ready)
        return f"Sleeping is not possible at {here.display_name}.", f"Go to {target.display_name}."
    if hotels:
        target = _nearest_sleep_target(catalog, here.location_id, hotels)
        hint = location_activities.state_unavailable_reason(
            catalog, target.sleep_consumes_state, f"Sleeping at {target.display_name}",
        )
        return f"Sleeping is not possible at {here.display_name}. {hint}", f"Go to {target.display_name}."
    remote = [place for place in catalog.locations.values()
              if place.sleepable and (place.is_home or place.sleep_consumes_state is not None)]
    target = min(
        remote,
        key=lambda place: (
            not place.is_home,
            catalog.graph.distance_meters(here.location_id, place.location_id, city_wide=False),
            place.location_id,
        ),
    )
    return f"Sleeping is not possible at {here.display_name}.", f"Go to {target.display_name}."


def _side_refusal(context: Context, main: Call | None, side: Call | None) -> Blocked | None:
    """@brief 副调用的对象条件：购买与用内容 app。"""
    if side is None:
        return None
    refusal = _SIDE_CHECKS[side.action](context, main, side)
    return None if refusal is None else Blocked(refusal, (side.tool,))


def _app_refusal(context: Context, main: Call | None, side: Call) -> Refusal | None:
    """@brief 用内容 app：登记了内容的 app 此刻须有合格内容；停留地点取请求前的世界，与出发同组时按出发地判定。"""
    del main
    catalog = context.inputs.catalog
    stay = present_location(context.state, context.agent_id)
    return app_prerequisite_refusal(catalog, side.rows[0]["object_id"],
                                    None if stay is None else catalog.locations[stay], _local_moment(context),
                                    context.state.agents[context.agent_id])


def _search_blocked(context: Context, search: Call) -> Blocked | None:
    """@brief 搜索要求人物此刻正停留在某地点、不在睡着且没有进行中的睡眠。"""
    if any(a.kind == ActivityKind.SLEEP and a.status == ActivityStatus.ACTIVE for a in context.open_activities):
        return Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_SLOT_REASON), (search.tool,))
    if present_location(context.state, context.agent_id) is None:
        refusal = Refusal("ACTIVITY_PRECONDITION_UNMET", "A search cannot start while travelling.",
                          "Start the search after arriving at a location.", ("stay_location",))
        return Blocked(refusal, (search.tool,))
    return None


def _purchase_refusal(context: Context, main: Call | None, side: Call) -> Refusal | None:
    """@brief 购买：逐份报价的拒绝按数组次序取第一条；同组出发时报价里不能有到店购买。"""
    try:
        groups, _ = quoted_basket(context.inputs, context.state, context.agent_id, side.goods_ids, side.prefer)
    except BusinessRuleError as error:
        _LOGGER.error("Purchase quote was refused: %s", error)
        return refusal_from_error(error)
    departs = main is not None and main.action == "travel"
    if departs and any(offer.fulfillment == "pickup" for offers in groups.values() for offer in offers):
        return Refusal("ACTIVITY_PRECONDITION_UNMET", "A local purchase cannot start with departure.",
                       "Complete or conclude the local purchase before leaving.")
    return None


#: 副调用对象条件的分支：每个副工具动作一支，没有兜底。
_SIDE_CHECKS = {"purchase": _purchase_refusal, "interact": _app_refusal}


def _funds_refusal(context: Context, main: Call | None, side: Call | None) -> Blocked | None:
    """@brief 余额：全部货款加各配送组的运费再加同组出行的车费；没有同组购买时只核对车费。

    货款与运费按带意向的路线算：意向让商品分到两家店、多出一份运费而余额不够时整组拒绝，不为余额放弃意向。
    """
    fare = planned_trip(context, main.rows[0]).fare_fen if main is not None and main.action == "travel" else 0
    purchases = side is not None and side.action == "purchase"
    goods = quoted_basket(context.inputs, context.state, context.agent_id, side.goods_ids,
                          side.prefer)[1] if purchases else 0
    account = context.state.agents[context.agent_id].balance_account_id
    if context.state.accounts[account] >= fare + goods:
        return None
    if not purchases:
        return Blocked(refusal_for_code("INSUFFICIENT_TRAVEL_FUNDS"), (main.tool,))
    tools = (main.tool, side.tool) if fare else (side.tool,)
    return Blocked(refusal_for_code("INSUFFICIENT_FUNDS"), tools)
