"""@brief ask_assistant 名称解析、槽位准入、在途导航交互、12 轮滑窗跨午夜保持、多源只读视图与双重 Fact Guard 测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import tomlkit

from tests.life.conftest import (
    MAIN_TOOL,
    SIDE_TOOL,
    action_identity,
    advance_next,
    advance_until_ready,
    conclude_request,
    do_at,
    pending_names,
    sleep,
    stage_day_plan,
    stub_day_session,
    tool_of,
    travel,
    use_app,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, action_result, events, observe_only
from worldmock.agents.prompt.narration import enforce_field_blacklist
from worldmock.foundation.errors import BusinessRuleError, ProtocolError
from worldmock.foundation.randomness import random_stream
from worldmock.recording_engine.events.models import EventDraft
from worldmock.simulation_engine.actions.start_group import ToolInvocation
from worldmock.simulation_engine.activities.assistant.assistant_activity import (
    ASSISTANT_SECONDS_MAX,
    ASSISTANT_SECONDS_MIN,
    assistant_seconds,
    build_assistant_task,
    due_assistant_activities,
    resolve_anchor_location,
    start_assistant,
)
from worldmock.simulation_engine.observation.layers.assistant_projection import (
    ASSISTANT_UNFINISHED,
    assistant_details,
)
from worldmock.simulation_engine.observation.memory.days import published_today
from worldmock.simulation_engine.observation.memory.entries import entry_full
from worldmock.state.decisions.barrier import AssistantSessionOutcome
from worldmock.state.decisions.suspended import SuspendedLoopState
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.assistant_requests import (
    InspectGoodsOffersRequest,
    QueryFootprintsRequest,
    QueryMemoriesRequest,
    SearchGoodsRequest,
    SearchPlacesRequest,
    SubmitAssistantReplyRequest,
)
from worldmock.state.interaction.requests import AskAssistantRequest, StartSideActivityRequest
from worldmock.state.world.kinds import ActivityStatus


def _ask(app: str, prompt: str, *, new_chat: bool = False) -> AskAssistantRequest:
    """@brief 构造强类型 AskAssistantRequest。"""
    return AskAssistantRequest(app=app, prompt=prompt, new_chat=new_chat)


def _suspended_assistant(wakeup, action_id: str, activity_id: str) -> SuspendedLoopState:
    """@brief 构造个人助手挂起循环状态。"""
    return SuspendedLoopState(
        kind="assistant",
        wakeup_id=wakeup.wakeup_id,
        action_id=action_id,
        activity_id=activity_id,
        pending_tool_call_id="call-assistant-1",
        turn_used=1,
        memory_search_count=0,
        accepted_action_ids=(action_id,),
        pending_memories=(),
        verified_experiences=(),
        local_rejection_counts={},
        observation_event_id=wakeup.observation["observation_event_id"],
        observation_parts=dict(wakeup.observation_parts),
        suspended_at=wakeup.observed_at,
    )


def _settle_other_wakeup(engine, wakeup):
    """@brief 为同屏障内非目标就绪人物自动收尾已完成活动并维持继续或入睡。"""
    sb = engine.open_sandbox(wakeup)
    pend = pending_names(wakeup.observation)
    if pend:
        sb.dispatch_world_tool("conclude_activity", conclude_request(*pend), f"{wakeup.wakeup_id}:auto-end")
    has_active = any(
        a.agent_id == wakeup.agent_id and a.status == ActivityStatus.ACTIVE
        for a in engine.context.state.activities.values()
    )
    if has_active:
        sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wakeup.wakeup_id}:auto-cont")
    else:
        sb.dispatch_world_tool(MAIN_TOOL, sleep(120), f"{wakeup.wakeup_id}:auto-slp")
    return sb.finish_wakeup(None, stub_day_session(wakeup))


def _ensure_agent_ready(engine, agent_id: int) -> None:
    """@brief 推进并自动结清其他就绪人物，直到指定人物进入当前就绪屏障。"""
    while agent_id not in engine.scheduling_state().ready_agent_ids:
        ready = engine.scheduling_state().ready_agent_ids
        if ready:
            wakeups = engine.prepare_barrier(ready)
            engine.commit_barrier([_settle_other_wakeup(engine, w) for w in wakeups])
        else:
            advance_next(engine)


def _start_assistant_suspended(engine, label: str, req: AskAssistantRequest, *, agent_id: int = 1):
    """@brief 通过真实屏障与沙盒发起 ask_assistant 并以 suspended 状态提交。"""
    _ensure_agent_ready(engine, agent_id)
    wakeups = engine.prepare_barrier()
    outcomes = []
    target_wakeup = None
    aid = ""
    act_id = ""
    for wakeup in wakeups:
        if wakeup.agent_id == agent_id:
            target_wakeup = wakeup
            sandbox = engine.open_sandbox(wakeup)
            aid = f"{wakeup.wakeup_id}:action:0001:{label}"
            res = sandbox.dispatch_world_tool(ASSISTANT_TOOL, req, aid)
            assert res.accepted and res.suspended and res.terminal_exit and res.activity_id
            act_id = res.activity_id
            base_session = stub_day_session(wakeup)
            assistant_tail = {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "call-assistant-1", "type": "function",
                                "function": {"name": ASSISTANT_TOOL, "arguments": "{}"}}],
            }
            suspended_session = base_session.model_copy(
                update={
                    "messages": (*base_session.messages, assistant_tail),
                    "pending_boundary_calls": ("call-assistant-1",),
                },
                deep=True,
            )
            outcomes.append(
                sandbox.finish_wakeup(_suspended_assistant(wakeup, aid, act_id), suspended_session)
            )
        else:
            outcomes.append(_settle_other_wakeup(engine, wakeup))
    engine.commit_barrier(outcomes)
    assert target_wakeup is not None
    return target_wakeup, aid, act_id


def _act_agent(engine, label: str, request: Any, tool: str | None = None, *, agent_id: int = 1):
    """@brief 在多人物环境中为指定就绪人物执行沙盒工具调用并连同其余就绪人物提交完整屏障。"""
    _ensure_agent_ready(engine, agent_id)
    wakeups = engine.prepare_barrier()
    outcomes = []
    target_wakeup = None
    aid = action_identity(label, 1, agent_id)
    tool_name = tool or tool_of(request)
    for wakeup in wakeups:
        if wakeup.agent_id == agent_id:
            target_wakeup = wakeup
            sandbox = engine.open_sandbox(wakeup)
            res = sandbox.dispatch_world_tool(tool_name, request, aid)
            suspended = _suspended_assistant(wakeup, aid, res.activity_id) if res.suspended and res.activity_id else None
            outcomes.append(sandbox.finish_wakeup(suspended, stub_day_session(wakeup)))
        else:
            outcomes.append(_settle_other_wakeup(engine, wakeup))
    engine.commit_barrier(outcomes)
    assert target_wakeup is not None
    return target_wakeup.observation, action_result(engine, aid)


def _assistant_env(
    tmp_path: Path,
    *,
    extra_apps: list[dict[str, Any]] | None = None,
    two_agents: bool = False,
    two_cities: bool = False,
) -> Path:
    """@brief 复制冻结夹具环境，登记个人助手应用与多档助手路由，按需扩展双人或双城目录。"""
    root = copy_environment(tmp_path / "assistant-env")
    apps = catalog_rows(root, "app-catalog.jsonl")
    apps.extend([
        {"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"},
        {"app_id": "claude", "name": "Claude", "role": "assistant"},
        *(extra_apps or []),
    ])
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda r: r["app_id"]))

    if two_cities:
        locs = catalog_rows(root, "location.jsonl")
        locs.extend([
            {"app_ids": [], "city_id": "city-b", "kind": "park", "location_id": "hub-b", "name": "乙城枢纽"},
            {"app_ids": [], "city_id": "city-b", "kind": "b_store", "location_id": "b-store",
             "name": "乙城甜品铺", "rating": 4.6},
        ])
        write_catalog_rows(root, "location.jsonl", sorted(locs, key=lambda r: r["location_id"]))
        goods = catalog_rows(root, "merchant-catalog.jsonl")
        goods.extend([
            {"app_ids": ["bilibili"], "category": "goods", "goods_id": "instant-pass",
             "instant": True, "name": "在线会员卡", "price_fen": 2500},
            {"category": "snack", "goods_id": "b-cake", "name": "乙城鲜奶蛋糕", "price_fen": 2200,
             "store_kinds": ["b_store"]},
        ])
        write_catalog_rows(root, "merchant-catalog.jsonl", sorted(goods, key=lambda r: r["goods_id"]))
        edges = catalog_rows(root, "map.jsonl") if (root / "catalog" / "map.jsonl").exists() else []
        edges.append({"a": "home", "b": "hub-b", "length_m": 60000, "travel_method_ids": ["driving"]})
        write_catalog_rows(root, "map.jsonl", sorted(edges, key=lambda r: (r["a"], r["b"])))

    if two_agents:
        first_persona = sorted((root / "personas").glob("*.toml"))[0]
        p_doc = tomlkit.parse(first_persona.read_text(encoding="utf-8"))
        p_doc["agent_id"] = 2
        p_doc["name"] = "顾言"
        p_doc["initial_state"]["location"] = p_doc["sociology"]["home_location"]
        (root / "personas" / "persona_2.toml").write_text(tomlkit.dumps(p_doc), encoding="utf-8", newline="\n")

    cfg_path = root / "config.toml"
    cfg = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    cfg["models"]["claude_prof"] = dict(cfg["models"]["reasoner"])
    cfg["model_routing"]["assistant"] = "reasoner"
    cfg["model_routing"]["assistant_apps"] = {"claude": "claude_prof"}
    cfg_path.write_text(tomlkit.dumps(cfg), encoding="utf-8", newline="\n")
    return root


def test_assistant_app_name_resolution_and_side_activity_isolation(engine_factory, tmp_path):
    """核验 ask_assistant 精确、归一、歧义、角色错配、未知应用与无助手环境拒绝，以及副工具对个人助手的隔离。"""
    # 1. 无个人助手应用的环境：工具层省略 assistant_apps，强行调用 ask_assistant 返回 ACTION_NOT_OFFERED
    bare_engine = engine_factory()
    stage_day_plan(bare_engine)
    bare_obs = bare_engine.observations.build_wakeup_observation(bare_engine.context.state.agents[1])[0]
    assert "assistant_apps" not in bare_obs["tool_layer"]["callable_index"]
    _, bare_res = act(bare_engine, "no-asst", _ask("ChatGPT", "你好"), ASSISTANT_TOOL)
    assert bare_res.status == "rejected" and bare_res.error_code == "ACTION_NOT_OFFERED"

    # 2. 含个人助手与归一同名歧义助手的环境
    env_dir = _assistant_env(tmp_path, extra_apps=[
        {"app_id": "ai-alpha", "name": "小助（模拟）", "role": "assistant"},
        {"app_id": "ai-beta", "name": "小助【模拟】", "role": "assistant"},
    ])
    engine = engine_factory(environment_root=env_dir)
    stage_day_plan(engine)
    [w] = engine.prepare_barrier((1,))
    assert w.observation["tool_layer"]["callable_index"]["assistant_apps"] == [
        {"app": "小助（模拟）", "session": "未开启对话"},
        {"app": "小助【模拟】", "session": "未开启对话"},
        {"app": "ChatGPT", "session": "未开启对话"},
        {"app": "Claude", "session": "未开启对话"},
    ]
    sandbox = engine.open_sandbox(w)

    # lookup_targets(kind="app") 绝不列出个人助手应用
    looked = sandbox.lookup_targets({"kind": "app", "keyword": None, "limit": 30, "offset": 0})
    app_names = {row["name"] for row in looked["result"]["targets"]}
    assert {"ChatGPT", "Claude", "小助（模拟）", "小助【模拟】"}.isdisjoint(app_names)

    # start_side_activity(action="interact") 误指个人助手应用 -> ACTION_NOT_OFFERED 引导改调 ask_assistant
    side_bad = sandbox.dispatch_world_tool(
        SIDE_TOOL, StartSideActivityRequest(action="interact", target=["ChatGPT"], detail=None, prefer=None), "c-side",
    )
    assert not side_bad.accepted
    side_item = side_bad.tool_message_payload["result"]["details"]["items"][0]
    assert side_item["error_code"] == "ACTION_NOT_OFFERED" and "ask_assistant" in side_item["why"]

    # 歧义个人助手名称 -> NAME_AMBIGUOUS + 完整 ask_assistant 候选
    amb = sandbox.dispatch_world_tool(ASSISTANT_TOOL, _ask("小助", "今天吃什么"), "c-amb")
    assert not amb.accepted
    amb_item = amb.tool_message_payload["result"]["details"]["items"][0]
    assert amb_item["error_code"] == "NAME_AMBIGUOUS" and amb_item["path"][-1] == "app"
    assert {c["arguments"]["app"] for c in amb_item["candidates"]} == {"小助（模拟）", "小助【模拟】"}
    assert all(c["tool"] == ASSISTANT_TOOL for c in amb_item["candidates"])

    # 写成内容/下单/功能应用 -> ACTION_NOT_OFFERED + 个人助手候选
    for non_asst in ("美团", "抖音", "支付宝"):
        wrong = sandbox.dispatch_world_tool(ASSISTANT_TOOL, _ask(non_asst, "查账单"), f"c-{non_asst}")
        assert not wrong.accepted
        w_item = wrong.tool_message_payload["result"]["details"]["items"][0]
        assert w_item["error_code"] == "ACTION_NOT_OFFERED" and w_item["path"][-1] == "app"
        assert "ChatGPT" in w_item["allowed_values"] and w_item["candidates"]

    # 未知名称 -> NAME_NOT_FOUND
    unk = sandbox.dispatch_world_tool(ASSISTANT_TOOL, _ask("不存在AI", "你好"), "c-unk")
    assert not unk.accepted
    u_item = unk.tool_message_payload["result"]["details"]["items"][0]
    assert u_item["error_code"] == "NAME_NOT_FOUND" and u_item["candidates"]

    # 无损名称归一（全角+空白+（模拟）） -> 受理并记录 resolved
    norm = sandbox.dispatch_world_tool(ASSISTANT_TOOL, _ask("Ｃｈａｔ ＧＰＴ（模拟）", "推荐早饭"), "c-norm")
    assert norm.accepted and norm.suspended and norm.activity_id
    norm_out = sandbox.finish_wakeup(_suspended_assistant(w, "c-norm", norm.activity_id), stub_day_session(w))
    norm_ev = [d for d in norm_out.evidence_drafts if d.event_type == "action_result" and d.action_id == "c-norm"][0]
    assert norm_ev.data["data"]["resolved"] == [{"written": "Ｃｈａｔ ＧＰＴ（模拟）", "as": "ChatGPT"}]


def test_assistant_slot_admission_duration_stream_navigation_and_early_cancellation(engine_factory, tmp_path):
    """核验 60..240s 随机流、停留与在途准入、不阻断出发、睡眠/副槽冲突、暂停拒绝、导航回切与提前取消零调用。"""
    env_dir = _assistant_env(tmp_path)
    engine = engine_factory(
        environment_root=env_dir,
        mutate=lambda _p, cfg: cfg.__setitem__("reconsideration_interval_seconds", 20),
    )
    stage_day_plan(engine)

    # 1. 耗时随机流恒落在 60..240 秒且确定性可复现
    samples = {assistant_seconds(engine.context.state.random_state, f"act:{i}") for i in range(40)}
    assert min(samples) >= ASSISTANT_SECONDS_MIN and max(samples) <= ASSISTANT_SECONDS_MAX and len(samples) > 1
    aid0 = action_identity("dur-check")
    expected_dur = random_stream(engine.context.state.random_state, f"assistant-duration:{aid0}").randint(60, 240)
    _, started0 = act(engine, "dur-check", _ask("ChatGPT", "帮我做个计划"), ASSISTANT_TOOL)
    act0 = engine.context.state.activities[started0.activity_id]
    assert act0.planned_duration_seconds == expected_dur
    assert due_assistant_activities(
        engine.context.state.model_copy(update={"current_time": engine.context.state.end_time}),
    ) == ()
    unrouted_cfg = engine.context.config.model_copy(
        update={
            "model_routing": engine.context.config.model_routing.model_copy(
                update={"assistant": None, "assistant_apps": {}},
            ),
        },
    )
    orig_inputs = engine.context.inputs
    engine.context.inputs = orig_inputs.__class__(**{**orig_inputs.__dict__, "config": unrouted_cfg})
    try:
        with pytest.raises(ProtocolError, match="Assistant model routing profile is missing"):
            build_assistant_task(engine.context, act0)
    finally:
        engine.context.inputs = orig_inputs

    # 2. 推进 20 秒到重估边界：副槽位已占用时拒绝新 ask_assistant，pause_activity 拒绝暂停个人助手，但允许同刻开始主槽位 travel 出发！
    advance_next(engine)
    [w_mid] = engine.prepare_barrier((1,))
    sb_mid = engine.open_sandbox(w_mid)
    conflict_side = sb_mid.dispatch_world_tool(ASSISTANT_TOOL, _ask("Claude", "再问一个"), f"{w_mid.wakeup_id}:dup")
    assert not conflict_side.accepted
    assert conflict_side.tool_message_payload["result"]["error_code"] == "RESOURCE_CONFLICT"
    pause_bad = sb_mid.dispatch_world_tool(
        "pause_activity",
        {"items": [{"activity_name": act0.name, "summary": "先停一下。"}], "errands": []},
        f"{w_mid.wakeup_id}:pause",
    )
    assert not pause_bad.accepted
    assert pause_bad.tool_message_payload["result"]["error_code"] == "ACTIVITY_PAUSE_UNAVAILABLE"

    dep = sb_mid.dispatch_world_tool(MAIN_TOOL, travel("公司", "驾车"), f"{w_mid.wakeup_id}:depart")
    assert dep.accepted
    engine.commit_barrier([sb_mid.finish_wakeup(None, stub_day_session(w_mid))])
    assert resolve_anchor_location(engine.context.state, 1) == ("office", True)
    assert resolve_anchor_location(engine.context.state.model_copy(update={"activities": {}}), 1) == ("home", True)

    # 3. 再推进 20 秒（共 40 秒 < 60 秒下限），提前用 conclude_activity 取消进行中个人助手：不产答案、不进 due_assistants、会话轮数仍为 0、展示「没有答完」
    advance_next(engine)
    _, cancelled = act(
        engine, "cancel-asst",
        {"items": [{"activity_name": act0.name, "summary": "不等回复了。", "memories": [], "views": []}], "errands": []},
        "conclude_activity",
    )
    assert cancelled.status == "completed"
    cancelled_act = engine.context.state.activities[act0.activity_id]
    assert cancelled_act.status == ActivityStatus.CANCELLED and "answer" not in cancelled_act.data
    assert engine.context.state.agents[1].suspended_loop is None
    assert engine.context.state.agents[1].assistant_threads["chatgpt"].turn_count == 0
    assert assistant_details(cancelled_act.model_dump(mode="json"), engine.context.inputs) == {
        "app": "ChatGPT", "state": ASSISTANT_UNFINISHED,
    }
    assert engine.due_assistants() == ()

    # 4. 在途启动与结束个人助手对导航前台的关闭与 50% 概率回切
    nav_outcomes: set[bool] = set()
    for seed in range(1, 25):
        nav_eng = engine_factory(
            environment_root=env_dir,
            mutate=lambda _p, cfg, s=seed: cfg.update(seed=s, reconsideration_interval_seconds=30),
        )
        stage_day_plan(nav_eng)
        _, trip_res = act(nav_eng, "go-office", travel("公司", "驾车"), MAIN_TOOL)
        trip_id = trip_res.activity_id
        assert nav_eng.context.state.agents[1].navigation_foreground is not None
        advance_next(nav_eng)
        if nav_eng.context.state.activities[trip_id].status != ActivityStatus.ACTIVE:
            continue
        _, asst_res = act(nav_eng, "ask-on-road", _ask("ChatGPT", "路上问一句"), ASSISTANT_TOOL)
        asst_act = nav_eng.context.state.activities[asst_res.activity_id]
        # 打开个人助手立刻关闭导航前台并写下 navigation 前台区间事件
        assert nav_eng.context.state.agents[1].navigation_foreground is None
        assert any(
            ev.data.get("kind") == "app_foreground" and ev.data.get("step") == "navigation"
            for ev in events(nav_eng, "environment_event")
        )
        while nav_eng.context.state.current_time < asst_act.planned_end_at:
            if nav_eng.due_assistants():
                break
            if nav_eng.context.state.activities[trip_id].status != ActivityStatus.ACTIVE:
                break
            st = nav_eng.scheduling_state()
            if st.ready_agent_ids:
                [wk] = nav_eng.prepare_barrier()
                sb = nav_eng.open_sandbox(wk)
                sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wk.wakeup_id}:c")
                nav_eng.commit_barrier([sb.finish_wakeup(None, stub_day_session(wk))])
                continue
            advance_next(nav_eng)
        if nav_eng.context.state.activities[trip_id].status != ActivityStatus.ACTIVE or not nav_eng.due_assistants():
            continue
        [(spec, _)] = nav_eng.due_assistants()
        expected_return = (
            random_stream(nav_eng.context.state.random_state, f"navigation-return:{trip_id}:{spec.activity_id}")
            .getrandbits(1) == 1
        )
        nav_eng.complete_assistants([AssistantSessionOutcome(
            action_id=spec.action_id, agent_id=1, activity_id=spec.activity_id, reply="路况正常。",
        )])
        returned = nav_eng.context.state.agents[1].navigation_foreground is not None
        assert returned is expected_return
        nav_outcomes.add(returned)
        if nav_outcomes == {True, False}:
            break
    assert nav_outcomes == {True, False}

    # 5. 睡眠期间、非法请求体与存在待收尾活动时拒绝 ask_assistant
    sleep_eng = engine_factory(environment_root=env_dir)
    stage_day_plan(sleep_eng)
    obs_sleep = observe_only(sleep_eng, "obs-sleep")
    with pytest.raises(BusinessRuleError, match="ACTION_REQUEST_INVALID"):
        start_assistant(
            sleep_eng.context,
            sleep_eng.context.state,
            ToolInvocation(1, "w-bad", "w-bad:action:0001", ASSISTANT_TOOL,
                           {"app": "ChatGPT", "prompt": "你好", "new_chat": "bad"}, "a" * 64, "ev-bad", obs_sleep, None),
        )
    act(sleep_eng, "sleep-now", sleep(60), MAIN_TOOL)
    with pytest.raises(BusinessRuleError, match="RESOURCE_CONFLICT"):
        start_assistant(
            sleep_eng.context,
            sleep_eng.context.state,
            ToolInvocation(1, "w-slp", "w-slp:action:0001", ASSISTANT_TOOL,
                           {"app": "ChatGPT", "prompt": "睡着能问吗", "new_chat": False}, "b" * 64, "ev-slp", obs_sleep, None),
        )
    assert advance_until_ready(sleep_eng)
    _, pending_refused = act(sleep_eng, "ask-before-conclude", _ask("ChatGPT", "待收尾能问吗"), ASSISTANT_TOOL)
    assert pending_refused.status == "rejected" and pending_refused.error_code == "ACTIVITY_CONCLUSION_REQUIRED"


def test_assistant_threads_12_turn_fifo_midnight_persistence_new_chat_and_external_wakeup_cleanup(
    engine_factory, tmp_path,
):
    """核验 12 轮 FIFO 滑窗、应用间会话独立、跨午夜保留、new_chat 重置及挂起中途外部唤醒清理 suspended_loop。"""
    env_dir = _assistant_env(tmp_path)
    engine = engine_factory(
        environment_root=env_dir,
        mutate=lambda _p, cfg: cfg.__setitem__("reconsideration_interval_seconds", 30),
    )
    stage_day_plan(engine)

    def run_one_consultation(app_name: str, prompt_text: str, reply_text: str, *, new_chat: bool = False):
        _start_assistant_suspended(engine, f"turn-{prompt_text}", _ask(app_name, prompt_text, new_chat=new_chat))
        while not engine.due_assistants():
            st = engine.scheduling_state()
            if st.ready_agent_ids:
                [wk] = engine.prepare_barrier()
                sb = engine.open_sandbox(wk)
                sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wk.wakeup_id}:cont")
                engine.commit_barrier([sb.finish_wakeup(None, stub_day_session(wk))])
                continue
            advance_next(engine)
        [(spec, _)] = engine.due_assistants()
        engine.complete_assistants([AssistantSessionOutcome(
            action_id=spec.action_id,
            agent_id=1,
            activity_id=spec.activity_id,
            reply=reply_text,
            referenced_goods_ids=("lemon-tea",),
            referenced_place_ids=("cafe",),
        )])
        return spec

    # 1. ChatGPT 连续对话 14 轮 + Claude 1 轮：验证滑窗最多保留最近 12 轮（轮次 3..14），累计轮数仍为 14
    for idx in range(1, 15):
        spec = run_one_consultation("ChatGPT", f"第{idx}问", f"第{idx}答")
        assert spec.thread_turn == idx
    first_thread_id = engine.context.state.agents[1].assistant_threads["chatgpt"].thread_id
    run_one_consultation("Claude", "Claude首问", "Claude首答")

    gpt_thread = engine.context.state.agents[1].assistant_threads["chatgpt"]
    claude_thread = engine.context.state.agents[1].assistant_threads["claude"]
    assert gpt_thread.turn_count == 14 and len(gpt_thread.turns) == 12
    assert [t.turn_index for t in gpt_thread.turns] == list(range(3, 15))
    assert claude_thread.turn_count == 1 and len(claude_thread.turns) == 1

    obs = engine.observations.build_wakeup_observation(engine.context.state.agents[1])[0]
    assert obs["tool_layer"]["callable_index"]["assistant_apps"] == [
        {"app": "ChatGPT", "session": "已聊 14 轮"},
        {"app": "Claude", "session": "已聊 1 轮"},
    ]

    # 第 15 轮追问时 prior_turns 注入最近 12 轮可读名称快照；随后用 new_chat=True 开启新对话重置 ChatGPT
    spec_15 = run_one_consultation("ChatGPT", "第15问", "第15答", new_chat=False)
    assert spec_15.thread_turn == 15 and len(spec_15.prior_turns) == 12
    assert spec_15.prior_turns[0]["turn"] == 3 and spec_15.prior_turns[-1]["turn"] == 14
    assert spec_15.prior_turns[-1]["referenced_goods"] == ["柠檬茶"]
    assert spec_15.prior_turns[-1]["referenced_places"] == ["三杯咖啡"]

    # 2. 挂起等待期间若外部边界（30s 复议间隔 < 60..240s 咨询时长）提前唤醒并提交新边界动作，清理旧 suspended_loop
    _start_assistant_suspended(engine, "mid-interrupt", _ask("ChatGPT", "中途被打断的提问"))
    assert engine.context.state.agents[1].suspended_loop is not None
    advance_next(engine)
    assert not engine.due_assistants() and engine.scheduling_state().ready_agent_ids == (1,)
    [mid_wakeup] = engine.prepare_barrier((1,))
    assert mid_wakeup.mode == "regular"
    mid_sb = engine.open_sandbox(mid_wakeup)
    assert mid_sb.dispatch_world_tool("continue_activity", {"reason": "继续等回复"}, f"{mid_wakeup.wakeup_id}:c").accepted
    mid_session = stub_day_session(mid_wakeup).model_copy(update={"pending_boundary_calls": ()}, deep=True)
    engine.commit_barrier([mid_sb.finish_wakeup(None, mid_session)])
    assert engine.context.state.agents[1].suspended_loop is None

    while not engine.due_assistants():
        st = engine.scheduling_state()
        if st.ready_agent_ids:
            [wk] = engine.prepare_barrier()
            sb = engine.open_sandbox(wk)
            sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wk.wakeup_id}:c")
            engine.commit_barrier([sb.finish_wakeup(None, stub_day_session(wk))])
            continue
        advance_next(engine)
    [(mid_spec, _)] = engine.due_assistants()
    engine.complete_assistants([AssistantSessionOutcome(
        action_id=mid_spec.action_id, agent_id=1, activity_id=mid_spec.activity_id, reply="中途唤醒后照常答完。",
    )])
    [after_wakeup] = engine.prepare_barrier((1,))
    assert after_wakeup.mode == "regular"
    assert any(
        ev.get("tool") == ASSISTANT_TOOL and ev["result"]["details"]["assistant"]["reply"] == "中途唤醒后照常答完。"
        for ev in after_wakeup.observation["progress_layer"]["events"]
    )

    # 3. new_chat=True 重置指定应用会话但保留另一应用会话
    reset_spec = run_one_consultation("ChatGPT", "全新话题", "全新回答", new_chat=True)
    assert reset_spec.new_chat is True and reset_spec.thread_turn == 1 and reset_spec.prior_turns == ()
    reset_gpt = engine.context.state.agents[1].assistant_threads["chatgpt"]
    assert reset_gpt.thread_id != first_thread_id and reset_gpt.turn_count == 1 and len(reset_gpt.turns) == 1
    assert engine.context.state.agents[1].assistant_threads["claude"].turn_count == 1

    # 4. 推进跨过午夜 00:00（advance_next 自动执行零点回顾、计划与节律结算）：day_session 清空，assistant_threads 原样保留
    from worldmock.foundation.time.readable import local_date

    start_day = local_date(engine.context.state.current_time, engine.context.config.timezone)
    while local_date(engine.context.state.current_time, engine.context.config.timezone) == start_day:
        st = engine.scheduling_state()
        if st.ready_agent_ids:
            [wk] = engine.prepare_barrier((1,))
            sb = engine.open_sandbox(wk)
            pend = pending_names(wk.observation)
            if pend:
                sb.dispatch_world_tool("conclude_activity", conclude_request(*pend), f"{wk.wakeup_id}:end")
            if not any(a.status == ActivityStatus.ACTIVE for a in engine.context.state.activities.values()):
                sb.dispatch_world_tool(MAIN_TOOL, sleep(60), f"{wk.wakeup_id}:sleep")
            else:
                sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wk.wakeup_id}:cont")
            engine.commit_barrier([sb.finish_wakeup(None, stub_day_session(wk))])
            continue
        advance_next(engine)
    assert engine.context.state.agents[1].day_session is None
    assert engine.context.state.agents[1].assistant_threads["chatgpt"].turn_count == 1
    assert engine.context.state.agents[1].assistant_threads["claude"].turn_count == 1


def test_assistant_context_view_queries_transit_anchoring_and_secondary_fact_guard(engine_factory, tmp_path):
    """核验 AssistantContextView 四大足迹领域、记忆与看法读取、跨人隔离、在途目的地城市锚定与双重 Fact Guard。"""
    env_dir = _assistant_env(tmp_path, two_agents=True, two_cities=True)
    engine = engine_factory(environment_root=env_dir)
    stage_day_plan(engine, agent_id=1)
    stage_day_plan(engine, agent_id=2)

    # 1. 构造人物 1 的活动、应用观看、收尾看法与消费，以及人物 2 的独立消费（验证跨人足迹隔离）
    from tests.life.conftest import submit_barrier

    _, [app_aid, p2_aid] = submit_barrier(engine, {
        1: (SIDE_TOOL, use_app("哔哩哔哩")),
        2: (SIDE_TOOL, StartSideActivityRequest(action="purchase", target=["薯片"], detail=None, prefer="美团")),
    })
    app_act, p2_buy = action_result(engine, app_aid), action_result(engine, p2_aid)
    assert app_act.status == "in_progress" and p2_buy.status == "in_progress"
    while engine.context.state.activities[app_act.activity_id].status == ActivityStatus.ACTIVE:
        ready = engine.scheduling_state().ready_agent_ids
        if ready:
            wks = engine.prepare_barrier(ready)
            engine.commit_barrier([_settle_other_wakeup(engine, w) for w in wks])
        else:
            advance_next(engine)
    app_name = engine.context.state.activities[app_act.activity_id].name
    _, concluded = _act_agent(
        engine, "conclude-bili",
        {
            "items": [{
                "activity_name": app_name,
                "summary": "看了一段视频。",
                "memories": [{"type": "reflection", "text": "中午想喝清爽茶饮。", "importance": 0.6, "keywords": ["茶饮"]}],
                "views": [
                    {"type": "relationship", "about": "老周", "text": "老周办事靠谱。", "importance": 0.7, "keywords": ["同事"]},
                    {"type": "preference", "about": "柠檬茶", "text": "喜欢少冰柠檬茶。", "importance": 0.8, "keywords": ["茶"]},
                ],
            }],
            "errands": [],
        },
        "conclude_activity",
        agent_id=1,
    )
    assert concluded.status == "completed"
    _, p1_buy = _act_agent(
        engine, "p1-buy",
        {"action": "purchase", "target": ["柠檬茶"], "detail": None, "prefer": "美团"}, SIDE_TOOL, agent_id=1,
    )
    assert p1_buy.status == "in_progress"
    from worldmock.state.planning.events import ScheduledKind

    while (
        engine.context.state.activities[p1_buy.activity_id].status == ActivityStatus.ACTIVE
        or engine.context.state.activities[p2_buy.activity_id].status == ActivityStatus.ACTIVE
        or any(
            ev.agent_id == 1 and (
                ev.kind in {ScheduledKind.DELIVERY_ARRIVAL, ScheduledKind.ORDER_SHIPPED}
                or ev.due_at <= engine.context.state.current_time + 300
            )
            for ev in engine.context.state.pending_events
        )
    ):
        ready = engine.scheduling_state().ready_agent_ids
        if ready:
            wks = engine.prepare_barrier(ready)
            outs_wait = []
            for w in wks:
                if w.agent_id == 1:
                    sb1 = engine.open_sandbox(w)
                    pend1 = pending_names(w.observation)
                    if pend1:
                        sb1.dispatch_world_tool("conclude_activity", conclude_request(*pend1), f"{w.wakeup_id}:end")
                    has_act1 = any(
                        a.agent_id == 1 and a.status == ActivityStatus.ACTIVE
                        for a in engine.context.state.activities.values()
                    )
                    if has_act1:
                        sb1.dispatch_world_tool("continue_activity", {"reason": None}, f"{w.wakeup_id}:cont")
                    outs_wait.append(sb1.finish_wakeup(None, stub_day_session(w)))
                else:
                    outs_wait.append(_settle_other_wakeup(engine, w))
            engine.commit_barrier(outs_wait)
        else:
            advance_next(engine)
    _ensure_agent_ready(engine, 1)
    pend_before_ask = pending_names(engine.observations.build_wakeup_observation(engine.context.state.agents[1])[0])
    if pend_before_ask:
        _act_agent(engine, "p1-end-before-ask", conclude_request(*pend_before_ask), "conclude_activity", agent_id=1)

    # 2. 人物 1 在家发起 ask_assistant，推进至 due_assistants 验证只读视图与完成态二次 Fact Guard
    origin_wakeup, _, asst_id = _start_assistant_suspended(
        engine, "home-consult", _ask("ChatGPT", "复盘今天开销并推荐饮料"), agent_id=1,
    )
    asst_target_end = engine.context.state.activities[asst_id].planned_end_at
    while engine.context.state.current_time < asst_target_end:
        if engine.due_assistants():
            break
        st = engine.scheduling_state()
        if st.ready_agent_ids:
            wks = engine.prepare_barrier(st.ready_agent_ids)
            outs = []
            for w in wks:
                sb = engine.open_sandbox(w)
                sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{w.wakeup_id}:cont")
                outs.append(sb.finish_wakeup(None, stub_day_session(w)))
            engine.commit_barrier(outs)
            continue
        advance_next(engine)
    [(spec, view)] = engine.due_assistants()
    assert spec.anchor_location_id == "home" and spec.in_transit is False

    # query_memories：不受 3 次上限约束，include_views 返回公开看法且无内部 ID，越界区间返回业务拒绝字典
    for _ in range(5):
        mem_no_views = view.query_memories(QueryMemoriesRequest(
            category="全部", time="今天", keyword=None, include_views=False,
        ))
        assert "结果" in mem_no_views and "views" not in mem_no_views
    mem_with_views = view.query_memories(QueryMemoriesRequest(
        category="全部", time="今天", keyword=None, include_views=True,
    ))
    assert mem_with_views["views"]["relationships"][0]["person"] == "老周"
    assert mem_with_views["views"]["preferences"][0]["subject"] == "柠檬茶"
    enforce_field_blacklist(mem_with_views)
    bad_mem = view.query_memories(QueryMemoriesRequest(
        category="全部", time="2025-01-01~2025-03-01", keyword=None, include_views=False,
    ))
    assert "error_code" in bad_mem

    # query_footprints：四大领域统计、分页、跨人物隔离（不含人物 2 的薯片）与内部标识完全剥离
    purchases_fp = view.query_footprints(QueryFootprintsRequest(
        domain="purchases", start_date="2026-01-05", end_date="2026-01-05",
        keyword=None, limit=1, offset=0,
    ))
    assert purchases_fp["summary"]["total_orders"] == 1
    assert [row["product"] for row in purchases_fp["items"]] == ["柠檬茶"]
    assert "美团" in purchases_fp["summary"]["by_channel"]

    stays_fp = view.query_footprints(QueryFootprintsRequest(
        domain="stays", start_date=None, end_date=None, keyword="家", limit=10, offset=0,
    ))
    assert stays_fp["summary"]["total_stays"] >= 1 and stays_fp["items"][0]["ongoing"] is True

    usage_fp = view.query_footprints(QueryFootprintsRequest(
        domain="app_usage", start_date=None, end_date=None, keyword="哔哩哔哩", limit=10, offset=0,
    ))
    assert usage_fp["summary"]["total_screen_seconds"] > 0
    assert "哔哩哔哩" in usage_fp["summary"]["by_app"]

    acts_fp = view.query_footprints(QueryFootprintsRequest(
        domain="activities", start_date=None, end_date=None, keyword=None, limit=1, offset=0,
    ))
    assert acts_fp["summary"]["total_activities"] >= 2 and acts_fp["has_more"] is True
    for fp_payload in (purchases_fp, stays_fp, usage_fp, acts_fp):
        enforce_field_blacklist(fp_payload)
        raw_fp = json.dumps(fp_payload, ensure_ascii=False)
        for secret in ("order_id", "payment_app_id", "session_id", "activity_id", "action_id", "oversleep_seconds"):
            assert secret not in raw_fp

    # 循环内与二次提交 Fact Guard：拒绝异城商品 b-cake、伪造 ID、十六进制串泄漏与非法证据草稿
    in_loop_bad = view.validate_submission(SubmitAssistantReplyRequest(
        reply="推荐异城蛋糕。", referenced_goods_ids=["b-cake"], referenced_place_ids=[],
    ))
    assert in_loop_bad["valid"] is False and in_loop_bad["error_code"] == "ASSISTANT_FACT_INVALID"

    with pytest.raises(ProtocolError, match="Missing assistant completion outcomes"):
        engine.complete_assistants([])
    for invalid_outcome in (
        AssistantSessionOutcome(action_id=spec.action_id, agent_id=1, activity_id="wrong-act", reply="错活动"),
        AssistantSessionOutcome(action_id="wrong", agent_id=1, activity_id=spec.activity_id, reply="错动作"),
        AssistantSessionOutcome(action_id=spec.action_id, agent_id=2, activity_id=spec.activity_id, reply="错人物"),
        AssistantSessionOutcome(action_id=spec.action_id, agent_id=1, activity_id=spec.activity_id,
                                reply="泄漏哈希 deadbeef"),
        AssistantSessionOutcome(action_id=spec.action_id, agent_id=1, activity_id=spec.activity_id,
                                reply="异城越界", referenced_goods_ids=("b-cake",)),
        AssistantSessionOutcome(action_id=spec.action_id, agent_id=1, activity_id=spec.activity_id,
                                reply="非法证据",
                                evidence_drafts=(EventDraft(event_type="action_result", occurred_at=0, agent_id=1),)),
    ):
        with pytest.raises(ProtocolError):
            engine.complete_assistants([invalid_outcome])

    receipt = engine.complete_assistants([AssistantSessionOutcome(
        action_id=spec.action_id,
        agent_id=1,
        activity_id=spec.activity_id,
        reply="今天买过一杯柠檬茶，下午可以再去三杯咖啡坐坐。",
        referenced_goods_ids=("lemon-tea",),
        referenced_place_ids=("cafe",),
    )])
    assert receipt.completed_count == 1
    wakeups_resume = engine.prepare_barrier()
    resumed_w = next(w for w in wakeups_resume if w.agent_id == 1)
    assert resumed_w.mode == "resume_assistant" and resumed_w.wakeup_id == origin_wakeup.wakeup_id
    assert resumed_w.resume_result_payload["assistant"]["reply"].startswith("今天买过一杯柠檬茶")
    assert resumed_w.resume_result_payload["assistant"]["goods_rows"][0]["product"] == "柠檬茶"
    assert resumed_w.resume_result_payload["assistant"]["place_rows"][0]["name"] == "三杯咖啡"

    res_sb = engine.open_sandbox(resumed_w)
    res_sb.dispatch_world_tool(MAIN_TOOL, do_at("家", "测试休息"), f"{resumed_w.wakeup_id}:action:0002")
    engine.commit_barrier([
        res_sb.finish_wakeup(None, stub_day_session(resumed_w)),
        *(engine.open_sandbox(w).finish_wakeup(None, stub_day_session(w)) for w in wakeups_resume if w.agent_id != 1),
    ])
    today = published_today(
        engine.context.inputs, engine.context.store, 1,
        engine.context.state.current_time, engine.context.store.last_event_seq,
    )
    merged = [e for e in today.entries if e.wakeup_id == origin_wakeup.wakeup_id]
    assert len(merged) == 1 and any(line.kind == "assistant" for line in merged[0].lines)
    full_row = entry_full(merged[0])
    assert "当时咨询" in full_row and any("柠檬茶" in item for item in full_row["当时咨询"])

    # 3. 在途跨城锚定：驾车前往乙城枢纽途中打开个人助手，实体目录自动锚定乙城且标记 buyable_in_transit
    transit_eng = engine_factory(
        environment_root=env_dir,
        mutate=lambda _p, cfg: cfg.__setitem__("reconsideration_interval_seconds", 60),
    )
    stage_day_plan(transit_eng, agent_id=1)
    stage_day_plan(transit_eng, agent_id=2)
    _, [trip_aid, _] = submit_barrier(transit_eng, {
        1: (MAIN_TOOL, travel("乙城枢纽", "驾车")),
        2: (MAIN_TOOL, sleep(120)),
    })
    trip = action_result(transit_eng, trip_aid)
    assert trip.status == "in_progress"
    advance_next(transit_eng)
    _start_assistant_suspended(transit_eng, "transit-consult", _ask("Claude", "到了乙城有什么吃的"), agent_id=1)
    while not transit_eng.due_assistants():
        st = transit_eng.scheduling_state()
        if st.ready_agent_ids:
            wks = transit_eng.prepare_barrier(st.ready_agent_ids)
            outs = []
            for w in wks:
                sb = transit_eng.open_sandbox(w)
                sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{w.wakeup_id}:cont")
                outs.append(sb.finish_wakeup(None, stub_day_session(w)))
            transit_eng.commit_barrier(outs)
            continue
        advance_next(transit_eng)
    [(t_spec, t_view)] = transit_eng.due_assistants()
    assert t_spec.app_id == "claude" and t_spec.anchor_location_id == "hub-b" and t_spec.in_transit is True

    b_goods = t_view.search_goods(SearchGoodsRequest(
        keywords=["蛋糕", "会员卡", "纸巾"], category=None, app=None, store=None,
        max_price_yuan=None, open_only=False, limit=20, offset=0,
    ))
    found_ids = {row["goods_id"] for row in b_goods["items"]}
    assert {"b-cake", "instant-pass"} <= found_ids and "tissue" not in found_ids

    offers = t_view.inspect_goods_offers(InspectGoodsOffersRequest(goods_ids=["instant-pass", "b-cake"]))
    by_gid = {row["goods_id"]: row for row in offers["items"]}
    assert by_gid["instant-pass"]["buyable_in_transit"] is True and by_gid["instant-pass"]["available"] is True
    assert by_gid["b-cake"]["buyable_in_transit"] is False and by_gid["b-cake"]["available"] is False
    assert "当前在途" in by_gid["b-cake"]["unavailable_reason"]

    b_places = t_view.search_places(SearchPlacesRequest(
        keywords=["乙城"], kind=None, open_only=False, limit=10, offset=0,
    ))
    assert {"hub-b", "b-store"} <= {row["location_id"] for row in b_places["items"]}
    assert t_view.validate_submission(SubmitAssistantReplyRequest(
        reply="抵达乙城后可去乙城甜品铺买乙城鲜奶蛋糕，现在路上可先买在线会员卡。",
        referenced_goods_ids=["instant-pass", "b-cake"],
        referenced_place_ids=["b-store"],
    ))["valid"] is True


def test_assistant_goods_query_orders_candidates_by_the_ask_assistant_action(engine_factory, tmp_path):
    """个人助手的 search_goods 与搜索同一次序：可下单的在前，同一组内按随机键 search-order:{action_id}:{goods_id}
    打散，action_id 是受理这次 ask_assistant 的那条动作（docs/design/04-simulation-engine.md「个人助手」）。"""
    env_dir = _assistant_env(tmp_path)
    goods = catalog_rows(env_dir, "merchant-catalog.jsonl")
    goods.extend({"category": "snack", "goods_id": f"order-snack-{index:02d}", "name": f"打散零食{index:02d}",
                  "price_fen": 300 + 10 * index, "store_kinds": ["restaurant" if index % 2 else "convenience_store"]}
                 for index in range(30))
    write_catalog_rows(env_dir, "merchant-catalog.jsonl", sorted(goods, key=lambda row: row["goods_id"]))
    engine = engine_factory(
        environment_root=env_dir,
        mutate=lambda _p, cfg: cfg.__setitem__("reconsideration_interval_seconds", 30),
    )
    stage_day_plan(engine)
    _, aid, _ = _start_assistant_suspended(engine, "order", _ask("Claude", "推荐几样零食"))
    while not engine.due_assistants():
        if engine.scheduling_state().ready_agent_ids:
            [wk] = engine.prepare_barrier()
            sb = engine.open_sandbox(wk)
            sb.dispatch_world_tool("continue_activity", {"reason": None}, f"{wk.wakeup_id}:cont")
            engine.commit_barrier([sb.finish_wakeup(None, stub_day_session(wk))])
            continue
        advance_next(engine)
    [(spec, view)] = engine.due_assistants()
    assert spec.action_id == aid
    items = view.search_goods({
        "keywords": ["打散零食"], "category": None, "app": None, "store": None,
        "max_price_yuan": None, "open_only": False, "limit": 50, "offset": 0,
    })["items"]
    assert len(items) == 30
    assert {row["goods_id"] for row in items} == {f"order-snack-{index:02d}" for index in range(30)}
    random_state = engine.context.state.random_state

    def designed(row):
        draw = random_stream(random_state, f"search-order:{aid}:{row['goods_id']}").random()
        return (not row["available"], draw, row["goods_id"])

    assert [row["goods_id"] for row in items] == [row["goods_id"] for row in sorted(items, key=designed)]
