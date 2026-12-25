"""@brief 个人助手隐藏模式零侵入、启用模式双档工具与系统规则、子会话隔离及记忆融合集成测试。"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

import jsonschema
import pytest
import tomlkit

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from tests.data_paths import ENVIRONMENT_ROOT  # noqa: E402
from tests.engine_fixture import engine_factory  # noqa: F401, E402
from tests.frozen_inputs import fixture_metadata  # noqa: E402
from tests.integration.runtime.current_contract_fixtures import (  # noqa: E402
    ScriptedModel,
    ToolResponse,
    decide,
    inputs,
    resolved_binding,
)
from tests.life.conftest import (  # noqa: E402
    MAIN_TOOL,
    SIDE_TOOL,
    StubMemoryDigestClient,
    advance_next,
    advance_next_async,
    advance_until_ready,
    conclude_request,
    main_arguments,
    progress_calls,
    settle_midnight_tasks_async,
    side_arguments,
    stage_day_plan,
)
from tests.life.current_world import stage_moment  # noqa: E402
from worldmock.agents.assistant.assistant_prompt import (  # noqa: E402
    ASSISTANT_SYSTEM_PROMPT,
    assistant_prompt_sha256,
    assistant_tool_schema_sha256,
    assistant_tools,
    assistant_user_message,
)
from worldmock.agents.assistant.assistant_session import AssistantSessionRunner  # noqa: E402
from worldmock.agents.life_agent import (  # noqa: E402
    LifeAgent,
    _FULL_MODELS,
    _models_for_mode,
    life_tool_schema_sha256,
    person_inputs,
)
from worldmock.agents.prompt import prompt_capacity  # noqa: E402
from worldmock.agents.prompt.life_prompt import (  # noqa: E402
    ASSISTANT_SYSTEM_RULE,
    LIFE_SYSTEM_LAYER,
    life_prompt_sha256,
    system_message,
    user_layer,
)
from worldmock.agents.prompt.narration import FORBIDDEN_OBSERVATION_KEYS, render_layer_json  # noqa: E402
from worldmock.agents.prompt.prompt_schemas import PROGRESS_LAYER_SCHEMA, validate_layer  # noqa: E402
from worldmock.configuration.inputs.environment import load_environment  # noqa: E402
from worldmock.configuration.model.model_registry import ModelRegistry  # noqa: E402
from worldmock.foundation.serialization import canonical_json  # noqa: E402
from worldmock.runtime.framework.setup import model_identity  # noqa: E402
from worldmock.simulation_engine.evidence import memory_digest  # noqa: E402
from worldmock.simulation_engine.observation.layers.assistant_projection import ASSISTANT_UNFINISHED  # noqa: E402
from worldmock.simulation_engine.observation.memory.days import published_today  # noqa: E402
from worldmock.simulation_engine.observation.memory.entries import entry_full  # noqa: E402
from worldmock.state.interaction.actions import ASSISTANT_TOOL, SEARCH_TOOL  # noqa: E402
from worldmock.state.interaction.assistant_requests import ASSISTANT_SESSION_MODELS  # noqa: E402
from worldmock.state.interaction.requests import SearchMemoryRequest  # noqa: E402
from worldmock.state.world.kinds import ActivityStatus  # noqa: E402

MULTI_AGENT_ENV = Path(__file__).resolve().parents[2] / "fixtures" / "multi-agent-environment"


@pytest.fixture(autouse=True)
def _fixed_context_window(monkeypatch) -> None:
    """@brief 固定模型上下文窗口容量，避免单测访问外部元数据表。"""
    monkeypatch.setattr(prompt_capacity, "model_context_length", lambda model, metadata: metadata.context_window)


@pytest.mark.asyncio
async def test_hidden_mode_preserves_zero_intrusion_across_prompt_tools_identity_and_digest(engine_factory) -> None:
    """@brief 未配置个人助手的环境保持 11 工具、23 条系统规则、无 assistant_apps、双阶段模型身份与原版日回顾提示词。"""
    frozen = inputs(ENVIRONMENT_ROOT)
    assert frozen.catalog.assistant_app_ids == ()

    # 系统层 23 条规则、不含 ask_assistant 规则句，且隐藏模式指纹恒定。
    sys_msg = system_message(False)
    assert sys_msg == system_message()
    assert sys_msg["content"] == render_layer_json(LIFE_SYSTEM_LAYER)
    rules = json.loads(sys_msg["content"])["rules"]
    assert len(rules) == 23
    assert ASSISTANT_SYSTEM_RULE not in rules
    assert ASSISTANT_TOOL not in sys_msg["content"]
    import hashlib

    assert life_prompt_sha256(False) == "1ea2b67241398a06b3e2fb5ecf8967e0f6452b22cc7f725d3976093527039cc4"
    assert hashlib.sha256(sys_msg["content"].encode("utf-8")).hexdigest() == (
        "6453350bdedab34ca2ff0433f4e1ae2e854ff0e3157834c54a2178246030ba21"
    )
    assert life_prompt_sha256(False) != life_prompt_sha256(True)

    # 模型身份含 action、search 与 content_filter 三个阶段指纹，不含 assistant。
    mi = model_identity(frozen.config, frozen.model_metadata)
    assert set(mi.prompt_sha256s) == {"action", "search", "content_filter"}
    assert set(mi.tool_schema_sha256s) == {"action", "search", "content_filter"}
    assert mi.prompt_sha256s["action"] == life_prompt_sha256(False)
    assert mi.tool_schema_sha256s["action"] == life_tool_schema_sha256(False)

    # 真实主循环请求下发 11 个工具，callable_index 不含 assistant_apps。
    def hidden_window(persona, cfg):
        persona["initial_state"]["sleep_debt_hours"] = 24.0
        cfg["stop_time"] = datetime.fromisoformat("2026-01-06T08:00:00+08:00")

    engine = engine_factory(mutate=hidden_window)
    stage_day_plan(engine, submitted=True)
    obs, [request], _, _ = await decide(engine, "hidden-check", [
        ToolResponse(MAIN_TOOL, main_arguments("sleep", "480")),
    ])
    tool_names = [row["function"]["name"] for row in request["tools"]]
    assert len(tool_names) == 11 and ASSISTANT_TOOL not in tool_names
    assert tuple(tool_names) == tuple(_models_for_mode(False))
    assert "assistant_apps" not in obs["tool_layer"]["callable_index"]
    user_layers = json.loads(request["messages"][1]["content"])
    assert "assistant_apps" not in user_layer(user_layers, "工具层")["callable_index"]

    # 推进跨过午夜生成日回顾输入：隐藏模式 has_assistant 为假，系统提示逐字等于 DAY_DIGEST_PROMPT。
    while not engine.midnight_rhythm_pending:
        state = engine.scheduling_state()
        if state.ready_agent_ids:
            pend = [
                a.name for a in engine.context.state.activities.values()
                if a.status != ActivityStatus.ACTIVE and a.concluded_at is None
            ]
            steps = [
                *(
                    [ToolResponse("conclude_activity", conclude_request(*pend).model_dump(mode="json"))]
                    if pend else []
                ),
                ToolResponse(MAIN_TOOL, main_arguments("sleep", "480")),
            ]
            await decide(engine, f"hidden-step-{engine.context.state.current_time}", steps)
        else:
            advance_next(engine, settle_midnight=False)
    [digest_in] = memory_digest.pending_inputs(engine.context, engine.observations, 1, "day")
    assert digest_in.has_assistant is False
    digest_cli = StubMemoryDigestClient()
    await settle_midnight_tasks_async(engine, digest_client=digest_cli)
    assert digest_cli.calls[0]["messages"][0]["content"] == memory_digest.DAY_DIGEST_PROMPT
    assert "当时咨询" not in digest_cli.calls[0]["messages"][0]["content"]


def test_enabled_mode_model_identity_and_three_tier_assistant_routing(tmp_path: Path) -> None:
    """@brief 启用模式冻结三阶段指纹，且 resolve_assistant 严格遵循 人物覆盖 > 应用映射 > 默认槽 三级优先级。"""
    env_copy = tmp_path / "routing-env"
    env_copy.mkdir(parents=True)
    for child in MULTI_AGENT_ENV.iterdir():
        target = env_copy / child.name
        if child.is_dir():
            import shutil
            shutil.copytree(child, target)
        else:
            target.write_bytes(child.read_bytes())

    cfg_path = env_copy / "config.toml"
    doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    # 让 claude 走默认槽 assistant="claude_assistant"，chatgpt 走应用映射 gpt_assistant，人物 2 覆盖 assistant="reasoner"。
    del doc["model_routing"]["assistant_apps"]["claude"]
    doc["model_routing"]["agent_overrides"]["2"]["assistant"] = "reasoner"
    cfg_path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")

    loaded = load_environment(env_copy, metadata_loader=fixture_metadata)
    assert loaded.catalog.assistant_app_ids == ("chatgpt", "claude")

    mi = model_identity(loaded.config, loaded.model_metadata)
    assert set(mi.prompt_sha256s) == {"action", "search", "content_filter", "assistant"}
    assert set(mi.tool_schema_sha256s) == {"action", "search", "content_filter", "assistant"}
    assert mi.prompt_sha256s["action"] == life_prompt_sha256(True) != life_prompt_sha256(False)
    assert mi.tool_schema_sha256s["action"] == life_tool_schema_sha256(True) != life_tool_schema_sha256(False)
    assert mi.prompt_sha256s["assistant"] == assistant_prompt_sha256()
    assert mi.tool_schema_sha256s["assistant"] == assistant_tool_schema_sha256()

    reg = ModelRegistry(loaded.config, loaded.model_metadata, client_factory=lambda prof: prof.requested_model)
    # Agent 1 无人物级 assistant 覆盖：chatgpt 命中 assistant_apps，claude 落回默认槽 assistant。
    assert reg.resolve_assistant("chatgpt", 1).profile_id == "gpt_assistant"
    assert reg.resolve_assistant("claude", 1).profile_id == "claude_assistant"
    # Agent 2 配置了 agent_overrides."2".assistant = "reasoner"，最高优先级覆盖两个助手应用。
    assert reg.resolve_assistant("chatgpt", 2).profile_id == "reasoner"
    assert reg.resolve_assistant("claude", 2).profile_id == "reasoner"


@pytest.mark.asyncio
async def test_enabled_mode_callable_index_subsession_resume_progress_carryover_and_memory(
    engine_factory, monkeypatch,
) -> None:
    """@brief 验证 12 工具与第 24 条规则、callable_index 轮次演进、子会话工具/Fact Guard、同唤醒恢复、进度层继承与记忆融合。"""
    import worldmock.simulation_engine.activities.assistant.assistant_activity as asst_act_mod

    seen_durations: dict[str, int] = {}
    monkeypatch.setattr(
        asst_act_mod,
        "assistant_seconds",
        lambda _rs, aid: seen_durations.setdefault(aid, 120 if len(seen_durations) < 2 else 240),
    )

    def _window(_persona, config) -> None:
        config["start_time"] = datetime.fromisoformat("2026-01-05T23:00:00+08:00")
        config["stop_time"] = datetime.fromisoformat("2026-01-06T08:00:00+08:00")
        config["reconsideration_interval_seconds"] = 180

    engine = engine_factory(environment_root=MULTI_AGENT_ENV, mutate=_window)
    stage_day_plan(engine, agent_id=1, submitted=True)
    stage_day_plan(engine, agent_id=2, submitted=True)
    frozen = engine.context.inputs

    # 核对启用模式系统消息含 24 条规则，末尾为 ASSISTANT_SYSTEM_RULE；工具面共 12 个且 ask_assistant 紧随 search_world。
    enabled_sys = json.loads(system_message(True)["content"])
    assert len(enabled_sys["rules"]) == 24 and enabled_sys["rules"][-1] == ASSISTANT_SYSTEM_RULE
    full_order = list(_FULL_MODELS)
    assert len(full_order) == 12
    assert full_order.index(ASSISTANT_TOOL) == full_order.index(SEARCH_TOOL) + 1

    # 第一轮双人屏障：人物 1 首次打开 ChatGPT 提问并挂起，人物 2 入睡。
    w1, w2 = engine.prepare_barrier((1, 2))
    assert w1.observation["tool_layer"]["callable_index"]["assistant_apps"] == [
        {"app": "ChatGPT", "session": "未开启对话"},
        {"app": "Claude", "session": "未开启对话"},
    ]
    sb1, sb2 = engine.open_sandbox(w1), engine.open_sandbox(w2)
    m1 = ScriptedModel([
        ToolResponse(ASSISTANT_TOOL, {"app": "ChatGPT", "prompt": "推荐一款适合夜里喝的饮品和附近去处", "new_chat": True},
                     call_id="call-ask-1", reasoning="先问问 ChatGPT。"),
    ])
    m2 = ScriptedModel([ToolResponse(MAIN_TOOL, main_arguments("sleep", "480"), call_id="call-a2-sleep")])
    a1 = LifeAgent(person_inputs(frozen.persona_by_id[1], has_assistant=True))
    a2 = LifeAgent(person_inputs(frozen.persona_by_id[2], has_assistant=True))
    out1 = await a1.decide_wakeup(w1, sb1, resolved_binding(m1, frozen=frozen, stage="action", agent_id=1))
    out2 = await a2.decide_wakeup(w2, sb2, resolved_binding(m2, frozen=frozen, stage="action", agent_id=2))
    assert out1.status == "suspended" and out2.status == "completed"
    offered = [row["function"]["name"] for row in m1.requests[0]["tools"]]
    assert offered == full_order
    assert m1.requests[0]["messages"][0] == system_message(True)
    engine.commit_barrier([out1, out2])

    sup1 = engine.context.state.agents[1].suspended_loop
    assert sup1 is not None and sup1.kind == "assistant" and sup1.pending_tool_call_id == "call-ask-1"

    # 推进到 ChatGPT 活动到期：运行真实 AssistantSessionRunner（含只读查询 + 非法编号本地纠错 + 合法交卷）。
    while not engine.due_assistants():
        advance_next(engine)
    [(task1, view1)] = engine.due_assistants()
    assert task1.app_id == "chatgpt" and task1.app_name == "ChatGPT" and task1.thread_turn == 1
    assert task1.prior_turns == () and task1.in_transit is False

    # 验证子会话系统/用户消息无禁键且开放恒定 6 个严格工具。
    user_msg = assistant_user_message(task1)
    for forbidden in FORBIDDEN_OBSERVATION_KEYS:
        assert f'"{forbidden}"' not in user_msg["content"]
    assert [row["function"]["name"] for row in assistant_tools()] == list(ASSISTANT_SESSION_MODELS)
    assert assistant_tool_schema_sha256() == hashlib.sha256(
        canonical_json({"assistant_tool_schemas": assistant_tools()}),
    ).hexdigest()

    sub_model_1 = ScriptedModel([
        ToolResponse("query_memories", {"category": "饮食", "time": "今天", "keyword": None, "include_views": True},
                     call_id="sub-qmem"),
        ToolResponse("query_footprints", {
            "domain": "purchases", "start_date": None, "end_date": None, "keyword": None, "limit": 5, "offset": 0,
        }, call_id="sub-qfp"),
        ToolResponse("search_goods", {
            "keywords": ["柠檬茶"], "category": None, "app": None, "store": None,
            "max_price_yuan": None, "open_only": False, "limit": 10, "offset": 0,
        }, call_id="sub-sg"),
        # 故意提交一个不存在的商品 ID，触发循环内 ASSISTANT_FACT_INVALID 纠错后重提真实 ID。
        ToolResponse("submit_assistant_reply", {
            "reply": "推荐三杯咖啡的柠檬茶。",
            "referenced_goods_ids": ["nonexistent-goods"],
            "referenced_place_ids": ["cafe"],
        }, call_id="sub-bad"),
        ToolResponse("submit_assistant_reply", {
            "reply": "推荐三杯咖啡的柠檬茶，清润解渴。",
            "referenced_goods_ids": ["lemon-tea"],
            "referenced_place_ids": ["cafe"],
        }, call_id="sub-ok"),
    ])
    gpt_binding = ModelRegistry(
        frozen.config, frozen.model_metadata, client_factory=lambda _p: sub_model_1,
    ).resolve_assistant("chatgpt", 1)
    sub_out_1 = await AssistantSessionRunner().run(task1, view1, gpt_binding)
    assert sub_model_1.requests[0]["messages"][0]["content"] == ASSISTANT_SYSTEM_PROMPT
    assert sub_model_1.requests[0]["extra_body"] == {"thinking": {"type": "enabled"}}
    fact_err = json.loads(sub_model_1.requests[4]["messages"][-1]["content"])
    assert fact_err["error_code"] == "ASSISTANT_FACT_INVALID"
    assert fact_err["invalid_goods_ids"] == ["nonexistent-goods"]
    req_drafts = [d for d in sub_out_1.evidence_drafts if d.event_type == "model_request"]
    assert all(d.data["purpose"] == "assistant_session" for d in req_drafts)
    assert req_drafts[0].data["call_id"] == f"{task1.action_id}:assistant:0001:attempt:1"
    assert req_drafts[0].activity_id == task1.activity_id and req_drafts[0].wakeup_id == task1.origin_wakeup_id
    engine.complete_assistants([sub_out_1])

    # 同唤醒 resume_assistant 恢复：在连续日会话末尾追加配对 tool 消息并下单柠檬茶。
    [resumed1] = engine.prepare_barrier((1,))
    assert resumed1.mode == "resume_assistant" and resumed1.wakeup_id == w1.wakeup_id
    assert resumed1.resume_result_payload is not None
    assert resumed1.resume_result_payload["assistant"]["app"] == "ChatGPT"
    assert resumed1.resume_result_payload["assistant"]["goods_rows"][0]["product"] == "柠檬茶"
    assert resumed1.resume_result_payload["assistant"]["place_rows"][0]["name"] == "三杯咖啡"

    m1_resume = ScriptedModel([
        ToolResponse(SIDE_TOOL, side_arguments("purchase", "柠檬茶", prefer="美团"),
                     call_id="call-buy-tea", content="听建议买杯柠檬茶。"),
    ])
    out1_resume = await a1.decide_wakeup(
        resumed1, engine.open_sandbox(resumed1),
        resolved_binding(m1_resume, frozen=frozen, stage="action", agent_id=1),
    )
    assert out1_resume.status == "completed"
    # 恢复请求无重复 user 消息，末尾正是配对 call-ask-1 的 role="tool" 结果。
    resumed_msgs = m1_resume.requests[0]["messages"]
    assert [m["role"] for m in resumed_msgs] == ["system", "user", "assistant", "tool"]
    assert resumed_msgs[-1]["tool_call_id"] == "call-ask-1"
    tool_body = json.loads(resumed_msgs[-1]["content"])
    assert tool_body["ok"] is True and tool_body["assistant"]["reply"] == "推荐三杯咖啡的柠檬茶，清润解渴。"
    engine.commit_barrier([out1_resume])

    # 校验 callable_index 轮次显示为「已聊 1 轮」，且同一停留会话内进度层继承已完成 ask_assistant 记录。
    obs_after_1, _ = engine.observations.build_wakeup_observation(engine.context.state.agents[1])
    assert obs_after_1["tool_layer"]["callable_index"]["assistant_apps"] == [
        {"app": "ChatGPT", "session": "已聊 1 轮"},
        {"app": "Claude", "session": "未开启对话"},
    ]
    validate_layer(obs_after_1["progress_layer"])
    jsonschema.validate(obs_after_1["progress_layer"], PROGRESS_LAYER_SCHEMA)
    ask_prog = progress_calls(obs_after_1, ASSISTANT_TOOL)
    assert len(ask_prog) == 1 and ask_prog[0]["result"]["details"]["assistant"]["thread_turn"] == 1

    # 推进到购买付款结束并收尾购买，紧接着发起第二轮追问（new_chat=False）以核对「已聊 2 轮」与 prior_turns。
    while 1 not in engine.scheduling_state().ready_agent_ids:
        advance_next(engine)
    buy_act = next(a for a in engine.context.state.activities.values() if a.agent_id == 1 and a.concluded_at is None)
    [w_fup] = engine.prepare_barrier((1,))
    sb_fup = engine.open_sandbox(w_fup)
    m_fup = ScriptedModel([
        ToolResponse("conclude_activity", conclude_request(buy_act.name, summary="买好了。").model_dump(mode="json"),
                     call_id="c-end-buy"),
        ToolResponse(ASSISTANT_TOOL, {"app": "ChatGPT", "prompt": "刚才推荐的那家店几点关门", "new_chat": False},
                     call_id="call-ask-2"),
    ])
    out_fup = await a1.decide_wakeup(
        w_fup, sb_fup, resolved_binding(m_fup, frozen=frozen, stage="action", agent_id=1),
    )
    engine.commit_barrier([out_fup])
    while not engine.due_assistants():
        advance_next(engine)
    [(task2, view2)] = engine.due_assistants()
    assert task2.thread_turn == 2 and task2.new_chat is False
    assert len(task2.prior_turns) == 1
    assert task2.prior_turns[0]["referenced_goods"] == ["柠檬茶"]
    assert task2.prior_turns[0]["referenced_places"] == ["三杯咖啡"]
    sub_model_2 = ScriptedModel([
        ToolResponse("submit_assistant_reply", {
            "reply": "三杯咖啡营业时间充足，可放心前往。",
            "referenced_goods_ids": [],
            "referenced_place_ids": ["cafe"],
        }, call_id="sub-ok-2"),
    ])
    gpt_binding_2 = ModelRegistry(
        frozen.config, frozen.model_metadata, client_factory=lambda _p: sub_model_2,
    ).resolve_assistant("chatgpt", 1)
    engine.complete_assistants([await AssistantSessionRunner().run(task2, view2, gpt_binding_2)])

    # 恢复后发起第三轮追问并在中途由 conclude_activity 提前取消，验证取消态「没有答完」且不污染已聊轮数，随后驾车去公司验证离开会话后进度层清空旧咨询。
    [resumed2] = engine.prepare_barrier((1,))
    m2_resume = ScriptedModel([
        ToolResponse(ASSISTANT_TOOL, {"app": "ChatGPT", "prompt": "临时问一句马上取消", "new_chat": False},
                     call_id="call-ask-cancel"),
    ])
    out2_resume = await a1.decide_wakeup(
        resumed2, engine.open_sandbox(resumed2),
        resolved_binding(m2_resume, frozen=frozen, stage="action", agent_id=1),
    )
    engine.commit_barrier([out2_resume])
    cancel_act = next(
        a for a in engine.context.state.activities.values()
        if a.agent_id == 1 and a.status == ActivityStatus.ACTIVE
    )
    # 推进 180 秒仍在 240 秒咨询中，由引擎重估唤醒收尾取消它，再驾车前往公司。
    advance_next(engine)
    [w_cancel] = engine.prepare_barrier((1,))
    m_cancel = ScriptedModel([
        ToolResponse("conclude_activity", conclude_request(cancel_act.name, summary="算了不问了。").model_dump(mode="json"),
                     call_id="c-cancel-ask"),
        ToolResponse(MAIN_TOOL, main_arguments("travel", "公司", "驾车"), call_id="c-drive-office"),
    ])
    out_cancel = await a1.decide_wakeup(
        w_cancel, engine.open_sandbox(w_cancel),
        resolved_binding(m_cancel, frozen=frozen, stage="action", agent_id=1),
    )
    engine.commit_barrier([out_cancel])
    assert engine.context.state.activities[cancel_act.activity_id].status == ActivityStatus.CANCELLED
    # 取消不增加 turn_count，会话状态仍为「已聊 2 轮」；在途观察不再携带家停留会话里的旧 ask_assistant 记录。
    obs_transit, _ = engine.observations.build_wakeup_observation(engine.context.state.agents[1])
    assert obs_transit["tool_layer"]["callable_index"]["assistant_apps"][0] == {
        "app": "ChatGPT", "session": "已聊 2 轮",
    }
    assert progress_calls(obs_transit, ASSISTANT_TOOL) == []

    # 验证取消态投影辅助与记忆层 TodayEntry 归并、「当时咨询」全文及 search_memory 检索命中。
    cancelled_snap = engine.context.state.activities[cancel_act.activity_id].model_dump(mode="json")
    from worldmock.simulation_engine.observation.layers.assistant_projection import assistant_details
    assert assistant_details(cancelled_snap, frozen) == {"app": "ChatGPT", "state": ASSISTANT_UNFINISHED}

    published = published_today(
        frozen, engine.context.store, 1, engine.context.state.current_time, engine.context.store.last_event_seq,
    )
    first_entry = next(e for e in published.entries if e.wakeup_id == w1.wakeup_id)
    assert any("咨询ChatGPT" in line and line.endswith("：已获答") for line in first_entry.shown["核验"])
    assert any("买柠檬茶" in line or "购买柠檬茶" in line for line in first_entry.shown["核验"])
    full_first = entry_full(first_entry)
    assert "当时咨询" in full_first
    consult_text = "\n".join(full_first["当时咨询"])
    assert "问ChatGPT：" in consult_text and "答：推荐三杯咖啡的柠檬茶，清润解渴。" in consult_text
    assert "柠檬茶" in consult_text and "三杯咖啡" in consult_text

    mem_ans = engine.search_memory(
        1, SearchMemoryRequest(category="全部", time="今天", keyword="清润解渴"), engine.context.store.last_event_seq,
    )
    assert len(mem_ans["结果"]) == 1 and "当时咨询" in mem_ans["结果"][0]

    # 推进跨过午夜 00:00，核对启用模式下日回顾使用 DAY_DIGEST_ASSISTANT_PROMPT 且 payload 带入「当时咨询」。
    while not engine.midnight_rhythm_pending:
        ready_ids = engine.scheduling_state().ready_agent_ids
        if ready_ids:
            wakeups_mid = engine.prepare_barrier(ready_ids)
            outs_mid = []
            for wk in wakeups_mid:
                aid_k = wk.agent_id
                pend = [a.name for a in engine.context.state.activities.values()
                        if a.agent_id == aid_k and a.status != ActivityStatus.ACTIVE and a.concluded_at is None]
                has_active = any(
                    a.agent_id == aid_k and a.status == ActivityStatus.ACTIVE
                    for a in engine.context.state.activities.values()
                )
                steps = []
                if pend:
                    steps.append(ToolResponse(
                        "conclude_activity", conclude_request(*pend).model_dump(mode="json"),
                        call_id=f"c-p-{aid_k}-{engine.context.state.current_time}",
                    ))
                if has_active:
                    steps.append(ToolResponse(
                        "continue_activity", {"reason": "继续当前活动"},
                        call_id=f"c-cont-{aid_k}-{engine.context.state.current_time}",
                    ))
                elif engine.context.state.agents[aid_k].location_id != "home":
                    steps.append(ToolResponse(
                        MAIN_TOOL, main_arguments("travel", "家", "驾车"),
                        call_id=f"c-home-{aid_k}-{engine.context.state.current_time}",
                    ))
                else:
                    steps.append(ToolResponse(
                        MAIN_TOOL, main_arguments("sleep", "240"),
                        call_id=f"c-s-{aid_k}-{engine.context.state.current_time}",
                    ))
                agent_runner = a1 if aid_k == 1 else a2
                outs_mid.append(await agent_runner.decide_wakeup(
                    wk, engine.open_sandbox(wk),
                    resolved_binding(ScriptedModel(steps), frozen=frozen, stage="action", agent_id=aid_k),
                ))
            engine.commit_barrier(outs_mid)
        else:
            advance_next(engine, settle_midnight=False)

    [d_in_1] = memory_digest.pending_inputs(engine.context, engine.observations, 1, "day")
    assert d_in_1.has_assistant is True
    d_cli = StubMemoryDigestClient()
    await settle_midnight_tasks_async(engine, digest_client=d_cli)
    assert d_cli.calls[0]["messages"][0]["content"] == memory_digest.DAY_DIGEST_ASSISTANT_PROMPT
    assert "当时咨询" in d_cli.calls[0]["messages"][0]["content"]
    assert "当时咨询" in d_cli.calls[0]["messages"][1]["content"]
