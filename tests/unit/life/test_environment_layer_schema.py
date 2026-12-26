"""环境层 Schema 里上班安排的说明 note、明天 tomorrow（docs/design/06-agent.md#agent-环境层-duty ）、胃口 palate
与渴望 craving：都是封闭对象里的必填键。"""

from __future__ import annotations

import copy

import pytest

from worldmock.agents.prompt.prompt_schemas import BODY_LEVELS, validate_layer


def _layer() -> dict:
    """一份合格的环境层：胃口与渴望两张清单都空，工作日带 null 说明，明天是星期二上班。"""
    return {"layer": "环境层", "observed_at": "2026-01-05T08:00:00+08:00",
            "body": {key: levels[0] for key, levels in BODY_LEVELS.items()},
            "palate": {"fatigued": [], "familiar": []},
            "craving": {"on_mind": [], "itching": []},
            "balance": "100 元",
            "location": {"session_kind": "stay", "name": "家"}, "weather": "晴", "temperature_c": 12,
            "duty": {"day": "工作日", "hours": "09:00–18:00", "place": "公司", "breaks": ["12:00–13:00"],
                     "note": None, "status": "未到上班时间"},
            "tomorrow": {"date": "2026-01-06", "weekday": "星期二", "day": "工作日"}}


def _without_note(layer):
    """duty 缺 note。"""
    del layer["duty"]["note"]


def _empty_note(layer):
    """note 是空串。"""
    layer["duty"]["note"] = ""


def _without_tomorrow(layer):
    """环境层缺 tomorrow。"""
    del layer["tomorrow"]


def _extra_tomorrow_key(layer):
    """tomorrow 多一个键。"""
    layer["tomorrow"]["hours"] = "09:00–18:00"


def _without_day(layer):
    """tomorrow 缺 day。"""
    del layer["tomorrow"]["day"]


def _short_weekday(layer):
    """weekday 写「周一」。"""
    layer["tomorrow"]["weekday"] = "周一"


def _date_with_time(layer):
    """date 带时刻。"""
    layer["tomorrow"]["date"] = "2026-01-06T00:00:00+08:00"


def _unknown_day(layer):
    """day 写「调休」。"""
    layer["tomorrow"]["day"] = "调休"


def _note_text(layer):
    """note 是一句说明。"""
    layer["duty"]["note"] = "平常星期一休息，今天按工作安排上班"


def _rest_day_with_note(layer):
    """休息日带说明，明天 day 为 null。"""
    layer["duty"] = {"day": "休息日", "hours": None, "place": None, "breaks": [],
                     "note": "平常星期一上班，今天按工作安排休息", "status": None}
    layer["tomorrow"]["day"] = None


def _no_duty(layer):
    """没有工作安排：duty 为 null，明天 day 为 null。"""
    layer["duty"] = None
    layer["tomorrow"]["day"] = None


def _without_palate(layer):
    """环境层缺 palate。"""
    del layer["palate"]


def _extra_palate_key(layer):
    """palate 多一个键。"""
    layer["palate"]["disliked"] = []


def _four_names(layer):
    """fatigued 列了四个名称，超过上限三个。"""
    layer["palate"]["fatigued"] = ["饭团", "柠檬茶", "薯片", "牛肉汤（中）微辣+烧饼2个套餐"]


def _name_not_text(layer):
    """familiar 的一项不是文字。"""
    layer["palate"]["familiar"] = [3]


def _blank_name(layer):
    """fatigued 的一项是空串。"""
    layer["palate"]["fatigued"] = [""]


def _three_names_each(layer):
    """两张清单各列三个名称，不同的行同名时照列。"""
    layer["palate"] = {"fatigued": ["饭团", "饭团", "四季便利"], "familiar": ["柠檬茶", "吃饭", "程家小吃城"]}


def _without_craving(layer):
    """环境层缺 craving。"""
    del layer["craving"]


def _extra_craving_key(layer):
    """craving 多一个键。"""
    layer["craving"]["wishlist"] = []


def _four_craving_names(layer):
    """on_mind 列了四个名称，超过上限三个。"""
    layer["craving"]["on_mind"] = ["吉他", "耳机", "门票", "相机"]


def _craving_name_not_text(layer):
    """itching 的一项不是文字。"""
    layer["craving"]["itching"] = [3]


def _blank_craving_name(layer):
    """on_mind 的一项是空串。"""
    layer["craving"]["on_mind"] = [""]


def _three_craving_names_each(layer):
    """渴望两张清单各列三个名称。"""
    layer["craving"] = {"on_mind": ["吉他", "耳机", "相机"], "itching": ["门票", "周边", "盲盒"]}


@pytest.mark.parametrize("change,accepted", [
    (_without_craving, False), (_extra_craving_key, False), (_four_craving_names, False),
    (_craving_name_not_text, False), (_blank_craving_name, False), (_three_craving_names_each, True),
], ids=["without-craving", "extra-craving-key", "four-names", "name-not-text", "blank-name", "three-names-each"])
def test_craving_is_required_closed_and_capped_at_three_names(change, accepted):
    """craving 是环境层封闭 Schema 里的必填键，只有 on_mind、itching 两张名称清单且各至多三项。"""
    layer = copy.deepcopy(_layer())
    validate_layer(layer)
    change(layer)
    if accepted:
        validate_layer(layer)
    else:
        with pytest.raises(ValueError, match="^Prompt layer 环境层 violates its schema"):
            validate_layer(layer)


@pytest.mark.parametrize("change,accepted", [
    (_without_palate, False), (_extra_palate_key, False), (_four_names, False), (_name_not_text, False),
    (_blank_name, False), (_three_names_each, True),
], ids=["without-palate", "extra-palate-key", "four-names", "name-not-text", "blank-name", "three-names-each"])
def test_palate_is_required_closed_and_capped_at_three_names(change, accepted):
    """palate 是环境层封闭 Schema 里的必填键，只有 fatigued、familiar 两张名称清单：缺 palate、palate 多一个键、
    一张清单四项、清单项不是文字、清单项是空串，各自被拒绝；两张清单为空或各列三个名称（可以重名）都通过。"""
    layer = copy.deepcopy(_layer())
    validate_layer(layer)
    change(layer)
    if accepted:
        validate_layer(layer)
    else:
        with pytest.raises(ValueError, match="^Prompt layer 环境层 violates its schema"):
            validate_layer(layer)


@pytest.mark.parametrize("change,accepted", [
    (_without_note, False), (_empty_note, False), (_without_tomorrow, False), (_extra_tomorrow_key, False),
    (_without_day, False), (_short_weekday, False), (_date_with_time, False), (_unknown_day, False),
    (None, True), (_note_text, True), (_rest_day_with_note, True), (_no_duty, True),
], ids=["without-note", "empty-note", "without-tomorrow", "extra-tomorrow-key", "without-day", "short-weekday",
        "date-with-time", "unknown-day", "null-note", "note-text", "rest-day-with-note", "no-duty"])
def test_duty_note_and_tomorrow_are_required_and_closed(change, accepted):
    """note 与 tomorrow 是封闭 Schema 里的必填键：缺 note、note 为空串、缺 tomorrow、tomorrow 多一个键、缺 day、
    weekday 不是七个星期名之一、date 带时刻、day 不是工作日或休息日，各自被拒绝；note 为文字或 null、day 为 null、
    duty 为 null 都通过。"""
    layer = copy.deepcopy(_layer())
    if change is not None:
        change(layer)
    if accepted:
        validate_layer(layer)
    else:
        with pytest.raises(ValueError, match="^Prompt layer 环境层 violates its schema"):
            validate_layer(layer)


@pytest.mark.parametrize("value,accepted", [
    ("0 元", True),
    ("84.5 元", True),
    ("128.05 元", True),
    ("8450", False),
    (8450, False),
    ("01 元", False),
    ("-5 元", False),
    ("", False),
    (None, False),
])
def test_balance_is_required_and_matches_money_phrase(value, accepted):
    """环境层 balance 必填且必须为 money_phrase 形态的中文元字符串，拒绝缺失、原分整数与非规范写法。"""
    missing = copy.deepcopy(_layer())
    del missing["balance"]
    with pytest.raises(ValueError, match="^Prompt layer 环境层 violates its schema"):
        validate_layer(missing)

    layer = copy.deepcopy(_layer())
    layer["balance"] = value
    if accepted:
        validate_layer(layer)
    else:
        with pytest.raises(ValueError, match="^Prompt layer 环境层 violates its schema"):
            validate_layer(layer)
