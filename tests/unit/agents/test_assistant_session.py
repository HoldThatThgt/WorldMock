"""@brief AssistantSessionRunner 纯单元测试：多轮只读并行查询、批次纠错、Fact Guard 纠偏、思考开关与预算耗尽草稿。"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from tests.profile.conftest import make_role
from worldmock.agents.assistant.assistant_session import AssistantSessionRunner
from worldmock.configuration.inputs.models import ModelMetadata, ModelProfileConfig
from worldmock.configuration.model.model_registry import ResolvedModelBinding
from worldmock.foundation.errors import ProtocolError
from worldmock.state.decisions.barrier import AssistantTaskSpec


def _task(turn_budget: int = 5) -> AssistantTaskSpec:
    """@brief 构造纯内存 AssistantTaskSpec 夹具。"""
    return AssistantTaskSpec(
        action_id="run:wake:200:v2:a1:action:0001",
        agent_id=1,
        activity_id="act-assistant-7",
        origin_wakeup_id="run:wake:200:v2:a1",
        app_id="chatgpt",
        thread_id="assistant-thread:1:chatgpt:200:1",
        anchor_location_id="home",
        in_transit=False,
        app_name="ChatGPT",
        thread_turn=1,
        new_chat=False,
        turn_budget=turn_budget,
        prior_turns=(),
        persona_role=make_role(),
        environment_snapshot={"observed_at": "2026-01-05T12:00:00+08:00", "weather": "晴",
                              "position": {"mode": "stay", "place": "家"}},
        todo_snapshot={"ongoing_activities": [], "paused_activities": [], "day_plan": None,
                       "errands": [], "in_transit_orders": []},
        open_apps=("美团",),
        category_overview={"正餐": 3},
        prompt="帮我看看这周点外卖花了多少钱，今晚吃什么合适？",
    )


def _call(cid: str, name: str, args: dict[str, Any]) -> SimpleNamespace:
    """@brief 构造原生函数调用响应项。"""
    return SimpleNamespace(
        id=cid, type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
    )


def _reply(calls: list[SimpleNamespace], *, reasoning: str | None = None) -> SimpleNamespace:
    """@brief 构造假模型响应。"""
    return SimpleNamespace(
        model="gpt-assistant",
        choices=[SimpleNamespace(
            finish_reason="tool_calls",
            message=SimpleNamespace(role="assistant", content=None,
                                    tool_calls=calls, reasoning_content=reasoning),
        )],
        usage={"prompt_tokens": 120, "completion_tokens": 24},
    )


class _ScriptedAssistantClient:
    """@brief 捕获请求字典并按预设队列返回响应的模型客户端替身。"""

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.requests: list[dict[str, Any]] = []

    async def call(self, request: dict[str, Any]) -> Any:
        self.requests.append(request)
        return self._script.pop(0)


class _FakeAssistantView:
    """@brief 记录全部六个 AssistantContextHandle 方法调用并按队列返回核验结果的视图替身。"""

    def __init__(self, verdicts: list[dict[str, Any]], *, fail_on: str | None = None) -> None:
        self._verdicts = list(verdicts)
        self._fail_on = fail_on
        self.calls: list[tuple[str, Any]] = []

    def query_memories(self, request) -> dict[str, Any]:
        if self._fail_on == "query_memories":
            raise RuntimeError("memory store failure")
        self.calls.append(("query_memories", request))
        return {"结果": [{"日期": "2026-01-04", "饮食": "昨晚吃了重油烧烤。"}], "views": {"relationships": [], "preferences": []}}

    def query_footprints(self, request) -> dict[str, Any]:
        if self._fail_on == "query_footprints":
            raise RuntimeError("footprint store failure")
        self.calls.append(("query_footprints", request))
        return {"domain": request.domain, "total": 1, "summary": {"total_orders": 1, "total_spent": "28 元"}, "items": []}

    def search_goods(self, request) -> dict[str, Any]:
        self.calls.append(("search_goods", request))
        return {"total": 1, "items": [{"goods_id": "lemon-tea", "name": "柠檬茶"}], "has_more": False, "next_offset": 1}

    def inspect_goods_offers(self, request) -> dict[str, Any]:
        self.calls.append(("inspect_goods_offers", request))
        return {"items": [{"goods_id": "lemon-tea", "found": True, "available": True}]}

    def search_places(self, request) -> dict[str, Any]:
        self.calls.append(("search_places", request))
        return {"total": 1, "items": [{"location_id": "cafe", "name": "三杯咖啡"}], "has_more": False, "next_offset": 1}

    def validate_submission(self, request) -> dict[str, Any]:
        self.calls.append(("validate_submission", request))
        return self._verdicts.pop(0)


def _binding(client: Any, *, thinking: bool = True, prompt_cache_key: bool = True) -> ResolvedModelBinding:
    """@brief 构造指定思考开关与缓存开关的 ResolvedModelBinding。"""
    profile = ModelProfileConfig(
        provider="openai_compatible", base_url="https://api.example.invalid/v1",
        requested_model="gpt-assistant", api_key_env="WORLDMOCK_API_KEY",
        metadata_url="https://api.example.invalid/v1/models", context_window=262144,
        thinking=thinking, max_output_tokens=4096, max_react_turns=8,
        prompt_cache_key=prompt_cache_key,
    )
    meta = ModelMetadata(
        requested_model="gpt-assistant", metadata_url="https://api.example.invalid/v1/models",
        context_window=262144, max_output_tokens=4096,
    )
    return ResolvedModelBinding("assistant-prof", profile, meta, client, 4096)


@pytest.mark.asyncio
async def test_assistant_session_multi_turn_queries_fact_guard_recovery_and_evidence():
    """@brief 多源并行只读查询、ASSISTANT_FACT_INVALID 循环内退回重交、思考模式透传及证据归属核验。"""
    runner = AssistantSessionRunner()
    view = _FakeAssistantView([
        {
            "valid": False,
            "error_code": "ASSISTANT_FACT_INVALID",
            "invalid_goods_ids": ["hallucinated-id"],
            "invalid_place_ids": [],
            "message": "Unknown goods id",
        },
        {"valid": True},
    ])
    client = _ScriptedAssistantClient([
        _reply([
            _call("q1", "query_memories", {"category": "饮食", "time": "今天", "keyword": None, "include_views": True}),
            _call("q2", "query_footprints", {"domain": "purchases", "start_date": "2026-01-01",
                                             "end_date": "2026-01-05", "keyword": None, "limit": 10, "offset": 0}),
        ], reasoning="先看记忆与账单"),
        _reply([
            _call("q3", "search_goods", {"keywords": ["柠檬茶"], "category": None, "app": None, "store": None,
                                         "max_price_yuan": None, "open_only": True, "limit": 5, "offset": 0}),
            _call("q4", "inspect_goods_offers", {"goods_ids": ["lemon-tea"]}),
            _call("q5", "search_places", {"keywords": ["咖啡"], "kind": None, "open_only": True, "limit": 5, "offset": 0}),
        ]),
        _reply([_call("s1", "submit_assistant_reply", {
            "reply": "推荐这款茶饮。",
            "referenced_goods_ids": ["hallucinated-id"],
            "referenced_place_ids": [],
        })]),
        _reply([_call("s2", "submit_assistant_reply", {
            "reply": "  这周已花 28 元，今晚可以喝柠檬茶或去三杯咖啡坐坐。  ",
            "referenced_goods_ids": ["lemon-tea"],
            "referenced_place_ids": ["cafe"],
        })]),
    ])
    outcome = await runner.run(_task(turn_budget=4), view, _binding(client, thinking=True, prompt_cache_key=True))
    assert outcome.reply == "这周已花 28 元，今晚可以喝柠檬茶或去三杯咖啡坐坐。"
    assert outcome.referenced_goods_ids == ("lemon-tea",)
    assert outcome.referenced_place_ids == ("cafe",)
    assert [name for name, _ in view.calls] == [
        "query_memories", "query_footprints", "search_goods",
        "inspect_goods_offers", "search_places", "validate_submission", "validate_submission",
    ]
    for req in client.requests:
        assert req["extra_body"] == {"thinking": {"type": "enabled"}}
        assert "prompt_cache_key" not in req["extra_body"]
        assert len(req["tools"]) == 6
    feedback_msg = client.requests[3]["messages"][-1]
    assert feedback_msg["role"] == "tool" and feedback_msg["tool_call_id"] == "s1"
    assert "ASSISTANT_FACT_INVALID" in feedback_msg["content"]

    assert len(outcome.evidence_drafts) == 8
    reqs = [d for d in outcome.evidence_drafts if d.event_type == "model_request"]
    resps = [d for d in outcome.evidence_drafts if d.event_type == "model_response"]
    assert [d.data["call_id"] for d in reqs] == [
        f"run:wake:200:v2:a1:action:0001:assistant:{turn:04d}:attempt:1" for turn in range(1, 5)
    ]
    assert all(
        d.data["purpose"] == "assistant_session"
        and d.activity_id == "act-assistant-7"
        and d.wakeup_id == "run:wake:200:v2:a1"
        for d in outcome.evidence_drafts
    )
    assert [r.caused_by[0] for r in resps] == [q.event_id for q in reqs]


@pytest.mark.asyncio
async def test_assistant_session_recovers_from_empty_or_mixed_batches_and_respects_disabled_thinking():
    """@brief 空工具调用、读写混批、双交卷混批均回传 TOOL_CALL_REQUIRED 纠错；thinking=False 时禁用思考并支持纯问答交卷。"""
    runner = AssistantSessionRunner()
    view = _FakeAssistantView([{"valid": True}])
    client = _ScriptedAssistantClient([
        _reply([]),
        _reply([
            _call("m1", "query_memories", {"category": "全部", "time": "今天", "keyword": None, "include_views": False}),
            _call("m2", "submit_assistant_reply", {"reply": "混批", "referenced_goods_ids": [], "referenced_place_ids": []}),
        ]),
        _reply([
            _call("d1", "submit_assistant_reply", {"reply": "第一条", "referenced_goods_ids": [], "referenced_place_ids": []}),
            _call("d2", "submit_assistant_reply", {"reply": "第二条", "referenced_goods_ids": [], "referenced_place_ids": []}),
        ]),
        _reply([_call("ok", "submit_assistant_reply", {
            "reply": "今晚在家早点休息即可，不必额外买东西。",
            "referenced_goods_ids": [],
            "referenced_place_ids": [],
        })]),
    ])
    outcome = await runner.run(_task(turn_budget=4), view, _binding(client, thinking=False))
    assert outcome.referenced_goods_ids == () and outcome.referenced_place_ids == ()
    assert all(req["extra_body"] == {"thinking": {"type": "disabled"}} for req in client.requests)
    assert "TOOL_CALL_REQUIRED" in client.requests[2]["messages"][-1]["content"]
    assert "TOOL_CALL_REQUIRED" in client.requests[3]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_assistant_session_budget_exhaustion_and_service_failure_attach_evidence_drafts(caplog):
    """@brief 回合预算耗尽抛 ProtocolError，视图服务异常抛 RuntimeError，两者均写英文错误日志并挂载 evidence_drafts。"""
    runner = AssistantSessionRunner()
    view = _FakeAssistantView([{"valid": False, "error_code": "ASSISTANT_FACT_INVALID"}])
    client = _ScriptedAssistantClient([
        _reply([_call("q1", "query_memories", {"category": "全部", "time": "今天", "keyword": None, "include_views": False})]),
        _reply([_call("s1", "submit_assistant_reply", {
            "reply": "未通过核验。", "referenced_goods_ids": ["bad-id"], "referenced_place_ids": [],
        })]),
    ])
    with caplog.at_level(logging.ERROR), pytest.raises(
        ProtocolError, match="^Assistant session turn budget exhausted$"
    ) as caught:
        await runner.run(_task(turn_budget=2), view, _binding(client))
    assert len(caught.value.evidence_drafts) == 4
    assert any("Assistant session act-assistant-7 failed" in r.getMessage() for r in caplog.records)

    broken_view = _FakeAssistantView([], fail_on="query_footprints")
    broken_client = _ScriptedAssistantClient([
        _reply([_call("f1", "query_footprints", {
            "domain": "stays", "start_date": None, "end_date": None, "keyword": None, "limit": 5, "offset": 0,
        })]),
    ])
    with pytest.raises(RuntimeError, match="TOOL_SERVICE_FAILED") as svc_err:
        await runner.run(_task(turn_budget=2), broken_view, _binding(broken_client))
    assert len(svc_err.value.evidence_drafts) == 2
