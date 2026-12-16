"""个人助手入口工具与子会话六个内部工具的严格请求模型、DeepSeek strict Schema 及本地校验契约。"""

from __future__ import annotations

import json
import logging
import re

import pytest
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError

from worldmock.agents.prompt.life_prompt import TOOL_DESCRIPTIONS
from worldmock.agents.prompt.narration import FORBIDDEN_OBSERVATION_KEYS
from worldmock.state.decisions.assistant_thread import (
    AssistantThreadState,
    AssistantTurnRecord,
)
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.assistant_requests import (
    ASSISTANT_REFERENCED_IDS_MAX,
    ASSISTANT_REPLY_MAX_CHARS,
    ASSISTANT_SESSION_MODELS,
    FOOTPRINT_KEYWORD_MAX_CHARS,
    InspectGoodsOffersRequest,
    QueryFootprintsRequest,
    QueryMemoriesRequest,
    SearchGoodsRequest,
    SearchPlacesRequest,
    SubmitAssistantReplyRequest,
    validate_assistant_reply,
)
from worldmock.state.interaction.errors import ARGUMENT_ROOT
from worldmock.state.interaction.request_errors import argument_report
from worldmock.state.interaction.requests import (
    ASSISTANT_PROMPT_MAX_CHARS,
    REQUEST_MODELS,
    ActionRequest,
    AskAssistantRequest,
)
from worldmock.state.interaction.schema import deepseek_strict_schema
from worldmock.state.interaction.search_requests import SEARCH_SESSION_MODELS

_FORBIDDEN_SCHEMA_TOKENS = ("$ref", "$defs", '"minLength"', '"maxLength"', '"minItems"', '"maxItems"',
                            '"oneOf"', '"default"')

_VALID_ASSISTANT_ENTRY = (
    {"app": "ChatGPT", "prompt": "今晚吃什么比较清爽？", "new_chat": False},
    {"app": "Claude", "prompt": "  " + "问" * ASSISTANT_PROMPT_MAX_CHARS + "  ", "new_chat": True},
)

_VALID_SESSION_PAYLOADS = {
    "query_memories": (
        {"category": "全部", "time": "今天", "keyword": None, "include_views": True},
        {"category": "饮食", "time": "2026-01-01~2026-01-31", "keyword": "牛肉面 柠檬茶", "include_views": False},
    ),
    "query_footprints": (
        {"domain": "purchases", "start_date": "2026-01-01", "end_date": "2026-01-05",
         "keyword": "咖啡", "limit": 20, "offset": 0},
        {"domain": "stays", "start_date": None, "end_date": None, "keyword": None, "limit": 50, "offset": 5},
        {"domain": "app_usage", "start_date": "2026-01-05", "end_date": None,
         "keyword": "字" * FOOTPRINT_KEYWORD_MAX_CHARS, "limit": 1, "offset": 0},
        {"domain": "activities", "start_date": None, "end_date": "2026-01-05",
         "keyword": None, "limit": 10, "offset": 0},
    ),
    "search_goods": (
        {"keywords": ["无糖乌龙茶"], "category": "饮料", "app": "美团", "store": None,
         "max_price_yuan": 18.0, "open_only": True, "limit": 10, "offset": 0},
    ),
    "inspect_goods_offers": (
        {"goods_ids": ["lemon-tea", "beef-noodles"]},
    ),
    "search_places": (
        {"keywords": ["咖啡"], "kind": None, "open_only": True, "limit": 10, "offset": 0},
    ),
    "submit_assistant_reply": (
        {"reply": "你这周外卖点得偏油腻，今晚推荐吃清淡一点。",
         "referenced_goods_ids": [], "referenced_place_ids": []},
        {"reply": "答" * ASSISTANT_REPLY_MAX_CHARS,
         "referenced_goods_ids": [f"g-{i}" for i in range(ASSISTANT_REFERENCED_IDS_MAX)],
         "referenced_place_ids": [f"p-{i}" for i in range(ASSISTANT_REFERENCED_IDS_MAX)]},
        {"reply": "第一条建议：清淡饮食。\n第二条建议：早点休息。",
         "referenced_goods_ids": [], "referenced_place_ids": []},
    ),
}


def _report_whys(model, tool: str, arguments: dict) -> list[tuple[tuple, str]]:
    """@brief 提取严格校验失败后经 argument_report 规整出的（字段路径，英文原因）列表。"""
    with pytest.raises(ValidationError) as caught:
        model.model_validate(arguments)
    report = argument_report(tool, caught.value, model, arguments)
    assert report.error_code == "ARGUMENTS_INVALID"
    return [(item.path, item.why) for item in report.items]


def test_assistant_models_registry_and_strict_schema_contracts() -> None:
    """AskAssistantRequest 与六个子会话工具均满足 DeepSeek strict 封闭 Schema 且复用目录模型单源。"""
    assert REQUEST_MODELS[ASSISTANT_TOOL] is AskAssistantRequest
    assert list(ASSISTANT_SESSION_MODELS) == [
        "query_memories", "query_footprints", "search_goods",
        "inspect_goods_offers", "search_places", "submit_assistant_reply",
    ]
    for shared in ("search_goods", "inspect_goods_offers", "search_places"):
        assert ASSISTANT_SESSION_MODELS[shared] is SEARCH_SESSION_MODELS[shared]

    all_models = [(ASSISTANT_TOOL, AskAssistantRequest, _VALID_ASSISTANT_ENTRY), *(
        (name, model, _VALID_SESSION_PAYLOADS[name]) for name, model in ASSISTANT_SESSION_MODELS.items()
    )]
    for tool_name, model, samples in all_models:
        schema = deepseek_strict_schema(model)
        Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])
        assert "description" not in schema
        serialized = json.dumps(schema, ensure_ascii=False)
        for forbidden in _FORBIDDEN_SCHEMA_TOKENS:
            assert forbidden not in serialized, f"{tool_name} schema leaked {forbidden}"
        if tool_name in ("query_memories", "query_footprints"):
            for prop_name, prop_schema in schema["properties"].items():
                if prop_name in ("time", "start_date", "end_date"):
                    patterns = ([prop_schema["pattern"]] if "pattern" in prop_schema else
                                [branch["pattern"] for branch in prop_schema.get("anyOf", []) if "pattern" in branch])
                    assert patterns and all(p.startswith("^") and p.endswith("$") for p in patterns)
                else:
                    assert '"pattern"' not in json.dumps(prop_schema)
        else:
            assert '"pattern"' not in serialized, f"{tool_name} schema must not contain wire pattern"
        validator = Draft202012Validator(schema)
        for sample in samples:
            assert list(validator.iter_errors(sample)) == []
            parsed = model.model_validate(sample)
            assert isinstance(parsed, model)
        first = samples[0]
        for field in first:
            missing = {k: v for k, v in first.items() if k != field}
            assert any(path == (field,) for path, _ in _report_whys(model, tool_name, missing))
        assert any(path == ("extra_key",) for path, _ in _report_whys(model, tool_name, {**first, "extra_key": 1}))


def test_ask_assistant_request_chinese_descriptions_and_bounds(caplog) -> None:
    """ask_assistant 工具用途与字段说明均为单句纯中文且零英文词泄漏，本地严格校验 1..1000 字与布尔值。"""
    schema = deepseek_strict_schema(AskAssistantRequest)
    purpose = TOOL_DESCRIPTIONS[ASSISTANT_TOOL]
    texts = [purpose, *(prop["description"] for prop in schema["properties"].values())]
    for text in texts:
        assert text.endswith("。") and text.count("。") == 1
        assert re.findall(r"[A-Za-z]{3,}", text) == []
        assert all(key not in text for key in FORBIDDEN_OBSERVATION_KEYS)

    parsed = TypeAdapter(ActionRequest).validate_python(_VALID_ASSISTANT_ENTRY[0])
    assert isinstance(parsed, AskAssistantRequest) and parsed.app == "ChatGPT"

    for bad, expected in (
        ({"app": "   ", "prompt": "你好", "new_chat": False},
         [(("app",), "A non-blank string matching the declared format is required.")]),
        ({"app": "ChatGPT", "prompt": " \t\n ", "new_chat": False},
         [(("prompt",), "A non-blank string matching the declared format is required.")]),
        ({"app": "ChatGPT", "prompt": "问" * 1001, "new_chat": False},
         [(("prompt",), "assistant prompt exceeds 1000 characters")]),
        ({"app": "ChatGPT", "prompt": "你好", "new_chat": 1},
         [(("new_chat",), "A JSON boolean is required.")]),
        ({"app": "ChatGPT", "prompt": "你好", "new_chat": "false"},
         [(("new_chat",), "A JSON boolean is required.")]),
    ):
        with caplog.at_level(logging.ERROR):
            assert _report_whys(AskAssistantRequest, ASSISTANT_TOOL, bad) == expected
    assert any("Assistant prompt exceeds" in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize("time_expr,accepted", [
    ("今天", True),
    ("今天 08:00~12:00", True),
    ("全部", True),
    ("2026", True),
    ("2026-01", True),
    ("2026-01-05", True),
    ("2026-01-01~2026-01-31", True),
    ("昨天", False),
    ("2026/01/05", False),
])
def test_query_memories_request_validates_time_keyword_and_include_views(time_expr: str, accepted: bool) -> None:
    """QueryMemoriesRequest 复用记忆时间正则与四词/40 字关键词上限，并严格校验布尔 include_views。"""
    base = {"category": "生活", "time": time_expr, "keyword": None, "include_views": True}
    if accepted:
        assert QueryMemoriesRequest.model_validate(base).time == time_expr
    else:
        with pytest.raises(ValidationError):
            QueryMemoriesRequest.model_validate(base)

    for bad_kw, msg in (
        ("", "memory search keyword must contain a word or be null"),
        (" \u3000 ", "memory search keyword must contain a word or be null"),
        ("词" * 41, "memory search keyword exceeds 40 characters"),
        ("甲 乙 丙 丁 戊", "memory search keyword has more than four words"),
    ):
        assert _report_whys(
            QueryMemoriesRequest, "query_memories",
            {"category": "饮食", "time": "今天", "keyword": bad_kw, "include_views": False},
        ) == [(("keyword",), msg)]
    assert _report_whys(
        QueryMemoriesRequest, "query_memories",
        {"category": "饮食", "time": "今天", "keyword": None, "include_views": 0},
    ) == [(("include_views",), "A JSON boolean is required.")]


@pytest.mark.parametrize("changes,expected_path,expected_text", [
    ({"domain": "orders"}, ("domain",), "The value is outside the declared allowed values."),
    ({"start_date": "2026-02-30"}, ("start_date",), "start_date must be a valid YYYY-MM-DD calendar date"),
    ({"end_date": "2026-13-01"}, ("end_date",), "end_date must be a valid YYYY-MM-DD calendar date"),
    ({"start_date": "2026-01-10", "end_date": "2026-01-05"}, ARGUMENT_ROOT, "start_date must not be after end_date"),
    ({"keyword": "   "}, ("keyword",), "A non-blank string matching the declared format is required."),
    ({"keyword": "字" * 101}, ("keyword",), "keyword must be within 100 characters"),
    ({"limit": 0}, ("limit",), "limit must be between 1 and 50"),
    ({"limit": 51}, ("limit",), "limit must be between 1 and 50"),
    ({"limit": True}, ("limit",), "A JSON integer is required."),
    ({"offset": -1}, ("offset",), "offset must be non-negative"),
    ({"offset": False}, ("offset",), "A JSON integer is required."),
])
def test_query_footprints_request_validates_calendar_dates_range_keyword_and_pagination(
    changes: dict, expected_path: tuple, expected_text: str, caplog,
) -> None:
    """QueryFootprintsRequest 校验四领域闭集、真实日历日期、起止先后、100 字关键词及分页上下界。"""
    stripped = QueryFootprintsRequest.model_validate({
        "domain": "purchases", "start_date": "2026-01-05", "end_date": "2026-01-05",
        "keyword": "  柠檬茶  ", "limit": 10, "offset": 0,
    })
    assert stripped.keyword == "柠檬茶"

    payload = {**_VALID_SESSION_PAYLOADS["query_footprints"][0], **changes}
    with caplog.at_level(logging.ERROR):
        errors = _report_whys(QueryFootprintsRequest, "query_footprints", payload)
    assert errors == [(expected_path, expected_text)]


@pytest.mark.parametrize("changes,expected_path,expected_text", [
    ({"reply": "   "}, ("reply",), "A non-blank string matching the declared format is required."),
    ({"reply": "答" * 2001}, ("reply",), "reply must be within 2000 characters"),
    ({"reply": "查看订单 deadbeef 的状态"}, ("reply",), "reply must not contain hexadecimal internal identifiers"),
    ({"reply": "内部哈希 0123456789abcdef 不可见"}, ("reply",), "reply must not contain hexadecimal internal identifiers"),
    ({"referenced_goods_ids": [f"g-{i}" for i in range(11)]},
     ("referenced_goods_ids",), "referenced_goods_ids must contain between 0 and 10 items"),
    ({"referenced_goods_ids": ["g-1", "g-1"]},
     ("referenced_goods_ids",), "referenced_goods_ids must contain distinct identifiers"),
    ({"referenced_goods_ids": [" "]},
     ("referenced_goods_ids", 0), "A non-blank string matching the declared format is required."),
    ({"referenced_place_ids": [f"p-{i}" for i in range(11)]},
     ("referenced_place_ids",), "referenced_place_ids must contain between 0 and 10 items"),
    ({"referenced_place_ids": ["p-1", "p-1"]},
     ("referenced_place_ids",), "referenced_place_ids must contain distinct identifiers"),
])
def test_submit_assistant_reply_rejects_hex_leaks_overflow_and_duplicates(
    changes: dict, expected_path: tuple, expected_text: str, caplog,
) -> None:
    """SubmitAssistantReplyRequest 裁剪首尾空白、拒绝 8 位以上十六进制串泄漏并限制 0..10 个去重引用 ID。"""
    ok_short_hex = SubmitAssistantReplyRequest.model_validate({
        "reply": "  推荐尝试 7654321 号套餐或 DEADBEE 品牌咖啡。  ",
        "referenced_goods_ids": ["lemon-tea"],
        "referenced_place_ids": ["cafe"],
    })
    assert ok_short_hex.reply == "推荐尝试 7654321 号套餐或 DEADBEE 品牌咖啡。"

    payload = {**_VALID_SESSION_PAYLOADS["submit_assistant_reply"][0], **changes}
    with caplog.at_level(logging.ERROR):
        errors = _report_whys(SubmitAssistantReplyRequest, "submit_assistant_reply", payload)
    assert errors == [(expected_path, expected_text)]


def test_assistant_thread_and_agent_state_invariants_reject_corrupted_records() -> None:
    """AssistantTurnRecord、AssistantThreadState、validate_assistant_reply 与 AgentState 会话映射严格拦截损坏不变量。"""
    from worldmock.state.world.agent import AgentState, BodyState

    with pytest.raises(ValueError, match="reply must not be blank"):
        validate_assistant_reply("   ")
    with pytest.raises(ValidationError, match="prompt must be non-blank"):
        AssistantTurnRecord(turn_index=1, asked_at=10, answered_at=20, prompt="   ", reply="正常回复")
    with pytest.raises(ValidationError, match="referenced_goods_ids must contain non-blank identifiers"):
        AssistantTurnRecord(
            turn_index=1, asked_at=10, answered_at=20, prompt="问", reply="答", referenced_goods_ids=("   ",),
        )
    with pytest.raises(ValidationError, match="answered_at must not be before asked_at"):
        AssistantTurnRecord(turn_index=1, asked_at=200, answered_at=100, prompt="问", reply="答")

    turn_1 = AssistantTurnRecord(turn_index=1, asked_at=10, answered_at=20, prompt="问1", reply="答1")
    turn_3 = AssistantTurnRecord(turn_index=3, asked_at=30, answered_at=40, prompt="问3", reply="答3")
    with pytest.raises(ValidationError, match="updated_at must not be before created_at"):
        AssistantThreadState(app_id="chatgpt", thread_id="t-1", created_at=50, updated_at=40, turn_count=0, turns=())
    with pytest.raises(ValidationError, match=r"turns length must equal min\(turn_count, 12\)"):
        AssistantThreadState(app_id="chatgpt", thread_id="t-1", created_at=10, updated_at=20, turn_count=2, turns=(turn_1,))
    with pytest.raises(ValidationError, match="turns must have strictly consecutive turn_index"):
        AssistantThreadState(
            app_id="chatgpt", thread_id="t-1", created_at=10, updated_at=40, turn_count=2, turns=(turn_1, turn_3),
        )
    twelve_turns = tuple(
        AssistantTurnRecord(turn_index=i, asked_at=i * 10, answered_at=i * 10 + 5, prompt=f"问{i}", reply=f"答{i}")
        for i in range(1, 13)
    )
    with pytest.raises(ValidationError, match="last turn_index must equal turn_count"):
        AssistantThreadState(
            app_id="chatgpt", thread_id="t-1", created_at=10, updated_at=200, turn_count=13, turns=twelve_turns,
        )

    body = BodyState(
        energy_kcal=1200.0, sleep_pressure=0.2, sleep_deficit_hours=0.0, sleep_need_hours=8.0,
        chronotype_midsleep=4.0, relaxation_need=0.2, social_need=0.2, social_need_growth_per_hour=0.06,
    )
    valid_thread = AssistantThreadState(
        app_id="chatgpt", thread_id="t-1", created_at=10, updated_at=20, turn_count=1, turns=(turn_1,),
    )
    with pytest.raises(ValidationError, match="assistant_threads must be a mapping"):
        AgentState(
            agent_id=1, name="林舟", location_id="home", balance_account_id="agent:1",
            body=body, body_settled_at=10, next_decision_at=10, assistant_threads=[],  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="assistant_threads app_id keys must be non-blank strings"):
        AgentState(
            agent_id=1, name="林舟", location_id="home", balance_account_id="agent:1",
            body=body, body_settled_at=10, next_decision_at=10, assistant_threads={"   ": valid_thread},
        )
    with pytest.raises(ValidationError, match="assistant_threads key must match thread.app_id"):
        AgentState(
            agent_id=1, name="林舟", location_id="home", balance_account_id="agent:1",
            body=body, body_settled_at=10, next_decision_at=10, assistant_threads={"claude": valid_thread},
        )
