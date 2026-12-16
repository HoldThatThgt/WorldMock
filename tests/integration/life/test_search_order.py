"""搜索候选次序：可下单的在前，同一组内按随机键 search-order:{action_id}:{goods_id} 打散；同一次搜索翻页、换筛选条件时不变，两次搜索不同，恢复与重放相同，人设、口味表与余额不进次序（docs/design/04-simulation-engine.md「出行、内容与搜索」，docs/design/08-configuration.md「唯一种子与随机键」）。"""

from __future__ import annotations

from pathlib import Path

from tests.integration.runtime_fixtures import BRANCH_BALANCE, branch_of
from tests.life.conftest import action_identity, advance_next, search_world
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act
from worldmock.foundation.randomness import random_stream
from worldmock.simulation_engine.activities.search.search_catalog import SearchCatalogView
from worldmock.state.world.agent import TasteRow, TasteTable

#: 副本里加入的三十件「打散零食」的商品身份。
_ORDER_IDS = frozenset(f"order-snack-{index:02d}" for index in range(30))
#: search_goods 请求的底：关键词「打散零食」，不加任何筛选，一页 50 件。
_BASE_REQUEST = {"keywords": ["打散零食"], "category": None, "app": None, "store": None,
                 "max_price_yuan": None, "open_only": False, "limit": 50, "offset": 0}


def _order_environment(tmp_path: Path) -> Path:
    """样例环境副本加 30 件「打散零食」：单价各不相同，奇数号由面馆卖、偶数号由便利店卖；人在三杯咖啡时面馆那一半
    可经外卖下单，便利店那一半不可下单。"""
    root = copy_environment(tmp_path / "search-order")
    rows = catalog_rows(root, "merchant-catalog.jsonl")
    rows.extend({"category": "snack", "goods_id": f"order-snack-{index:02d}", "name": f"打散零食{index:02d}",
                 "price_fen": 300 + 10 * index, "store_kinds": ["restaurant" if index % 2 else "convenience_store"]}
                for index in range(30))
    write_catalog_rows(root, "merchant-catalog.jsonl", sorted(rows, key=lambda row: row["goods_id"]))
    return root


def _at_cafe(persona, config):
    """人物从三杯咖啡开始。"""
    del config
    persona["initial_state"]["location"] = "三杯咖啡"


def _tasting_at_cafe(persona, config):
    """人物从三杯咖啡开始，口味偏好写成「打散零食」，重样厌倦度与熟店依恋度都是 high。"""
    _at_cafe(persona, config)
    persona["psychology"]["preferences"]["food"] = ["打散零食"]
    persona["psychology"]["drives"]["repeat_fatigue"] = "high"
    persona["psychology"]["drives"]["familiar_attachment"] = "high"


def _due_search(engine, label: str):
    """以标签 label 搜「打散零食」并推进到这次搜索到期，返回唯一的（任务，只读视图）。"""
    _, started = act(engine, label, search_world("打散零食"))
    assert started.status == "in_progress", started.error_code
    while not engine.due_searches():
        advance_next(engine)
    [(task, view)] = engine.due_searches()
    return task, view


def _items(view, **changes) -> list[dict]:
    """在底请求上合入 changes 后调 search_goods，返回这一页的候选行。"""
    return view.search_goods({**_BASE_REQUEST, **changes})["items"]


def _ids(view, **changes) -> list[str]:
    """同 _items，只取这一页候选的商品身份。"""
    return [row["goods_id"] for row in _items(view, **changes)]


def _designed_order(random_state: str, action_id: str, items) -> list[str]:
    """按设计直接算出的次序，不调用生产帮手：每件取随机键 search-order:{action_id}:{goods_id} 那条流的第一个
    random() 作 draw，按 (not available, draw, goods_id) 升序。"""
    def key(row):
        draw = random_stream(random_state, f"search-order:{action_id}:{row['goods_id']}").random()
        return (not row["available"], draw, row["goods_id"])

    return [row["goods_id"] for row in sorted(items, key=key)]


def test_orderable_goods_come_first_and_each_group_follows_the_search_order_key(engine_factory, tmp_path):
    """在三杯咖啡搜「打散零食」：任务的动作身份是受理 search_world 的那条动作；恰 30 件候选，可下单的全在不可下单的
    之前；次序等于按随机键算出的设计次序，不是按单价排出的旧次序。"""
    engine = engine_factory(_order_environment(tmp_path), mutate=_at_cafe)
    task, view = _due_search(engine, "order")
    assert task.action_id == action_identity("order")
    items = _items(view)
    ids = [row["goods_id"] for row in items]
    assert len(ids) == 30 and set(ids) == _ORDER_IDS
    available = [row["available"] for row in items]
    assert True in available and False in available
    assert available == sorted(available, reverse=True)
    assert ids == _designed_order(engine.context.state.random_state, task.action_id, items)
    by_price = sorted(items, key=lambda row: (not row["available"], row["price_fen"], row["goods_id"]))
    assert ids != [row["goods_id"] for row in by_price]


def test_pages_and_filters_of_one_search_keep_every_goods_in_its_place(engine_factory, tmp_path):
    """同一次搜索里连查两次结果相同；limit 7 的五页依次相接恰是整表；换五种筛选条件，每次结果非空，并且是整表按
    同一商品集合过滤后的子序列。"""
    engine = engine_factory(_order_environment(tmp_path), mutate=_at_cafe)
    _, view = _due_search(engine, "order")
    whole = _ids(view)
    assert _ids(view) == whole
    pages = [_ids(view, limit=7, offset=offset) for offset in (0, 7, 14, 21, 28)]
    assert [goods_id for page in pages for goods_id in page] == whole
    for changes in ({"max_price_yuan": 4.5}, {"open_only": True}, {"category": "零食"},
                    {"keywords": ["打散零食0", "打散零食2"]}, {"store": "一心面馆"}):
        narrowed = _ids(view, **changes)
        assert narrowed, changes
        kept = set(narrowed)
        assert narrowed == [goods_id for goods_id in whole if goods_id in kept], changes


def test_two_searches_order_the_same_candidates_differently(engine_factory, tmp_path):
    """同一环境的两个引擎（random_state 相同）在同一起始时刻分别以 order-a、order-b 搜索：各件候选可不可下单完全相同，
    次序不同，各自等于用自己的动作身份算出的设计次序。"""
    root = _order_environment(tmp_path)
    first, second = engine_factory(root, mutate=_at_cafe), engine_factory(root, mutate=_at_cafe)
    assert first.context.state.random_state == second.context.state.random_state
    assert first.context.state.current_time == second.context.state.current_time
    task_a, view_a = _due_search(first, "order-a")
    task_b, view_b = _due_search(second, "order-b")
    items_a, items_b = _items(view_a), _items(view_b)
    assert ({row["goods_id"]: row["available"] for row in items_a}
            == {row["goods_id"]: row["available"] for row in items_b})
    ids_a, ids_b = [row["goods_id"] for row in items_a], [row["goods_id"] for row in items_b]
    assert ids_a != ids_b
    assert ids_a == _designed_order(first.context.state.random_state, task_a.action_id, items_a)
    assert ids_b == _designed_order(second.context.state.random_state, task_b.action_id, items_b)


def test_resume_and_replay_keep_the_order_of_a_running_search(engine_factory, tmp_path):
    """父运行以 order 开始搜索后写检查点，开出恢复分支与改了余额的重放分支：三个引擎各自推进到到期，动作身份相同；
    同一引擎两次重建视图次序相同；三个引擎的次序两两相等。"""
    parent = engine_factory(_order_environment(tmp_path), mutate=_at_cafe)
    observed, started = act(parent, "order", search_world("打散零食"))
    assert started.status == "in_progress", started.error_code
    branches = []
    try:
        branches.append(branch_of(parent, tmp_path / "resume", "resume", observed["observation_event_id"]))
        branches.append(branch_of(parent, tmp_path / "replay", "replay", observed["observation_event_id"]))
        replayed = branches[1]
        assert replayed.context.state.accounts["agent:1"] == BRANCH_BALANCE
        assert parent.context.state.accounts["agent:1"] != BRANCH_BALANCE
        orders = []
        for engine in (parent, *branches):
            while not engine.due_searches():
                advance_next(engine)
            [(task, view)] = engine.due_searches()
            assert task.action_id == action_identity("order")
            [(_, rebuilt)] = engine.due_searches()
            assert _ids(rebuilt) == _ids(view)
            orders.append(_ids(view))
        assert orders[0] == orders[1] == orders[2]
        assert set(orders[0]) == _ORDER_IDS
    finally:
        for branch in branches:
            branch.close()


def test_persona_tastes_and_the_taste_table_stay_out_of_the_order(engine_factory, tmp_path):
    """人设的口味偏好与两个口味档位不同的两个引擎以同一标签搜索，次序相同；把这一刻的世界深复制，给人物写满口味表
    （30 件候选、一心面馆与四季便利各一行，两个存量都是 5.0），用同一任务构造的视图查到的次序也相同。"""
    root = _order_environment(tmp_path)
    plain, tasting = engine_factory(root, mutate=_at_cafe), engine_factory(root, mutate=_tasting_at_cafe)
    psych = tasting.context.inputs.persona_by_id[1].psychology
    assert (psych.preferences.food, psych.drives.repeat_fatigue, psych.drives.familiar_attachment) == (
        ("打散零食",), "high", "high")
    assert plain.context.inputs.persona_by_id[1].psychology != psych
    task, view = _due_search(plain, "order")
    _, tasting_view = _due_search(tasting, "order")
    whole = _ids(view)
    assert _ids(tasting_view) == whole
    world = plain.context.state.model_copy(deep=True)
    now = world.current_time
    goods = {goods_id: TasteRow(fatigue_stock=5.0, habit_stock=5.0, last_eaten_at=now) for goods_id in whole}
    stores = {store_id: TasteRow(fatigue_stock=5.0, habit_stock=5.0, last_eaten_at=now)
              for store_id in ("noodle-1", "store")}
    world.agents[1] = world.agents[1].model_copy(
        update={"taste_table": TasteTable(goods=goods, stores=stores)}, deep=True)
    assert set(world.agents[1].taste_table.goods) == _ORDER_IDS
    assert _ids(SearchCatalogView(plain.context.inputs, world, task)) == whole
