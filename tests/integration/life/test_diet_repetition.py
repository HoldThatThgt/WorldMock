"""饮食重样与熟店的整条链路：在四季便利真实买下一份 → 环境层清单 → 搜索结果行与个人助手卡片的短语 → 收货句的半句 →
今天条目 → 零点日回顾输入与「近三天」（docs/design/06-agent.md「环境层」「今天条目」「日、月、年回顾」）。

人物档位在每个用例里设定，不依赖夹具人物所填的档位；品质需要确定时给 Random.gauss 打桩。
"""

from __future__ import annotations

from pathlib import Path
from random import Random
from unittest.mock import patch

import pytest
import tomlkit

from tests.life.conftest import (
    ASSISTANT_TOOL,
    SEARCH_TOOL,
    StubMemoryDigestClient,
    action_identity,
    advance_next,
    advance_until_ready,
    ask_assistant,
    conclude_request,
    pending_names,
    progress_calls,
    purchase,
    search_world,
    settle_midnight_tasks,
    stage_day_plan,
    stage_default_content_filters,
    stub_day_session,
    tool_of,
    travel,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import (
    _suspended_for,
    action_result,
    events,
    observe_only,
    settle_decision,
    until_ended,
)
from worldmock.agents.prompt.prompt_schemas import validate_layer
from worldmock.exchange_engine.definitions.constants import PALATE_FATIGUE_RELAXATION
from worldmock.simulation_engine.body.palate import PALATE_CAUSE
from worldmock.simulation_engine.evidence import memory_digest
from worldmock.simulation_engine.observation.layers.assistant_projection import assistant_details
from worldmock.simulation_engine.observation.wording.settled_text import experience_sentence
from worldmock.simulation_engine.scheduling.plans.day_plan_inputs import plan_inputs
from worldmock.state.decisions.barrier import AssistantSessionOutcome, SearchSessionOutcome
from worldmock.state.observation.labels import PALATE_TAILS, palate_variants

#: 日回顾模板新插入的那一句里足以辨认它的一段。
DIGEST_SENTENCE = "那是他当时的胃口，照实写进日记，这不算拿别的日子作比较；"


def _diner(repeat_fatigue: str, familiar_attachment: str):
    """运行配置：人物在四季便利开始，口味的两个档位按给定值填写。"""
    def mutate(persona, config):
        persona["initial_state"]["location"] = "四季便利"
        persona["psychology"]["drives"]["repeat_fatigue"] = repeat_fatigue
        persona["psychology"]["drives"]["familiar_attachment"] = familiar_attachment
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


def _decide(engine, label: str, request):
    """人物就绪时的一次决策：先给全部待收尾的活动收尾，再登记 request；搜索与个人助手照常挂起。返回 request 的第一条结果。"""
    assert advance_until_ready(engine)
    [wakeup] = engine.prepare_barrier((1,))
    sandbox = engine.open_sandbox(wakeup)
    pending = pending_names(wakeup.observation)
    if pending:
        sandbox.dispatch_world_tool("conclude_activity", conclude_request(*pending), action_identity(label, 1))
    identity, tool = action_identity(label, 2 if pending else 1), tool_of(request)
    dispatched = sandbox.dispatch_world_tool(tool, request, identity)
    kind = "assistant" if tool == ASSISTANT_TOOL else "search"
    suspended = _suspended_for(wakeup, identity, dispatched.activity_id, kind) if dispatched.suspended else None
    outcome = sandbox.finish_wakeup(suspended, stub_day_session(wakeup))
    stage_default_content_filters(engine, engine.prepare_interact_filters([outcome]))
    engine.commit_barrier([outcome])
    return action_result(engine, identity)


def _buy(engine, label: str, *goods: str, sample: float | None = None):
    """在四季便利到店买下 goods 并推进到拿到手；sample 给出时这期间的品质抽样都取它。"""
    bought = _decide(engine, label, purchase(*goods))
    assert bought.status == "in_progress", bought.error_code
    if sample is None:
        until_ended(engine, bought.activity_id)
        return bought
    with patch.object(Random, "gauss", return_value=sample):
        until_ended(engine, bought.activity_id)
    return bought


def _receipts(engine) -> list:
    """已提交的收货事件，按序号。"""
    return [event for event in events(engine, "environment_event") if event.data.get("kind") == "goods_received"]


def _palate_flows(event) -> list[dict]:
    """一条收货事件里胃口那一笔的分录。"""
    return [flow for flow in event.data["resource_flows"] if flow["cause"] == PALATE_CAUSE]


def _receipt_lines(observed: dict, product: str) -> list[str]:
    """记忆层「今天」各条目里这件商品在四季便利的收货品质行，按条目先后。"""
    return [line for entry in observed["memory_layer"]["今天"] for line in entry.get("核验", ())
            if f"四季便利 · {product}：这份品质" in line]


def _to_midnight(engine) -> None:
    """逐边界推进并照常处理决策机会，停在下一个零点（零点任务一个都不跑）。"""
    counter = 0
    while not engine.midnight_rhythm_pending:
        state = engine.scheduling_state()
        if state.ready_agent_ids:
            counter += 1
            settle_decision(engine, f"night-{counter}")
        else:
            advance_next(engine, settle_midnight=False)


def test_observing_a_hundred_times_writes_nothing(engine_factory):
    """重样厌倦度与熟店依恋度都是中档的人经真实购买收到两份饭团后，连续 100 次只读观察：每次之后已提交世界的 JSON、
    口味表与事件序号都与第一次之后相同，环境层的胃口也相同。"""
    engine = engine_factory(mutate=_diner("medium", "medium"))
    _buy(engine, "rice", "饭团", "饭团")
    first = observe_only(engine)["environment_layer"]["palate"]
    assert first == {"fatigued": ["饭团", "四季便利"], "familiar": []}
    world, table = engine.context.state.model_dump(mode="json"), engine.context.state.agents[1].taste_table
    last = engine.context.store.last_event_seq
    for _ in range(99):
        assert observe_only(engine)["environment_layer"]["palate"] == first
        assert engine.context.state.model_dump(mode="json") == world
        assert engine.context.state.agents[1].taste_table == table
    assert engine.context.store.last_event_seq == last


def test_one_portion_flows_from_the_palate_to_the_day_digest_input(engine_factory):
    """中档重样厌倦度、中档熟店依恋度的人在四季便利：买一杯柠檬茶 → 环境层 fatigued 恰是柠檬茶 → 搜索柠檬茶与饭团，结果行
    依次带「刚喝过有点腻」「尚未尝过」→ 再买一杯，进度层 receipt 记录带「连着喝有些腻了」并通过 Schema，这条收货恰有一条
    胃口分录、数额等于 palate.applied，第一杯既没有结论也没有这条分录 → 下一次决策的今天条目里第二杯的收货品质行以
    「，连着喝有些腻了」结尾 → 零点日回顾输入的饮食核验含这一行、请求的系统消息含模板新句 → 写下日回顾之后，第二天
    「近三天」的饮食格就是这段正文。"""
    engine = engine_factory(mutate=_diner("medium", "medium"))
    stage_day_plan(engine, submitted=True)
    _buy(engine, "tea-1", "柠檬茶")
    [first] = _receipts(engine)
    assert first.data["palate"] is None and _palate_flows(first) == []
    assert observe_only(engine)["environment_layer"]["palate"] == {"fatigued": ["柠檬茶"], "familiar": []}

    searched = _decide(engine, "menu", search_world("柠檬茶和饭团"))
    assert searched.status == "in_progress", searched.error_code
    while not engine.due_searches():
        advance_next(engine)
    [(task, _)] = engine.due_searches()
    engine.complete_searches([SearchSessionOutcome(
        action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
        goods_ids=("lemon-tea", "rice-ball"), place_ids=(), summary="四季便利有柠檬茶和饭团")])
    answer = engine.context.state.activities[task.activity_id].data["answer"]
    assert [row["palate"] for row in answer["goods_rows"]] == ["fatigued", "untried"]
    rows = progress_calls(observe_only(engine), SEARCH_TOOL)[-1]["result"]["details"]["search"]["goods_rows"]
    assert [(row["product"], row.get("palate")) for row in rows] == [("柠檬茶", "刚喝过有点腻"), ("饭团", "尚未尝过")]

    _buy(engine, "tea-2", "柠檬茶")
    [_, second] = _receipts(engine)
    palate = second.data["palate"]
    assert palate["verdict"] == "fatigued"
    assert palate["provided"] == pytest.approx(PALATE_FATIGUE_RELAXATION, abs=1e-9)
    [flow] = _palate_flows(second)
    assert (flow["direction"], flow["amount"]) == ("source", palate["applied"]) and flow["amount"] > 0
    observed = observe_only(engine)
    [record] = [row for row in observed["progress_layer"]["events"] if row["type"] == "receipt"]
    assert (record["product"], record["palate"]) == ("柠檬茶", "连着喝有些腻了")
    validate_layer(observed["progress_layer"])

    _decide(engine, "home", travel("家"))
    untouched, tired = _receipt_lines(observe_only(engine), "柠檬茶")
    assert untouched.endswith(f"这份品质{first.data['quality']}")
    assert tired.endswith(f"这份品质{second.data['quality']}，连着喝有些腻了")

    _to_midnight(engine)
    [inputs] = memory_digest.pending_inputs(engine.context, engine.observations, 1, "day")
    food = [line for row in inputs.payload["饮食"] for line in row.get("核验", ())]
    [carried] = [line for line in food if line.endswith("，连着喝有些腻了")]
    assert carried.endswith(f"四季便利 · 柠檬茶：这份品质{second.data['quality']}，连着喝有些腻了")
    client = StubMemoryDigestClient()
    settle_midnight_tasks(engine, digest_client=client)
    system = client.calls[0]["messages"][0]["content"]
    assert system == memory_digest.DAY_DIGEST_PROMPT and DIGEST_SENTENCE in system
    [digest] = [event for event in events(engine, "environment_event")
                if event.data.get("kind") == "memory_digest_generated"]
    text = digest.data["digests"]["food"]["text"]
    assert "柠檬茶" in text
    [cell] = observe_only(engine)["memory_layer"]["近三天"]["饮食"]
    assert (cell["日期"], cell["回顾"]) == ("2026-01-05", text)


def test_store_fatigue_says_this_shop(engine_factory):
    """重样厌倦度中档的人在同一家店先买柠檬茶与薯片（店那一行各按一半记），再买饭团：饭团这样东西没吃过，店已经腻了，
    饭团的收货品质行以「，这家店连着吃有些腻了」结尾，前两样没有半句。"""
    engine = engine_factory(mutate=_diner("medium", "none"))
    _buy(engine, "snacks", "柠檬茶", "薯片")
    _buy(engine, "rice", "饭团")
    verdicts = {event.data["goods_id"]: event.data["palate"] for event in _receipts(engine)}
    assert (verdicts["lemon-tea"], verdicts["chips"]) == (None, None)
    assert verdicts["rice-ball"]["verdict"] == "store_fatigued"
    _decide(engine, "home", travel("家"))
    observed = observe_only(engine)
    [rice] = _receipt_lines(observed, "饭团")
    assert rice.endswith("，这家店连着吃有些腻了")
    assert not any(line.endswith("腻了") for product in ("柠檬茶", "薯片") for line in _receipt_lines(observed, product))


def test_familiar_needs_a_quality_that_is_not_bad(engine_factory):
    """熟店依恋度高、重样厌倦度无的人连买三份饭团，品质抽样打桩：前两份都是「好」之后，第三份「好」的收货品质行以
    「，还是吃惯的老味道」结尾；第三份「坏」没有半句，事件上也没有结论。前两份都没有半句。"""
    for sample, quality, verdict in ((4.0, "好", "familiar"), (2.0, "坏", None)):
        engine = engine_factory(mutate=_diner("none", "high"))
        for number, drawn in enumerate((4.0, 4.0, sample), start=1):
            _buy(engine, f"rice-{number}", "饭团", sample=drawn)
        receipts = _receipts(engine)
        assert [event.data["quality"] for event in receipts] == ["好", "好", quality]
        assert [event.data["palate"] for event in receipts[:2]] == [None, None]
        assert (receipts[2].data["palate"] or {}).get("verdict") == verdict
        _decide(engine, "home", travel("家"))
        lines = _receipt_lines(observe_only(engine), "饭团")
        assert [line.endswith("这份品质好") for line in lines[:2]] == [True, True]
        expected = "这份品质好，还是吃惯的老味道" if verdict else "这份品质坏"
        assert len(lines) == 3 and lines[2].endswith(expected)


def test_verified_experiences_and_the_plan_input_carry_no_half_sentence(engine_factory):
    """连买两杯柠檬茶、第二杯腻了：同一份收货的已核验经历句只写到品质；推进到当晚零点，零点计划输入回顾的那一天含两份
    收货，它的经历句与动作结果里也没有任何半句。"""
    engine = engine_factory(mutate=_diner("medium", "none"))
    _buy(engine, "tea-1", "柠檬茶")
    _buy(engine, "tea-2", "柠檬茶")
    second = _receipts(engine)[-1]
    assert second.data["palate"]["verdict"] == "fatigued"
    observed = observe_only(engine)
    [fact] = [item for item in observed["verified_experiences"]
              if item["kind"] == "received" and item["source_event_id"] == second.event_id]
    layer = engine.observations._layer_context(engine.context.state.agents[1], [])
    assert experience_sentence(layer, fact).endswith(f"四季便利 · 柠檬茶：这份品质{second.data['quality']}")
    _to_midnight(engine)
    assert engine.midnight_rhythm_pending
    planned = plan_inputs(engine.context, engine.observations, engine.midnight_rhythm_pending, 1)
    texts = [text for text, _ in planned.experiences] + list(planned.payload["动作结果"])
    assert sum("四季便利 · 柠檬茶：这份品质" in text for text in texts) == 2
    assert not [text for text in texts for variant in palate_variants(PALATE_TAILS) if variant in text]


def test_assistant_cards_carry_the_same_phrase(engine_factory, tmp_path):
    """喝过一杯柠檬茶后咨询个人助手，答复引用柠檬茶、饭团与四季便利：卡片依次带「刚喝过有点腻」「尚未尝过」，机器行存的是
    结论代码，地点卡片没有 palate；完结前后口味表逐值不变；恢复载荷里的同一组卡片相同。"""
    engine = engine_factory(_assistant_environment(tmp_path / "assistant"), mutate=_diner("medium", "none"))
    _buy(engine, "tea", "柠檬茶")
    asked = _decide(engine, "ask", ask_assistant("ChatGPT", "再来点什么好"))
    assert asked.status == "in_progress", asked.error_code
    while not engine.due_assistants():
        advance_next(engine)
    [(task, _)] = engine.due_assistants()
    table = engine.context.state.agents[1].taste_table.model_dump(mode="json")
    engine.complete_assistants([AssistantSessionOutcome(
        action_id=task.action_id, agent_id=1, activity_id=task.activity_id, reply="柠檬茶刚喝过，可以试试饭团。",
        referenced_goods_ids=("lemon-tea", "rice-ball"), referenced_place_ids=("store",))])
    assert engine.context.state.agents[1].taste_table.model_dump(mode="json") == table
    activity = engine.context.state.activities[task.activity_id]
    assert [row["palate"] for row in activity.data["answer"]["goods_rows"]] == ["fatigued", "untried"]
    details = assistant_details(activity.model_dump(mode="json"), engine.context.inputs)
    assert [(row["product"], row.get("palate")) for row in details["goods_rows"]] == [
        ("柠檬茶", "刚喝过有点腻"), ("饭团", "尚未尝过")]
    assert details["place_rows"] and all("palate" not in row for row in details["place_rows"])
    [resumed] = engine.prepare_barrier((1,))
    assert resumed.mode == "resume_assistant"
    assert resumed.resume_result_payload["assistant"]["goods_rows"] == details["goods_rows"]
