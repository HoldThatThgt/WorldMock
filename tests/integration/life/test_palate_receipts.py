"""收货吃下一份：食品、零食、饮料的每份收货在这一份原有的效果与品质之后写口味表，到店与外卖另写实际卖出分店一行（按一半
记），驿站取件与即时到账只写商品一行、品质按中计；胃口结论登记在收货事件的 palate 上，放松需要那一笔接在原有分录之后。

都经真实请求、引擎与 SQLite，用 tests/fixtures/dataset-environment；驿站取件与即时到账用加了两行商品的副本
（docs/design/04-simulation-engine.md「购买、付款与收货」，02-exchange-engine.md「吃腻与吃顺口」）。人物档位在用例里设定，
没写档位的用例两档都取中档；期望值用口味常数算出。
"""

from __future__ import annotations

import itertools
import json
from datetime import timedelta

import pytest

from tests.integration.runtime_fixtures import write_agent_workspace
from tests.life.conftest import advance_next, advance_until_ready, do_at, purchase, travel, use_app
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, events, finish_activity, observe_only, reach, settle_decision
from worldmock.exchange_engine.definitions.constants import (
    TASTE_FATIGUE_PER_PORTION,
    TASTE_HABIT_PER_PORTION,
    TASTE_ITEM_COEFFICIENT,
    TASTE_QUALITY_WEIGHTS,
    TASTE_STORE_COEFFICIENT,
)
from worldmock.foundation.serialization import canonical_json
from worldmock.recording_engine.storage.checkpoint import snapshot_directory
from worldmock.simulation_engine.commerce.fulfillment.commerce import deliver_order
from worldmock.simulation_engine.commerce.fulfillment.receipt import settle_receipt
from worldmock.simulation_engine.commerce.purchase.storefront_runtime import StorefrontRuntime
from worldmock.simulation_engine.engine import LifeEngine
from worldmock.state.world.agent import TasteTable
from worldmock.state.world.kinds import FulfillmentKind
from worldmock.state.world.world import WorldState

#: 驿站取件的饮料：只在哔哩哔哩卖、不带店，走快递到驿站。
COURIER_TEA = {"app_ids": ["bilibili"], "category": "drink", "goods_id": "courier-tea", "name": "盒装冷泡茶",
               "price_fen": 1500}
#: 即时到账的零食：付款当秒收货。
INSTANT_SNACK = {"app_ids": ["bilibili"], "category": "snack", "goods_id": "instant-snack", "instant": True,
                 "name": "电子零食券", "price_fen": 800}
#: 胃口那一笔分录的原因。
PALATE = "palate:verdict"
#: 不适脉冲分录的原因。
PULSE = "relaxation:event"
#: 身体结算记录自己记账的四项资源。
RESOURCES = ("energy_kcal", "sleep_deficit_hours", "relaxation_need", "social_need")
#: 饿着上班的探测运行的初始放松需要：高于「很想放松」的下界 0.6，整段都不跨放松需要的分级。
PROBE_RELAXATION = 0.62


def tastes(repeat_fatigue="medium", familiar_attachment="medium", *more):
    """运行配置：人物声明的重样厌倦度与熟店依恋度，再叠加别的配置。"""
    def mutate(persona, config):
        persona["psychology"]["drives"]["repeat_fatigue"] = repeat_fatigue
        persona["psychology"]["drives"]["familiar_attachment"] = familiar_attachment
        for item in more:
            item(persona, config)
    return mutate


def energy(kcal):
    """运行配置：初始能量。"""
    def mutate(persona, config):
        persona["initial_state"]["energy_kcal"] = kcal
    return mutate


def relaxation(value):
    """运行配置：初始放松需要。"""
    def mutate(persona, config):
        persona["initial_state"]["relaxation_need"] = value
    return mutate


def at_store(persona, config):
    """运行配置：人物从四季便利开始。"""
    persona["initial_state"]["location"] = "四季便利"


def six_days(persona, config):
    """运行配置：运行六个本地日，足够快递到站。"""
    config["stop_time"] = config["start_time"] + timedelta(days=6)


def parcel_environment(destination):
    """样例环境副本：商品多盒装冷泡茶（快递到驿站）与电子零食券（即时到账），两行都只在哔哩哔哩卖。"""
    root = copy_environment(destination)
    rows = [*catalog_rows(root, "merchant-catalog.jsonl"), COURIER_TEA, INSTANT_SNACK]
    write_catalog_rows(root, "merchant-catalog.jsonl", sorted(rows, key=lambda row: row["goods_id"]))
    return root


def receipts(engine):
    """已提交的收货事件，按事件序号。"""
    return [row for row in events(engine, "environment_event") if row.data.get("kind") == "goods_received"]


def table(engine):
    """人物此刻的口味表。"""
    return engine.context.state.agents[1].taste_table


def stocks(row):
    """口味表一行的两个存量（厌倦，习惯）。"""
    return row.fatigue_stock, row.habit_stock


def fresh(coefficient, quality):
    """两档都是中档的人在尚未尝过的一行吃下一份之后的两个存量（厌倦，习惯）：s = c·φ，h = max(0, c·α·w(q))。"""
    return (coefficient * TASTE_FATIGUE_PER_PORTION["medium"],
            max(0.0, coefficient * TASTE_HABIT_PER_PORTION["medium"] * TASTE_QUALITY_WEIGHTS[quality]))


def bought(engine, label, *goods, prefer=None):
    """下单 goods 并推进到这次购买结束、收尾；返回购买活动身份与这次的订单（按订单身份）。"""
    _, result = act(engine, label, purchase(*goods, prefer=prefer))
    assert result.status == "in_progress", result.error_code
    finish_activity(engine, result, label)
    state = engine.context.state
    order_ids = sorted(state.activities[result.activity_id].data["order_ids"])
    return result.activity_id, [state.deliveries[key] for key in order_ids]


def delivered(engine, label, *goods):
    """在家点 goods 外卖，保持清醒推进到最后一份送到的那一秒；返回购买活动身份与送到后的订单。"""
    activity_id, orders = bought(engine, label, *goods)
    _, watching = act(engine, f"{label}-wait", use_app("哔哩哔哩"))
    assert watching.status == "in_progress", watching.error_code
    reach(engine, max(order.arrival_due_at() for order in orders))
    received = [engine.context.state.deliveries[order.order_id] for order in orders]
    assert {order.status for order in received} == {"delivered"}
    return activity_id, received


def body_settlement(engine, moment):
    """那一秒人物 1 的身体结算记录。"""
    [row] = [item for item in events(engine, "environment_event")
             if item.data.get("kind") == "body_settlement" and item.occurred_at == moment and item.agent_id == 1]
    return row


def pulse_of(record):
    """一条身体结算记录上不适脉冲的数额。"""
    return sum(flow["amount"] for flow in record.data["resource_flows"] if flow["cause"] == PULSE)


def balanced(record):
    """四项资源都满足「结算前」加上本记录的 source 分录、减去 drain 分录等于「结算后」。"""
    settlement, flows = record.data["body_settlement"], record.data["resource_flows"]
    for name in RESOURCES:
        delta = sum(flow["amount"] if flow["direction"] == "source" else -flow["amount"]
                    for flow in flows if flow["resource"] == name)
        assert settlement["after"][name] == pytest.approx(settlement["before"][name] + delta, abs=1e-9), name


def step(engine, label):
    """往前走一步：有决策机会就按实际活动处理，没有就推进到下一个边界。"""
    if engine.scheduling_state().ready_agent_ids:
        settle_decision(engine, label)
    else:
        advance_next(engine)


def until_free(engine, label):
    """推进并处理决策机会，直到人物有决策机会而手上没有进行中或待收尾的活动。"""
    for counter in range(500):
        if not engine.scheduling_state().ready_agent_ids:
            advance_next(engine)
            continue
        occupied = [item for item in engine.context.state.activities.values()
                    if item.status == "active" or item.status not in {"paused", "truncated"}
                    and item.concluded_at is None]
        if not occupied:
            return
        settle_decision(engine, f"{label}-free-{counter}")
    raise AssertionError("the person never became free")


def collect_at_station(engine, orders, label):
    """推进到这几单快递都到站，等人物空下来，开车去快递驿站，在那里点名「驿站取件」，同一次受理里领走全部包裹。"""
    reach(engine, max(order.arrival_due_at() for order in orders))
    until_free(engine, label)
    _, trip = act(engine, f"{label}-trip", travel("快递驿站", "驾车"))
    assert trip.status == "in_progress", trip.error_code
    finish_activity(engine, trip, f"{label}-arrived")
    assert {engine.context.state.deliveries[order.order_id].status for order in orders} == {"ready_for_pickup"}
    _, collected = act(engine, f"{label}-collect", do_at("快递驿站", "驿站取件"))
    assert collected.status == "in_progress", collected.error_code
    assert {engine.context.state.deliveries[order.order_id].status for order in orders} == {"delivered"}


def assert_no_receipt_line(engine, label):
    """下一次观察的进度层里没有收货品质记录；再过一次决策后，今天条目里也没有收货品质行；两处文字都没有胃口半句。"""
    observed = observe_only(engine, label)
    assert [row for row in observed["progress_layer"]["events"] if row["type"] == "receipt"] == []
    assert advance_until_ready(engine)
    settle_decision(engine, f"{label}-decision")
    today = observe_only(engine, f"{label}-today")["memory_layer"]["今天"]
    text = json.dumps([observed["progress_layer"], today], ensure_ascii=False)
    for phrase in ("：这份品质", "连着喝有些腻了", "连着吃有些腻了"):
        assert phrase not in text, phrase


def test_a_delivered_meal_writes_the_goods_and_the_selling_store_at_half(engine_factory):
    """在家点一份牛肉面外卖：送到那一秒写商品一行与实际卖出分店一行，两行的存量按这一份抽到的品质算得，分店一行按一半记，
    上次进食时刻都是收货那一秒；这是第一份，收货事件的 palate 为 null，resource_flows 只有补能。"""
    engine = engine_factory(mutate=tastes("medium", "medium", energy(1000.0)))
    _, [order] = delivered(engine, "noodles", "牛肉面")
    [received] = receipts(engine)
    quality, rows = received.data["quality"], table(engine)
    assert order.fulfillment == FulfillmentKind.DELIVERY and received.data["store_id"] == order.store_id
    assert received.data["palate"] is None
    assert [(flow["resource"], flow["direction"]) for flow in received.data["resource_flows"]] == [
        ("energy_kcal", "source")]
    assert set(rows.goods) == {"beef-noodles"} and set(rows.stores) == {order.store_id} and rows.contents == {}
    goods, store = rows.goods["beef-noodles"], rows.stores[order.store_id]
    assert stocks(goods) == pytest.approx(fresh(TASTE_ITEM_COEFFICIENT, quality), abs=1e-9)
    assert stocks(store) == pytest.approx(fresh(TASTE_STORE_COEFFICIENT, quality), abs=1e-9)
    assert stocks(store) == pytest.approx((goods.fatigue_stock / 2, goods.habit_stock / 2), abs=1e-9)
    assert goods.last_eaten_at == store.last_eaten_at == order.received_at == received.occurred_at


def test_a_store_pickup_writes_the_goods_and_the_store(engine_factory):
    """在四季便利到店买饭团：商品一行与四季便利一行都写，按这一份抽到的品质算得；上次进食时刻是购买完成那一秒。"""
    engine = engine_factory(mutate=tastes("medium", "medium", at_store))
    activity_id, [order] = bought(engine, "rice-ball", "饭团")
    [received] = receipts(engine)
    finished_at = engine.context.state.activities[activity_id].ended_at
    quality, rows = received.data["quality"], table(engine)
    assert (order.fulfillment, received.data["store_id"]) == (FulfillmentKind.PICKUP, "store")
    assert set(rows.goods) == {"rice-ball"} and set(rows.stores) == {"store"} and rows.contents == {}
    goods, store = rows.goods["rice-ball"], rows.stores["store"]
    assert stocks(goods) == pytest.approx(fresh(TASTE_ITEM_COEFFICIENT, quality), abs=1e-9)
    assert stocks(store) == pytest.approx(fresh(TASTE_STORE_COEFFICIENT, quality), abs=1e-9)
    assert goods.last_eaten_at == store.last_eaten_at == received.occurred_at == finished_at


def test_the_second_of_two_portions_is_judged_after_the_first(engine_factory):
    """中档的人一次点两份牛肉面：第一份没有结论；第二份读的是第一份写下之后的口味表，结论是腻，应得 0.06；它的
    resource_flows 依次是补能与原因 palate:verdict 的 source，后者数额等于证据的实得；顶层 applied 只等于补能那一条。"""
    engine = engine_factory(mutate=tastes("medium", "medium", energy(1000.0)))
    delivered(engine, "noodles", "牛肉面", "牛肉面")
    first, second = receipts(engine)
    palate = second.data["palate"]
    assert first.data["palate"] is None
    assert palate == {"verdict": "fatigued", "provided": pytest.approx(0.06, abs=1e-9), "applied": palate["applied"]}
    assert palate["applied"] > 0
    fed, palate_flow = second.data["resource_flows"]
    assert (fed["resource"], fed["direction"], fed["cause"]) == ("energy_kcal", "source", "settle:shared:energy_kcal")
    assert palate_flow == {"resource": "relaxation_need", "owner": "agent:1", "direction": "source",
                           "amount": palate["applied"], "cause": PALATE}
    assert second.data["applied"] == fed["amount"]


def test_a_tired_drink_is_relieved_before_the_palate_entry(engine_factory):
    """中档的人在四季便利一次买两份柠檬茶：第二份的分录依次是 goods:receipt 的 0.1 drain 与 palate:verdict 的 source；
    世界里的放松需要等于从那一秒的结算后起，按两份饮料、胃口那一笔的次序各自到界为止的结果（再加同一秒的脉冲）。"""
    engine = engine_factory(mutate=tastes("medium", "medium", at_store, relaxation(0.5)))
    bought(engine, "tea", "柠檬茶", "柠檬茶")
    first, second = receipts(engine)
    assert first.occurred_at == second.occurred_at
    record = body_settlement(engine, second.occurred_at)
    level = record.data["body_settlement"]["after"]["relaxation_need"] - pulse_of(record)
    level -= min(0.1, level)
    relieved = min(0.1, level)
    level -= relieved
    applied = min(0.06, 1.0 - level)
    level += applied
    assert first.data["palate"] is None and [flow["cause"] for flow in first.data["resource_flows"]] == [
        "goods:receipt"]
    palate = second.data["palate"]
    assert palate == {"verdict": "fatigued", "provided": pytest.approx(0.06, abs=1e-9),
                      "applied": pytest.approx(applied, abs=1e-9)}
    assert relieved == pytest.approx(0.1, abs=1e-9) and second.data["applied"] == pytest.approx(0.1, abs=1e-9)
    assert second.data["resource_flows"] == [
        {"resource": "relaxation_need", "owner": "agent:1", "direction": "drain", "amount": second.data["applied"],
         "cause": "goods:receipt"},
        {"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": palate["applied"],
         "cause": PALATE}]
    world = engine.context.state.agents[1].body.relaxation_need
    assert world == pytest.approx(level + pulse_of(record), abs=1e-9)


def test_a_third_different_portion_at_one_store_is_store_fatigued(engine_factory):
    """中档的人在四季便利一次买饭团、薯片、柠檬茶：三样东西各是新的一行，分店一行每份按一半记；按事件序号前两份没有
    结论，第三份时这家店已腻，结论为 store_fatigued。"""
    engine = engine_factory(mutate=tastes("medium", "medium", at_store))
    bought(engine, "three", "饭团", "薯片", "柠檬茶")
    rows = receipts(engine)
    assert len(rows) == 3 and {row.data["store_id"] for row in rows} == {"store"}
    assert [row.data["palate"] for row in rows[:2]] == [None, None]
    assert rows[2].data["palate"]["verdict"] == "store_fatigued"
    assert rows[2].data["resource_flows"][-1]["cause"] == PALATE


def test_goods_category_writes_no_row_and_no_palate_key(engine_factory):
    """中档的人在四季便利买扑克牌（商品类）：口味表不变，收货事件没有 palate 键。"""
    engine = engine_factory(mutate=tastes("medium", "medium", at_store))
    bought(engine, "cards", "扑克牌")
    [received] = receipts(engine)
    assert received.data["goods_id"] == "playing-cards" and "palate" not in received.data
    assert table(engine).model_dump() == TasteTable().model_dump()


def test_station_pickup_and_instant_write_only_the_goods_at_medium(engine_factory, tmp_path):
    """副本里一次在哔哩哔哩买盒装冷泡茶（驿站取件）与电子零食券（即时到账）：两份各写商品一行，厌倦存量 φ、习惯存量
    α·w("中")，没有商铺行；两条收货事件都带 palate 键，都没有 store_id 与 quality。"""
    engine = engine_factory(parcel_environment(tmp_path / "parcel"), mutate=tastes("medium", "medium", six_days))
    _, orders = bought(engine, "online", "盒装冷泡茶", "电子零食券", prefer="哔哩哔哩")
    kinds = {order.goods_id: order.fulfillment for order in orders}
    assert kinds == {"courier-tea": FulfillmentKind.STATION_PICKUP, "instant-snack": FulfillmentKind.INSTANT}
    collect_at_station(engine, [order for order in orders if order.goods_id == "courier-tea"], "parcel")
    by_goods = {row.data["goods_id"]: row for row in receipts(engine)}
    rows = table(engine)
    assert set(by_goods) == set(rows.goods) == {"courier-tea", "instant-snack"}
    assert rows.stores == {} and rows.contents == {}
    expected = (TASTE_FATIGUE_PER_PORTION["medium"], TASTE_HABIT_PER_PORTION["medium"] * TASTE_QUALITY_WEIGHTS["中"])
    for goods_id, received in by_goods.items():
        assert "palate" in received.data and not {"store_id", "quality"} & set(received.data)
        assert stocks(rows.goods[goods_id]) == pytest.approx(expected, abs=1e-9)
        assert rows.goods[goods_id].last_eaten_at == received.occurred_at


def test_a_tired_station_pickup_or_instant_portion_still_settles_the_entry(engine_factory, tmp_path):
    """中档：副本里一次驿站取件两份盒装冷泡茶；另一台引擎一次即时到账两份电子零食券。各自第二份的结论是腻，最后一条
    分录是原因 palate:verdict 的放松需要 source、数额等于证据的实得；这两种收货没有收货品质行，下一次观察的进度层与之后
    的今天条目里都没有它，也没有胃口半句。"""
    root = parcel_environment(tmp_path / "parcel")
    station = engine_factory(root, mutate=tastes("medium", "medium", six_days))
    _, orders = bought(station, "teas", "盒装冷泡茶", "盒装冷泡茶", prefer="哔哩哔哩")
    collect_at_station(station, orders, "teas")
    instant = engine_factory(root, mutate=tastes("medium", "medium"))
    bought(instant, "snacks", "电子零食券", "电子零食券", prefer="哔哩哔哩")
    for engine, goods_id in ((station, "courier-tea"), (instant, "instant-snack")):
        first, second = receipts(engine)
        palate = second.data["palate"]
        assert (first.data["goods_id"], second.data["goods_id"]) == (goods_id, goods_id)
        assert first.data["palate"] is None and palate["verdict"] == "fatigued" and palate["applied"] > 0
        assert second.data["resource_flows"][-1] == {"resource": "relaxation_need", "owner": "agent:1",
                                                     "direction": "source", "amount": palate["applied"],
                                                     "cause": PALATE}
        assert_no_receipt_line(engine, goods_id)


def test_a_delivered_order_settled_again_writes_nothing(engine_factory):
    """牛肉面送到之后，对已提交世界再调 settle_receipt：没有收货草稿，返回的世界就是原对象；对同一次购买再调
    complete_purchase、对同一张订单再调 deliver_order 也原样返回；三者的口味表与身体都与收货之后逐值相同。"""
    engine = engine_factory(mutate=tastes("medium", "medium", energy(1000.0)))
    activity_id, [order] = delivered(engine, "noodles", "牛肉面")
    state = engine.context.state
    person = state.agents[1]
    kept = (person.taste_table.model_dump(), person.body.model_dump())
    assert set(person.taste_table.goods) == {"beef-noodles"}
    again = settle_receipt(state, engine.context, order.order_id)
    assert again.receipts == () and again.state is state
    completed, drafts = StorefrontRuntime(engine.context).complete_purchase(state, state.activities[activity_id])
    assert drafts == [] and completed is state
    redelivered = deliver_order(state, engine.context, order.order_id)
    assert redelivered.receipts == () and redelivered.state is state
    for world in (again.state, completed, redelivered.state):
        assert (world.agents[1].taste_table.model_dump(), world.agents[1].body.model_dump()) == kept
    assert len(receipts(engine)) == 1


def test_a_restored_world_eats_the_same_portion(engine_factory):
    """中档的人先吃过一份牛肉面（等外卖时睡下，醒来收尾），再点第二份：取送达前的已提交世界，把时刻改到这张订单的到期
    那一秒，经规范 JSON 往返得到第二份世界；两份世界各结算这次收货，收货草稿的 data 逐值相同（含 palate，结论是腻），
    口味表也相同。"""
    engine = engine_factory(mutate=tastes("medium", "medium", energy(1000.0)))
    delivered(engine, "first", "牛肉面")
    until_free(engine, "first")
    _, [order] = bought(engine, "second", "牛肉面")
    assert engine.context.state.current_time < order.arrival_due_at() and order.status == "pending"
    committed = engine.context.state.model_copy(update={"current_time": order.arrival_due_at()}, deep=True)
    restored = WorldState.model_validate(json.loads(canonical_json(committed.model_dump(mode="json"))))
    outcomes = [settle_receipt(world, engine.context, order.order_id) for world in (committed, restored)]
    data = [outcome.receipts[0].data for outcome in outcomes]
    assert data[0] == data[1] and data[0]["palate"]["verdict"] == "fatigued"
    tables = [outcome.state.agents[1].taste_table.model_dump() for outcome in outcomes]
    assert tables[0] == tables[1] and tables[0] != committed.agents[1].taste_table.model_dump()


def test_reopening_after_a_checkpoint_keeps_the_table_and_eats_nothing_again(engine_factory, tmp_path):
    """牛肉面送到后写检查点、重新打开存储：口味表逐值相同，收货事件仍是一条；继续推进几步也不再写这一份。"""
    engine = engine_factory(mutate=tastes("medium", "medium", energy(1000.0)))
    delivered(engine, "noodles", "牛肉面")
    kept = table(engine).model_dump()
    assert set(kept["goods"]) == {"beef-noodles"} and len(receipts(engine)) == 1
    workspace = write_agent_workspace(tmp_path / "agent")
    engine.checkpoint({"agent:1": snapshot_directory(workspace, engine.context.store.assets)})
    inputs, run_dir = engine.context.inputs, engine.context.store.run_dir
    engine.close()
    reopened = LifeEngine.open(inputs, run_dir)
    try:
        assert table(reopened).model_dump() == kept and len(receipts(reopened)) == 1
        start = reopened.context.state.current_time
        for counter in itertools.count():
            if reopened.context.state.current_time > start + 3600:
                break
            step(reopened, f"after-{counter}")
        assert table(reopened).model_dump() == kept and len(receipts(reopened)) == 1
    finally:
        reopened.close()


def hungry_at_work(relaxation_need):
    """人物在公司、能量见底（清醒且饥饿即不适），初始放松需要给定，两档都是中档。"""
    def mutate(persona, config):
        persona["initial_state"]["location"] = "公司"
        persona["initial_state"]["relaxation_need"] = relaxation_need
        persona["initial_state"]["energy_kcal"] = 0.0
        persona["psychology"]["drives"]["repeat_fatigue"] = "medium"
        persona["psychology"]["drives"]["familiar_attachment"] = "medium"
    return mutate


def tired_lunch_at_work(engine_factory, relaxation_need):
    """饿着在公司整理数据两个半小时后点两份牛肉面外卖，推进到两份都送到的那一秒；返回引擎与第二份（被判腻的那一份）的
    收货事件。"""
    engine = engine_factory(mutate=hungry_at_work(relaxation_need))
    started = engine.context.state.current_time
    _, work = act(engine, "hungry-work", do_at("公司", "季度销售数据整理"))
    assert work.status == "in_progress", work.error_code
    reach(engine, started + 2 * 3600 + 1800)
    _, ordered = act(engine, "noodles", purchase("牛肉面", "牛肉面"))
    assert ordered.status == "in_progress", ordered.error_code
    order_ids = engine.context.state.activities[ordered.activity_id].data["order_ids"]
    reach(engine, max(engine.context.state.deliveries[key].arrival_due_at() for key in order_ids))
    first, second = receipts(engine)
    assert first.data["palate"] is None and second.data["palate"]["verdict"] == "fatigued"
    return engine, second


def test_a_discomfort_pulse_in_the_second_of_a_tired_meal_stays_within_one(engine_factory):
    """饿着上班的人一次点两份牛肉面，第二份腻。先跑一遍探测：两遍都从高于 0.6 的放松需要开始，整段不跨分级，边界与脉冲
    计费完全相同，送达那一秒的结算后 S 只差初值之差；据此把初值取到 S = 1 − 整份脉冲 / 2。前提：第二份的胃口实得大于 0，
    S 加整份脉冲会超过 1。断言：世界放松需要不超过 1；那条身体结算记录平衡；脉冲数额等于 min(0.10 h, 1 − S, 1 − W)，
    W 是收货之后的世界值；世界等于 W 加脉冲数额。"""
    probe, tired = tired_lunch_at_work(engine_factory, PROBE_RELAXATION)
    record = body_settlement(probe, tired.occurred_at)
    hours = (record.data["interval_end"] - record.data["interval_start"]) / 3600
    probed = record.data["body_settlement"]["after"]["relaxation_need"] - pulse_of(record)
    start = PROBE_RELAXATION + (1.0 - 0.10 * hours / 2) - probed
    assert 0.6 < start < 1.0
    engine, tired = tired_lunch_at_work(engine_factory, start)
    record = body_settlement(engine, tired.occurred_at)
    pulse = pulse_of(record)
    settled = record.data["body_settlement"]["after"]["relaxation_need"] - pulse
    assert record.data["interval_end"] - record.data["interval_start"] == round(hours * 3600)
    assert tired.data["palate"]["applied"] > 0 and settled + 0.10 * hours > 1.0
    world = settled + sum(flow["amount"] if flow["direction"] == "source" else -flow["amount"]
                          for row in receipts(engine) if row.occurred_at == tired.occurred_at
                          for flow in row.data["resource_flows"] if flow["resource"] == "relaxation_need")
    final = engine.context.state.agents[1].body.relaxation_need
    assert final <= 1.0
    balanced(record)
    assert pulse == pytest.approx(min(0.10 * hours, 1.0 - settled, 1.0 - world), abs=1e-9)
    assert final == pytest.approx(world + pulse, abs=1e-9)
