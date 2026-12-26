"""口味表的写一侧与「换算到此刻」：settle_portion 按这一份之前的存量定胃口结论、结算放松需要那一笔、再写这样东西
那一行与卖出商铺那一行；stocks_at 只读换算一行（docs/design/02-exchange-engine.md「吃腻与吃顺口」）。

人物状态与人设口味都直接构造，不建引擎。
"""

import pytest

from worldmock.configuration.inputs.models import PsychologyDrivesConfig
from worldmock.exchange_engine.commerce.taste import TasteStocks, fed_stocks
from worldmock.exchange_engine.definitions.constants import (
    TASTE_FATIGUE_HALF_LIFE_SECONDS, TASTE_HABIT_HALF_LIFE_SECONDS, TASTE_HABIT_PER_PORTION, TASTE_QUALITY_WEIGHTS)
from worldmock.simulation_engine.body.palate import Portion, settle_portion, stocks_at
from worldmock.state.world.agent import AgentState, BodyState, TasteRow, TasteTable

#: 2026-01-01 12:00 UTC：用例里吃下一份的时刻。
NOW = 1_767_268_800


def _agent(table: TasteTable | None = None, relaxation_need: float = 0.5) -> AgentState:
    """编号 1、账户 agent:1 的最小人物，身体各项取合法值，带指定的口味表。"""
    body = BodyState(energy_kcal=1200.0, sleep_pressure=0.2, sleep_deficit_hours=0.0, sleep_need_hours=8.0,
                     chronotype_midsleep=3.5, social_need=0.3, relaxation_need=relaxation_need,
                     social_need_growth_per_hour=0.05)
    return AgentState(agent_id=1, name="测试人物", location_id="home", balance_account_id="agent:1", body=body,
                      body_settled_at=0, next_decision_at=0, taste_table=TasteTable() if table is None else table)


def _tastes(repeat_fatigue: str, familiar_attachment: str) -> PsychologyDrivesConfig:
    """只设两个口味档位与默认社交增长率的人设心理驱力配置。"""
    return PsychologyDrivesConfig(
        social_need_growth_per_hour=0.05,
        repeat_fatigue=repeat_fatigue,
        familiar_attachment=familiar_attachment,
        impulse_sensitivity="none",
    )


def _row(fatigue: float, habit: float, eaten_at: int = NOW) -> TasteRow:
    """口味表的一行。"""
    return TasteRow(fatigue_stock=fatigue, habit_stock=habit, last_eaten_at=eaten_at)


def _goods(key: str = "beef-noodles", store_id: str | None = None, quality: str | None = None) -> Portion:
    """记在商品行的一份。"""
    return Portion(kind="goods", key=key, store_id=store_id, quality=quality)


def _values(row: TasteRow) -> tuple:
    """一行的两个存量与上次进食时刻。"""
    return row.fatigue_stock, row.habit_stock, row.last_eaten_at


def test_stocks_at_converts_a_row_without_writing_it():
    """没有行时两个存量都是 0；有行时等于两条半衰期公式在离上次进食经过的秒数上的值；同一行同一时刻读 100 次结果
    相同，行与人物都不变。"""
    assert stocks_at(None, NOW) == TasteStocks(0.0, 0.0)
    agent = _agent(TasteTable(goods={"beef-noodles": _row(1.4, 0.3, NOW - 7 * 3600)}))
    row = agent.taste_table.goods["beef-noodles"]
    before_row, before_agent = row.model_dump(mode="json"), agent.model_dump(mode="json")
    elapsed = 7 * 3600
    expected = TasteStocks(1.4 * 2 ** (-elapsed / TASTE_FATIGUE_HALF_LIFE_SECONDS),
                           0.3 * 2 ** (-elapsed / TASTE_HABIT_HALF_LIFE_SECONDS))
    readings = [stocks_at(agent.taste_table.goods["beef-noodles"], NOW) for _ in range(100)]
    assert readings[0].fatigue == pytest.approx(expected.fatigue, abs=1e-12)
    assert readings[0].habit == pytest.approx(expected.habit, abs=1e-12)
    assert set(readings) == {readings[0]}
    assert row.model_dump(mode="json") == before_row
    assert agent.model_dump(mode="json") == before_agent


def test_the_first_portion_writes_the_item_and_the_store_at_half():
    """重样厌倦度与熟店依恋度都是中档，第一份到店品质好：没有结论、没有分录、身体不变；商品行 (1.4, 0.3)，
    卖出商铺那一行按一半记 (0.7, 0.15)，两行的上次进食时刻都是此刻；供餐的事那一类不变。"""
    agent = _agent()
    fed, evidence, flows = settle_portion(agent, _tastes("medium", "medium"),
                                          _goods(store_id="noodle-1", quality="好"), NOW)
    assert (evidence, flows) == (None, [])
    assert fed.body == agent.body
    goods, store = fed.taste_table.goods["beef-noodles"], fed.taste_table.stores["noodle-1"]
    assert _values(goods) == (pytest.approx(1.4, abs=1e-9), pytest.approx(0.3, abs=1e-9), NOW)
    assert _values(store) == (pytest.approx(0.7, abs=1e-9), pytest.approx(0.15, abs=1e-9), NOW)
    assert fed.taste_table.contents == {}


def test_a_portion_without_a_store_writes_no_store_row_and_counts_as_medium():
    """没有卖出商铺、没有品质的一份：不写商铺行，习惯存量按 α × w("中") 加；已有顺口的行时结论是顺口。"""
    tastes = _tastes("medium", "medium")
    fed, evidence, _ = settle_portion(_agent(), tastes, _goods(), NOW)
    assert fed.taste_table.stores == {}
    assert fed.taste_table.goods["beef-noodles"].habit_stock == pytest.approx(
        TASTE_HABIT_PER_PORTION["medium"] * TASTE_QUALITY_WEIGHTS["中"], abs=1e-12)
    assert evidence is None
    familiar = _agent(TasteTable(goods={"beef-noodles": _row(0.0, 1.2)}))
    fed, evidence, flows = settle_portion(familiar, tastes, _goods(), NOW)
    assert evidence["verdict"] == "familiar"
    assert [flow["direction"] for flow in flows] == ["drain"]
    assert fed.taste_table.stores == {}


def test_a_content_portion_writes_only_the_content_row():
    """记在供餐的事那一行的一份只写 contents，商品行与商铺行原样。"""
    table = TasteTable(goods={"lemon-tea": _row(0.5, 0.2)}, stores={"store": _row(0.3, 0.1)})
    fed, _, _ = settle_portion(_agent(table), _tastes("medium", "medium"),
                               Portion(kind="contents", key="c-rest", store_id=None, quality=None), NOW)
    assert list(fed.taste_table.contents) == ["c-rest"]
    assert _values(fed.taste_table.contents["c-rest"]) == (
        pytest.approx(1.4, abs=1e-9), pytest.approx(0.15, abs=1e-9), NOW)
    assert fed.taste_table.goods == table.goods
    assert fed.taste_table.stores == table.stores


def test_rows_are_converted_to_the_moment_before_adding():
    """已有一行吃于 t0，在 t 再吃一份：新存量等于把旧行换算到 t 之后再加这一份，上次进食时刻改为 t。"""
    old = _row(1.4, 0.3, NOW - 9 * 3600)
    fed, _, _ = settle_portion(_agent(TasteTable(goods={"beef-noodles": old})), _tastes("low", "high"),
                               _goods(quality="好"), NOW)
    expected = fed_stocks(stocks_at(old, NOW), 1.0, "low", "high", "好")
    row = fed.taste_table.goods["beef-noodles"]
    assert (row.fatigue_stock, row.habit_stock) == (expected.fatigue, expected.habit)
    assert row.last_eaten_at == NOW


def test_same_second_second_portion_is_judged_after_the_first():
    """同一秒同款两份：重样厌倦度中档的第二份吃前厌倦存量 1.4，结论是腻、放松需要加 0.06；低档的第二份吃前 0.75，
    没有结论。"""
    tastes = _tastes("medium", "none")
    first, evidence, _ = settle_portion(_agent(), tastes, _goods(), NOW)
    assert evidence is None
    assert stocks_at(first.taste_table.goods["beef-noodles"], NOW).fatigue == pytest.approx(1.4, abs=1e-9)
    second, evidence, _ = settle_portion(first, tastes, _goods(), NOW)
    assert evidence == {"verdict": "fatigued", "provided": 0.06, "applied": pytest.approx(0.06, abs=1e-9)}
    assert second.body.relaxation_need == pytest.approx(0.56, abs=1e-9)
    low = _tastes("low", "none")
    first, _, _ = settle_portion(_agent(), low, _goods(), NOW)
    assert stocks_at(first.taste_table.goods["beef-noodles"], NOW).fatigue == pytest.approx(0.75, abs=1e-9)
    _, evidence, flows = settle_portion(first, low, _goods(), NOW)
    assert (evidence, flows) == (None, [])


def test_a_tired_store_gives_store_fatigued_and_adds_to_relaxation():
    """商铺行的厌倦存量过了腻线、商品行为空：结论是这家店腻了，放松需要加 0.06，分录方向 source。"""
    agent = _agent(TasteTable(stores={"store": _row(1.0, 0.0)}))
    fed, evidence, flows = settle_portion(agent, _tastes("none", "none"), _goods("rice-ball", "store", "好"), NOW)
    assert evidence["verdict"] == "store_fatigued"
    assert fed.body.relaxation_need == pytest.approx(0.56, abs=1e-9)
    assert [(flow["direction"], flow["cause"]) for flow in flows] == [("source", "palate:verdict")]


def test_a_bad_portion_is_not_familiar():
    """习惯存量过了顺口线、不腻：品质好的一份是顺口并有一条 drain 分录；品质坏的一份没有结论、没有分录。"""
    agent = _agent(TasteTable(goods={"beef-noodles": _row(0.0, 1.5)}))
    tastes = _tastes("none", "none")
    _, evidence, flows = settle_portion(agent, tastes, _goods(store_id="noodle-1", quality="好"), NOW)
    assert evidence["verdict"] == "familiar"
    assert [flow["direction"] for flow in flows] == ["drain"]
    fed, evidence, flows = settle_portion(agent, tastes, _goods(store_id="noodle-1", quality="坏"), NOW)
    assert (evidence, flows) == (None, [])
    assert fed.body == agent.body


#: 让这一份得到各个结论的口味表：这样东西腻、卖它的店腻、这样东西顺口、什么都没有。
_TABLES = {
    "fatigued": TasteTable(goods={"beef-noodles": _row(1.2, 0.0)}),
    "store_fatigued": TasteTable(stores={"noodle-1": _row(1.2, 0.0)}),
    "familiar": TasteTable(goods={"beef-noodles": _row(0.0, 1.5)}),
    None: TasteTable(),
}
#: 到店、品质好的那一份。
_STORE_PORTION = Portion(kind="goods", key="beef-noodles", store_id="noodle-1", quality="好")


def _before_the_portion(case: str | None, need: float) -> tuple[AgentState, PsychologyDrivesConfig]:
    """这一份之前的人物与人设口味。third 是重样厌倦度高的人第 1、2 天中午各吃过一份同款（放松需要从 need 起），
    第三份在第 2 天同一秒吃，吃前厌倦存量 3.5859；其余情形是带 _TABLES 那张口味表、两个档位都是 none 的人。"""
    if case != "third":
        return _agent(_TABLES[case], need), _tastes("none", "none")
    tastes = _tastes("high", "none")
    tired, _, _ = settle_portion(_agent(relaxation_need=need), tastes, _STORE_PORTION, NOW - 86400)
    tired, _, _ = settle_portion(tired, tastes, _STORE_PORTION, NOW)
    assert stocks_at(tired.taste_table.goods["beef-noodles"], NOW).fatigue == pytest.approx(3.5859, abs=1e-4)
    return tired, tastes


@pytest.mark.parametrize(("case", "need", "after", "applied"), [
    pytest.param("fatigued", 0.5, 0.56, 0.06, id="fatigued-adds"),
    pytest.param("fatigued", 0.97, 1.0, 0.03, id="fatigued-up-to-one"),
    pytest.param("fatigued", 1.0, 1.0, 0.0, id="fatigued-at-one"),
    pytest.param("store_fatigued", 0.5, 0.56, 0.06, id="store-fatigued-adds"),
    pytest.param("familiar", 0.5, 0.45, 0.05, id="familiar-drains"),
    pytest.param("familiar", 0.02, 0.0, 0.02, id="familiar-down-to-zero"),
    pytest.param("familiar", 0.0, 0.0, 0.0, id="familiar-at-zero"),
    pytest.param(None, 0.5, 0.5, None, id="no-verdict"),
    pytest.param("third", 0.5, 0.62, 0.06, id="third-portion-far-past-the-line"),
])
def test_relaxation_entry_amounts_and_limits(case, need, after, applied):
    """胃口那一笔：腻（这样东西或这家店）加 0.06、顺口减 0.05，到 1 或到 0 为止；实得为 0 时证据照写、没有分录；没有
    结论就没有证据也没有分录；分录的数额恒等于证据的实得。数额与超出腻线多少无关：重样厌倦度高的人连吃两天、第二天
    同一秒再吃第三份（吃前厌倦存量 3.5859）仍恰加 0.06。"""
    agent, tastes = _before_the_portion(case, need)
    fed, evidence, flows = settle_portion(agent, tastes, _STORE_PORTION, NOW)
    assert fed.body.relaxation_need == pytest.approx(after, abs=1e-9)
    if case is None:
        assert (evidence, flows) == (None, [])
        return
    verdict = "fatigued" if case == "third" else case
    provided = 0.05 if verdict == "familiar" else 0.06
    assert evidence == {"verdict": verdict, "provided": provided, "applied": pytest.approx(applied, abs=1e-9)}
    assert [flow["amount"] for flow in flows] == ([evidence["applied"]] if applied else [])
    assert all(flow["amount"] == evidence["applied"] for flow in flows)
    if applied:
        [flow] = flows
        assert flow == {"resource": "relaxation_need", "owner": "agent:1",
                        "direction": "drain" if verdict == "familiar" else "source",
                        "amount": pytest.approx(applied, abs=1e-9), "cause": "palate:verdict"}


def test_rows_only_grow_and_a_none_none_persona_still_gets_rows():
    """两个档位都是 none 的人吃一份也建行，存量 (0.0, 0.0)，上次进食时刻是此刻，没有结论；一年后行还在，再吃一样别的
    东西，商品行只多不少。"""
    tastes = _tastes("none", "none")
    fed, evidence, _ = settle_portion(_agent(), tastes, _goods(store_id="noodle-1", quality="好"), NOW)
    assert evidence is None
    assert _values(fed.taste_table.goods["beef-noodles"]) == (0.0, 0.0, NOW)
    assert _values(fed.taste_table.stores["noodle-1"]) == (0.0, 0.0, NOW)
    later = NOW + 365 * 86400
    assert stocks_at(fed.taste_table.goods["beef-noodles"], later) == TasteStocks(0.0, 0.0)
    again, _, _ = settle_portion(fed, tastes, _goods("lemon-tea"), later)
    assert set(again.taste_table.goods) == {"beef-noodles", "lemon-tea"}
    assert again.taste_table.goods["beef-noodles"] == fed.taste_table.goods["beef-noodles"]
    assert set(again.taste_table.stores) == {"noodle-1"}


def test_settle_portion_leaves_the_input_agent_unchanged():
    """settle_portion 返回新人物，传入的人物逐值不变。"""
    agent = _agent(TasteTable(goods={"beef-noodles": _row(1.2, 1.5)}, stores={"noodle-1": _row(0.4, 0.2)}))
    before = agent.model_dump(mode="json")
    fed, _, _ = settle_portion(agent, _tastes("high", "high"), _goods(store_id="noodle-1", quality="好"), NOW)
    assert agent.model_dump(mode="json") == before
    assert fed.model_dump(mode="json") != before
