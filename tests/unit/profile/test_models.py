"""@brief 统一静态 Role 由 PersonaConfig v6 三维本体确定性编译：固定键序、零超参泄漏、起点快照隔离。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from tests.life.persona_inputs import persona_document, persona_with
from tests.profile.conftest import make_role
from worldmock.configuration.inputs.models import PersonaConfig
from worldmock.configuration.persona.role import (
    CLOSENESS_TEXTS,
    FAMILIAR_ATTACHMENT_TEXTS,
    IMPULSE_SENSITIVITY_TEXTS,
    REPEAT_FATIGUE_TEXTS,
    SLEEP_STYLE_TEXTS,
    compile_persona_role,
    compile_sleep_style,
    known_persons_from_role,
)


def test_role_is_compiled_from_three_dimensions_with_fixed_key_order():
    """统一 Role 固定顶层与子层键序，仅取生理/心理/社会定性语义槽位，绝不包含宿主超参与起点快照。"""
    document = persona_document()
    role = compile_persona_role(persona_with())
    assert list(role) == ["layer", "name", "physiology", "psychology", "sociology"]
    assert role["layer"] == "人设层" and role["name"] == document["name"]
    assert list(role["physiology"]) == ["age", "constitution", "sleep_style"]
    assert role["physiology"] == {
        "age": document["physiology"]["age"],
        "constitution": document["physiology"]["constitution"],
        "sleep_style": compile_sleep_style(
            document["physiology"]["chronotype_midsleep"],
            document["physiology"]["sleep_need_hours"],
        ),
    }
    assert role["physiology"]["sleep_style"] in SLEEP_STYLE_TEXTS
    assert list(role["psychology"]) == ["traits", "adaptations", "preferences", "palate_style", "impulse_style"]
    assert role["psychology"]["traits"] == document["psychology"]["traits"]
    assert role["psychology"]["adaptations"] == document["psychology"]["adaptations"]
    assert role["psychology"]["preferences"] == document["psychology"]["preferences"]
    assert role["psychology"]["palate_style"] == {
        "repeat_fatigue": REPEAT_FATIGUE_TEXTS[document["psychology"]["drives"]["repeat_fatigue"]],
        "familiar_attachment": FAMILIAR_ATTACHMENT_TEXTS[document["psychology"]["drives"]["familiar_attachment"]],
    }
    assert role["psychology"]["impulse_style"] == IMPULSE_SENSITIVITY_TEXTS[
        document["psychology"]["drives"]["impulse_sensitivity"]
    ]
    assert list(role["sociology"]) == ["occupation", "living_arrangement", "mobility", "social_style", "relationships"]
    assert role["sociology"]["occupation"] == document["sociology"]["occupation"]
    assert role["sociology"]["living_arrangement"] == document["sociology"]["living_arrangement"]
    assert role["sociology"]["mobility"] == document["sociology"]["mobility"]
    assert role["sociology"]["social_style"] == document["sociology"]["social_style"]
    assert role["sociology"]["relationships"] == [
        {
            "person": item["person"],
            "role": item["role"],
            "closeness": CLOSENESS_TEXTS[item["closeness"]],
            "channels": list(item["channels"]),
        }
        for item in document["sociology"]["relationships"]
    ]
    dumped = json.dumps(role, ensure_ascii=False)
    for forbidden in ("mass_kg", "chronotype_midsleep", "sleep_need_hours", "lunch_window", "dinner_window",
                      "social_need_growth_per_hour", "home_location", "work_schedule", "initial_state",
                      "prior_facts", "current_goals", "balance_fen", "energy_kcal"):
        assert forbidden not in dumped


def test_role_compilation_is_deterministic_and_independent_of_initial_state_and_hyperparams():
    """同一人物本体换起点快照或纯数值超参后，编译得到的静态 Role 逐字节相等；跨档调整睡眠节律会更新定性作息句。"""
    base = compile_persona_role(persona_with())
    mutated = compile_persona_role(persona_with(
        physiology={"mass_kg": 80.0, "lunch_window": ["11:30", "12:30"], "dinner_window": ["19:00", "20:00"]},
        psychology={"drives": {"social_need_growth_per_hour": 0.09}},
        initial_state={"location": "公司", "balance_fen": 999999, "energy_kcal": 1200.0,
                       "prior_facts": ["开跑前去过图书馆。"], "current_goals": "准备汇报。"},
    ))
    assert base == mutated
    night_owl = compile_persona_role(persona_with(
        physiology={"chronotype_midsleep": 5.2, "sleep_need_hours": 7.0},
    ))
    assert night_owl["physiology"]["sleep_style"] != base["physiology"]["sleep_style"]
    assert night_owl["physiology"]["sleep_style"] == compile_sleep_style(5.2, 7.0)


def test_optional_constitution_and_mobility_stay_explicit_null_keys():
    """未配置 constitution 与 mobility 时仍输出显式 null 键，不省略键名，保持固定 Schema 键序。"""
    role = make_role(physiology={"constitution": None}, sociology={"mobility": None, "relationships": []})
    assert list(role["physiology"]) == ["age", "constitution", "sleep_style"] and role["physiology"]["constitution"] is None
    assert list(role["sociology"]) == ["occupation", "living_arrangement", "mobility", "social_style", "relationships"]
    assert role["sociology"]["mobility"] is None and role["sociology"]["relationships"] == []
    assert known_persons_from_role(role) == ()


def test_persona_config_rejects_retired_v5_fields():
    """PersonaConfig v6 封闭模型拒绝全部退役 v5 字段。"""
    base = persona_document()
    for retired in ("background_story", "health_habits", "wake_window", "tastes", "identity", "habits", "body"):
        with pytest.raises(ValidationError):
            PersonaConfig.model_validate({**base, retired: "retired"})
