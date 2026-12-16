"""胃口的隔离与不泄漏：搜索与个人助手子会话收到的全部消息与工具回执里没有胃口短语，子会话的报价行没有 palate；
人物收到的各层里没有口味表的存量、档位代码与机器结论代码（docs/design/06-agent.md「LLM Search Session 与 Fact Guard」
「个人助手子会话」，docs/design/04-simulation-engine.md「搜索」）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import tomlkit

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from tests.integration.runtime.current_contract_fixtures import ScriptedModel, ToolResponse, resolved_binding  # noqa: E402
from tests.life.conftest import (  # noqa: E402
    SEARCH_TOOL,
    SIDE_TOOL,
    advance_next,
    ask_assistant,
    search_world,
    side_arguments,
    stage_day_plan,
    use_app,
)
from tests.life.current_world import stage_taste_table  # noqa: E402
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows  # noqa: E402
from tests.life.environment_runtime import act  # noqa: E402
from worldmock.agents.assistant.assistant_session import AssistantSessionRunner  # noqa: E402
from worldmock.agents.life_agent import LifeAgent, person_inputs  # noqa: E402
from worldmock.agents.prompt import prompt_capacity  # noqa: E402
from worldmock.agents.prompt.life_prompt import user_layer  # noqa: E402
from worldmock.agents.search.search_session import SearchSessionRunner  # noqa: E402
from worldmock.configuration.model.model_registry import ModelRegistry  # noqa: E402
from worldmock.configuration.persona.role import (  # noqa: E402
    FAMILIAR_ATTACHMENT_TEXTS,
    REPEAT_FATIGUE_TEXTS,
)
from worldmock.exchange_engine.definitions.constants import TASTE_FAMILIAR_LINE, TASTE_FATIGUE_LINE  # noqa: E402
from worldmock.simulation_engine.activities.search.search_catalog import project_goods_row  # noqa: E402
from worldmock.simulation_engine.observation.memory.days import published_today  # noqa: E402
from worldmock.simulation_engine.observation.memory.entries import entry_full  # noqa: E402
from worldmock.state.decisions.barrier import SearchSessionOutcome  # noqa: E402
from worldmock.state.interaction.actions import ASSISTANT_TOOL  # noqa: E402
from worldmock.state.world.agent import TasteRow, TasteTable  # noqa: E402

#: 结果行的七个胃口写法（逐字写出，不从生产表取）。
_ROW_PHRASES = ("刚吃过有点腻", "刚喝过有点腻", "这家店最近吃得多", "这家店最近喝得多", "常吃顺口", "常喝顺口", "尚未尝过")
#: 四件商品依次让四个结论成立：柠檬茶的商品行腻、薯片卖出商铺的商铺行腻、牛肉面的商品行顺口、饭团没有行。
_FOUR = ("lemon-tea", "chips", "beef-noodles", "rice-ball")
#: 四件商品各自的结论代码，与 _FOUR 依次对应。
_FOUR_VERDICTS = ["fatigued", "store_fatigued", "familiar", "untried"]
#: 子会话里按名称查这四件商品的 search_goods 参数。
_GOODS_QUERY = {"keywords": ["柠檬茶", "薯片", "牛肉面", "饭团"], "category": None, "app": None, "store": None,
                "max_price_yuan": None, "open_only": False, "limit": 20, "offset": 0}
#: 子会话里查三杯咖啡的 search_places 参数。
_PLACE_QUERY = {"keywords": ["三杯咖啡"], "kind": None, "open_only": False, "limit": 10, "offset": 0}


@pytest.fixture(autouse=True)
def _fixed_context_window(monkeypatch) -> None:
    """@brief 固定模型上下文窗口容量，避免访问外部元数据表。"""
    monkeypatch.setattr(prompt_capacity, "model_context_length", lambda model, metadata: metadata.context_window)


def _assistant_environment(tmp_path: Path) -> Path:
    """样例环境副本登记个人助手 Claude，个人助手阶段走 reasoner 档案。"""
    root = copy_environment(tmp_path / "isolation-env")
    apps = catalog_rows(root, "app-catalog.jsonl")
    apps.append({"app_id": "claude", "name": "Claude", "role": "assistant"})
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda row: row["app_id"]))
    config_path = root / "config.toml"
    config = tomlkit.parse(config_path.read_text(encoding="utf-8"))
    config["model_routing"]["assistant"] = "reasoner"
    config_path.write_text(tomlkit.dumps(config), encoding="utf-8", newline="\n")
    return root


def _at_cafe(persona, config):
    """人物从三杯咖啡开始：柠檬茶、薯片当场买，牛肉面经外卖从面馆下单，饭团此刻不可下单。"""
    del config
    persona["initial_state"]["location"] = "三杯咖啡"


def _tiered_at_cafe(persona, config):
    """人物从三杯咖啡开始，重样厌倦度 medium、熟店依恋度 high。"""
    _at_cafe(persona, config)
    persona["psychology"]["drives"]["repeat_fatigue"] = "medium"
    persona["psychology"]["drives"]["familiar_attachment"] = "high"


def _store_of(engine, goods_id: str) -> str | None:
    """此刻这件商品报价行上的卖出商铺。"""
    return project_goods_row(engine.context.inputs, engine.context.state, 1, goods_id)["store_id"]


def _four_verdict_table(engine) -> TasteTable:
    """让四个结论都成立的口味表：柠檬茶的商品行与薯片卖出商铺的商铺行远过腻线，牛肉面的商品行远过顺口线且不腻，
    饭团没有行。"""
    chips_store = _store_of(engine, "chips")
    assert chips_store is not None and chips_store != _store_of(engine, "beef-noodles")
    now = engine.context.state.current_time
    tired = TasteRow(fatigue_stock=3 * TASTE_FATIGUE_LINE, habit_stock=0.0, last_eaten_at=now)
    return TasteTable(
        goods={"lemon-tea": tired,
               "beef-noodles": TasteRow(fatigue_stock=0.0, habit_stock=3 * TASTE_FAMILIAR_LINE, last_eaten_at=now)},
        stores={chips_store: TasteRow(fatigue_stock=3 * TASTE_FATIGUE_LINE, habit_stock=0.0, last_eaten_at=now)},
    )


def _wire(requests) -> str:
    """一个脚本模型收到的全部消息（系统、用户、助手的工具调用与每条工具回执）序列化成一段文字，中文不转义。"""
    return json.dumps([request["messages"] for request in requests], ensure_ascii=False)


def _answer_verdicts(engine, activity_id: str) -> list:
    """完结时存进活动答案的机器行上的结论代码。"""
    return [row["palate"] for row in engine.context.state.activities[activity_id].data["answer"]["goods_rows"]]


async def _run_search_session(engine) -> list:
    """开始一次搜索并推进到到期，子会话依次调三个目录工具再交卷四件商品，完结后返回子模型收到的请求。"""
    _, started = act(engine, "iso-search", search_world("柠檬茶、薯片、牛肉面和饭团"))
    assert started.status == "in_progress", started.error_code
    while not engine.due_searches():
        advance_next(engine)
    [(task, view)] = engine.due_searches()
    model = ScriptedModel([
        ToolResponse("search_goods", _GOODS_QUERY, call_id="iso-sg", reasoning=None),
        ToolResponse("inspect_goods_offers", {"goods_ids": list(_FOUR)}, call_id="iso-io", reasoning=None),
        ToolResponse("search_places", _PLACE_QUERY, call_id="iso-sp", reasoning=None),
        ToolResponse("submit_search_results", {"goods_ids": list(_FOUR), "place_ids": ["cafe"],
                                               "summary": "四样吃的都查到了。"}, call_id="iso-sub", reasoning=None),
    ])
    binding = resolved_binding(model, frozen=engine.context.inputs, stage="search")
    engine.complete_searches([await SearchSessionRunner().run(task, view, binding)])
    assert _answer_verdicts(engine, task.activity_id) == _FOUR_VERDICTS
    return model.requests


async def _run_assistant_session(engine) -> list:
    """搜索完结后在同一唤醒里问 Claude 并推进到到期，子会话读今天的记忆、调三个目录工具再交卷四件商品，完结后返回
    子模型收到的请求。"""
    _, asked = act(engine, "iso-ask", ask_assistant("Claude", "附近有什么吃的喝的"), ASSISTANT_TOOL)
    assert asked.status == "in_progress", asked.error_code
    while not engine.due_assistants():
        advance_next(engine)
    [(task, view)] = engine.due_assistants()
    model = ScriptedModel([
        ToolResponse("query_memories", {"category": "全部", "time": "今天", "keyword": None, "include_views": False},
                     call_id="iso-qm"),
        ToolResponse("search_goods", _GOODS_QUERY, call_id="iso-asg"),
        ToolResponse("inspect_goods_offers", {"goods_ids": list(_FOUR)}, call_id="iso-aio"),
        ToolResponse("search_places", _PLACE_QUERY, call_id="iso-asp"),
        ToolResponse("submit_assistant_reply", {
            "reply": "三杯咖啡有柠檬茶和薯片，面馆的牛肉面能送过来，饭团要去便利店买。",
            "referenced_goods_ids": list(_FOUR), "referenced_place_ids": ["cafe"],
        }, call_id="iso-asub"),
    ])
    frozen = engine.context.inputs
    binding = ModelRegistry(frozen.config, frozen.model_metadata,
                            client_factory=lambda _profile: model).resolve_assistant(task.app_id, 1)
    engine.complete_assistants([await AssistantSessionRunner().run(task, view, binding)])
    assert _answer_verdicts(engine, task.activity_id) == _FOUR_VERDICTS
    return model.requests


@pytest.mark.asyncio
async def test_palate_phrases_never_reach_the_sub_sessions(engine_factory, tmp_path):
    """口味表让四个结论都成立时，搜索与个人助手子会话收到的全部消息里没有七个结果行写法中的任何一个，也没有
    palate 键；子会话的报价行出自 project_goods_row，它的返回没有 palate；「当时查到」「当时咨询」记忆行不含结果行写法。"""
    engine = engine_factory(_assistant_environment(tmp_path), mutate=_at_cafe)
    stage_day_plan(engine, submitted=True)
    stage_taste_table(engine, _four_verdict_table(engine))
    for goods_id in _FOUR:
        assert "palate" not in project_goods_row(engine.context.inputs, engine.context.state, 1, goods_id)
    for requests in (await _run_search_session(engine), await _run_assistant_session(engine)):
        receipts = [message["content"] for request in requests for message in request["messages"]
                    if message["role"] == "tool"]
        assert all(any(name in receipt for receipt in receipts) for name in ("柠檬茶", "薯片", "牛肉面", "饭团"))
        wire = _wire(requests)
        assert '"palate"' not in wire
        assert not [phrase for phrase in _ROW_PHRASES if phrase in wire]
    _, after = act(engine, "iso-after", use_app("哔哩哔哩"))
    assert after.status == "in_progress", after.error_code
    today = published_today(engine.context.inputs, engine.context.store, 1,
                            engine.context.state.current_time, engine.context.store.last_event_seq)
    full = [entry_full(entry) for entry in today.entries]
    searched = [line for row in full for line in row.get("当时查到", ())]
    consulted = [line for row in full for line in row.get("当时咨询", ())]
    assert any("柠檬茶" in line for line in searched) and any("柠檬茶" in line for line in consulted)
    assert not [line for line in (*searched, *consulted) if any(phrase in line for phrase in _ROW_PHRASES)]


@pytest.mark.asyncio
async def test_no_stock_or_tier_code_reaches_the_persona(engine_factory):
    """口味表各行存量取可辨认的值：人物两次决策收到的消息（六层 user 消息与带搜索结果的工具回执）里没有口味表的字段名、
    机器结论代码 store_fatigued 与 untried，也没有这些存量的 repr；人设层 tastes 两键是句子而不是档位代码；环境层
    palate 下只有字符串；搜索结果行上的胃口是短语。"""
    engine = engine_factory(mutate=_tiered_at_cafe)
    stage_day_plan(engine, submitted=True)
    now = engine.context.state.current_time
    stocks = (1.2345678, 0.2345678, 0.3456789, 2.3456789, 1.4567891, 0.4567891, 0.5678912, 1.5678912)
    rows = [TasteRow(fatigue_stock=stocks[index], habit_stock=stocks[index + 1], last_eaten_at=now)
            for index in range(0, len(stocks), 2)]
    stage_taste_table(engine, TasteTable(goods={"lemon-tea": rows[0], "beef-noodles": rows[1]},
                                         stores={_store_of(engine, "chips"): rows[2]}, contents={"c-rest": rows[3]}))
    frozen = engine.context.inputs
    agent = LifeAgent(person_inputs(frozen.persona_by_id[1]))
    [wakeup] = engine.prepare_barrier((1,))
    first = ScriptedModel([ToolResponse(SEARCH_TOOL, {"query": "柠檬茶、薯片、牛肉面和饭团", "prefer": None},
                                        call_id="call-iso-search")])
    outcome = await agent.decide_wakeup(wakeup, engine.open_sandbox(wakeup),
                                        resolved_binding(first, frozen=frozen, stage="action", agent_id=1))
    assert outcome.status == "suspended"
    engine.commit_barrier([outcome])
    while not engine.due_searches():
        advance_next(engine)
    [(task, _)] = engine.due_searches()
    engine.complete_searches([SearchSessionOutcome(
        action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
        goods_ids=_FOUR, place_ids=("cafe",), summary="四样吃的都查到了。",
    )])
    assert _answer_verdicts(engine, task.activity_id) == _FOUR_VERDICTS
    [resumed] = engine.prepare_barrier((1,))
    second = ScriptedModel([ToolResponse(SIDE_TOOL, side_arguments("purchase", "薯片"), call_id="call-iso-buy")])
    outcome = await agent.decide_wakeup(resumed, engine.open_sandbox(resumed),
                                        resolved_binding(second, frozen=frozen, stage="action", agent_id=1))
    assert outcome.status == "completed"
    engine.commit_barrier([outcome])

    wire = _wire([*first.requests, *second.requests])
    for forbidden in ("taste_table", "fatigue_stock", "habit_stock", "last_eaten_at", "store_fatigued", "untried",
                      *(repr(value) for value in stocks)):
        assert forbidden not in wire, forbidden
    results = second.requests[0]["messages"][-1]["content"]
    assert all(phrase in results for phrase in ("刚喝过有点腻", "这家店最近吃得多", "常吃顺口", "尚未尝过"))
    layers = json.loads(first.requests[0]["messages"][1]["content"])
    assert len(layers) == 6
    palate_style = user_layer(layers, "人设层")["psychology"]["palate_style"]
    assert palate_style["repeat_fatigue"] == REPEAT_FATIGUE_TEXTS["medium"]
    assert palate_style["familiar_attachment"] == FAMILIAR_ATTACHMENT_TEXTS["high"]
    assert {palate_style["repeat_fatigue"], palate_style["familiar_attachment"]}.isdisjoint(
        {"none", "low", "medium", "high"})
    palate = user_layer(layers, "环境层")["palate"]
    assert set(palate) == {"fatigued", "familiar"} and palate["fatigued"] and palate["familiar"]
    assert all(isinstance(name, str) for names in palate.values() for name in names)
