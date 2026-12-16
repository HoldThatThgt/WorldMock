"""@brief 四阶段统一静态 Role 逐字节一致、search 与月/年回顾零人设隔离、world_context 隔离与 Compaction 保真集成测试。"""

from __future__ import annotations

import copy
from datetime import datetime
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from typing import Any

import tomlkit

from tests.frozen_inputs import fixture_metadata
from tests.life.conftest import (
    StubMemoryDigestClient,
    StubPlanDayClient,
    action_identity,
    advance_next,
    conclude_request,
    drive,
    search_world,
    settle_midnight_tasks,
    sleep,
    stage_day_plan,
    stage_routing_registry,
    stub_day_session,
    wakeup_for,
)
from tests.life.environment_inputs import copy_environment
from tests.life.environment_runtime import act, make_engine
from tests.life.persona_inputs import declare
from worldmock.agents.assistant.assistant_session import AssistantSessionRunner
from worldmock.agents.life_agent import LifeAgent, person_inputs
from worldmock.agents.prompt.life_prompt import system_message, user_layer
from worldmock.agents.prompt.prompt_capacity import CompactionInput, compact_day_session
from worldmock.agents.search.search_session import SearchSessionRunner
from worldmock.configuration.inputs.environment import load_environment
from worldmock.configuration.persona.role import compile_persona_role
from worldmock.runtime.lifecycle.midnight import settle_pending_day_plans, settle_pending_memory_digests
from worldmock.simulation_engine.observation.layers.observe import layer_changes
from worldmock.state.interaction.actions import ASSISTANT_TOOL, START_TOOLS

MAIN_TOOL = START_TOOLS[0]

_MULTI_AGENT_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/multi-agent-environment"
_WORLD_CONTEXT = "2026年1月测试背景标记：仅供内容过滤阶段可见，绝不可泄露给数字人或子会话。"
_PRIOR_FACTS = (
    "2025-12-20 已与团队完成年度需求对齐。",
    "开跑前已在家里备妥本周常备物资。",
)
_CURRENT_GOALS = "完成本周需求评审并保持规律作息。"
_CONSTITUTION = "日常体力活动水平偏低，体育爱好以观赛为主、极少亲自上场。"


def _canonical_bytes(value: Any) -> bytes:
    """@brief 按确定性紧凑 UTF-8 JSON 编码对象，供四阶段逐字节一致比对。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _tool_reply(tool_name: str, arguments: dict[str, Any], *, call_id: str, model: str) -> Any:
    """@brief 构造标准 LiteLLM 样式单工具调用模型响应。"""
    call = SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=tool_name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )
    message = SimpleNamespace(
        role="assistant",
        content="",
        reasoning_content="结合处境作答。",
        tool_calls=[call],
    )
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(finish_reason="tool_calls", message=message)],
        usage={"prompt_tokens": 120, "completion_tokens": 24, "total_tokens": 144},
    )


class _RecordingClient:
    """@brief 记录全部原始模型请求并按脚本队列返回响应的确定性客户端桩。"""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        """@brief 保存深拷贝请求并返回下一条预设响应。"""
        self.calls.append(copy.deepcopy(request))
        return self._responses.pop(0)

    async def close(self) -> None:
        """@brief 空关闭钩子，满足注册表回收协议。"""


def _prepare_assistant_env(
    dest: Path,
    *,
    start_iso: str = "2026-01-05T23:00:00+08:00",
    stop_iso: str = "2026-01-06T08:00:00+08:00",
) -> Path:
    """@brief 复制含个人助手应用的单人环境，并写入体质、既往事实、阶段目标与 world_context。"""
    shutil.copytree(_MULTI_AGENT_FIXTURE, dest)
    (dest / "personas" / "persona_2.toml").unlink()
    cfg_path = dest / "config.toml"
    cfg = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    cfg["start_time"] = datetime.fromisoformat(start_iso)
    cfg["stop_time"] = datetime.fromisoformat(stop_iso)
    cfg["world_context"] = _WORLD_CONTEXT
    cfg["model_routing"]["agent_overrides"] = tomlkit.table()
    cfg_path.write_text(tomlkit.dumps(cfg), encoding="utf-8", newline="\n")
    declare(
        dest,
        **{
            "physiology.constitution": _CONSTITUTION,
            "initial_state.prior_facts": list(_PRIOR_FACTS),
            "initial_state.current_goals": _CURRENT_GOALS,
        },
    )
    return dest


def test_four_stages_receive_byte_identical_role_and_zero_world_context_leak(tmp_path: Path) -> None:
    """@brief 验证 action、plan_day、digest(day)、assistant 四阶段收到逐字节相同 Role 且均零泄露 world_context。"""
    root = _prepare_assistant_env(tmp_path / "four-stage-env")
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    persona = loaded.persona_by_id[1]
    expected_role = compile_persona_role(persona)
    expected_bytes = _canonical_bytes(expected_role)

    engine = make_engine(tmp_path / "run", root)
    try:
        # 1. plan_day 阶段：通过真实零点计划入口采集发往模型的载荷。
        plan_client = StubPlanDayClient({"requested_model": "test-model"})
        digest_client = StubMemoryDigestClient({"requested_model": "test-model"})
        action_client = _RecordingClient([
            _tool_reply(
                ASSISTANT_TOOL,
                {"app": "ChatGPT", "prompt": "帮我看看今晚怎么安排合适？", "new_chat": True},
                call_id="call-ask-1",
                model="test-model",
            ),
        ])
        assistant_client = _RecordingClient([
            _tool_reply(
                "submit_assistant_reply",
                {
                    "reply": "今晚先好好休息，明天按节奏推进评审即可。",
                    "referenced_goods_ids": [],
                    "referenced_place_ids": [],
                },
                call_id="call-asst-1",
                model="test-gpt-assistant",
            ),
        ])
        registry = stage_routing_registry(
            engine.context.config,
            engine.context.inputs.model_metadata,
            action_client,
            stage_clients={"plan_day": plan_client, "digest": digest_client},
        )
        drive(settle_pending_day_plans(engine, registry))
        assert len(plan_client.calls) == 1
        plan_req = plan_client.calls[0]
        plan_payload = json.loads(plan_req["messages"][1]["content"])
        assert _canonical_bytes(plan_payload["人设层"]) == expected_bytes
        assert plan_payload["既往事实"] == list(_PRIOR_FACTS)
        assert plan_payload["当前阶段目标"] == _CURRENT_GOALS
        assert _WORLD_CONTEXT not in json.dumps(plan_req, ensure_ascii=False)

        # 2. action 阶段：驱动真实 LifeAgent 发起 ask_assistant，采集主决策请求载荷。
        wakeup = wakeup_for(engine)
        sandbox = engine.open_sandbox(wakeup)
        agent_runner = LifeAgent(person_inputs(loaded.persona_by_id[1], has_assistant=True))
        outcome = drive(agent_runner.decide_wakeup(wakeup, sandbox, registry.resolve("action", 1)))
        engine.commit_barrier([outcome])
        assert len(action_client.calls) == 1
        action_req = action_client.calls[0]
        action_layers = json.loads(action_req["messages"][1]["content"])
        action_role = next(layer for layer in action_layers if layer.get("layer") == "人设层")
        action_memory = next(layer for layer in action_layers if layer.get("layer") == "记忆层")
        assert _canonical_bytes(action_role) == expected_bytes
        assert action_memory["既往事实"] == list(_PRIOR_FACTS)
        assert _WORLD_CONTEXT not in json.dumps(action_req, ensure_ascii=False)

        # 3. assistant 阶段：推进至个人助手到期，驱动真实 AssistantSessionRunner 采集请求载荷。
        while not engine.due_assistants():
            advance_next(engine)
        due_asst = engine.due_assistants()
        assert len(due_asst) == 1
        task, view = due_asst[0]
        asst_binding = registry.resolve_assistant(task.app_id, task.agent_id)
        asst_binding = SimpleNamespace(
            profile_id=asst_binding.profile_id,
            profile=asst_binding.profile,
            metadata=asst_binding.metadata,
            client=assistant_client,
            effective_max_tokens=asst_binding.effective_max_tokens,
        )
        asst_outcome = drive(AssistantSessionRunner().run(task, view, asst_binding))
        engine.complete_assistants([asst_outcome])
        assert len(assistant_client.calls) == 1
        asst_req = assistant_client.calls[0]
        asst_payload = json.loads(asst_req["messages"][1]["content"])
        assert _canonical_bytes(asst_payload["persona"]) == expected_bytes
        assert _WORLD_CONTEXT not in json.dumps(asst_req, ensure_ascii=False)

        # 4. digest(day) 阶段：在当天睡觉跨过零点，执行真实日回顾采集请求载荷。
        wake2 = wakeup_for(engine)
        sb2 = engine.open_sandbox(wake2)
        pending = [
            item.name
            for item in engine.context.state.activities.values()
            if item.status != "active" and item.concluded_at is None
        ]
        if pending:
            sb2.dispatch_world_tool("conclude_activity", conclude_request(*pending), action_identity("c1", 1))
        sb2.dispatch_world_tool(MAIN_TOOL, sleep(600), action_identity("slp", 2))
        engine.commit_barrier([sb2.finish_wakeup(None, stub_day_session(wake2))])
        while not engine.midnight_rhythm_pending:
            advance_next(engine, settle_midnight=False)
        drive(settle_pending_memory_digests(engine, registry))
        assert len(digest_client.calls) == 1
        digest_req = digest_client.calls[0]
        digest_payload = json.loads(digest_req["messages"][1]["content"])
        assert _canonical_bytes(digest_payload["人设层"]) == expected_bytes
        assert _WORLD_CONTEXT not in json.dumps(digest_req, ensure_ascii=False)
    finally:
        engine.close()


def test_search_and_month_year_digests_have_zero_persona_and_zero_world_context(tmp_path: Path) -> None:
    """@brief 验证 search 子会话与月/年回顾严格零人设注入且零 world_context 泄露。"""
    root = _prepare_assistant_env(
        tmp_path / "cross-year-env",
        start_iso="2025-12-31T23:00:00+08:00",
        stop_iso="2026-01-01T08:00:00+08:00",
    )
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    persona = loaded.persona_by_id[1]
    engine = make_engine(tmp_path / "run", root)
    try:
        stage_day_plan(engine)
        # 1. search 子会话零人设与零 world_context 断言。
        _, started = act(engine, "search-food", search_world("牛肉面"))
        assert started.status == "in_progress"
        while not engine.due_searches():
            advance_next(engine)
        search_task, catalog_view = engine.due_searches()[0]
        search_client = _RecordingClient([
            _tool_reply(
                "submit_search_results",
                {"goods_ids": [], "place_ids": [], "summary": "当前时段暂无可下单门店。"},
                call_id="call-search-1",
                model="test-search-model",
            ),
        ])
        registry = stage_routing_registry(
            engine.context.config,
            engine.context.inputs.model_metadata,
            search_client,
            stage_clients={"search": search_client},
        )
        search_out = drive(SearchSessionRunner().run(search_task, catalog_view, registry.resolve("search", 1)))
        engine.complete_searches([search_out])
        assert len(search_client.calls) == 1
        search_text = json.dumps(search_client.calls[0], ensure_ascii=False)
        for forbidden in ("人设层", '"persona"', persona.name, _CONSTITUTION, _PRIOR_FACTS[0], _WORLD_CONTEXT):
            assert forbidden not in search_text

        # 2. 跨过 2026-01-01 00:00 零点，一次性结算日、月、年三级回顾并逐级核验。
        act(engine, "sleep-over-year", sleep(480))
        while not engine.midnight_rhythm_pending:
            advance_next(engine, settle_midnight=False)
        digest_client = StubMemoryDigestClient({"requested_model": "test-model"})
        plan_client = StubPlanDayClient({"requested_model": "test-model"})
        settle_midnight_tasks(engine, plan_client=plan_client, digest_client=digest_client)

        assert len(digest_client.calls) == 3
        day_payload = json.loads(digest_client.calls[0]["messages"][1]["content"])
        month_payload = json.loads(digest_client.calls[1]["messages"][1]["content"])
        year_payload = json.loads(digest_client.calls[2]["messages"][1]["content"])
        assert day_payload["人设层"] == compile_persona_role(persona)
        for higher_req, higher_payload in (
            (digest_client.calls[1], month_payload),
            (digest_client.calls[2], year_payload),
        ):
            assert "人设层" not in higher_payload
            assert "persona" not in higher_payload
            raw = json.dumps(higher_req, ensure_ascii=False)
            for forbidden in ("人设层", persona.name, _CONSTITUTION, _WORLD_CONTEXT):
                assert forbidden not in raw
    finally:
        engine.close()


def test_prior_facts_do_not_churn_and_survive_intraday_compaction(tmp_path: Path) -> None:
    """@brief 验证 记忆层.既往事实 在连续唤醒增量比对中零抖动，且经日内 Compaction 后完整保真。"""
    root = copy_environment(tmp_path / "compaction-env")
    declare(
        root,
        **{
            "physiology.constitution": _CONSTITUTION,
            "initial_state.prior_facts": list(_PRIOR_FACTS),
        },
    )
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    expected_role = compile_persona_role(loaded.persona_by_id[1])
    engine = make_engine(tmp_path / "run", root)
    try:
        stage_day_plan(engine)
        wake1 = wakeup_for(engine)
        assert wake1.observation["memory_layer"]["既往事实"] == list(_PRIOR_FACTS)

        # 发起并完成睡眠后再次唤醒，核对 layer_changes 不把静态既往事实误报为变动。
        act(engine, "nap", sleep(30))
        while engine.scheduling_state().ready_agent_ids == ():
            advance_next(engine)
        wake2 = wakeup_for(engine)
        assert wake2.observation["memory_layer"]["既往事实"] == list(_PRIOR_FACTS)
        diff = layer_changes(wake1.observation, wake2.observation)
        memory_diff = diff.get("记忆层") or diff.get("memory_layer") or {}
        assert "既往事实" not in memory_diff

        # 构造带 8 组对话尾部的真实日内 Compaction 输入，验证重建后人设层与既往事实逐字保真。
        base_layers = [
            copy.deepcopy(expected_role),
            *(copy.deepcopy(wake1.observation[key]) for key in (
                "memory_layer", "todo_layer", "tool_layer", "environment_layer", "progress_layer",
            )),
        ]
        sys_text = system_message()["content"]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_text},
            {"role": "user", "content": json.dumps(base_layers, ensure_ascii=False, separators=(",", ":"))},
        ]
        for idx in range(8):
            cid = f"tc-{idx}"
            messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": cid,
                    "type": "function",
                    "function": {"name": "continue_activity", "arguments": "{}"},
                }],
            })
            messages.append({
                "role": "tool",
                "tool_call_id": cid,
                "content": json.dumps({"ok": True, "step": idx}, ensure_ascii=False),
            })

        session = stub_day_session(wake1).model_copy(
            update={"system_prompt": sys_text, "messages": copy.deepcopy(messages)},
            deep=True,
        )
        snapshot = {
            **{
                key: copy.deepcopy(wake2.observation[key])
                for key in ("tool_layer", "memory_layer", "todo_layer", "environment_layer", "progress_layer")
            },
            "progress_meta": list(wake2.observation.get("progress_meta", ())),
        }
        compacted = compact_day_session(CompactionInput(
            model="test-model",
            tools=[],
            messages=messages,
            day_session=session,
            snapshot=snapshot,
            settled_day_events=wake2.settled_day_events,
        ))
        assert compacted is not None
        rebuilt_layers = json.loads(compacted.messages[1]["content"])
        rebuilt_role = next(layer for layer in rebuilt_layers if layer.get("layer") == "人设层")
        rebuilt_memory = next(layer for layer in rebuilt_layers if layer.get("layer") == "记忆层")
        assert _canonical_bytes(rebuilt_role) == _canonical_bytes(expected_role)
        assert rebuilt_memory["既往事实"] == list(_PRIOR_FACTS)
    finally:
        engine.close()
