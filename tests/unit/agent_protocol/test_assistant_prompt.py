"""@brief 个人助手子会话提示词、轻量处境用户消息黑名单隔离、指纹计算与主决策动态显隐 Schema 验证。"""

from __future__ import annotations

import json

import pytest

from tests.profile.conftest import make_role
from worldmock.agents.assistant import assistant_prompt
from worldmock.agents.assistant.assistant_prompt import (
    ASSISTANT_SYSTEM_PROMPT,
    ASSISTANT_TOOL_DESCRIPTIONS,
    assistant_prompt_sha256,
    assistant_system_message,
    assistant_tool_schema_sha256,
    assistant_tools,
    assistant_user_message,
)
from worldmock.agents.life_agent import LifeAgent, PersonInputs, life_tool_schema_sha256
from worldmock.agents.prompt.life_prompt import (
    ASSISTANT_SYSTEM_RULE,
    LIFE_SYSTEM_LAYER,
    life_prompt_sha256,
    life_system_layer,
)
from worldmock.agents.prompt.narration import (
    FORBIDDEN_OBSERVATION_KEYS,
    ForbiddenObservationFieldError,
)
from worldmock.agents.prompt.prompt_schemas import validate_layer
from worldmock.state.decisions.barrier import AssistantTaskSpec
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.assistant_requests import ASSISTANT_SESSION_MODELS


def _task(*, in_transit: bool = False, new_chat: bool = False) -> AssistantTaskSpec:
    """@brief 构造只含脱敏公开快照的 AssistantTaskSpec 测试样本。"""
    position = (
        {
            "mode": "transit",
            "origin": "家",
            "destination": "公司",
            "method": "驾车",
            "eta": "2026-01-05T08:40:00+08:00",
            "remaining": "20 分钟",
        }
        if in_transit
        else {"mode": "stay", "place": "家"}
    )
    return AssistantTaskSpec(
        action_id="run:wake:100:v1:a1:action:0001",
        agent_id=1,
        activity_id="act-asst-1",
        origin_wakeup_id="run:wake:100:v1:a1",
        app_id="chatgpt",
        thread_id="assistant-thread:1:chatgpt:100:1",
        anchor_location_id="office" if in_transit else "home",
        in_transit=in_transit,
        app_name="ChatGPT",
        thread_turn=2,
        new_chat=new_chat,
        turn_budget=8,
        prior_turns=(
            {
                "turn": 1,
                "asked_at": "2026-01-05T08:05:00+08:00",
                "prompt": "帮我看看今天早饭吃什么",
                "reply": "早饭可以试试热豆浆配饭团。",
                "referenced_goods": ["饭团"],
                "referenced_places": [],
            },
        ),
        persona_role=make_role(),
        environment_snapshot={
            "observed_at": "2026-01-05T08:20:00+08:00",
            "local_date": "2026-01-05",
            "weather": "晴",
            "position": position,
            "duty": {"status": "即将上班", "workplace": "公司"},
            "tomorrow": {"date": "2026-01-06", "weekday": "星期二", "day": "工作日"},
            "body": {"appetite": "有点饿", "sleepiness": "清醒", "relaxation": "不闷", "social": "不想找人"},
            "balance": "500 元",
        },
        todo_snapshot={
            "ongoing_activities": [],
            "paused_activities": [],
            "day_plan": {"date": "2026-01-05", "goals": []},
            "errands": [],
            "in_transit_orders": [],
        },
        open_apps=("美团", "饿了么"),
        category_overview={"正餐": 4, "饮料": 2},
        prompt="到公司附近买哪杯咖啡提神比较好？",
    )


def test_assistant_system_and_user_messages_enforce_lightweight_snapshot_and_blacklist() -> None:
    """@brief 子会话消息只暴露 11 个公开键，new_chat=True 强制清空历史，任何黑名单键泄漏直接拦截。"""
    sys_msg = assistant_system_message()
    assert sys_msg == {"role": "system", "content": ASSISTANT_SYSTEM_PROMPT}
    for required_word in ("query_memories", "query_footprints", "search_goods", "submit_assistant_reply"):
        assert required_word in sys_msg["content"]

    stay_msg = assistant_user_message(_task(in_transit=False, new_chat=False))
    assert stay_msg["role"] == "user"
    decoded = json.loads(stay_msg["content"])
    assert set(decoded) == {
        "app_name", "thread_turn", "new_chat", "turn_budget", "prior_turns",
        "persona", "environment", "todo", "open_apps", "category_overview", "prompt",
    }
    assert decoded["persona"] == make_role()
    assert decoded["environment"]["position"] == {"mode": "stay", "place": "家"}
    assert len(decoded["prior_turns"]) == 1 and decoded["prior_turns"][0]["referenced_goods"] == ["饭团"]
    for internal_key in (
        "action_id", "agent_id", "activity_id", "origin_wakeup_id",
        "app_id", "thread_id", "anchor_location_id", "in_transit",
    ):
        assert internal_key not in decoded

    transit_new_msg = assistant_user_message(_task(in_transit=True, new_chat=True))
    transit_decoded = json.loads(transit_new_msg["content"])
    assert transit_decoded["new_chat"] is True and transit_decoded["prior_turns"] == []
    assert transit_decoded["environment"]["position"]["mode"] == "transit"
    assert transit_decoded["environment"]["position"]["destination"] == "公司"

    for poisoned_key in ("location_id", "balance_fen", "persona_views", "activities", "energy_kcal"):
        assert poisoned_key in FORBIDDEN_OBSERVATION_KEYS
        poisoned_task = _task().model_copy(
            update={"environment_snapshot": {**_task().environment_snapshot, poisoned_key: "leaked"}}
        )
        with pytest.raises(ForbiddenObservationFieldError):
            assistant_user_message(poisoned_task)


def test_assistant_tools_and_sha256_fingerprints_react_to_changes(monkeypatch) -> None:
    """@brief 六个严格工具按固定次序输出，提示词与工具 Schema 指纹均为确定性 64 位 SHA-256 并随变更刷新。"""
    tools = assistant_tools()
    assert [item["function"]["name"] for item in tools] == list(ASSISTANT_SESSION_MODELS)
    assert set(ASSISTANT_TOOL_DESCRIPTIONS) == set(ASSISTANT_SESSION_MODELS)
    for item in tools:
        fn = item["function"]
        assert item["type"] == "function" and fn["strict"] is True
        assert fn["description"] == ASSISTANT_TOOL_DESCRIPTIONS[fn["name"]]
        raw = json.dumps(fn["parameters"], ensure_ascii=False)
        for banned in ('"default"', '"minLength"', '"maxLength"', '"minItems"', '"maxItems"', '"oneOf"'):
            assert banned not in raw
        assert r'"pattern": "\\S"' not in raw

    base_prompt_sha = assistant_prompt_sha256()
    base_tools_sha = assistant_tool_schema_sha256()
    assert base_prompt_sha == "a970ad4c7dd4bff24e50477541ffbf54774cf96dbf2d9efca0728103f5989257"
    assert base_tools_sha == "408d16ba800f4cc56f2d3be9ae365d13e6fad5145e02fb25233f8d9b52825e28"

    monkeypatch.setattr(assistant_prompt, "ASSISTANT_SYSTEM_PROMPT", ASSISTANT_SYSTEM_PROMPT + "补充。")
    assert assistant_prompt_sha256() != base_prompt_sha

    monkeypatch.setitem(
        assistant_prompt.ASSISTANT_TOOL_DESCRIPTIONS,
        "query_footprints",
        ASSISTANT_TOOL_DESCRIPTIONS["query_footprints"] + "改",
    )
    assert assistant_tool_schema_sha256() != base_tools_sha


def test_life_prompt_and_layer_schemas_support_dynamic_assistant_surface() -> None:
    """@brief 主决策在无/有个人助手两种模式下准确切换第 24 条系统规则、工具集、指纹及工具层与进度层 Schema。"""
    layer_off = life_system_layer(False)
    layer_on = life_system_layer(True)
    assert len(layer_off["rules"]) == 23 and ASSISTANT_SYSTEM_RULE not in layer_off["rules"]
    assert len(layer_on["rules"]) == 24 and layer_on["rules"] == [*LIFE_SYSTEM_LAYER["rules"], ASSISTANT_SYSTEM_RULE]
    validate_layer(layer_off)
    validate_layer(layer_on)
    assert life_prompt_sha256(False) != life_prompt_sha256(True)
    assert life_tool_schema_sha256(False) != life_tool_schema_sha256(True)

    agent_off = LifeAgent(PersonInputs(1, "林舟", make_role(), "身份", has_assistant=False))
    agent_on = LifeAgent(PersonInputs(1, "林舟", make_role(), "身份", has_assistant=True))
    names_off = [item["function"]["name"] for item in agent_off.turn_tools(16, False)]
    names_on = [item["function"]["name"] for item in agent_on.turn_tools(16, False)]
    assert len(names_off) == 11 and ASSISTANT_TOOL not in names_off
    assert len(names_on) == 12 and names_on[3] == ASSISTANT_TOOL

    gate = {"main_slot_busy": False, "side_slot_busy": False, "sleeping": False,
            "in_transit": False, "pending_conclusions": []}
    validate_layer({"layer": "工具层", "gate": gate, "targets": [],
                    "callable_index": {"goods": [], "online_goods": [], "prefer_apps": []}})
    validate_layer({
        "layer": "工具层",
        "gate": gate,
        "targets": [],
        "callable_index": {
            "goods": [],
            "online_goods": [],
            "prefer_apps": ["美团"],
            "assistant_apps": [
                {"app": "ChatGPT", "session": "未开启对话"},
                {"app": "Claude", "session": "已聊 12 轮"},
            ],
        },
    })
    with pytest.raises(ValueError, match="violates its schema"):
        validate_layer({
            "layer": "工具层", "gate": gate, "targets": [],
            "callable_index": {"goods": [], "assistant_apps": [{"app": "ChatGPT", "session": "已聊 0 轮"}]},
        })

    answered_progress = {
        "layer": "进度层",
        "session_started_at": "2026-01-05T08:00:00+08:00",
        "rejected_today": [],
        "events": [{
            "occurred_at": "2026-01-05T08:03:00+08:00",
            "type": "tool_call",
            "tool": "ask_assistant",
            "arguments": {"app": "ChatGPT", "prompt": "喝什么", "new_chat": False},
            "result": {
                "occurred_at": "2026-01-05T08:03:00+08:00",
                "status": "completed",
                "error_code": None,
                "message": "Assistant consultation completed",
                "details": {
                    "assistant": {
                        "app": "ChatGPT",
                        "thread_turn": 1,
                        "new_chat": False,
                        "reply": "推荐三杯咖啡的冰美式。",
                        "goods_rows": [{
                            "product": "冰美式",
                            "route": "外卖",
                            "store": "三杯咖啡",
                            "rating": 4.8,
                            "apps": ["美团"],
                            "price": "18 元",
                            "delivery_fee": "3 元",
                            "expected_at": "2026-01-05T08:35:00+08:00",
                            "now": "可以下单",
                            "reason": None,
                        }],
                        "place_rows": [],
                    },
                },
            },
        }],
    }
    validate_layer(answered_progress)
    unfinished_progress = {
        **answered_progress,
        "events": [{
            **answered_progress["events"][0],
            "result": {
                **answered_progress["events"][0]["result"],
                "status": "cancelled",
                "details": {"assistant": {"app": "ChatGPT", "state": "没有答完"}},
            },
        }],
    }
    validate_layer(unfinished_progress)
