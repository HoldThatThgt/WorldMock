"""@brief 查看与受理共用的确定性商品履约报价。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
from zoneinfo import ZoneInfo

from worldmock.foundation.errors import BusinessRuleError, PreconditionError
from worldmock.exchange_engine.definitions.constants import DELIVERY_PREP_SECONDS
from worldmock.exchange_engine.commerce.operators import (
    delivery_fee_fen, delivery_seconds, delivery_weather_delay_seconds,
)
from worldmock.state.world.kinds import ActivityKind, FulfillmentKind
from worldmock.state.world.world import WorldState, active_activities
from worldmock.foundation.randomness import random_stream
from worldmock.simulation_engine.observation.wording.content_prerequisite import time_phrase
from worldmock.simulation_engine.scheduling.clock.weather import city_weather_factor

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Offer:
    """@brief 每件商品在当前真实环境中的冻结履约事实。"""

    #: 商品身份。
    goods_id: str
    #: 实体店铺；快递为空。
    store_id: str | None
    #: 下单 app：意向用得上时是意向 app，否则是当天抽到的；到店为空。
    app_id: str | None
    #: 真实末端目的地。
    destination_id: str
    #: 受理时冻结的预计到达时刻。
    expected_at: int
    #: 到店、外卖或快递。
    fulfillment: str
    #: 该商品组合的运费策略。
    delivery_fee_fen: int
    #: 外卖收货地址或快递住处。
    delivery_address_id: str
    #: 外卖图路径；快递只含驿站。
    path: tuple[str, ...]
    #: 外卖行程身份；其他为空。
    trip_id: str | None
    #: 外卖路径长度。
    distance_meters: int
    #: 外卖备餐秒数。
    prep_seconds: int
    #: 外卖本次报价的天气总延长；到店和快递为空。
    weather_delay_seconds: int | None


def present_location(state: WorldState, agent_id: int) -> str | None:
    """@brief 正在出行没有停留收货地点。"""
    travelling = any(item.kind == ActivityKind.TRAVEL for item in active_activities(state, agent_id))
    return None if travelling else state.agents[agent_id].location_id


def quote_goods(inputs, state: WorldState, agent_id: int, goods_id: str, prefer: str | None) -> Offer:
    """@brief 按绑定侧、所在城市与真实现场定一件商品的路线并报价，不消费未来请求身份。

    :param prefer: 已认出的意向 app 身份；没有意向时为 None（工具层预览写 None）。
    """
    goods = inputs.catalog.goods.get(goods_id)
    if goods is None:
        _LOGGER.error("Requested goods %s does not exist in catalog", goods_id)
        raise BusinessRuleError("SUPPLY_NOT_FOUND")
    _require_sale_window(goods, state.current_time, inputs.config.timezone)
    if goods.app_ids:
        return _app_offer(
            inputs, state, agent_id, goods, order_app(state, f"{goods_id}:courier", goods.app_ids, prefer))
    here = present_location(state, agent_id)
    current_city = inputs.catalog.locations[state.agents[agent_id].location_id].city_id
    stores = tuple(key for key in sorted(inputs.catalog.goods_by_store)
                   if goods_id in inputs.catalog.goods_by_store[key]
                   and inputs.catalog.locations[key].city_id == current_city)
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(inputs.config.timezone))
    if here in stores:
        if not inputs.catalog.locations[here].is_open(local):
            raise BusinessRuleError("LOCATION_CLOSED")
        return Offer(goods_id, here, None, here, state.current_time, "pickup", 0, here,
                     (here,), None, 0, 0, None)
    if here is None:
        raise PreconditionError("ACTIVITY_PRECONDITION_UNMET", ["delivery_destination"],
                                public_reason="Place the order after arriving at a location.")
    eligible = tuple(key for key in stores if inputs.catalog.apps_by_store[key]
                     and inputs.catalog.locations[key].is_open(local))
    preferred = tuple(key for key in eligible if prefer in inputs.catalog.apps_by_store[key])
    if not eligible:
        _require_store(inputs, state, agent_id, stores, local)
    # 意向用得上时只在登记了意向 app 的店里选，可以因此换到更远的店；用不上时在全部候选店里选。
    # 同价时取离收货地点最近的店，同距取较小的店铺身份；配送时长随距离只增不减，最近的店也最早送达。
    store = min(preferred or eligible, key=lambda key: (goods.price_fen + delivery_fee_fen(),
                inputs.catalog.shortest_m(key, here), key))
    app = order_app(state, store, inputs.catalog.apps_by_store[store], prefer)
    return delivery_offer(inputs, state, goods, (store, app), here)


def _require_sale_window(goods, now: int, timezone_name: str) -> None:
    """@brief 校验商品售卖时效窗口：未到开售时刻或已过截止时刻时以售卖窗口前提拒绝。"""
    if goods.sale_window is None:
        return
    starts = goods.sale_window.starts_epoch(timezone_name)
    if starts is not None and now < starts:
        moment = datetime.fromtimestamp(starts, ZoneInfo(timezone_name))
        _LOGGER.error("Goods %s is not on sale yet until %s", goods.goods_id, goods.sale_window.starts)
        raise PreconditionError(
            "ACTIVITY_PRECONDITION_UNMET", ["sale_window"],
            public_reason=f"This item goes on sale at {moment.month}月{moment.day}日 {moment:%H:%M}.",
        )
    ends = goods.sale_window.ends_epoch(timezone_name)
    if ends is not None and now >= ends:
        _LOGGER.error("Goods %s sale window ended at %s", goods.goods_id, goods.sale_window.ends)
        raise PreconditionError(
            "ACTIVITY_PRECONDITION_UNMET", ["sale_window"],
            public_reason="This item is no longer on sale.",
        )


def _app_offer(inputs, state: WorldState, agent_id: int, goods, app: str) -> Offer:
    """@brief 按 instant 声明在即时电子履约报价与驿站快递报价之间分流。"""
    if goods.instant:
        return instant_offer(state, agent_id, goods, app)
    return courier_offer(inputs, state, goods, (agent_id, app))


def instant_offer(state: WorldState, agent_id: int, goods, app: str) -> Offer:
    """@brief 即时电子商品报价：零运费、无门店与无路径，下单付款完成当秒即收货。"""
    destination = present_location(state, agent_id) or state.agents[agent_id].location_id
    return Offer(
        goods.goods_id, None, app, destination, state.current_time, FulfillmentKind.INSTANT.value,
        0, destination, (), None, 0, 0, None,
    )


def _nearest_store(catalog, origin: str, candidates: tuple[str, ...]) -> str:
    """@brief 按当前停留地点到门店的最短距离升序（同距按店铺身份升序）选取最近门店。"""
    return min(candidates, key=lambda key: (catalog.shortest_m(origin, key), key))


def _require_store(
    inputs, state: WorldState, agent_id: int, stores: tuple[str, ...], local: datetime,
) -> None:
    """@brief 当前城市没有营业外卖门店时，区分本城无店、仅支持到店自提与外卖门店当前打烊并给出营业窗口。"""
    if not stores:
        _LOGGER.error("No stores in the current city sell the requested store goods")
        raise PreconditionError("ACTIVITY_PRECONDITION_UNMET", ["required_location_id"],
                                public_reason="No stores in the current city sell this item.")
    catalog = inputs.catalog
    origin = state.agents[agent_id].location_id
    open_pickup = tuple(
        key for key in stores if not catalog.apps_by_store[key] and catalog.locations[key].is_open(local)
    )
    if open_pickup:
        name = catalog.locations[_nearest_store(catalog, origin, open_pickup)].display_name
        _LOGGER.error("Requested store goods require in-person pickup at open store %s", name)
        raise PreconditionError("ACTIVITY_PRECONDITION_UNMET", ["required_location_id"],
                                public_reason=f"Purchase requires presence at {name} while it is open.")
    delivery_stores = tuple(key for key in stores if catalog.apps_by_store[key])
    if delivery_stores:
        loc = catalog.locations[_nearest_store(catalog, origin, delivery_stores)]
        phrase = time_phrase(loc.opens, local.date())
        _LOGGER.error("All delivery stores for requested goods are closed; nearest is %s (%s)", loc.location_id, phrase)
        raise PreconditionError("LOCATION_CLOSED", ["opening_hours"],
                                public_reason=f"No delivery store is open right now; {loc.display_name} is {phrase}.")
    loc = catalog.locations[_nearest_store(catalog, origin, stores)]
    phrase = time_phrase(loc.opens, local.date())
    _LOGGER.error("All pickup-only stores for requested goods are closed; nearest is %s (%s)", loc.location_id, phrase)
    raise PreconditionError(
        "ACTIVITY_PRECONDITION_UNMET", ["required_location_id"],
        public_reason=f"Purchase requires presence at {loc.display_name} while it is open ({phrase}).",
    )


def order_app(state: WorldState, source: str, apps: tuple[str, ...], prefer: str | None) -> str:
    """@brief 定下单 app：意向 app 在给定的 app 之内就用它，否则按抽取来源与本地日期在其中等概率抽一个。

    抽取来源：店铺商品是店铺身份，快递类商品是商品身份加快递标记。同一家店同一本地日没有意向时总抽到同一个下单 app，
    一家店在一次购买里因此只有一个配送组、一份运费：经意向选中的店都登记了意向 app，另选选中的店一定没有登记它。

    :param source: 抽取来源。
    :param apps: 这家店或这件商品登记的 app。
    :param prefer: 已认出的意向 app 身份，可以为 None。
    :return: 下单 app 的身份。
    """
    if prefer in apps:
        return prefer
    local_date = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone)).date().isoformat()
    key = f"order-app:{source}:{local_date}"
    return random_stream(state.random_state, key).choice(sorted(apps))


def delivery_offer(inputs, state: WorldState, goods, route: tuple[str, str], here: str) -> Offer:
    """@brief 一家店经定好的下单 app 送到收货地点的外卖报价；保留完整图路线，不因距离长而改为快递。

    按店铺和收货地点取距离和路径，按当下天气计算预计送达，app 原样写进报价。不判断营业，也不判断店铺是否登记这个 app，
    由定路线的一方保证。

    :param route: 选好的（店铺身份，下单 app 身份）。
    :param here: 收货地点。
    """
    catalog = inputs.catalog
    store, app = route
    meters = catalog.shortest_m(store, here)
    city_id = catalog.locations[store].city_id
    delay = delivery_weather_delay_seconds(meters, city_weather_factor(catalog, state, city_id))
    expected = state.current_time + delivery_seconds(meters) + delay // 2
    return Offer(goods.goods_id, store, app, here, expected,
                 "delivery", delivery_fee_fen(), here, catalog.graph.path(store, here),
                 f"{store}->{here}:delivery", meters, DELIVERY_PREP_SECONDS, delay)


def courier_offer(inputs, state: WorldState, goods, target: tuple[int, str]) -> Offer:
    """@brief 经定好的下单 app 下单的快递报价：按本地日期边界到站，到站天数与运费按人物住处所在驿站取。"""
    agent_id, app = target
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone))
    days_key = f"courier-days:{goods.goods_id}:{app}:{local.date().isoformat()}"
    days = random_stream(state.random_state, days_key).choice((2, 3, 4, 5))
    arrival = datetime.combine(local.date() + timedelta(days=days), time.min, local.tzinfo)
    fee = random_stream(state.random_state, f"courier-fee:{goods.goods_id}:{app}").choice((0, delivery_fee_fen()))
    home = inputs.home_location_ids[agent_id]
    station = inputs.catalog.nearest_parcel_station(home)
    return Offer(goods.goods_id, None, app, station, int(arrival.timestamp()), "station_pickup", fee,
                 home, (station,), None, 0, 0, None)
