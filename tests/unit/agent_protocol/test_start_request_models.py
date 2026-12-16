"""开始工具与搜索启动工具的严格请求模型：字段全必填、交叉约束逐条定位与 DeepSeek strict Schema。"""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError

from worldmock.exchange_engine.conditions.activity_rules import (
    ACTIVITY_ACTIONS,
    APP_BOUND_ACTIONS,
    MAIN_ACTIVITY_ACTIONS,
    SIDE_ACTIVITY_ACTIONS,
    activity_slot,
)
from worldmock.state.interaction.actions import ASSISTANT_TOOL, BOUNDARY_TOOLS, SEARCH_TOOL, START_TOOLS
from worldmock.state.interaction.requests import (
    QUERY_MODELS,
    REQUEST_MODELS,
    ActionRequest,
    AskAssistantRequest,
    ContinueActivityRequest,
    LookupTargetsRequest,
    SearchWorldRequest,
    StartMainActivityRequest,
    StartSideActivityRequest,
)
from worldmock.state.interaction.schema import deepseek_strict_schema
from worldmock.state.interaction.request_errors import argument_report
from worldmock.state.interaction.sleep import (
    SLEEP_MINUTES_REASON,
)

_MAIN_VALID = (
    {"action": "travel", "target": "公司", "detail": "驾车"},
    {"action": "interact", "target": "家", "detail": "测试休息"},
    {"action": "sleep", "target": "470", "detail": None},
)
_SIDE_VALID = (
    {"action": "purchase", "target": ["牛肉面", "柠檬茶", "柠檬茶"], "detail": None, "prefer": None},
    {"action": "purchase", "target": ["冰美式咖啡"], "detail": None, "prefer": "瑞幸咖啡"},
    {"action": "interact", "target": ["哔哩哔哩"], "detail": None, "prefer": None},
    {"action": "interact", "target": ["哔哩哔哩"], "detail": "找一条科技评测", "prefer": None},
)
_SEARCH_VALID = (
    {"query": "无糖乌龙茶", "prefer": "美团"},
    {"query": "附近的咖啡馆或茶室", "prefer": None},
)
_CONTINUE_VALID = (
    {"reason": None},
    {"reason": "继续当前活动"},
)
_LOOKUP_VALID = (
    {"kind": None, "keyword": None, "limit": 10, "offset": 0},
    {"kind": "location", "keyword": "咖啡", "limit": 1, "offset": 5},
    {"kind": "app", "keyword": None, "limit": 30, "offset": 0},
    {"kind": "product", "keyword": "茶" * 100, "limit": 30, "offset": 0},
)
#: 副工具 detail 字段的说明原文。
_SIDE_DETAIL_DESCRIPTION = "purchase 写 null；interact 打开内容 app 有明确目的时写简短意图，随便浏览写 null。"
#: 副工具 prefer 字段的说明原文。
_PREFER_DESCRIPTION = "purchase 写想用来下单的内容 app 的完整名称，没有想法写 null；interact 写 null。"


def _report(model, tool: str, arguments) -> list[tuple]:
    """严格校验失败时宿主与环境共用的明细：（参数内路径，所写原值，允许值，原因）。"""
    with pytest.raises(ValidationError) as caught:
        model.model_validate(arguments)
    report = argument_report(tool, caught.value, model, arguments)
    assert report.error_code == "ARGUMENTS_INVALID" and report.fix == "Correct every reported parameter."
    assert report.reason == "; ".join(item.why for item in report.items)
    return [(item.path, item.written, item.allowed_values, item.why) for item in report.items]


def test_action_closed_sets_and_start_tools_are_declared_once():
    """动作闭集、两个开始工具、搜索启动工具与个人助手工具按顺序声明在请求模型字典最前。"""
    assert ACTIVITY_ACTIONS == ("travel", "purchase", "sleep", "interact", "search", "assistant")
    assert APP_BOUND_ACTIONS == ("interact", "search", "assistant")
    assert MAIN_ACTIVITY_ACTIONS == ("travel", "interact", "sleep")
    assert SIDE_ACTIVITY_ACTIONS == ("purchase", "interact")
    assert START_TOOLS == ("start_main_activity", "start_side_activity")
    assert SEARCH_TOOL == "search_world"
    assert ASSISTANT_TOOL == "ask_assistant"
    assert BOUNDARY_TOOLS == (*START_TOOLS, SEARCH_TOOL, ASSISTANT_TOOL, "continue_activity")
    assert list(REQUEST_MODELS) == [*START_TOOLS, SEARCH_TOOL, ASSISTANT_TOOL, "continue_activity",
                                    "recall_task_summary", "report_status", "pause_activity",
                                    "conclude_activity", "revise_day_plan"]
    assert REQUEST_MODELS["start_main_activity"] is StartMainActivityRequest
    assert REQUEST_MODELS["start_side_activity"] is StartSideActivityRequest
    assert REQUEST_MODELS["search_world"] is SearchWorldRequest
    assert REQUEST_MODELS["ask_assistant"] is AskAssistantRequest
    assert REQUEST_MODELS["continue_activity"] is ContinueActivityRequest
    assert QUERY_MODELS["lookup_targets"] is LookupTargetsRequest
    assert "start_activity" not in REQUEST_MODELS


@pytest.mark.parametrize("action,app_id,slot", [
    ("travel", None, "first"), ("sleep", None, "first"), ("interact", None, "first"),
    ("purchase", None, "second"), ("interact", "bilibili", "second"), ("search", None, "second"),
    ("search", "meituan", "second"), ("assistant", None, "second"), ("assistant", "chatgpt", "second"),
])
def test_slot_is_given_by_the_action_and_the_content_app(action, app_id, slot):
    """出行、睡眠和在地点做事占槽位 1，购买、搜索、个人助手和用内容 app 占槽位 2。"""
    assert activity_slot(action, app_id) == slot


@pytest.mark.parametrize("action", ["wait", "do", "query", "travel_to", "Sleep", "interact ", "", "walk",
                                    "drive", "take_taxi", "take_bus", "walking", "driving"])
def test_unknown_action_cannot_acquire_a_slot(action):
    with pytest.raises(ValueError, match="Unknown activity action"):
        activity_slot(action, None)


@pytest.mark.parametrize("arguments", _MAIN_VALID)
def test_main_request_accepts_the_three_declared_shapes(arguments):
    request = StartMainActivityRequest.model_validate(arguments)
    assert request.model_dump(mode="json") == arguments


@pytest.mark.parametrize("arguments", _SIDE_VALID)
def test_side_request_accepts_arrays_and_repeated_names(arguments):
    """购买不设上限并允许同名重复：同一个名称写两次就是两份；prefer 写名称和写 null 都通过，原文照存。"""
    request = StartSideActivityRequest.model_validate(arguments)
    assert request.model_dump(mode="json") == arguments
    many = {"action": "purchase", "target": ["薯片"] * 12, "detail": None, "prefer": None}
    assert StartSideActivityRequest.model_validate(many).target == ["薯片"] * 12


@pytest.mark.parametrize("arguments", _SEARCH_VALID)
def test_search_world_request_accepts_valid_inputs(arguments):
    """search_world 接受非空检索意图与可空意向 app。"""
    request = SearchWorldRequest.model_validate(arguments)
    assert request.model_dump(mode="json") == arguments


def test_both_models_generate_closed_strict_schemas_with_verbatim_descriptions():
    """开始工具、search_world、continue_activity 与 lookup_targets 全部通过 DeepSeek strict 校验；每个参数都必填。"""
    main = deepseek_strict_schema(StartMainActivityRequest)
    side = deepseek_strict_schema(StartSideActivityRequest)
    search = deepseek_strict_schema(SearchWorldRequest)
    cont = deepseek_strict_schema(ContinueActivityRequest)
    lookup = deepseek_strict_schema(LookupTargetsRequest)
    for schema in (main, side, search, cont, lookup):
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False and schema["required"] == list(schema["properties"])
        assert "$ref" not in json.dumps(schema) and "description" not in schema
        assert "maxLength" not in json.dumps(schema) and "minLength" not in json.dumps(schema)
        assert "default" not in json.dumps(schema)
    assert list(main["properties"]) == ["action", "target", "detail"]
    assert main["properties"]["action"]["enum"] == ["travel", "interact", "sleep"]
    assert main["properties"]["target"]["type"] == "string" and main["properties"]["target"]["pattern"] == r"\S"
    assert main["properties"]["detail"]["anyOf"] == [{"pattern": r"\S", "type": "string"}, {"type": "null"}]
    assert list(side["properties"]) == side["required"] == ["action", "target", "detail", "prefer"]
    assert side["properties"]["action"]["enum"] == ["purchase", "interact"]
    assert side["properties"]["target"]["type"] == "array"
    assert side["properties"]["target"]["items"] == {"pattern": r"\S", "type": "string"}
    assert side["properties"]["detail"]["anyOf"] == [{"pattern": r"\S", "type": "string"}, {"type": "null"}]
    assert side["properties"]["prefer"]["anyOf"] == [{"pattern": r"\S", "type": "string"}, {"type": "null"}]
    assert side["properties"]["prefer"]["anyOf"] == main["properties"]["detail"]["anyOf"]
    assert list(search["properties"]) == ["query", "prefer"]
    assert search["properties"]["query"]["type"] == "string" and search["properties"]["query"]["pattern"] == r"\S"
    assert search["properties"]["prefer"]["anyOf"] == [{"pattern": r"\S", "type": "string"}, {"type": "null"}]
    assert main["properties"]["action"]["description"] == "做什么：travel 出行，interact 在当前地点做一件事，sleep 睡觉。"
    assert main["properties"]["target"]["description"] == (
        "travel 写目的地地点的完整名称；interact 写当前所在地点的完整名称；sleep 写要睡的分钟数，只写数字，例如 470。")
    assert main["properties"]["detail"]["description"] == (
        "travel 写出行方式的名称，照工具层该目的地下列出的写；interact 写要做的那件事的名称，"
        "照工具层当前地点下列出的写；sleep 写 null。")
    assert side["properties"]["action"]["description"] == "做什么：purchase 购买商品，interact 使用内容 app。"
    assert side["properties"]["target"]["description"] == (
        "名称数组。purchase 逐份写商品的完整名称，同一个名称写两次就是两份；interact 只写一个内容 app 的完整名称。")
    assert side["properties"]["detail"]["description"] == _SIDE_DETAIL_DESCRIPTION
    assert side["properties"]["prefer"]["description"] == _PREFER_DESCRIPTION
    for arguments in _MAIN_VALID:
        assert list(Draft202012Validator(main).iter_errors(arguments)) == []
    for arguments in _SIDE_VALID:
        assert list(Draft202012Validator(side).iter_errors(arguments)) == []
    for arguments in _SEARCH_VALID:
        assert list(Draft202012Validator(search).iter_errors(arguments)) == []
    for arguments in _CONTINUE_VALID:
        assert list(Draft202012Validator(cont).iter_errors(arguments)) == []
    for arguments in _LOOKUP_VALID:
        assert list(Draft202012Validator(lookup).iter_errors(arguments)) == []


@pytest.mark.parametrize("model,tool,valid", [
    (StartMainActivityRequest, "start_main_activity", _MAIN_VALID[0]),
    (StartSideActivityRequest, "start_side_activity", _SIDE_VALID[0]),
    (SearchWorldRequest, "search_world", _SEARCH_VALID[0]),
    (ContinueActivityRequest, "continue_activity", _CONTINUE_VALID[0]),
    (LookupTargetsRequest, "lookup_targets", _LOOKUP_VALID[0]),
])
def test_every_parameter_is_required_and_extra_keys_are_refused(model, tool, valid):
    """每个参数都必须出现在请求里；多写任何键按多余字段拒绝，旧的 items 形状同样被拒。"""
    for field in valid:
        missing = {key: value for key, value in valid.items() if key != field}
        assert _report(model, tool, missing) == [((field,), None, _allowed(model, field),
                                                  f"This required field was omitted: {field}.")]
    extra = {**valid, "way": "步行"}
    assert _report(model, tool, extra) == [(("way",), "步行", (), "This field is not declared and must be removed.")]
    retired = {"items": [{"action": "walk", "target": "公司"}]}
    paths = {item[0] for item in _report(model, tool, retired)}
    assert ("items",) in paths and {(field,) for field in valid} <= paths


def _allowed(model, field: str) -> tuple:
    """字段在 Schema 里声明的完整闭集（没有闭集时为空）。"""
    schema = model.model_json_schema()["properties"][field]
    if "enum" in schema:
        return tuple(schema["enum"])
    branches = schema.get("anyOf", [])
    if branches and all("enum" in part or part.get("type") == "null" for part in branches):
        return tuple(value for part in branches for value in (part["enum"] if "enum" in part else [None]))
    return ()


@pytest.mark.parametrize("model,tool,valid,allowed", [
    (StartMainActivityRequest, "start_main_activity", _MAIN_VALID[0], ("travel", "interact", "sleep")),
    (StartSideActivityRequest, "start_side_activity", _SIDE_VALID[0], ("purchase", "interact")),
])
@pytest.mark.parametrize("action", ["walk", "drive", "take_taxi", "take_bus", "Travel", "wait", "query"])
def test_action_outside_the_enum_is_refused_with_all_allowed_values(model, tool, valid, allowed, action):
    """退役动作作为 action 被拒，并返回这个工具允许的全部动作。"""
    assert _report(model, tool, {**valid, "action": action}) == [
        (("action",), action, allowed, "The value is outside the declared allowed values.")]


@pytest.mark.parametrize("arguments,expected", [
    ({"action": "travel", "target": "公司", "detail": None},
     [(("detail",), None, (), "detail is required when action is travel")]),
    ({"action": "interact", "target": "家", "detail": None},
     [(("detail",), None, (), "detail is required when action is interact")]),
    ({"action": "sleep", "target": "470", "detail": "家"},
     [(("detail",), "家", (), "detail must be null when action is sleep")]),
    ({"action": "sleep", "target": "8h", "detail": None}, [(("target",), "8h", (), SLEEP_MINUTES_REASON)]),
    ({"action": "sleep", "target": "721", "detail": "家"},
     [(("target",), "721", (), SLEEP_MINUTES_REASON), (("detail",), "家", (), "detail must be null when action is sleep")]),
    ({"action": "travel", "target": " ", "detail": "步行"},
     [(("target",), " ", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "travel", "target": "公司", "detail": " "},
     [(("detail",), " ", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "travel", "target": ["公司"], "detail": "步行"}, [(("target",), ["公司"], (), "A JSON string is required.")]),
])
def test_main_cross_constraints_report_one_item_per_violation(arguments, expected):
    """detail 的三条交叉约束与睡眠分钟数各报一条，定位到所在字段；两种情形同时出现时两条都报。"""
    assert _report(StartMainActivityRequest, "start_main_activity", arguments) == expected


@pytest.mark.parametrize("arguments,expected", [
    ({"action": "purchase", "target": [], "detail": None, "prefer": None},
     [(("target",), [], (), "target requires at least one name")]),
    ({"action": "interact", "target": [], "detail": None, "prefer": None},
     [(("target",), [], (), "target requires at least one name"),
      (("target",), [], (), "target takes exactly one app name when action is interact")]),
    ({"action": "interact", "target": ["哔哩哔哩", "抖音"], "detail": None, "prefer": None},
     [(("target",), ["哔哩哔哩", "抖音"], (), "target takes exactly one app name when action is interact")]),
    ({"action": "purchase", "target": "牛肉面", "detail": None, "prefer": None},
     [(("target",), "牛肉面", (), "A JSON array is required.")]),
    ({"action": "purchase", "target": ["牛肉面", " "], "detail": None, "prefer": None},
     [(("target", 1), " ", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "purchase", "target": ["牛肉面", 2], "detail": None, "prefer": None},
     [(("target", 1), 2, (), "A JSON string is required.")]),
])
def test_side_target_is_always_a_non_empty_array_and_one_app(arguments, expected):
    """名称数组至少一项，查询的空数组同样定位到 target；用内容 app 时恰好一项；项数由本地校验执行，严格 Schema
    不带长度约束。"""
    assert _report(StartSideActivityRequest, "start_side_activity", arguments) == expected
    schema = deepseek_strict_schema(StartSideActivityRequest)
    assert "minItems" not in json.dumps(schema) and "maxItems" not in json.dumps(schema)


def test_numeric_minutes_must_be_written_as_text():
    """睡眠时长是数字文字：JSON 数字按类型错误拒绝。"""
    assert _report(StartMainActivityRequest, "start_main_activity",
                   {"action": "sleep", "target": 470, "detail": None}) == [
        (("target",), 470, (), "A JSON string is required.")]


@pytest.mark.parametrize("arguments,expected", [
    ({"action": "purchase", "target": ["柠檬茶"], "detail": None},
     [(("prefer",), None, (), "This required field was omitted: prefer.")]),
    ({"action": "purchase", "target": ["柠檬茶"], "detail": None, "prefer": ""},
     [(("prefer",), "", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "purchase", "target": ["柠檬茶"], "detail": None, "prefer": " \u3000"},
     [(("prefer",), " \u3000", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "purchase", "target": ["柠檬茶"], "detail": None, "prefer": 3},
     [(("prefer",), 3, (), "A JSON string is required.")]),
    ({"action": "purchase", "target": ["柠檬茶"], "detail": None, "prefer": ["饿了么"]},
     [(("prefer",), ["饿了么"], (), "A JSON string is required.")]),
])
def test_prefer_is_required_and_is_a_non_blank_string_or_null(arguments, expected):
    """prefer 没有缺省值：没写、空白、不是字符串也不是 null 各报规格里的那一句，定位 prefer，允许值为空。"""
    assert _report(StartSideActivityRequest, "start_side_activity", arguments) == expected


@pytest.mark.parametrize("arguments,expected", [
    ({"action": "interact", "target": ["哔哩哔哩"], "detail": None, "prefer": "饿了么"},
     [(("prefer",), "饿了么", (), "prefer must be null when action is interact")]),
    ({"action": "interact", "target": ["哔哩哔哩"], "detail": None, "prefer": "哔哩哔哩"},
     [(("prefer",), "哔哩哔哩", (), "prefer must be null when action is interact")]),
    ({"action": "interact", "target": ["哔哩哔哩", "抖音"], "detail": None, "prefer": "抖音"},
     [(("target",), ["哔哩哔哩", "抖音"], (), "target takes exactly one app name when action is interact"),
      (("prefer",), "抖音", (), "prefer must be null when action is interact")]),
    ({"action": "purchase", "target": ["柠檬茶"], "detail": "少冰", "prefer": None},
     [(("detail",), "少冰", (), "detail must be null when action is purchase")]),
    ({"action": "interact", "target": ["哔哩哔哩"], "detail": " ", "prefer": None},
     [(("detail",), " ", (), "A non-blank string matching the declared format is required.")]),
    ({"action": "interact", "target": ["哔哩哔哩"], "detail": "意" * 201, "prefer": None},
     [(("detail",), "意" * 201, (), "detail must be at most 200 characters when action is interact")]),
])
def test_opening_an_app_requires_a_null_prefer(arguments, expected):
    """打开 app 时 prefer 必须为 null、detail 长度不超 200 字，购买时 detail 必须为 null。"""
    assert _report(StartSideActivityRequest, "start_side_activity", arguments) == expected


@pytest.mark.parametrize("arguments,expected", [
    ({"query": "  ", "prefer": None},
     [(("query",), "  ", (), "A non-blank string matching the declared format is required.")]),
    ({"query": "乌龙茶", "prefer": " "},
     [(("prefer",), " ", (), "A non-blank string matching the declared format is required.")]),
    ({"query": 123, "prefer": None},
     [(("query",), 123, (), "A JSON string is required.")]),
    ({"query": "茶" * 201, "prefer": None},
     [(("query",), "茶" * 201, (), "search query exceeds 200 characters")]),
])
def test_search_world_request_validates_query_and_prefer(arguments, expected):
    """search_world 在严格校验里限制 query 非空且去空白后至多 200 字，prefer 非空白或 null。"""
    assert _report(SearchWorldRequest, "search_world", arguments) == expected


def test_continue_activity_request_strips_reason_and_joins_action_union():
    """continue_activity 去除 reason 首尾空白、限制 1..200 字并纳入 ActionRequest 联合类型。"""
    assert ContinueActivityRequest.model_validate({"reason": None}).reason is None
    assert ContinueActivityRequest.model_validate({"reason": "  继续阅读  "}).reason == "继续阅读"
    assert ContinueActivityRequest.model_validate({"reason": "字" * 200}).reason == "字" * 200
    parsed = TypeAdapter(ActionRequest).validate_python({"reason": "维持午睡"})
    assert isinstance(parsed, ContinueActivityRequest) and parsed.reason == "维持午睡"

    for bad_reason, message in (
        ("", "continue_activity reason must be 1 to 200 non-blank characters"),
        ("   ", "continue_activity reason must be 1 to 200 non-blank characters"),
        ("字" * 201, "continue_activity reason must be 1 to 200 non-blank characters"),
        (123, "A JSON string is required."),
    ):
        assert _report(ContinueActivityRequest, "continue_activity", {"reason": bad_reason}) == [
            (("reason",), bad_reason, (), message)]


def test_lookup_targets_request_validates_kind_keyword_limit_and_offset():
    """lookup_targets 严格校验类别闭集、关键词长度 1..100、limit 1..30 与非负 offset。"""
    for arguments in _LOOKUP_VALID:
        req = LookupTargetsRequest.model_validate(arguments)
        assert req.limit == arguments["limit"] and req.offset == arguments["offset"]
    assert LookupTargetsRequest.model_validate(
        {"kind": None, "keyword": "  乌龙茶  ", "limit": 5, "offset": 0}
    ).keyword == "乌龙茶"

    for bad_args, field, written, allowed, message in (
        ({"kind": "activity", "keyword": None, "limit": 10, "offset": 0},
         ("kind",), "activity", ("location", "app", "product", None), "The value is outside the declared allowed values."),
        ({"kind": None, "keyword": "   ", "limit": 10, "offset": 0},
         ("keyword",), "   ", (), "lookup_targets keyword must be 1 to 100 non-blank characters"),
        ({"kind": None, "keyword": "茶" * 101, "limit": 10, "offset": 0},
         ("keyword",), "茶" * 101, (), "lookup_targets keyword must be 1 to 100 non-blank characters"),
        ({"kind": None, "keyword": None, "limit": 0, "offset": 0},
         ("limit",), 0, (), "lookup_targets limit must be between 1 and 30"),
        ({"kind": None, "keyword": None, "limit": 31, "offset": 0},
         ("limit",), 31, (), "lookup_targets limit must be between 1 and 30"),
        ({"kind": None, "keyword": None, "limit": True, "offset": 0},
         ("limit",), True, (), "A JSON integer is required."),
        ({"kind": None, "keyword": None, "limit": 10, "offset": -1},
         ("offset",), -1, (), "lookup_targets offset must be non-negative"),
        ({"kind": None, "keyword": None, "limit": 10, "offset": False},
         ("offset",), False, (), "A JSON integer is required."),
    ):
        assert _report(LookupTargetsRequest, "lookup_targets", bad_args) == [
            (field, written, allowed, message)]
