"""环境层的胃口：顶层键 palate 紧接 body、总是出现、只读换算口味表，变了整份进差量，不叫醒人物，个人助手的即时环境
不带它（docs/design/06-agent.md「环境层」）。

口味表用 stage_taste_table 布置，或经真实购买写下；人物档位在用例里设定，不依赖夹具人物。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import tomlkit

from tests.life.conftest import advance_next, advance_until_ready, ask_assistant, do_at, purchase
from tests.life.current_world import stage_moment, stage_taste_table
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, events, observe_only, until_ended
from worldmock.agents.assistant.assistant_prompt import assistant_user_message
from worldmock.agents.prompt.prompt_schemas import validate_layer
from worldmock.exchange_engine.commerce.taste import taste_feeling
from worldmock.exchange_engine.definitions.constants import TASTE_FATIGUE_HALF_LIFE_SECONDS
from worldmock.foundation.serialization import canonical_json
from worldmock.simulation_engine.body.palate import stocks_at
from worldmock.simulation_engine.observation.layers.environment_layer import environment_layer
from worldmock.simulation_engine.observation.layers.observe import ObservationBuilder
from worldmock.state.world.agent import TasteRow, TasteTable

#: 环境层的键序：palate 紧接 body，craving 紧接 palate，balance 紧接 craving，tomorrow 仍是最后一个键。
ENVIRONMENT_KEYS = [
    "layer", "observed_at", "body", "palate", "craving", "balance",
    "location", "weather", "temperature_c", "duty", "tomorrow",
]
#: 四项体感的键。
BODY_KEYS = {"appetite", "sleepiness", "relaxation", "social"}


def _rows(now: int) -> TasteTable:
    """一张三类行都有的口味表：饭团与四季便利吃腻了，柠檬茶不腻而吃顺口了，牛肉面两条线都没到。"""
    return TasteTable(
        goods={"rice-ball": TasteRow(fatigue_stock=2.0, habit_stock=0.1, last_eaten_at=now - 3600),
               "lemon-tea": TasteRow(fatigue_stock=0.2, habit_stock=1.6, last_eaten_at=now - 7200),
               "beef-noodles": TasteRow(fatigue_stock=0.5, habit_stock=0.5, last_eaten_at=now - 600)},
        stores={"store": TasteRow(fatigue_stock=1.2, habit_stock=0.0, last_eaten_at=now - 3600)})


#: _rows 在布置那一刻换算出的胃口：腻的按厌倦存量从大到小，顺口的按习惯存量从大到小。
STAGED_PALATE = {"fatigued": ["饭团", "四季便利"], "familiar": ["柠檬茶"]}


def _at_store_tasting(level: str, start: str | None = None):
    """运行配置：人物在四季便利开始，重样厌倦度为 level、熟店依恋度为 none；start 给出时改运行开始时刻。"""
    def mutate(persona, config):
        persona["initial_state"]["location"] = "四季便利"
        persona["psychology"]["drives"]["repeat_fatigue"] = level
        persona["psychology"]["drives"]["familiar_attachment"] = "none"
        if start is not None:
            config["start_time"] = datetime.fromisoformat(f"{start}+08:00")
    return mutate


def _assistant_environment(root: Path) -> Path:
    """复制单人环境并登记 ChatGPT 个人助手应用及其模型路由。"""
    copy_environment(root)
    apps = catalog_rows(root, "app-catalog.jsonl")
    apps.append({"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"})
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda row: row["app_id"]))
    path = root / "config.toml"
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    document["model_routing"]["assistant"] = "reasoner"
    document["model_routing"]["assistant_apps"] = {"chatgpt": "reasoner"}
    path.write_bytes(tomlkit.dumps(document).encode("utf-8"))
    return root


def test_the_environment_layer_carries_palate_after_body(engine_factory):
    """新人物的环境层键序是 layer、observed_at、body、palate、location、weather、duty、tomorrow；palate 是两张空清单，
    整层通过环境层 Schema。"""
    engine = engine_factory()
    layer = observe_only(engine)["environment_layer"]
    assert list(layer) == ENVIRONMENT_KEYS
    assert layer["palate"] == {"fatigued": [], "familiar": []}
    validate_layer(layer)


def test_a_tired_item_is_listed_and_leaves_after_it_decays(engine_factory):
    """重样厌倦度中档的人在四季便利买一份饭团：收到之后的下一次观察 fatigued 恰是「饭团」（店那一行按一半记，没到腻线）；
    收到之后 17 小时仍在，18 小时后厌倦存量跌出腻线，清单变空；观察不写口味表。"""
    engine = engine_factory(mutate=_at_store_tasting("medium", "2026-01-05T05:00:00"))
    _, bought = act(engine, "rice", purchase("饭团"))
    assert bought.status == "in_progress", bought.error_code
    until_ended(engine, bought.activity_id)
    [receipt] = [event for event in events(engine, "environment_event") if event.data.get("kind") == "goods_received"]
    assert observe_only(engine)["environment_layer"]["palate"] == {"fatigued": ["饭团"], "familiar": []}
    table = engine.context.state.agents[1].taste_table
    row = table.goods["rice-ball"]
    assert row.last_eaten_at == receipt.occurred_at
    for hours, listed in ((17, ["饭团"]), (18, [])):
        moment = receipt.occurred_at + hours * 3600
        stage_moment(engine, moment)
        assert observe_only(engine)["environment_layer"]["palate"] == {"fatigued": listed, "familiar": []}
        assert (taste_feeling(stocks_at(row, moment)) == "fatigued") == bool(listed)
        assert engine.context.state.agents[1].taste_table == table


def test_the_palate_is_shown_when_not_hungry(engine_factory):
    """同一张口味表：能量充足、饥饿体感是「不饿」的人照样看到 palate；能量低、饿着的人看到同样的两张清单；直接按两种体感
    分级重算环境层也一样。"""
    def hungry(persona, config):
        persona["initial_state"]["energy_kcal"] = 600.0

    full, starving = engine_factory(), engine_factory(mutate=hungry)
    for engine in (full, starving):
        stage_taste_table(engine, _rows(engine.context.state.current_time))
    sated, peckish = observe_only(full), observe_only(starving)
    assert sated["body"]["levels"]["appetite"] == "不饿"
    assert peckish["body"]["levels"]["appetite"] != "不饿"
    assert sated["environment_layer"]["palate"] == peckish["environment_layer"]["palate"] == STAGED_PALATE
    context = full.observations._layer_context(full.context.state.agents[1], [])
    levels = dict(sated["body"]["levels"])
    for appetite in ("不饿", "饿"):
        assert environment_layer(context, {**levels, "appetite": appetite})["palate"] == STAGED_PALATE


def test_observing_a_hundred_times_keeps_the_palate(engine_factory):
    """同一时刻完整观察 100 次：每次的 palate 都相同，世界的规范 JSON 与事件序号都不变。"""
    engine = engine_factory()
    stage_taste_table(engine, _rows(engine.context.state.current_time))
    world, last = canonical_json(engine.context.state.model_dump(mode="json")), engine.context.store.last_event_seq
    agent = engine.context.state.agents[1]
    palates = [engine.observations._observation_data(agent)["environment_layer"]["palate"] for _ in range(100)]
    assert palates == [STAGED_PALATE] * 100
    assert canonical_json(engine.context.state.model_dump(mode="json")) == world
    assert engine.context.store.last_event_seq == last


def test_the_sandbox_recomputes_the_same_palate(engine_factory):
    """沙盒重算（sandbox_layers）与完整观察用同一个函数：同一世界上两者的 palate 相同。"""
    engine = engine_factory()
    stage_taste_table(engine, _rows(engine.context.state.current_time))
    observed = observe_only(engine)
    recomputed = engine.observations.sandbox_layers(engine.context.state, observed)
    assert recomputed["environment_layer"]["palate"] == observed["environment_layer"]["palate"] == STAGED_PALATE


def test_a_palate_change_alone_does_not_wake_the_persona(engine_factory):
    """两台引擎只差口味表一行：饭团那一行布置时刚过腻线、一分钟后跌回线下，习惯存量已过顺口线。两边同样在家做 15 分钟
    测试休息再推进到下一次决策：决策时刻、下次决策时刻与待处理的唤醒原因都相同，决策参照恰是四项体感；而胃口清单不同，
    且有那一行的引擎在这段时间里从「腻」变成了「顺口」。"""
    plain, tasted = engine_factory(), engine_factory()
    now = plain.context.state.current_time
    crossing = now + 60
    stage_taste_table(plain, TasteTable())
    stage_taste_table(tasted, TasteTable(goods={"rice-ball": TasteRow(
        fatigue_stock=2 ** (60 / TASTE_FATIGUE_HALF_LIFE_SECONDS), habit_stock=1.5, last_eaten_at=now)}))
    assert observe_only(tasted)["environment_layer"]["palate"] == {"fatigued": ["饭团"], "familiar": []}
    for engine in (plain, tasted):
        _, rest = act(engine, "rest", do_at("家", "测试休息"))
        assert rest.status == "in_progress", rest.error_code
        assert advance_until_ready(engine)
    assert plain.context.state.current_time == tasted.context.state.current_time >= crossing
    first, second = plain.context.state.agents[1], tasted.context.state.agents[1]
    assert first.next_decision_at == second.next_decision_at
    assert first.pending_wake_reasons == second.pending_wake_reasons
    assert first.felt_bands_at_last_decision == second.felt_bands_at_last_decision
    assert set(second.felt_bands_at_last_decision) == BODY_KEYS
    assert observe_only(plain)["environment_layer"]["palate"] == {"fatigued": [], "familiar": []}
    assert observe_only(tasted)["environment_layer"]["palate"] == {"fatigued": [], "familiar": ["饭团"]}


def test_a_palate_change_is_delivered_whole(engine_factory):
    """同一时刻只改口味表前后两次观察：环境层差量恰是整个 palate 对象（两张清单一起）；口味表不变再观察一次，差量里
    没有环境层。"""
    engine = engine_factory()
    before = observe_only(engine)
    stage_taste_table(engine, _rows(engine.context.state.current_time))
    after = observe_only(engine)
    assert ObservationBuilder.layer_changes(before, after)["环境层"] == {"palate": STAGED_PALATE}
    again = observe_only(engine)
    assert "环境层" not in ObservationBuilder.layer_changes(after, again)


def test_the_assistant_environment_carries_palate_and_craving(engine_factory, tmp_path):
    """口味表里饭团吃腻了、人物的环境层列着它时咨询个人助手：子会话首条消息的 environment 同步携带 palate 与 craving。"""
    engine = engine_factory(_assistant_environment(tmp_path / "assistant"))
    stage_taste_table(engine, _rows(engine.context.state.current_time))
    assert observe_only(engine)["environment_layer"]["palate"] == STAGED_PALATE
    _, asked = act(engine, "ask", ask_assistant("ChatGPT", "中午吃点什么好"))
    assert asked.status == "in_progress", asked.error_code
    while not engine.due_assistants():
        advance_next(engine)
    [(task, _)] = engine.due_assistants()
    payload = json.loads(assistant_user_message(task)["content"])
    assert payload["environment"]["palate"] == STAGED_PALATE
    assert payload["environment"]["craving"] == {"on_mind": [], "itching": []}


def test_balance_is_shown_in_environment_layer_and_delivered_on_payment(engine_factory):
    """环境层直接展示 money_phrase 形态的可用余额 balance，且消费扣款后经环境层差量实时交付最新 balance。"""
    engine = engine_factory(mutate=_at_store_tasting("medium", "2026-01-05T08:00:00"))
    before = observe_only(engine)
    assert before["environment_layer"]["balance"] == "2000 元"
    validate_layer(before["environment_layer"])
    _, bought = act(engine, "rice-bal", purchase("饭团"))
    assert bought.status == "in_progress", bought.error_code
    until_ended(engine, bought.activity_id)
    after = observe_only(engine)
    assert after["environment_layer"]["balance"] != before["environment_layer"]["balance"]
    delta = ObservationBuilder.layer_changes(before, after)
    assert delta["环境层"]["balance"] == after["environment_layer"]["balance"]
    assert "balance_fen" not in json.dumps(after["environment_layer"], ensure_ascii=False)
