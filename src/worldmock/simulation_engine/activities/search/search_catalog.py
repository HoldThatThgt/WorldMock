"""@brief 隔离子搜索会话的只读环境目录与 Fact Guard 校验视图。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.configuration.inputs.environment import EnvironmentInputs
from worldmock.exchange_engine.definitions.types import GOODS_CATEGORY_LABELS
from worldmock.foundation.errors import BusinessRuleError
from worldmock.foundation.randomness import random_stream
from worldmock.foundation.time.readable import duration_phrase, interval_phrases, iso_time, money_phrase
from worldmock.resource_engine.catalog.travel_methods import travel_method, travel_methods
from worldmock.simulation_engine.actions import admission
from worldmock.simulation_engine.activities.content.location_activities import (
    location_units,
    unit_hidden_at_location,
)
from worldmock.simulation_engine.activities.travel.travel import plan_trip
from worldmock.simulation_engine.commerce.purchase.order_apps import order_app_ids, preferred_app_id
from worldmock.simulation_engine.commerce.purchase.purchase_offers import quote_goods
from worldmock.simulation_engine.observation.targets.object_labels import resolve_name
from worldmock.simulation_engine.scheduling.clock.weather import trip_weather_factor
from worldmock.state.decisions.barrier import SearchTaskSpec
from worldmock.state.interaction.search_requests import (
    InspectGoodsOffersRequest,
    SearchGoodsRequest,
    SearchPlacesRequest,
    SubmitSearchResultsRequest,
)
from worldmock.state.world.kinds import ROUTE_NAMES
from worldmock.state.world.world import WorldState

_LOGGER = logging.getLogger(__name__)


class SearchCatalogView:
    """@brief 实现 SearchCatalogHandle 协议的只读搜索视图：零状态写入、强制作用域与 Fact Guard。"""

    def __init__(self, inputs: EnvironmentInputs, state: WorldState, task: SearchTaskSpec) -> None:
        """@brief 绑定冻结环境目录、只读世界快照与本次搜索任务契约。"""
        self._inputs = inputs
        self._state = state
        self._task = task

    def search_goods(self, request: SearchGoodsRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 按条件分页检索当前作用域内商品与实时可用报价。"""
        req = request if isinstance(request, SearchGoodsRequest) else SearchGoodsRequest.model_validate(request)
        current_city = _anchor_city(self._inputs.catalog, self._task.current_location_id)
        app_filter = _resolve_app_filter(self._inputs.catalog, req.app)
        store_filter = _resolve_store_filter(self._inputs.catalog, req.store, current_city)
        rows = _matching_goods_rows(self._inputs, self._state, self._task, (req, app_filter, store_filter))
        page = rows[req.offset:req.offset + req.limit]
        next_offset = req.offset + len(page)
        return {"total": len(rows), "offset": req.offset, "limit": req.limit,
                "has_more": next_offset < len(rows), "next_offset": next_offset, "items": page}

    def inspect_goods_offers(self, request: InspectGoodsOffersRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 查询指定商品集合在当前人物位置的精确履约途径、售价、运费与预计到达时刻。"""
        req = (request if isinstance(request, InspectGoodsOffersRequest)
               else InspectGoodsOffersRequest.model_validate(request))
        items = [_inspect_one_goods(self._inputs, self._state, self._task, gid) for gid in req.goods_ids]
        return {"items": items}

    def search_places(self, request: SearchPlacesRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 按距离排序检索同城、直达枢纽及连续路网可达异地地点的营业状态、内容单元与出行方案。"""
        req = request if isinstance(request, SearchPlacesRequest) else SearchPlacesRequest.model_validate(request)
        rows = _matching_place_rows(self._inputs, self._state, self._task, req)
        page = rows[req.offset:req.offset + req.limit]
        next_offset = req.offset + len(page)
        return {"total": len(rows), "offset": req.offset, "limit": req.limit,
                "has_more": next_offset < len(rows), "next_offset": next_offset, "items": page}

    def validate_submission(self, request: SubmitSearchResultsRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 按 Fact Guard 白名单校验最终提交的 goods_ids、place_ids 与摘要。"""
        req = (request if isinstance(request, SubmitSearchResultsRequest)
               else SubmitSearchResultsRequest.model_validate(request))
        here = self._task.current_location_id
        invalid_goods, invalid_places = validate_fact_ids(
            self._inputs.catalog, self._task.scoped_app_id, req.goods_ids, req.place_ids, here)
        if invalid_goods or invalid_places:
            _LOGGER.error("Search submission contains out-of-scope or unknown ids: goods=%s places=%s",
                          invalid_goods, invalid_places)
            return {"valid": False, "error_code": "SEARCH_FACT_INVALID",
                    "invalid_goods_ids": list(invalid_goods), "invalid_place_ids": list(invalid_places),
                    "message": "Submitted goods_ids or place_ids are unknown or outside scoped app."}
        return {"valid": True, "goods_ids": list(req.goods_ids),
                "place_ids": list(req.place_ids), "summary": req.summary}


def validate_fact_ids(catalog, scoped_app_id: str | None,
                      goods_ids: tuple[str, ...] | list[str],
                      place_ids: tuple[str, ...] | list[str],
                      here_location_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """@brief 校验商品与地点身份均为冻结环境真实对象、满足意向 app 及当前可达地点作用域。"""
    current_city = catalog.graph.city_of(here_location_id)
    bad_goods = tuple(
        gid for gid in goods_ids
        if gid not in catalog.goods or not _goods_in_scope(catalog, gid, current_city, scoped_app_id)
    )
    bad_places = tuple(
        pid for pid in place_ids
        if pid not in catalog.locations or not place_in_scope(catalog, here_location_id, pid)
    )
    return bad_goods, bad_places


def _anchor_city(catalog, location_id: str) -> str:
    """@brief 返回锚定地点所属城市身份。"""
    return catalog.locations[location_id].city_id


def _unpack_origin(state: WorldState, origin: int | tuple[int, str]) -> tuple[int, str]:
    """@brief 解析商品报价起点：支持直接传人物编号或显式传人物编号与锚定地点标识元组。"""
    if isinstance(origin, int):
        return origin, state.agents[origin].location_id
    return origin


def _local_stores(catalog, goods_id: str, current_city: str) -> tuple[str, ...]:
    """@brief 返回当前城市里售卖该商品的实体门店身份，按身份升序。"""
    return tuple(sid for sid in sorted(catalog.goods_by_store)
                 if goods_id in catalog.goods_by_store[sid] and catalog.locations[sid].city_id == current_city)


def local_selling_app_ids(catalog, goods_id: str, current_city: str) -> tuple[str, ...]:
    """@brief 线上 app 登记或当前城市售卖门店登记的下单 app，按身份升序。"""
    local = set(_local_stores(catalog, goods_id, current_city))
    return tuple(
        key for key in sorted(catalog.apps)
        if goods_id in catalog.goods_by_app[key]
        or any(goods_id in catalog.goods_by_store[sid] for sid in catalog.stores_by_app[key] if sid in local)
    )


def _goods_in_scope(catalog, goods_id: str, current_city: str, scoped_app_id: str | None) -> bool:
    """@brief 网上有售商品跨城可见；实体门店商品须在当前城市有售且满足作用域 app。"""
    local = _local_stores(catalog, goods_id, current_city)
    if not catalog.goods[goods_id].app_ids and not local:
        return False
    return scoped_app_id is None or scoped_app_id in local_selling_app_ids(catalog, goods_id, current_city)


def place_in_scope(catalog, here: str, loc_id: str) -> bool:
    """@brief 地点在检索作用域内当且仅当位于当前城市、存在单跳跨城声明边，或经任一已登记出行方式可达。"""
    graph = catalog.graph
    if graph.city_of(loc_id) == graph.city_of(here):
        return True
    if loc_id in dict(graph.intercity_edges_from(here)):
        return True
    return any(
        graph.shortest_route(here, loc_id, method.travel_method_id, method.city_wide) is not None
        for method in travel_methods(catalog)
    )


def search_scope_counts(catalog: Any, here_location_id: str, scoped_app_id: str | None = None) -> tuple[int, int]:
    """@brief 统计当前停留地点与限定应用作用域内的可达商品数与可达地点数。"""
    current_city = _anchor_city(catalog, here_location_id)
    goods_count = sum(1 for gid in catalog.goods if _goods_in_scope(catalog, gid, current_city, scoped_app_id))
    place_count = sum(1 for pid in catalog.locations if place_in_scope(catalog, here_location_id, pid))
    return goods_count, place_count


def _resolve_app_filter(catalog, app_text: str | None) -> tuple[bool, str | None]:
    """@brief 把调用方所写的下单 app 文本规整为唯一 app_id，未命中时返回不可匹配标记。"""
    if app_text is None:
        return True, None
    if app_text in order_app_ids(catalog):
        return True, app_text
    found = preferred_app_id(catalog, app_text)
    return (found is not None), found


def _resolve_store_filter(catalog, store_text: str | None, current_city: str) -> tuple[bool, str | None]:
    """@brief 把调用方所写的店铺名称或身份规整为当前城市的唯一地点身份。"""
    if store_text is None:
        return True, None
    if store_text in catalog.locations:
        ok = catalog.locations[store_text].city_id == current_city
        return ok, (store_text if ok else None)
    by_name = {loc.display_name: key for key, loc in catalog.locations.items() if loc.city_id == current_city}
    matched = resolve_name(store_text, list(by_name)).name
    return (matched is not None), (None if matched is None else by_name[matched])


def _matching_goods_rows(inputs: EnvironmentInputs, state: WorldState,
                         task: SearchTaskSpec, filters: tuple) -> list[dict[str, Any]]:
    """@brief 筛选商品候选并附带可用报价概览：可下单的在前，同一组内按本次搜索的随机键 search-order 打散。"""
    req, (app_ok, app_filter), (store_ok, store_filter) = filters
    if not app_ok or not store_ok:
        return []
    catalog = inputs.catalog
    scoped = task.scoped_app_id
    anchor_id = task.current_location_id
    current_city = _anchor_city(catalog, anchor_id)
    rows: list[tuple[tuple, dict[str, Any]]] = []
    for goods_id in sorted(catalog.goods):
        goods = catalog.goods[goods_id]
        if not _goods_in_scope(catalog, goods_id, current_city, scoped):
            continue
        sellers = local_selling_app_ids(catalog, goods_id, current_city)
        if app_filter is not None and app_filter not in sellers:
            continue
        if store_filter is not None and goods_id not in catalog.goods_by_store.get(store_filter, ()):
            continue
        if not _matches_goods_category(goods, req.category):
            continue
        if req.max_price_yuan is not None and goods.price_fen > round(req.max_price_yuan * 100):
            continue
        if not _matches_goods_keywords(catalog, goods, req.keywords, current_city):
            continue
        row = project_goods_row(inputs, state, (task.agent_id, anchor_id), goods_id, scoped)
        if req.open_only and not row["available"]:
            continue
        draw = _search_order_draw(state.random_state, task.action_id, goods_id)
        rows.append(((not row["available"], draw, goods_id), row))
    return [row for _, row in sorted(rows, key=lambda item: item[0])]


def _search_order_draw(random_state: str, action_id: str, goods_id: str) -> float:
    """@brief 这次搜索里一件候选商品的打散值：随机键 search-order:{action_id}:{goods_id} 那条流的第一个 random()。"""
    return random_stream(random_state, f"search-order:{action_id}:{goods_id}").random()


def _matches_goods_category(goods, category: str | None) -> bool:
    """@brief 品类筛选为空时通过，否则同时支持内部品类键与中文展示品类标签。"""
    if category is None:
        return True
    return category in (goods.category, GOODS_CATEGORY_LABELS.get(goods.category))


def _matches_goods_keywords(catalog, goods, keywords: tuple[str, ...] | list[str], current_city: str) -> bool:
    """@brief 关键词空时全部通过，否则商品名、摘要、类别或当前城市售卖店名至少命中一条不区分大小写子串。"""
    if not keywords:
        return True
    stores = " ".join(
        catalog.locations[sid].display_name for sid in _local_stores(catalog, goods.goods_id, current_city)
    )
    parts = (goods.name, goods.summary or "", GOODS_CATEGORY_LABELS.get(goods.category, goods.category), stores)
    haystack = " ".join(parts).casefold()
    return any(kw.casefold() in haystack for kw in keywords)


def _unavailable_reason(
    inputs: EnvironmentInputs,
    state: WorldState,
    origin: int | tuple[int, str],
    goods_id: str,
    scoped_app_id: str | None,
) -> str:
    """@brief 将不可下单的商品状态映射为固定中文原因（含出行在途目的地门店状态说明）。"""
    agent_id, anchor_id = _unpack_origin(state, origin)
    catalog = inputs.catalog
    goods = catalog.goods[goods_id]
    if goods.sale_window is not None:
        starts = goods.sale_window.starts_epoch(inputs.config.timezone)
        if starts is not None and state.current_time < starts:
            moment = datetime.fromtimestamp(starts, ZoneInfo(inputs.config.timezone))
            return f"{moment.month}月{moment.day}日 {moment:%H:%M} 开售"
        ends = goods.sale_window.ends_epoch(inputs.config.timezone)
        if ends is not None and state.current_time >= ends:
            return "已截止售卖"
    current_city = _anchor_city(catalog, anchor_id)
    sellers = local_selling_app_ids(catalog, goods_id, current_city)
    if scoped_app_id is not None and scoped_app_id not in sellers:
        return "这个 app 里没有"
    here = admission.present_location(state, agent_id)
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(inputs.config.timezone))
    stores = _local_stores(catalog, goods_id, current_city)
    if here is None:
        if any(catalog.locations[sid].is_open(local) for sid in stores):
            return "当前在途，抵达目的地后可到店或外卖下单"
        return "当前在途需抵达后下单，且目的地门店此刻未营业"
    if here in stores and not catalog.locations[here].is_open(local):
        return "这家店此刻已打烊"
    if scoped_app_id is not None:
        return "上了这个 app、卖这件商品的店此刻都没有营业"
    if any(not catalog.apps_by_store[sid] and catalog.locations[sid].is_open(local) for sid in stores):
        return "这家店没有上任何 app，要到店里买"
    return "此刻没有营业的店卖这件商品"


def _next_open_label(inputs: EnvironmentInputs, state: WorldState,
                     task: SearchTaskSpec, goods_id: str) -> str | None:
    """@brief 为当前不可售商品找出售卖开售时刻或作用域内锚定城市店铺当日接下来最早开放时刻。"""
    catalog = inputs.catalog
    goods = catalog.goods[goods_id]
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(inputs.config.timezone))
    if goods.sale_window is not None:
        ends = goods.sale_window.ends_epoch(inputs.config.timezone)
        if ends is not None and state.current_time >= ends:
            return None
        starts = goods.sale_window.starts_epoch(inputs.config.timezone)
        if starts is not None and state.current_time < starts:
            moment = datetime.fromtimestamp(starts, ZoneInfo(inputs.config.timezone))
            return moment.strftime("%H:%M") if moment.date() == local.date() else goods.sale_window.starts
    current_city = _anchor_city(catalog, task.current_location_id)
    minute = local.hour * 60 + local.minute
    candidates: list[str] = []
    for sid in _local_stores(catalog, goods_id, current_city):
        if task.scoped_app_id is not None and task.scoped_app_id not in catalog.apps_by_store[sid]:
            continue
        for starts, _ in catalog.locations[sid].opening_intervals(local.date()):
            start_min = int(starts[:2]) * 60 + int(starts[3:])
            if start_min > minute:
                candidates.append(starts)
    return min(candidates) if candidates else None


def project_goods_row(
    inputs: EnvironmentInputs,
    state: WorldState,
    origin: int | tuple[int, str],
    goods_id: str,
    scoped_app_id: str | None = None,
) -> dict[str, Any]:
    """@brief 与购买报价共用同一判定生成单件商品搜索或推荐事实行，支持在途目的地城市锚定。"""
    agent_id, anchor_id = _unpack_origin(state, origin)
    catalog = inputs.catalog
    goods = catalog.goods[goods_id]
    current_city = _anchor_city(catalog, anchor_id)
    sellers = local_selling_app_ids(catalog, goods_id, current_city)
    base: dict[str, Any] = {
        "goods_id": goods_id, "name": goods.name, "category": goods.category,
        "category_label": GOODS_CATEGORY_LABELS.get(goods.category, goods.category),
        "unit_hint": "1 份", "price_fen": goods.price_fen, "price_yuan": round(goods.price_fen / 100, 2),
        "app_ids": list(sellers), "selling_app_ids": list(sellers),
        "selling_apps": [catalog.apps[aid].name for aid in sellers],
    }
    if goods.summary is not None:
        base["summary"] = goods.summary
    try:
        offer = quote_goods(inputs, state, agent_id, goods_id, scoped_app_id)
    except BusinessRuleError:
        reason = _unavailable_reason(inputs, state, (agent_id, anchor_id), goods_id, scoped_app_id)
        base.update(available=False, orderable=False, open_now=False, delivery_seconds=None,
                    reason=reason, unavailable_reason=reason, fulfillment=None, route=None,
                    total_price_fen=goods.price_fen, delivery_fee_fen=None, selling_app_id=None, app_id=None,
                    selling_app=None, store_id=None, store=None, store_name=None, rating=None,
                    store_rating=None, expected_at=None)
        return base
    store = None if offer.store_id is None else catalog.locations[offer.store_id]
    store_name = None if store is None else store.display_name
    store_rating = None if store is None else store.rating
    base.update(
        available=True, orderable=True, open_now=True,
        delivery_seconds=max(0, offer.expected_at - state.current_time),
        reason=None, unavailable_reason=None, fulfillment=offer.fulfillment,
        route=ROUTE_NAMES.get(offer.fulfillment), total_price_fen=goods.price_fen + offer.delivery_fee_fen,
        delivery_fee_fen=offer.delivery_fee_fen, selling_app_id=offer.app_id, app_id=offer.app_id,
        selling_app=None if offer.app_id is None else catalog.apps[offer.app_id].name,
        store_id=offer.store_id, store=store_name, store_name=store_name,
        rating=store_rating, store_rating=store_rating,
        expected_at=iso_time(offer.expected_at, inputs.config.timezone),
    )
    return base


def _inspect_one_goods(inputs: EnvironmentInputs, state: WorldState,
                       task: SearchTaskSpec, goods_id: str) -> dict[str, Any]:
    """@brief 检查单个商品在本作用域与锚定城市内的存在性与履约报价细节；在途时附带 buyable_in_transit。"""
    anchor_id = task.current_location_id
    bad, _ = validate_fact_ids(inputs.catalog, task.scoped_app_id, (goods_id,), (), anchor_id)
    if bad:
        return {"goods_id": goods_id, "found": False, "error": "Out of scope or unknown goods_id"}
    row = project_goods_row(inputs, state, (task.agent_id, anchor_id), goods_id, task.scoped_app_id)
    available_from = None if row["available"] else _next_open_label(inputs, state, task, goods_id)
    result = {"found": True, **row, "available_from": available_from}
    if admission.present_location(state, task.agent_id) is None:
        result["buyable_in_transit"] = bool(row["available"])
    return result


def _matching_place_rows(inputs: EnvironmentInputs, state: WorldState,
                         task: SearchTaskSpec, req: SearchPlacesRequest) -> list[dict[str, Any]]:
    """@brief 筛选同城与直达异地枢纽地点并按最短路距离排序搜索候选。"""
    catalog = inputs.catalog
    here = admission.present_location(state, task.agent_id) or task.current_location_id
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(inputs.config.timezone))
    rows: list[tuple[tuple, dict[str, Any]]] = []
    for loc_id in sorted(catalog.locations):
        if not place_in_scope(catalog, here, loc_id):
            continue
        location = catalog.locations[loc_id]
        if req.kind is not None and location.kind != req.kind:
            continue
        open_now = location.is_open(local)
        if req.open_only and not open_now:
            continue
        if not _matches_place_keywords(catalog, location, req.keywords):
            continue
        dist = catalog.graph.distance_meters(here, loc_id, city_wide=False)
        rows.append(((dist, loc_id), project_place_row(inputs, state, (task.agent_id, here), loc_id)))
    return [row for _, row in sorted(rows, key=lambda item: item[0])]


def _matches_place_keywords(catalog, location, keywords: tuple[str, ...] | list[str]) -> bool:
    """@brief 匹配地点显示名、类型或归属该场馆城市的内容单元名。"""
    if not keywords:
        return True
    units = " ".join(
        unit.name for unit in location_units(catalog, location.kind)
        if any(item.prerequisite is None or not item.prerequisite.city_ids
               or location.city_id in item.prerequisite.city_ids for item in unit.contents)
    )
    haystack = " ".join((location.display_name, location.kind, units)).casefold()
    return any(kw.casefold() in haystack for kw in keywords)


def project_place_row(inputs: EnvironmentInputs, state: WorldState,
                      agent_here: tuple[int, str], loc_id: str) -> dict[str, Any]:
    """@brief 生成单个地点的营业、评星、已解锁内容单元与当前可行的出行方案。"""
    agent_id, here = agent_here
    catalog = inputs.catalog
    location = catalog.locations[loc_id]
    agent = state.agents[agent_id]
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(inputs.config.timezone))
    intervals = location.opening_intervals(local.date())
    opening_hours = ["全天营业"] if location.opens is None else (list(interval_phrases(intervals)) or ["今日休息"])
    unlocked = [
        unit.name for unit in location_units(catalog, location.kind)
        if not unit_hidden_at_location(unit.contents, agent, location)
    ]
    return {
        "location_id": loc_id, "name": location.display_name, "kind": location.kind,
        "open_now": location.is_open(local), "today_hours": "、".join(opening_hours),
        "opening_hours": opening_hours, "rating": location.rating,
        "sleepable": location.sleepable, "accepts_parcels": location.accepts_parcels,
        "units": unlocked, "has_content": bool(unlocked),
        "content_summary": "、".join(unlocked) if unlocked else None,
        "travel_options": _travel_options(inputs, state, here, loc_id),
    }


def _travel_options(inputs: EnvironmentInputs, state: WorldState,
                    origin: str, destination: str) -> list[dict[str, Any]]:
    """@brief 计算当前路径天气下前往目标地点的全部合法出行方式报价。"""
    if origin == destination:
        return []
    catalog = inputs.catalog
    options: list[dict[str, Any]] = []
    for method in travel_methods(catalog):
        route = catalog.graph.shortest_route(origin, destination, method.travel_method_id, method.city_wide)
        if route is None:
            continue
        cities = tuple(dict.fromkeys(catalog.locations[node].city_id for node in route[1]))
        weather = trip_weather_factor(catalog, state, *cities)
        try:
            trip = plan_trip(catalog.graph, origin, destination,
                             travel_method(catalog, method.travel_method_id), weather)
        except BusinessRuleError:
            continue
        options.append({"method": method.name, "fare_fen": trip.fare_fen,
                        "fare": money_phrase(trip.fare_fen),
                        "duration_seconds": trip.duration_seconds,
                        "duration": duration_phrase(trip.duration_seconds)})
    return options
