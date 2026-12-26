"""@brief 人物提示七层的机器可读 Schema（JSON Schema 2020-12）与测试用的校验入口。

依据 docs/design/06-agent.md与接口合同登记：系统层、工具层、人设层、记忆层、待办层、环境层、进度层各一份
Schema，另有原生 tools 的一项定义。各层构建器的输出由测试逐层校验；发送前不做逐层校验（裁决 #2），运行时只有提示指纹
（life_prompt.life_prompt_sha256）读取本模块。枚举直接读取各领域的冻结闭集，Schema 不维护字面副本。
"""

from __future__ import annotations
import itertools
import logging
from jsonschema import Draft202012Validator
from worldmock.agents.prompt.tool_groups import expand_tool_layer

from typing import Any, get_args

from worldmock.exchange_engine.definitions.constants import (
    PUSH_SUMMARY_MAX_CHARS,
    WEATHER_LABELS,
    WEATHER_MAX_TEMP_C,
    WEATHER_MIN_TEMP_C,
)
from worldmock.exchange_engine.definitions.types import GoodsQuality

from worldmock.recording_engine.projections.presentation.display_wording import TITLE_LIST_LIMIT
from worldmock.state.interaction.actions import ASSISTANT_TOOL, SEARCH_TOOL, START_TOOLS
from worldmock.state.interaction.control_items import CONTROL_TOOLS
from worldmock.exchange_engine.conditions.activity_rules import ACTIVITY_ACTIONS
from worldmock.state.world.kinds import ActionStatus, ROUTE_NAMES
from worldmock.state.planning.schedule import INTENT_KINDS
from worldmock.configuration.persona.role import (
    CLOSENESS_TEXTS,
    FAMILIAR_ATTACHMENT_TEXTS,
    IMPULSE_SENSITIVITY_TEXTS,
    REPEAT_FATIGUE_TEXTS,
    SLEEP_STYLE_TEXTS,
)
from worldmock.configuration.persona.work_schedule import DUTY_DAYS, DUTY_STATUSES, WEEKDAY_NAMES
from worldmock.state.model.memory import MEMORY_CATEGORIES, MEMORY_DIGEST_TEXT_LIMITS
from worldmock.state.observation.labels import (
    CRAVING_LIST_LIMIT,
    CRAVING_ROW_PHRASES,
    CRAVING_TAILS,
    PALATE_LIST_LIMIT,
    PALATE_ROW_PHRASES,
    PALATE_TAILS,
    palate_variants,
)

_LOGGER = logging.getLogger(__name__)

#: 带时区的 ISO 8601 时刻（秒精度）。
_TIME = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$"}
#: 场景本地日期。
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
#: 非空文本与可空文本。
_TEXT = {"type": "string", "minLength": 1}
_NULLABLE_TEXT = {"type": ["string", "null"], "minLength": 1}
_LINES = {"type": "array", "items": _TEXT}
#: 内容简介：可以为空，至多 200 字；推送记录与结果明细里的内容共用这一种写法。
_SUMMARY = {"type": "string", "maxLength": 200}

#: 工具层目标类别闭集，只含当前真实目标。
TARGET_KINDS = ("location", "product", "app", "activity")
#: 以目标名称为参数的其他工具。
TARGET_TOOLS = CONTROL_TOOLS
#: 动作状态由生产枚举按声明顺序投影。
ACTION_STATUSES = tuple(status.value for status in ActionStatus)
#: 可调用索引每类示例名称上限与待办层在途订单展示行数上限。
_MAX_EXAMPLES = 3
_ORDER_ROW_LIMIT = 6
#: 五项体感分级文字（与模拟引擎 felt 模块分级文字一致）。
BODY_LEVELS = {
    "appetite": ("不饿", "有点想吃", "饿", "很饿", "饿得难受", "饿得发慌"),
    "sleepiness": ("清醒", "有点乏", "困", "很困", "撑不住"),
    "relaxation": ("不闷", "有点想放松", "很想放松"),
    "social": ("不想找人", "想和人说说话", "有点孤单"),
}

def _object(properties: dict[str, Any], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    """@brief 封闭对象：properties 中除 optional 以外的键都必填，不接受其他键。"""
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": [key for key in properties if key not in optional]}


def _reason_unless(schema: dict[str, Any], condition: dict[str, Any]) -> dict[str, Any]:
    """@brief 给带 reason 键的封闭对象加条件：满足 condition 时 reason 为 null，否则 reason 是非空原因。"""
    schema["if"] = {"properties": condition}
    schema["then"] = {"properties": {"reason": {"type": "null"}}}
    schema["else"] = {"properties": {"reason": _TEXT}}
    return schema


def _availability(extra: dict[str, Any]) -> dict[str, Any]:
    """@brief 带 available 与 reason 的对象：可用时 reason 为 null，不可用时 reason 是非空原因。"""
    return _reason_unless(_object({**extra, "available": {"type": "boolean"}, "reason": _NULLABLE_TEXT}),
                          {"available": {"const": True}})


def _tool_action(tools: tuple[str, ...]) -> dict[str, Any]:
    """@brief 以目标名称为参数的一项工具及其可用性。"""
    return _availability({"tool": {"enum": list(tools)}})


_VERB_ACTION = _availability({
    "action": {"enum": list(ACTIVITY_ACTIONS)}, "detail": _NULLABLE_TEXT, "price": _NULLABLE_TEXT,
    "duration": _NULLABLE_TEXT, "quantity": _NULLABLE_TEXT, "note": _NULLABLE_TEXT})




_TARGET = _object({
    "name": _TEXT, "kind": {"enum": list(TARGET_KINDS)}, "phase": {"enum": ["进行中", "刚结束", None]},
    "state": _NULLABLE_TEXT, "last_report": _TEXT,
    "actions": {"type": "array", "items": _VERB_ACTION},
    "tools": {"type": "array", "items": _tool_action(TARGET_TOOLS)},
}, optional=("last_report",))
_TARGET["allOf"] = [
    {"if": {"properties": {"kind": {"const": "activity"}}},
     "then": {"properties": {"phase": {"enum": ["进行中", "刚结束"]}, "actions": {"maxItems": 0}}},
     "else": {"properties": {"phase": {"type": "null"}}}},
    {"if": {"properties": {"kind": {"const": "activity"}}}, "else": {
        "properties": {"tools": {"maxItems": 0}}}},
]

SYSTEM_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "系统层",
    **_object({"layer": {"const": "系统层"}, "role": _TEXT,
               "rules": {"type": "array", "minItems": 1, "uniqueItems": True, "items": _TEXT}}),
}

_INDEX_CATEGORY = _object({"category": _TEXT, "count": {"type": "string", "pattern": r"^[1-9][0-9]* 个$"},
                           "examples": {"type": "array", "maxItems": _MAX_EXAMPLES, "uniqueItems": True,
                                        "items": _TEXT}})
_ONLINE_GOODS_APP = _object({
    "app": _TEXT,
    "count": {"type": "string", "pattern": r"^[1-9][0-9]* 个$"},
    "categories": {"type": "array", "minItems": 1, "uniqueItems": True, "items": _TEXT},
    "examples": {"type": "array", "minItems": 1, "maxItems": _MAX_EXAMPLES, "uniqueItems": True, "items": _TEXT},
})
_ASSISTANT_APP_ENTRY = _object({
    "app": _TEXT,
    "session": {"type": "string", "pattern": r"^(未开启对话|已聊 [1-9][0-9]* 轮)$"},
})
#: 工具层的可调用索引（docs/design/04-simulation-engine.md）：只有名称、品类与计数，不带动作与条件。
_CALLABLE_INDEX = _object({
    "goods": {"type": "array", "items": _INDEX_CATEGORY},
    "online_goods": {"type": "array", "items": _ONLINE_GOODS_APP},
    "prefer_apps": {"type": "array", "uniqueItems": True, "items": _TEXT},
    "assistant_apps": {"type": "array", "items": _ASSISTANT_APP_ENTRY},
}, optional=("assistant_apps",))

#: 工具层顶层全局门禁：主副槽位占用、睡眠状态、出行在途与当前待收尾活动显示名称列表。
_GATE = _object({
    "main_slot_busy": {"type": "boolean"},
    "side_slot_busy": {"type": "boolean"},
    "sleeping": {"type": "boolean"},
    "in_transit": {"type": "boolean"},
    "pending_conclusions": {"type": "array", "items": _TEXT},
})

TOOL_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "工具层",
    **_object({"layer": {"const": "工具层"}, "gate": _GATE, "targets": {"type": "array", "items": _TARGET},
               "callable_index": _CALLABLE_INDEX}),
}


_GROUP = _object({"kind": {"enum": list(TARGET_KINDS)}, "action": {"enum": [*ACTIVITY_ACTIONS, None]},
                  "shared": {"type": "object"},
                  "targets": {"type": "array", "minItems": 1, "items": {"type": "object"}}})
COMPACT_TOOL_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "工具层",
    **_object({"layer": {"const": "工具层"}, "gate": _GATE, "groups": {"type": "array", "items": _GROUP},
               "callable_index": _CALLABLE_INDEX}),
}

TOOL_LAYER_SCHEMA["$defs"] = {"compact": COMPACT_TOOL_LAYER_SCHEMA}

#: 统一静态 Role 生理层三键（constitution 未配置时为 null，键名必填不省略；sleep_style 取自封闭定性作息表）。
_PHYSIOLOGY = _object({
    "age": {"type": "integer"},
    "constitution": _NULLABLE_TEXT,
    "sleep_style": {"enum": list(SLEEP_STYLE_TEXTS)},
})
#: 统一静态 Role 心理层五子表（大五 OCEAN、价值观与应对、领域偏好、口味两档与消费冲动定性句）。
_PSYCHOLOGY = _object({
    "traits": _object({
        "openness": _TEXT,
        "conscientiousness": _TEXT,
        "extraversion": _TEXT,
        "agreeableness": _TEXT,
        "neuroticism": _TEXT,
    }),
    "adaptations": _object({"values": _TEXT, "coping": _TEXT}),
    "preferences": _object({"food": _LINES, "content": _LINES, "apps": _LINES}),
    "palate_style": _object({
        "repeat_fatigue": {"enum": list(REPEAT_FATIGUE_TEXTS.values())},
        "familiar_attachment": {"enum": list(FAMILIAR_ATTACHMENT_TEXTS.values())},
    }),
    "impulse_style": {"enum": list(IMPULSE_SENSITIVITY_TEXTS.values())},
})
#: 统一静态 Role 关系行四键（Granovetter 三档语义枚举直接取自 CLOSENESS_TEXTS）。
_RELATIONSHIP = _object({
    "person": _TEXT,
    "role": _TEXT,
    "closeness": {"enum": list(CLOSENESS_TEXTS.values())},
    "channels": _LINES,
})
#: 统一静态 Role 社会层五键（mobility 未配置时为 null，键名必填不省略）。
_SOCIOLOGY = _object({
    "occupation": _TEXT,
    "living_arrangement": _TEXT,
    "mobility": _NULLABLE_TEXT,
    "social_style": _TEXT,
    "relationships": {"type": "array", "items": _RELATIONSHIP},
})
PERSONA_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "人设层",
    **_object({
        "layer": {"const": "人设层"},
        "name": _TEXT,
        "physiology": _PHYSIOLOGY,
        "psychology": _PSYCHOLOGY,
        "sociology": _SOCIOLOGY,
    }),
}

#: 「类别」：类别闭集里互不相同的一到三项，以「、」相连。
_CATEGORY_TEXT = {"enum": ["、".join(names) for size in range(1, len(MEMORY_CATEGORIES) + 1)
                           for names in itertools.permutations(MEMORY_CATEGORIES, size)]}
#: 今天条目的一项核验或自述：每条合计至多 120 字（由条目构建器保证），所以单项也至多 120 字。
_ENTRY_LINES = {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1, "maxLength": 120}}
#: 今天条目：时刻、类别，核验与自述至少有一。
_TODAY_ENTRY = _object({"时刻": {"type": "string", "pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"},
                        "类别": _CATEGORY_TEXT, "核验": _ENTRY_LINES, "自述": _ENTRY_LINES}, optional=("核验", "自述"))
_TODAY_ENTRY["anyOf"] = [{"required": ["核验"]}, {"required": ["自述"]}]
#: 「可查」：能查到的最早日期；还没有可查的日期时是空对象。
_AVAILABLE = _object({"最早日期": _DATE}, optional=("最早日期",))
#: 日内 Compaction 生成的确定性前序折叠摘要。
_FOLD_SUMMARY = _object({
    "folded_through_seq": {"type": "integer", "minimum": 0},
    "folded_until_clock": {"type": "string", "pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"},
    "completed_activities": _LINES,
    "places_visited": _LINES,
    "purchases": _LINES,
    "body_and_balance_notes": _LINES,
    "open_commitments": _LINES,
})


def _recent_cells(work: bool) -> dict[str, Any]:
    """@brief 一类「近三天」的格子数组 Schema：至多三格；每格有日期、星期，工作格另有安排；回顾是 1 到日回顾上限
    （MEMORY_DIGEST_TEXT_LIMITS["day"]，1000）字的段落，没整理出来时回顾为 null 并带「未整理」。"""
    head = {"日期": _DATE, "星期": {"enum": list(WEEKDAY_NAMES)}, **({"安排": {"enum": list(DUTY_DAYS)}} if work else {})}
    text = {"type": "string", "minLength": 1, "maxLength": MEMORY_DIGEST_TEXT_LIMITS["day"]}
    return {"type": "array", "maxItems": 3, "items": {"oneOf": [
        _object({**head, "回顾": text}),
        _object({**head, "回顾": {"type": "null"}, "未整理": {"const": True}})]}}


#: 「近三天」三类各自的格子数组。
_RECENT_CELLS = {name: _recent_cells(name == MEMORY_CATEGORIES[1]) for name in MEMORY_CATEGORIES}
MEMORY_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "记忆层",
    **_object({
        "layer": {"const": "记忆层"},
        "可查": _AVAILABLE,
        "既往事实": {"type": "array", "items": _TEXT},
        "近三天": _object(_RECENT_CELLS, optional=MEMORY_CATEGORIES),
        "今天": {"type": "array", "items": _TODAY_ENTRY},
        "折叠摘要": _FOLD_SUMMARY,
    }, optional=("折叠摘要",)),
}

_GOAL = _object({"intent_kind": {"enum": list(INTENT_KINDS)}, "goal": _TEXT,
                 "remind_time": {"type": ["string", "null"], "pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"},
                 "around_time": {"type": ["string", "null"], "pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"}})
#: 待办层的一条个人事务（docs/design/04-simulation-engine.md）：六键，不含内部身份、状态枚举与可用性。
_ERRAND = _object({"name": _TEXT, "done_when": _TEXT, "progress": _TEXT, "memo": _NULLABLE_TEXT,
                   "remind_time": {"type": ["string", "null"], "pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"},
                   "noted_on": _DATE})
#: 待办层的一行在途订单（docs/design/09-io-formats.md「提示层的机器形状」）：订单标签、状态、送到的地点与预计到达。
_ORDER = _object({"order": _TEXT, "status": {"enum": ["pending", "arrived", "ready_for_pickup"]},
                  "destination": _TEXT, "expected_at": _TIME})
#: 在途订单多于 _ORDER_ROW_LIMIT 行时末尾的合成行。
_MORE_ORDERS = _object({"order": {"type": "string", "pattern": r"^另有 [1-9][0-9]* 笔在途$"}})
TODO_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "待办层",
    **_object({
        "layer": {"const": "待办层"},
        "paused_activities": {"type": "array", "items": _object({
            "name": _TEXT, "paused_at": _TIME, "place": _TEXT, "progress": _TEXT,
            "tools": {"type": "array", "minItems": 2, "maxItems": 2, "prefixItems": [
                _tool_action(("report_status",)), _tool_action(("conclude_activity",))]}})},
        "errands": {"type": "array", "maxItems": 8, "items": _ERRAND},
        "orders": {"type": "array", "maxItems": _ORDER_ROW_LIMIT + 1, "items": {"oneOf": [_ORDER, _MORE_ORDERS]}},
        "day_plan": {"oneOf": [{"type": "null"}, _object({
            "date": _DATE, "goals": {"type": "array", "maxItems": 8, "items": _GOAL}})]},
    }),
}



#: 工作日写班次、工作地点名与四种状态之一；note 是日期例外改了上不上班时的一句说明，其余为 null。
_DUTY = _object({"day": {"enum": list(DUTY_DAYS)}, "hours": _NULLABLE_TEXT, "place": _NULLABLE_TEXT,
                 "breaks": {"type": "array", "items": _TEXT}, "note": _NULLABLE_TEXT,
                 "status": {"enum": [*DUTY_STATUSES, None]}})
_DUTY["if"] = {"properties": {"day": {"const": "休息日"}}}
_DUTY["then"] = {"properties": {"hours": {"type": "null"}, "place": {"type": "null"},
                                "status": {"type": "null"}, "breaks": {"maxItems": 0}}}
_DUTY["else"] = {"properties": {"hours": _TEXT, "place": _TEXT, "status": {"enum": list(DUTY_STATUSES)}}}
#: 明天：下一个本地日的日期、星期名与那天是工作日还是休息日；没有工作安排时 day 为 null。
_TOMORROW = _object({"date": _DATE, "weekday": {"enum": list(WEEKDAY_NAMES)}, "day": {"enum": [*DUTY_DAYS, None]}})
#: 胃口：最近吃腻的与常吃顺口的名称清单，各至多 PALATE_LIST_LIMIT 个，可以为空。
_PALATE_NAMES = {"type": "array", "maxItems": PALATE_LIST_LIMIT, "items": _TEXT}
#: 心念：心里惦记与心痒难耐的非饮食商品名称清单，各至多 CRAVING_LIST_LIMIT 个，可以为空。
_CRAVING_NAMES = {"type": "array", "maxItems": CRAVING_LIST_LIMIT, "items": _TEXT}
#: 环境层可用余额：money_phrase 渲染的中文可读元字符串（不含内部 balance_fen 或 account_id）。
_MONEY_BALANCE = {"type": "string", "pattern": r"^(0|[1-9][0-9]*)(\.[0-9]{1,2})? 元$"}
ENVIRONMENT_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "环境层",
    **_object({
        "layer": {"const": "环境层"}, "observed_at": _TIME,
        "body": _object({key: {"enum": list(levels)} for key, levels in BODY_LEVELS.items()}),
        "palate": _object({"fatigued": _PALATE_NAMES, "familiar": _PALATE_NAMES}),
        "craving": _object({"on_mind": _CRAVING_NAMES, "itching": _CRAVING_NAMES}),
        "balance": _MONEY_BALANCE,
        "location": _object({"session_kind": {"enum": ["stay", "transit"]}, "name": _TEXT,
                             "travel_method": _TEXT}, optional=("travel_method",)),
        "weather": {"enum": list(WEATHER_LABELS.values())},
        "temperature_c": {"type": "integer", "minimum": int(WEATHER_MIN_TEMP_C), "maximum": int(WEATHER_MAX_TEMP_C)},
        "duty": {"oneOf": [{"type": "null"}, _DUTY]},
        "tomorrow": _TOMORROW,
    }),
}

#: 只有实际售货地点有评分，查询和购买共用同一取值域。
_STORE_RATING = {"type": "number", "minimum": 1, "maximum": 5}
#: 购买明细的一行：到店与外卖显示成交分店与评分；没有付款的配 price，付了款的配 paid。
_PURCHASE = _object({"product": _TEXT, "quantity": _TEXT, "channel": _TEXT, "destination": _TEXT,
                     "expected_at": _TIME, "store": _TEXT, "rating": _STORE_RATING, "paid": _TEXT, "price": _TEXT},
                    optional=("store", "rating", "paid", "price"))
_PURCHASE["dependentRequired"] = {"store": ["rating"], "rating": ["store"]}
_PURCHASE["oneOf"] = [{"required": ["paid"], "not": {"required": ["price"]}},
                       {"required": ["price"], "not": {"required": ["paid"]}}]
#: 第一条结果里实际开始的那条内容；在地点做的事 app 为 null。
_CONTENT = _object({"app": _NULLABLE_TEXT, "title": _TEXT, "summary": _SUMMARY, "duration": _TEXT,
                    "pushed": {"type": "boolean"}})
#: 第二条结果里做过的各条内容，一到 TITLE_LIST_LIMIT 行；finished 表示这条做到了头。
_CONTENTS = {"type": "array", "minItems": 1, "maxItems": TITLE_LIST_LIMIT, "items": _object({
    "title": _TEXT, "summary": _SUMMARY, "duration": _TEXT, "finished": {"type": "boolean"}})}
#: contents 多于 TITLE_LIST_LIMIT 行时没写出的行数，至少一行时才写。
_CONTENTS_OMITTED = {"type": "string", "pattern": r"^还有 [1-9][0-9]* 条没列$"}
#: 搜索回答的一条商品报价行：指向商铺时同时告知评分；可以下单时 reason 为 null，否则是非空原因；
#: 饮食与食材包行可带 palate，非饮食非食材包行可带 craving，两项互斥。
_SEARCH_ROW = _reason_unless(_object({
    "product": _TEXT,
    "summary": {"type": "string", "minLength": 1, "maxLength": PUSH_SUMMARY_MAX_CHARS},
    "palate": {"enum": list(palate_variants(PALATE_ROW_PHRASES))},
    "craving": {"enum": list(CRAVING_ROW_PHRASES.values())},
    "route": {"enum": [*ROUTE_NAMES.values(), None]}, "store": _NULLABLE_TEXT,
    "rating": _STORE_RATING,
    "apps": {"type": "array", "uniqueItems": True, "items": _TEXT}, "price": _TEXT,
    "delivery_fee": _NULLABLE_TEXT, "expected_at": {**_TIME, "type": ["string", "null"]},
    "now": {"enum": ["可以下单", "不可下单"]}, "reason": _NULLABLE_TEXT},
    optional=("rating", "palate", "craving", "summary")),
    {"now": {"const": "可以下单"}})
_SEARCH_ROW["allOf"] = [
    {"if": {"properties": {"store": _TEXT}}, "then": {"required": ["rating"]},
     "else": {"not": {"required": ["rating"]}}},
    {"not": {"required": ["palate", "craving"]}},
]
#: 搜索回答的一条同城地点行：含展示名称、类别、营业状态、当日时段、评分、可用单元与出行方式。
_PLACE_ROW = _object({
    "name": _TEXT, "kind": _TEXT, "open_now": {"type": "boolean"},
    "today_hours": {"type": "array", "items": _TEXT},
    "rating": {"type": ["number", "null"], "minimum": 1, "maximum": 5},
    "units": {"type": "array", "items": {"type": ["string", "object"]}},
    "travel_options": {"type": "array", "items": {"type": ["string", "object"]}},
})
#: 查完的搜索回答：app 为 null 时一定列出全部途径；没列出的件数为 0 时不写 omitted。
_SEARCH_ANSWERED = _object({
    "app": _NULLABLE_TEXT, "scope": {"enum": ["只列经这个 app 能买的", "列出全部途径"]},
    "goods_rows": {"type": "array", "items": _SEARCH_ROW},
    "place_rows": {"type": "array", "items": _PLACE_ROW},
    "summary": _TEXT,
    "omitted": {"type": "string", "pattern": r"^还有 [1-9][0-9]* 件没列$"}}, optional=("omitted",))
_SEARCH_ANSWERED["if"] = {"properties": {"app": {"type": "null"}}}
_SEARCH_ANSWERED["then"] = {"properties": {"scope": {"const": "列出全部途径"}}}
#: 搜索的第二条结果：查完的回答，或提前结束、被截断时的「没有查完」。
_SEARCH = {"oneOf": [_SEARCH_ANSWERED, _object({"app": _NULLABLE_TEXT, "state": {"const": "没有查完"}})]}
#: 个人助手完成态回答与提前取消、截断时的「没有答完」联合定义。
_ASSISTANT_ANSWERED = _object({
    "app": _TEXT,
    "thread_turn": {"type": "integer", "minimum": 1},
    "new_chat": {"type": "boolean"},
    "reply": _TEXT,
    "goods_rows": {"type": "array", "items": _SEARCH_ROW},
    "place_rows": {"type": "array", "items": _PLACE_ROW},
})
_ASSISTANT = {"oneOf": [_ASSISTANT_ANSWERED, _object({"app": _TEXT, "state": {"const": "没有答完"}})]}
_RESULT_DETAILS = _object({
    "purchases": {"type": "array", "items": _PURCHASE},
    "planned": {"type": "array", "items": _object({"name": _TEXT, "duration": _TEXT})},
    "content": _CONTENT, "contents": _CONTENTS, "search": _SEARCH, "assistant": _ASSISTANT,
    "contents_omitted": _CONTENTS_OMITTED,
    "arrival": _object({"place": _TEXT, "access": {"enum": ["进入", "没能进去"]}}),
    "recall": {"type": "object"}, "reason": _TEXT, "next_step": _TEXT, "fix": _TEXT,
    "items": {"type": "array", "items": {"type": "object"}},
    "outcome": {"type": "array", "items": _object({"activity": _TEXT, "outcome": _TEXT})},
    "resolved": {"type": "array", "items": {"type": "object"}},
    "notes": {"type": "array", "items": _TEXT},
    "errands": {"type": "array", "items": _object({"errand": _TEXT, "change": _TEXT})},
}, optional=("purchases", "planned", "content", "contents", "contents_omitted", "search", "assistant",
             "arrival", "recall", "reason", "next_step", "fix", "items", "outcome", "resolved", "notes", "errands"))
_RESULT = _object({"occurred_at": _TIME, "status": {"enum": list(ACTION_STATUSES)},
                   "error_code": _NULLABLE_TEXT, "message": _TEXT, "details": _RESULT_DETAILS})


def _record(kind: str, fields: dict[str, Any], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    """@brief 进度层的一种记录：occurred_at、type 与该类型的内容字段。"""
    return _object({"occurred_at": _TIME, "type": {"const": kind}, **fields}, optional=optional)


#: 带品质的收货记录：可附带互斥的胃口或圆梦执念半句。
_RECEIPT_QUALITY = _record(
    "receipt",
    {
        "store": _TEXT, "product": _TEXT,
        "quality": {"enum": list(get_args(GoodsQuality))},
        "palate": {"enum": list(palate_variants(PALATE_TAILS))},
        "craving": {"enum": list(CRAVING_TAILS.values())},
    },
    optional=("palate", "craving"),
)
_RECEIPT_QUALITY["not"] = {"required": ["palate", "craving"]}
#: 无品质的圆梦收货记录（即时电子票与驿站快递）。
_RECEIPT_CRAVING = _record("receipt", {"product": _TEXT, "craving": {"enum": list(CRAVING_TAILS.values())}})

PROGRESS_LAYER_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "进度层",
    **_object({
        "layer": {"const": "进度层"}, "session_started_at": _TIME,
        "rejected_today": {"type": "array", "maxItems": 8, "items": _object({
            "written": {}, "why": {"type": "string", "maxLength": 60},
            "times": {"type": "integer", "minimum": 1}, "last": _TIME, "accepted_as": {}})},
        "events": {"type": "array", "items": {"oneOf": [
            _record("tool_call", {"tool": {"enum": [*START_TOOLS, SEARCH_TOOL, ASSISTANT_TOOL]},
                                  "arguments": {"type": "object"}, "result": _RESULT}),
            _record("delivery", {"order": _TEXT,
                                 "status": {"enum": ["pending", "arrived", "ready_for_pickup", "delivered"]},
                                 "message": _TEXT}),
            _RECEIPT_QUALITY,
            _RECEIPT_CRAVING,
            _record("craving_expired", {"product": _TEXT, "message": _TEXT}),
            _record("app_push", {"app": _TEXT, "title": _TEXT, "summary": _SUMMARY}),
            _record("callback_reminder", {"app": _TEXT, "text": _TEXT}),
            _record("balance_decreased", {"message": _TEXT}),
            _record("plan_reminder", {"goal": _TEXT}),
            _record("errand_reminder", {"errand": _TEXT}),
            _record("errand_completed", {"errand": _TEXT}),
            _record("condensed", {"until_at": _TIME, "lines": _LINES}),
        ]}},
    }),
}

#: user 消息中六层的固定顺序：整次运行不变的在前，进度层在最后（docs/design/06-agent.md「提示与工具」）。
USER_LAYER_NAMES: tuple[str, ...] = ("人设层", "记忆层", "待办层", "工具层", "环境层", "进度层")
#: 层名（含系统层）→ Schema。
LAYER_SCHEMAS: dict[str, dict[str, Any]] = {
    "系统层": SYSTEM_LAYER_SCHEMA, "工具层": TOOL_LAYER_SCHEMA, "人设层": PERSONA_LAYER_SCHEMA,
    "记忆层": MEMORY_LAYER_SCHEMA, "待办层": TODO_LAYER_SCHEMA, "环境层": ENVIRONMENT_LAYER_SCHEMA,
    "进度层": PROGRESS_LAYER_SCHEMA,
}


def validate_layer(layer: dict) -> None:
    """@brief 按 layer 字段取对应 Schema 校验一层（jsonschema Draft 2020-12）；不符或层名未知时抛 ValueError。"""

    name = layer.get("layer") if isinstance(layer, dict) else None
    if name not in LAYER_SCHEMAS:
        _LOGGER.error("Unknown prompt layer: %r", name)
        raise ValueError(f"Unknown prompt layer: {name!r}")
    schema = COMPACT_TOOL_LAYER_SCHEMA if name == "工具层" and "groups" in layer else LAYER_SCHEMAS[name]
    errors = sorted(Draft202012Validator(schema).iter_errors(layer), key=lambda item: list(item.path))
    if name == "工具层" and "groups" in layer and not errors:

        validate_layer(expand_tool_layer(layer))
    if errors:
        first = errors[0]
        _LOGGER.error("Prompt layer %s violates its schema at %s: %s", name, list(first.path), first.message)
        raise ValueError(f"Prompt layer {name} violates its schema at {list(first.path)}: {first.message}")
