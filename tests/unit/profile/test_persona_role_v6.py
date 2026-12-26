"""@brief PersonaConfig v6 三维本体校验、钟点工具、统一静态 Role 编译、汉字预算、Markdown 排版与已审队列边界单元测试。"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
import tomllib
from typing import Any

from pydantic import ValidationError
import pytest

from worldmock.configuration.inputs.models import (
    PersonaConfig,
    PhysiologyConfig,
    WorkSchedule,
    WorkShift,
)
from worldmock.configuration.persona.role import (
    CLOSENESS_TEXTS,
    FAMILIAR_ATTACHMENT_TEXTS,
    IMPULSE_SENSITIVITY_TEXTS,
    PERSONA_ROLE_HANZI_BUDGET,
    REPEAT_FATIGUE_TEXTS,
    RenderBudgetExceededError,
    SLEEP_STYLE_TEXTS,
    compile_persona_role,
    compile_sleep_style,
    count_hanzi,
    format_role_markdown,
    known_persons_from_role,
    require_persona_role_within_budget,
    role_hanzi_count,
)
from worldmock.exchange_engine.definitions.constants import CONTENT_FILTER_QUEUE_MAX_ITEMS
from worldmock.foundation.time.calendar import ISO_WEEKDAYS, clock_minutes, clock_window_hours
from worldmock.state.world.activity import ActivityState
from worldmock.state.world.kinds import ActivityKind, ActivityStatus

_PERSONA_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/dataset-environment/personas/persona_1.toml"


def _base_persona_data() -> dict[str, Any]:
    """@brief 读取测试夹具中的合法 PersonaConfig v6 原始字典副本。"""
    return copy.deepcopy(tomllib.loads(_PERSONA_FIXTURE.read_text(encoding="utf-8")))


def _activity_kwargs(**overrides: Any) -> dict[str, Any]:
    """@brief 构造合法 ActivityState 最小参数字典，支持按字段覆盖测试队列校验分支。"""
    base: dict[str, Any] = {
        "activity_id": "act-1",
        "agent_id": 1,
        "location_id": "home",
        "kind": ActivityKind.INTERACT,
        "status": ActivityStatus.ACTIVE,
        "started_at": 1000,
        "ended_at": None,
        "planned_end_at": 1600,
        "last_settled_at": 1000,
        "elapsed_seconds": 0,
        "planned_duration_seconds": 600,
        "origin_action_id": "action-1",
        "origin_wakeup_id": "wake-1",
        "origin_request_event_id": "req-1",
        "approved_queue": (),
        "autoplay_enabled": True,
    }
    base.update(overrides)
    return base


def test_clock_minutes_and_window_hours_accept_valid_and_reject_invalid() -> None:
    """@brief 验证 ISO_WEEKDAYS、clock_minutes 与 clock_window_hours 的正反边界。"""
    assert ISO_WEEKDAYS == ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    assert clock_minutes("00:00") == 0
    assert clock_minutes("09:30") == 570
    assert clock_minutes("23:59") == 1439
    assert clock_minutes("24:00", allow_day_end=True) == 1440
    assert clock_window_hours(("12:00", "13:30")) == (12.0, 13.5)
    assert clock_window_hours(("22:00", "24:00")) == (22.0, 24.0)

    for bad in ("24:00", "24:01", "25:00", "9:30", "12:60", "12:00 ", "ab:cd", ""):
        with pytest.raises(ValueError, match="must be HH:MM"):
            clock_minutes(bad)
    with pytest.raises(ValueError, match="must be HH:MM"):
        clock_minutes(1200)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="00:00\\.\\.24:00"):
        clock_minutes("24:01", allow_day_end=True)


def test_constitution_rejects_clock_times_and_sleep_anchors() -> None:
    """@brief 验证 constitution 拦截显式钟点与睡眠钟点锚句，同时放行非钟点体质与运动偏好叙述。"""
    base_phy = _base_persona_data()["physiology"]

    rejected_texts = (
        "习惯07:30起床慢跑",
        "晚上23:00前必须休息",
        "每天7点起床锻炼",
        "习惯23点半睡",
        "经常12点15分吃午饭",
        "偶尔熬夜到2点才停",
        "通常入睡12点后",
        "平时睡觉11点前",
        "工作日早起床6点",
        "就寝23点较规律",
    )
    for bad in rejected_texts:
        candidate = dict(base_phy, constitution=bad)
        with pytest.raises(
            ValidationError,
            match="constitution must not declare clock times or sleep-clock anchors",
        ):
            PhysiologyConfig.model_validate(candidate)

    allowed_texts = (
        None,
        "平时习惯慢跑",
        "点外卖不挑剔，少油清淡",
        "体育爱好以观赛为主、极少亲自上场",
        "春季花粉季易过敏性鼻塞，用药前先查适应症；日常体力活动水平低，体育爱好以观赛为主、极少亲自上场。",
    )
    for ok in allowed_texts:
        parsed = PhysiologyConfig.model_validate(dict(base_phy, constitution=ok))
        assert parsed.constitution == ok


def test_work_shift_and_schedule_validate_weekdays_hours_and_breaks() -> None:
    """@brief 验证 WorkShift 与 WorkSchedule 的 mon..sun 星期键、HH:MM 钟点及休息区间校验。"""
    shift = WorkShift.model_validate({
        "starts": "10:30",
        "ends": "24:00",
        "breaks": [["12:00", "13:30"], ["18:00", "18:30"]],
    })
    assert shift.start_minutes == 630
    assert shift.end_minutes == 1440
    assert shift.break_ranges == ((720, 810), (1080, 1110))

    with pytest.raises(ValidationError, match="0 <= starts < ends <= 1440"):
        WorkShift.model_validate({"starts": "18:00", "ends": "18:00", "breaks": []})
    with pytest.raises(ValidationError, match="0 <= starts < ends <= 1440"):
        WorkShift.model_validate({"starts": "bad", "ends": "18:00", "breaks": []})
    with pytest.raises(ValidationError, match="breaks must lie within the shift"):
        WorkShift.model_validate({"starts": "09:00", "ends": "18:00", "breaks": [["08:30", "09:30"]]})
    with pytest.raises(ValidationError, match="ascending and must not overlap"):
        WorkShift.model_validate({
            "starts": "09:00",
            "ends": "18:00",
            "breaks": [["12:00", "13:30"], ["13:00", "14:00"]],
        })

    schedule = WorkSchedule.model_validate({
        "workplace": "公司",
        "weekly": {"mon": {"starts": "09:00", "ends": "18:00", "breaks": [["12:00", "13:00"]]}},
        "exceptions": {"2025-04-04": []},
    })
    assert list(schedule.weekly) == ["mon"]
    assert schedule.exceptions["2025-04-04"] == ()

    with pytest.raises(ValidationError, match="invalid weekday"):
        WorkSchedule.model_validate({
            "workplace": "公司",
            "weekly": {"0": {"starts": "09:00", "ends": "18:00"}},
        })
    with pytest.raises(ValidationError, match="canonical ISO format"):
        WorkSchedule.model_validate({
            "workplace": "公司",
            "weekly": {},
            "exceptions": {"2025/04/04": []},
        })
    with pytest.raises(ValidationError, match="shift or an empty list"):
        WorkSchedule.model_validate({
            "workplace": "公司",
            "weekly": {},
            "exceptions": {"2025-04-04": [{"starts": "09:00", "ends": "12:00"}]},
        })


def test_persona_v6_validates_optional_fields_duplicates_and_rejects_v5_keys() -> None:
    """@brief 验证 PersonaConfig v6 可选字段省略、关系重名拒绝、上限边界与已退役 v5 键拒绝。"""
    minimal = _base_persona_data()
    minimal["physiology"]["constitution"] = None
    minimal["sociology"]["mobility"] = None
    minimal["sociology"]["work_schedule"] = None
    minimal["sociology"]["relationships"] = []
    minimal["initial_state"]["prior_facts"] = []
    minimal["initial_state"]["current_goals"] = None
    parsed = PersonaConfig.model_validate(minimal)
    assert parsed.schema_version == 7
    assert parsed.physiology.constitution is None
    assert parsed.sociology.work_schedule is None
    assert parsed.sociology.relationships == ()
    assert parsed.initial_state.prior_facts == ()
    assert parsed.initial_state.current_goals is None

    dup_rel = _base_persona_data()
    dup_rel["sociology"]["relationships"] = [
        {"person": "老周", "role": "同事", "closeness": "moderate", "channels": ["微信"]},
        {"person": " 老周 ", "role": "朋友", "closeness": "strong", "channels": ["飞书"]},
    ]
    with pytest.raises(ValidationError, match="duplicate person names"):
        PersonaConfig.model_validate(dup_rel)

    for retired_key in ("background_story", "tastes", "health_habits", "initial_location", "persona_card"):
        stale = _base_persona_data()
        stale[retired_key] = "retired"
        with pytest.raises(ValidationError):
            PersonaConfig.model_validate(stale)

    old_ver = _base_persona_data()
    old_ver["schema_version"] = 5
    with pytest.raises(ValidationError):
        PersonaConfig.model_validate(old_ver)

    too_many_facts = _base_persona_data()
    too_many_facts["initial_state"]["prior_facts"] = [f"事实{idx}" for idx in range(33)]
    with pytest.raises(ValidationError):
        PersonaConfig.model_validate(too_many_facts)

    exact_chars = _base_persona_data()
    exact_chars["initial_state"]["prior_facts"] = ["a" * 2400]
    assert len(PersonaConfig.model_validate(exact_chars).initial_state.prior_facts) == 1

    over_chars = _base_persona_data()
    over_chars["initial_state"]["prior_facts"] = ["a" * 2401]
    with pytest.raises(ValidationError, match="prior_facts total length exceeds 2400 characters: 2401 > 2400"):
        PersonaConfig.model_validate(over_chars)


def test_compile_persona_role_structure_and_zero_numeric_leakage() -> None:
    """@brief 验证 compile_persona_role 输出固定封闭键序，不含数值超参、钟点锚点或内部标识。"""
    persona = PersonaConfig.model_validate(_base_persona_data())
    role = compile_persona_role(persona)

    assert list(role) == ["layer", "name", "physiology", "psychology", "sociology"]
    assert role["layer"] == "人设层"
    assert role["name"] == persona.name
    assert list(role["physiology"]) == ["age", "constitution", "sleep_style"]
    assert role["physiology"]["sleep_style"] == compile_sleep_style(
        persona.physiology.chronotype_midsleep,
        persona.physiology.sleep_need_hours,
    )
    assert role["physiology"]["sleep_style"] in SLEEP_STYLE_TEXTS
    assert list(role["psychology"]) == ["traits", "adaptations", "preferences", "palate_style", "impulse_style"]
    assert list(role["psychology"]["traits"]) == [
        "openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism",
    ]
    assert list(role["psychology"]["adaptations"]) == ["values", "coping"]
    assert list(role["psychology"]["preferences"]) == ["food", "content", "apps"]
    assert role["psychology"]["palate_style"] == {
        "repeat_fatigue": REPEAT_FATIGUE_TEXTS[persona.psychology.drives.repeat_fatigue],
        "familiar_attachment": FAMILIAR_ATTACHMENT_TEXTS[persona.psychology.drives.familiar_attachment],
    }
    assert role["psychology"]["impulse_style"] == IMPULSE_SENSITIVITY_TEXTS[
        persona.psychology.drives.impulse_sensitivity
    ]
    assert list(role["sociology"]) == [
        "occupation", "living_arrangement", "mobility", "social_style", "relationships",
    ]
    assert CLOSENESS_TEXTS == {"strong": "很亲近", "moderate": "一般", "weak": "疏远"}
    for row, src in zip(role["sociology"]["relationships"], persona.sociology.relationships, strict=True):
        assert list(row) == ["person", "role", "closeness", "channels"]
        assert row["closeness"] == CLOSENESS_TEXTS[src.closeness]

    serialized = str(role)
    for forbidden in (
        "mass_kg", "chronotype_midsleep", "sleep_need_hours", "social_need_growth_per_hour",
        "lunch_window", "dinner_window", "work_schedule", "home_location", "initial_state",
        "prior_facts", "current_goals", "agent_id",
    ):
        assert forbidden not in serialized


def test_hanzi_count_budget_enforcement_and_error_logging(caplog: pytest.LogCaptureFixture) -> None:
    """@brief 验证 count_hanzi 仅计 CJK 基本区、role_hanzi_count 不计 layer，超 4000 汉字抛错并记英文日志，且 4000 汉字顶格角色可装入 MEMORY.md。"""
    from worldmock.agents.memory.life_memory import render_memory_view

    assert PERSONA_ROLE_HANZI_BUDGET == 4000
    assert count_hanzi("林奕聪21岁，NLP科研！123 abc。") == 6

    persona = PersonaConfig.model_validate(_base_persona_data())
    role = require_persona_role_within_budget(persona)
    assert role == compile_persona_role(persona)
    assert role_hanzi_count(role) <= PERSONA_ROLE_HANZI_BUDGET

    # layer 键中的「人设层」三个汉字不计入预算。
    role_with_long_layer = dict(role, layer="人设层附加说明汉字")
    assert role_hanzi_count(role_with_long_layer) == role_hanzi_count(role)

    # 精确凑到 4000 汉字通过（含 32 项偏好与英文词及五条已核验经历，仍可顺利渲染 MEMORY.md），凑到 4001 汉字立即拒绝。
    base_count = role_hanzi_count(role)
    room = PERSONA_ROLE_HANZI_BUDGET - base_count
    exact_data = _base_persona_data()
    exact_data["psychology"]["adaptations"]["values"] += "字" * room
    exact_persona = PersonaConfig.model_validate(exact_data)
    exact_role = require_persona_role_within_budget(exact_persona)
    assert role_hanzi_count(exact_role) == PERSONA_ROLE_HANZI_BUDGET
    sample_facts = [
        {"kind": "received", "occurred_at": 100 + i, "goods_id": "beef-noodles", "quantity": 1,
         "store_id": "noodle-shop", "quality": "很好", "source_event_id": f"evt-{i:032d}"}
        for i in range(5)
    ]
    memory_md = render_memory_view("\n".join(format_role_markdown(exact_role)), sample_facts)
    assert "## 身份" in memory_md

    wide_prefs_data = _base_persona_data()
    wide_prefs_data["psychology"]["preferences"] = {
        "food": [f"特色菜品{idx}" for idx in range(32)],
        "content": [f"专题栏目Topic{idx}" for idx in range(32)],
        "apps": [f"应用App{idx}" for idx in range(32)],
    }
    wide_role = compile_persona_role(PersonaConfig.model_validate(wide_prefs_data))
    wide_room = PERSONA_ROLE_HANZI_BUDGET - role_hanzi_count(wide_role)
    wide_prefs_data["psychology"]["adaptations"]["values"] += "字" * wide_room
    wide_exact = require_persona_role_within_budget(PersonaConfig.model_validate(wide_prefs_data))
    assert role_hanzi_count(wide_exact) == PERSONA_ROLE_HANZI_BUDGET
    wide_md = render_memory_view("\n".join(format_role_markdown(wide_exact)), sample_facts)
    assert "## 身份" in wide_md

    over_data = _base_persona_data()
    over_data["psychology"]["adaptations"]["values"] += "字" * (room + 1)
    over_persona = PersonaConfig.model_validate(over_data)
    with caplog.at_level(logging.ERROR, logger="worldmock.configuration.persona.role"):
        with pytest.raises(
            RenderBudgetExceededError,
            match="persona role render exceeds budget: 4001 hanzi > 4000 \\(input-side problem, not truncated\\)",
        ):
            require_persona_role_within_budget(over_persona)
    assert any("Persona role exceeds hanzi budget: 4001 > 4000" in rec.getMessage() for rec in caplog.records)


def test_format_role_markdown_and_known_persons_handle_optional_sections() -> None:
    """@brief 验证 format_role_markdown 与 known_persons_from_role 覆盖可选段落存在与省略两种分支。"""
    full_data = _base_persona_data()
    full_data["physiology"]["constitution"] = "春季易过敏，偏爱观赛。"
    full_data["sociology"]["mobility"] = "日常地铁通勤。"
    full_role = compile_persona_role(PersonaConfig.model_validate(full_data))
    full_lines = format_role_markdown(full_role)
    assert any(line.startswith("体质与运动：春季易过敏，偏爱观赛。") for line in full_lines)
    assert any(line == f"作息习惯：{full_role['physiology']['sleep_style']}。" for line in full_lines)
    assert any(line.startswith("出行习惯：日常地铁通勤。") for line in full_lines)
    assert any(line.startswith("人际关系：母亲（家人，很亲近，") for line in full_lines)
    assert known_persons_from_role(full_role) == ("母亲", "老周")

    sparse_data = _base_persona_data()
    sparse_data["physiology"]["constitution"] = None
    sparse_data["sociology"]["mobility"] = None
    sparse_data["sociology"]["relationships"] = []
    sparse_data["psychology"]["preferences"] = {"food": [], "content": [], "apps": []}
    sparse_role = compile_persona_role(PersonaConfig.model_validate(sparse_data))
    sparse_lines = format_role_markdown(sparse_role)
    assert not any(line.startswith("体质与运动：") for line in sparse_lines)
    assert not any(line.startswith("出行习惯：") for line in sparse_lines)
    assert not any(line.startswith("人际关系：") for line in sparse_lines)
    assert any(line.startswith("偏好与口味：口味习惯：") for line in sparse_lines)
    assert any(line == f"作息习惯：{sparse_role['physiology']['sleep_style']}。" for line in sparse_lines)
    assert known_persons_from_role(sparse_role) == ()


def test_compile_sleep_style_covers_chronotype_and_need_bands_without_digits() -> None:
    """@brief 验证 compile_sleep_style 对早睡、居中、夜猫子（含 uid_25）与极晚档均输出零数字定性中文句。"""
    assert len(SLEEP_STYLE_TEXTS) == 12
    assert all(not any(ch.isdigit() for ch in text) for text in SLEEP_STYLE_TEXTS)
    assert compile_sleep_style(5.2, 7.0) == (
        "作息偏晚睡晚起，傍晚到前半夜精神清醒，常在凌晨入睡、上午晚些起床；日常睡眠时长偏短，睡够即可恢复精力"
    )
    assert compile_sleep_style(23.5, 7.5) == "作息偏早睡早起，入夜较早犯困，清晨醒得早；日常睡眠时长适中，睡够即醒不必多睡"
    assert compile_sleep_style(4.0, 7.5) == "作息居中规律，常在午夜前后入睡、早晨起床；日常睡眠时长适中，睡够即醒不必多睡"
    assert compile_sleep_style(6.5, 8.5) == (
        "作息明显偏晚，前半夜到凌晨仍清醒，常在深更入睡、临近中午起床；日常需要较充足的睡眠时长才能睡饱"
    )
    assert all(
        compile_sleep_style(mid, need) in SLEEP_STYLE_TEXTS
        for mid in (0.5, 3.24, 3.25, 4.49, 4.5, 6.24, 6.25, 16.0, 23.0)
        for need in (7.0, 7.25, 7.5, 8.24, 8.25, 9.0)
    )


def test_activity_state_validates_approved_queue_and_autoplay_enabled() -> None:
    """@brief 验证 ActivityState 对已审顺播队列长度、空白、重项与 autoplay_enabled 冲突的校验分支。"""
    browse_act = ActivityState.model_validate(
        _activity_kwargs(approved_queue=("c-2", "c-3"), autoplay_enabled=True)
    )
    assert browse_act.approved_queue == ("c-2", "c-3")
    assert browse_act.autoplay_enabled is True

    single_act = ActivityState.model_validate(
        _activity_kwargs(approved_queue=(), autoplay_enabled=False)
    )
    assert single_act.approved_queue == ()
    assert single_act.autoplay_enabled is False

    too_long = tuple(f"c-{idx}" for idx in range(CONTENT_FILTER_QUEUE_MAX_ITEMS + 1))
    with pytest.raises(ValidationError, match=f"at most {CONTENT_FILTER_QUEUE_MAX_ITEMS} items"):
        ActivityState.model_validate(_activity_kwargs(approved_queue=too_long, autoplay_enabled=True))

    with pytest.raises(ValidationError, match="non-blank strings"):
        ActivityState.model_validate(_activity_kwargs(approved_queue=("c-1", "   "), autoplay_enabled=True))

    with pytest.raises(ValidationError, match="must not contain duplicates"):
        ActivityState.model_validate(_activity_kwargs(approved_queue=("c-1", "c-1"), autoplay_enabled=True))

    with pytest.raises(ValidationError, match="empty when autoplay_enabled is false"):
        ActivityState.model_validate(_activity_kwargs(approved_queue=("c-1",), autoplay_enabled=False))
