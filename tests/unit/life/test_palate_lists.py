"""口味表的读一侧：环境层的胃口清单 palate_lists 与交还人物的商品行的胃口结论 goods_palate，都只读换算、不写口味表
（docs/design/02-exchange-engine.md「吃腻与吃顺口」，docs/design/06-agent.md「环境层」）。

目录用夹具目录 loaded_catalog（没有回调状态，kit_goods() 为空）；食材包的几项另用 grocery_environment 的目录，那里
登记的 groceries 由扑克牌重置；同名的几项另用把两件内容改名「饭团」的样例环境副本。口味表直接构造。
"""

from tests.life.environment_inputs import copy_environment, grocery_environment, set_content
from worldmock.resource_engine.catalog.loader import load_catalog
from worldmock.simulation_engine.body.palate import _standing_rows, goods_palate, palate_lists
from worldmock.state.world.agent import AgentState, BodyState, TasteRow, TasteTable

#: 2026-01-01 12:00 UTC：口味表里各行的上次进食时刻，也是读取的时刻。
NOW = 1_767_268_800


def _agent(table: TasteTable) -> AgentState:
    """编号 1 的最小人物，带指定的口味表。"""
    body = BodyState(energy_kcal=1200.0, sleep_pressure=0.2, sleep_deficit_hours=0.0, sleep_need_hours=8.0,
                     chronotype_midsleep=3.5, social_need=0.3, relaxation_need=0.5,
                     social_need_growth_per_hour=0.05)
    return AgentState(agent_id=1, name="测试人物", location_id="home", balance_account_id="agent:1", body=body,
                      body_settled_at=0, next_decision_at=0, taste_table=table)


def _row(fatigue: float, habit: float, eaten_at: int = NOW) -> TasteRow:
    """口味表的一行。"""
    return TasteRow(fatigue_stock=fatigue, habit_stock=habit, last_eaten_at=eaten_at)


def _kit_catalog(tmp_path):
    """grocery_environment 的目录：扑克牌是食材包商品，纸巾不是。"""
    return load_catalog(grocery_environment(tmp_path / "kit") / "catalog", 7)


def _same_name_catalog(tmp_path):
    """样例环境的副本：内容 c-rest（家）与 topic-sales（公司）的标题都改为「饭团」，与商品饭团 rice-ball 同名；两件
    内容不共用地点类型，准入不把它们当作同名活动。"""
    root = copy_environment(tmp_path / "same-name")
    for content_id in ("c-rest", "topic-sales"):
        set_content(root, content_id, title="饭团")
    return load_catalog(root / "catalog", 7)


def test_an_empty_table_gives_two_empty_lists(loaded_catalog):
    """新人物的口味表为空：清单恰两键 fatigued、familiar，都为空。"""
    lists = palate_lists(_agent(TasteTable()), loaded_catalog, NOW)
    assert lists == {"fatigued": [], "familiar": []}
    assert list(lists) == ["fatigued", "familiar"]


def test_lists_are_ordered_by_stock_then_name(loaded_catalog, tmp_path):
    """腻的按厌倦存量从大到小；顺口的只列不腻的行，按习惯存量从大到小；存量相同按名称码点序（柠 < 测，一 < 四）；
    名称也相同时按行类（商品、供餐的事、商铺）与行键的先后。

    同名不去重：商品饭团与两件改名「饭团」的内容厌倦存量相同，各占清单一格，排在薯片（薯 < 饭）之后，第三个饭团在
    上限之外。存量与名称都相同的行在清单里只露出同一个名称，它们的先后由候选的次序（行类，再行键升序；口味表的
    映射故意不按行键插入）与稳定排序保留，候选次序用各不相同的习惯存量认出。"""
    table = TasteTable(
        goods={"rice-ball": _row(0.0, 2.0), "chips": _row(2.0, 0.0), "lemon-tea": _row(1.5, 0.0),
               "beef-noodles": _row(1.2, 5.0)},
        contents={"c-rest": _row(1.5, 0.0)},
        stores={"store": _row(0.0, 1.1), "noodle-1": _row(0.0, 1.1)})
    lists = palate_lists(_agent(table), loaded_catalog, NOW)
    assert lists["fatigued"] == ["薯片", "柠檬茶", "测试休息"]
    assert lists["familiar"] == ["饭团", "一心面馆", "四季便利"]
    assert "牛肉面" not in lists["familiar"]
    rows = _standing_rows(table, loaded_catalog, NOW)
    assert [row.name for row in rows] == ["牛肉面", "薯片", "柠檬茶", "饭团", "测试休息", "一心面馆", "四季便利"]
    same = _same_name_catalog(tmp_path)
    tied = TasteTable(goods={"rice-ball": _row(1.5, 0.1), "chips": _row(1.5, 0.0)},
                      contents={"topic-sales": _row(1.5, 0.3), "c-rest": _row(1.5, 0.2)})
    assert palate_lists(_agent(tied), same, NOW) == {"fatigued": ["薯片", "饭团", "饭团"], "familiar": []}
    candidates = [(row.name, row.stocks.habit) for row in _standing_rows(tied, same, NOW)]
    assert candidates == [("薯片", 0.0), ("饭团", 0.1), ("饭团", 0.2), ("饭团", 0.3)]


def test_each_list_keeps_three_names(loaded_catalog):
    """四个腻的行与四个顺口的行：两张清单各只列存量最大的三个名称。"""
    table = TasteTable(
        goods={"beef-noodles": _row(1.1, 0.0), "chips": _row(1.2, 0.0), "lemon-tea": _row(1.3, 0.0),
               "rice-ball": _row(1.4, 0.0)},
        contents={"c-rest": _row(0.0, 1.1), "c-chat": _row(0.0, 1.2)},
        stores={"store": _row(0.0, 1.3), "cafe": _row(0.0, 1.4)})
    lists = palate_lists(_agent(table), loaded_catalog, NOW)
    assert lists == {"fatigued": ["饭团", "柠檬茶", "薯片"], "familiar": ["三杯咖啡", "四季便利", "测试闲聊"]}


def test_each_row_kind_shows_its_catalog_name(tmp_path):
    """商品行写商品名（含食材包），供餐的事那一行写内容标题，商铺行写地点显示名。"""
    catalog = _kit_catalog(tmp_path)
    assert "playing-cards" in catalog.kit_goods()
    table = TasteTable(goods={"playing-cards": _row(1.5, 0.0), "lemon-tea": _row(1.4, 0.0)},
                       contents={"cook": _row(1.3, 0.0)}, stores={"noodle-1": _row(0.0, 1.2)})
    lists = palate_lists(_agent(table), catalog, NOW)
    assert lists == {"fatigued": ["扑克牌", "柠檬茶", "做饭"], "familiar": ["一心面馆"]}
    assert catalog.locations["noodle-1"].display_name == "一心面馆"


def test_a_row_leaves_the_list_when_it_decays(loaded_catalog):
    """同一张表在跌出两条线前后两个时刻给出不同清单：厌倦 1.4 的一行过 18 小时不再腻，习惯 1.05 的一行过两天不再顺口。"""
    table = TasteTable(goods={"lemon-tea": _row(1.4, 0.0)}, contents={"c-rest": _row(0.0, 1.05)})
    agent = _agent(table)
    assert palate_lists(agent, loaded_catalog, NOW) == {"fatigued": ["柠檬茶"], "familiar": ["测试休息"]}
    assert palate_lists(agent, loaded_catalog, NOW + 17 * 3600)["fatigued"] == ["柠檬茶"]
    assert palate_lists(agent, loaded_catalog, NOW + 18 * 3600)["fatigued"] == []
    assert palate_lists(agent, loaded_catalog, NOW + 2 * 86400) == {"fatigued": [], "familiar": []}


def test_reading_the_lists_a_hundred_times_changes_nothing(loaded_catalog):
    """同一时刻读 100 次清单，结果相同，口味表与人物逐值不变。"""
    table = TasteTable(goods={"lemon-tea": _row(1.4, 0.0, NOW - 3600)},
                       stores={"store": _row(0.2, 1.3, NOW - 7200)})
    agent = _agent(table)
    before_table, before_agent = table.model_dump(mode="json"), agent.model_dump(mode="json")
    readings = [palate_lists(agent, loaded_catalog, NOW) for _ in range(100)]
    assert readings == [{"fatigued": ["柠檬茶"], "familiar": ["四季便利"]}] * 100
    assert agent.taste_table.model_dump(mode="json") == before_table
    assert agent.model_dump(mode="json") == before_agent


def _row_of(goods_id: str, category: str, store_id: str | None = "store") -> dict:
    """交还人物的一行商品：只用到商品身份、这一行的店与品类。"""
    return {"goods_id": goods_id, "store_id": store_id, "category": category}


def test_goods_palate_priority(loaded_catalog, tmp_path):
    """商品腻且店腻是这样东西腻；店腻且商品顺口是这家店腻；只顺口是顺口；口味表里没有这件商品是尚未尝过；有行但两条线
    都不到没有结论；这一行没有店时不看店。纸巾（品类 goods、不是食材包）不判断；扑克牌（食材包）没有行时尚未尝过，
    商品行厌倦存量 1.4 时腻。"""
    tea = _row_of("lemon-tea", "drink")
    tired, familiar, plain = _row(1.2, 0.0), _row(0.0, 1.5), _row(0.5, 0.5)
    cases = [
        (TasteTable(goods={"lemon-tea": tired}, stores={"store": tired}), tea, "fatigued"),
        (TasteTable(goods={"lemon-tea": familiar}, stores={"store": tired}), tea, "store_fatigued"),
        (TasteTable(goods={"lemon-tea": familiar}), tea, "familiar"),
        (TasteTable(stores={"store": plain}), tea, "untried"),
        (TasteTable(goods={"lemon-tea": plain}, stores={"store": plain}), tea, None),
        (TasteTable(goods={"lemon-tea": familiar}, stores={"store": tired}), _row_of("lemon-tea", "drink", None),
         "familiar"),
        (TasteTable(goods={"lemon-tea": plain}, stores={"store": tired}), _row_of("lemon-tea", "drink", None), None),
    ]
    for table, row, expected in cases:
        assert goods_palate(_agent(table), loaded_catalog, row, NOW) == expected
    kits = _kit_catalog(tmp_path)
    assert goods_palate(_agent(TasteTable()), kits, _row_of("tissue", "goods"), NOW) is None
    cards = _row_of("playing-cards", "goods")
    assert goods_palate(_agent(TasteTable()), kits, cards, NOW) == "untried"
    assert goods_palate(_agent(TasteTable(goods={"playing-cards": _row(1.4, 0.0)})), kits, cards, NOW) == "fatigued"
