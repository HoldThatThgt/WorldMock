"""在地点做完一件供餐的事：做到末端的那一秒吃下一份，没用食材包时记在刚做完的那条内容自己那一行（系列是供餐的那一集），
没有商铺行，品质按中计；提前结束、运行截止时没做完都不记，再做一遍再记一份，胃口结论作为完成效果的第四个成员 palate。

都经真实请求、引擎与 SQLite：样例环境副本 meal_environment 里「测试休息」供一餐，家的三集系列「做晚饭」只有《吃晚饭》
供一餐（docs/design/04-simulation-engine.md「出行、内容与搜索」，02-exchange-engine.md「吃腻与吃顺口」）。人物档位在用例里
设定，没写档位的用例两档都取中档；期望值用口味常数与 stocks_at 算出。
"""

from __future__ import annotations

import itertools

import pytest

from tests.integration.runtime_fixtures import write_agent_workspace
from tests.life.conftest import advance_next, advance_until_ready, conclude_request, do_at
from tests.life.environment_inputs import meal_environment, set_content
from tests.life.environment_runtime import (
    act,
    events,
    every_five_minutes,
    one_hour,
    reach,
    settle_decision,
    until_ended,
)
from worldmock.exchange_engine.definitions.constants import (
    TASTE_FATIGUE_PER_PORTION,
    TASTE_HABIT_PER_PORTION,
    TASTE_QUALITY_WEIGHTS,
)
from worldmock.recording_engine.storage.checkpoint import snapshot_directory
from worldmock.simulation_engine.body.palate import stocks_at
from worldmock.simulation_engine.engine import LifeEngine
from worldmock.state.world.agent import TasteRow, TasteTable

#: 完成效果证据的四个成员。
MEMBERS = {"food", "relaxation_relief", "social_relief", "palate"}


def tastes(repeat_fatigue="medium", familiar_attachment="medium", *more):
    """运行配置：人物声明的重样厌倦度与熟店依恋度，再叠加别的配置。"""
    def mutate(persona, config):
        persona["psychology"]["drives"]["repeat_fatigue"] = repeat_fatigue
        persona["psychology"]["drives"]["familiar_attachment"] = familiar_attachment
        for item in more:
            item(persona, config)
    return mutate


def energy(kcal):
    """运行配置：初始能量，给几顿饭的补能留出余量。"""
    def mutate(persona, config):
        persona["initial_state"]["energy_kcal"] = kcal
    return mutate


def meal_engine(engine_factory, tmp_path, mutate, change=None):
    """meal_environment 副本上的真实引擎；change(root) 在副本上再改几行，mutate 改人设与运行配置。"""
    root = meal_environment(tmp_path / "meal")
    if change is not None:
        change(root)
    return engine_factory(root, mutate=mutate)


def table(engine):
    """人物此刻的口味表。"""
    return engine.context.state.agents[1].taste_table


def stocks(row):
    """口味表一行的两个存量（厌倦，习惯）。"""
    return row.fatigue_stock, row.habit_stock


def one_portion(level="medium"):
    """尚未尝过的一行吃下一份没有品质（按中计）的供餐的事之后的两个存量（厌倦，习惯）。"""
    return TASTE_FATIGUE_PER_PORTION[level], TASTE_HABIT_PER_PORTION[level] * TASTE_QUALITY_WEIGHTS["中"]


def finished(engine, activity_id):
    """这项活动里内容做到末端的那几条 activity_progress。"""
    return [row for row in events(engine, "activity_progress")
            if row.activity_id == activity_id and row.data.get("content", {}).get("completed")]


def with_palate(engine):
    """完成效果证据里带 palate 成员的 activity_progress。"""
    return [row for row in events(engine, "activity_progress")
            if "palate" in ((row.data.get("content") or {}).get("completion_effects") or {})]


def conclude(engine, activity_id, label):
    """按本人活动名收尾一项活动。"""
    name = engine.context.state.activities[activity_id].name
    _, concluded = act(engine, label, conclude_request(name), "conclude_activity")
    assert concluded.status == "completed", concluded.error_code


def eat_rest(engine, label):
    """点名「测试休息」做到末端并收尾；返回它做完的那条 activity_progress。"""
    _, rest = act(engine, label, do_at("家", "测试休息"))
    assert rest.status == "in_progress", rest.error_code
    until_ended(engine, rest.activity_id)
    [done] = finished(engine, rest.activity_id)
    conclude(engine, rest.activity_id, f"{label}-conclude")
    return done


def test_a_finished_meal_writes_the_content_row(engine_factory, tmp_path):
    """做完「测试休息」：写 contents["c-rest"]，厌倦存量 φ、习惯存量 α·w("中")，上次进食时刻是做完那一秒；商品行与商铺行
    不变；completion_effects 恰四个成员，这是第一份，palate 为 null。"""
    engine = meal_engine(engine_factory, tmp_path, tastes())
    done = eat_rest(engine, "rest")
    effects = done.data["content"]["completion_effects"]
    rows = table(engine)
    assert set(effects) == MEMBERS and effects["food"] is not None and effects["palate"] is None
    assert set(rows.contents) == {"c-rest"} and rows.goods == {} and rows.stores == {}
    assert stocks(rows.contents["c-rest"]) == pytest.approx(one_portion(), abs=1e-9)
    assert rows.contents["c-rest"].last_eaten_at == done.occurred_at


def test_ending_early_writes_nothing(engine_factory, tmp_path):
    """「测试休息」做 5 分钟就收尾：口味表不变，这项活动的内容证据里 completion_effects 都为 null。"""
    engine = meal_engine(engine_factory, tmp_path, tastes("medium", "medium", every_five_minutes))
    _, rest = act(engine, "rest", do_at("家", "测试休息"))
    assert rest.status == "in_progress", rest.error_code
    assert advance_until_ready(engine)
    conclude(engine, rest.activity_id, "end")
    assert engine.context.state.activities[rest.activity_id].status == "cancelled"
    assert table(engine).model_dump() == TasteTable().model_dump()
    rows = [row for row in events(engine, "activity_progress")
            if row.activity_id == rest.activity_id and "content" in row.data]
    assert rows and all(row.data["content"]["completion_effects"] is None for row in rows)


def test_doing_it_again_writes_again_and_judges_on_the_first(engine_factory, tmp_path):
    """中档的人连做两次「测试休息」：第二次读的是第一次写下的那一行换算到此刻的存量，结论为腻；resource_flows 依次是
    energy_kcal 补能与 palate:verdict 的 source，后者数额等于证据的实得；那一行是换算后的存量再加一份。"""
    engine = meal_engine(engine_factory, tmp_path, tastes("medium", "medium", energy(1000.0)))
    first = eat_rest(engine, "first")
    second = eat_rest(engine, "second")
    assert first.data["content"]["completion_effects"]["palate"] is None
    effects = second.data["content"]["completion_effects"]
    palate = effects["palate"]
    assert palate == {"verdict": "fatigued", "provided": pytest.approx(0.06, abs=1e-9), "applied": palate["applied"]}
    assert palate["applied"] > 0 and effects["food"]["applied"] > 0
    assert second.data["resource_flows"][:2] == [
        {"resource": "energy_kcal", "owner": "agent:1", "direction": "source", "amount": effects["food"]["applied"],
         "cause": "settle:shared:energy_kcal"},
        {"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": palate["applied"],
         "cause": "palate:verdict"}]
    fatigue, habit = one_portion()
    before = stocks_at(TasteRow(fatigue_stock=fatigue, habit_stock=habit, last_eaten_at=first.occurred_at),
                       second.occurred_at)
    row = table(engine).contents["c-rest"]
    assert stocks(row) == pytest.approx((before.fatigue + fatigue, before.habit + habit), abs=1e-9)
    assert row.last_eaten_at == second.occurred_at


def test_a_series_writes_only_its_meal_episode(engine_factory, tmp_path):
    """做完三集「做晚饭」：只写 contents["dinner-2-eat"]（供餐的那一集），时刻是那一集做完那一秒；三条做完的
    activity_progress 里只有那一集的 completion_effects 不为 null。"""
    engine = meal_engine(engine_factory, tmp_path, tastes())
    _, dinner = act(engine, "dinner", do_at("家", "做晚饭"))
    assert dinner.status == "in_progress", dinner.error_code
    until_ended(engine, dinner.activity_id)
    rows = finished(engine, dinner.activity_id)
    assert [row.data["content"]["content_id"] for row in rows] == ["dinner-1-cook", "dinner-2-eat", "dinner-3-wash"]
    assert [row.data["content"]["completion_effects"] is not None for row in rows] == [False, True, False]
    taste = table(engine)
    assert set(taste.contents) == {"dinner-2-eat"} and taste.goods == {} and taste.stores == {}
    assert stocks(taste.contents["dinner-2-eat"]) == pytest.approx(one_portion(), abs=1e-9)
    assert taste.contents["dinner-2-eat"].last_eaten_at == rows[1].occurred_at


@pytest.mark.parametrize("seconds,settles", [(3600, True), (3601, False)], ids=["finished-at-the-cut-off", "cut-short"])
def test_the_run_cut_off_writes_only_a_meal_finished_by_then(engine_factory, tmp_path, seconds, settles):
    """一小时的运行里点名时长 seconds 的「测试休息」：恰在截止那一秒做完写一行（时刻是截止那一秒），被截断的口味表不变。"""
    change = lambda root: set_content(root, "c-rest", duration_seconds=seconds)
    engine = meal_engine(engine_factory, tmp_path, tastes("medium", "medium", one_hour), change)
    _, rest = act(engine, "rest", do_at("家", "测试休息"))
    assert rest.status == "in_progress", rest.error_code
    reach(engine, engine.context.state.end_time)
    assert engine.context.state.activities[rest.activity_id].status == ("completed" if settles else "truncated")
    taste = table(engine)
    if settles:
        assert set(taste.contents) == {"c-rest"} and taste.goods == {} and taste.stores == {}
        assert taste.contents["c-rest"].last_eaten_at == engine.context.state.end_time
    else:
        assert taste.model_dump() == TasteTable().model_dump()


def test_a_meal_never_writes_a_store_row(engine_factory, tmp_path):
    """两档都高的人连做三次「测试休息」：每次做完后 stores 都为空；三份的结论依次是没有、腻、腻，没有一份是
    store_fatigued。"""
    engine = meal_engine(engine_factory, tmp_path, tastes("high", "high", energy(500.0)))
    verdicts = []
    for label in ("first", "second", "third"):
        palate = eat_rest(engine, label).data["content"]["completion_effects"]["palate"]
        verdicts.append(None if palate is None else palate["verdict"])
        assert table(engine).stores == {}
    assert verdicts == [None, "fatigued", "fatigued"]


def test_reopening_after_a_checkpoint_does_not_eat_the_meal_again(engine_factory, tmp_path):
    """「测试休息」做到一半写检查点、重新打开存储、做完并再推进一会儿：那一行只含一份的存量，带 palate 的完成证据只有一条。"""
    engine = meal_engine(engine_factory, tmp_path, tastes("medium", "medium", every_five_minutes))
    _, rest = act(engine, "rest", do_at("家", "测试休息"))
    assert rest.status == "in_progress", rest.error_code
    assert advance_until_ready(engine)
    workspace = write_agent_workspace(tmp_path / "agent")
    engine.checkpoint({"agent:1": snapshot_directory(workspace, engine.context.store.assets)})
    inputs, run_dir = engine.context.inputs, engine.context.store.run_dir
    engine.close()
    reopened = LifeEngine.open(inputs, run_dir)
    try:
        assert table(reopened).model_dump() == TasteTable().model_dump()
        until_ended(reopened, rest.activity_id)
        [done] = finished(reopened, rest.activity_id)
        conclude(reopened, rest.activity_id, "conclude")
        for counter in itertools.count():
            if reopened.context.state.current_time > done.occurred_at + 1800:
                break
            if reopened.scheduling_state().ready_agent_ids:
                settle_decision(reopened, f"after-{counter}")
            else:
                advance_next(reopened)
        taste = table(reopened)
        assert set(taste.contents) == {"c-rest"} and taste.contents["c-rest"].last_eaten_at == done.occurred_at
        assert stocks(taste.contents["c-rest"]) == pytest.approx(one_portion(), abs=1e-9)
        assert with_palate(reopened) == [done]
    finally:
        reopened.close()
