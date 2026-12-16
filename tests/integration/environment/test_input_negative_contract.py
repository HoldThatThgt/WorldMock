"""完整输入文件中的人设表、日期与运行窗口反例必须在纯准入阶段拒绝。"""

from datetime import datetime
from pathlib import Path

import pytest
import tomlkit

from tests.frozen_inputs import fixture_metadata
from tests.life.environment_inputs import copy_environment
from worldmock.configuration.inputs.environment import load_environment, parse_persona_file, parse_run_config_file
from worldmock.foundation.errors import EnvironmentInputError


def write_input(root, name, values):
    document = tomlkit.parse((root / name).read_text(encoding="utf-8"))
    for key, value in values.items():
        parts = key.split(".")
        target = document
        for part in parts[:-1]:
            if part not in target or not isinstance(target[part], dict):
                target[part] = tomlkit.table()
            target = target[part]
        target[parts[-1]] = value
    (root / name).write_text(tomlkit.dumps(document), encoding="utf-8", newline="\n")


@pytest.mark.parametrize("shift", [
    {"starts": "10:00", "ends": "10:00", "breaks": []},
    {"starts": "10:00", "ends": "15:00", "breaks": [["09:50", "11:40"]]},
    {"starts": "10:00", "ends": "15:00", "breaks": [["11:40"]]},
    {"starts": "10:00", "ends": "15:00", "breaks": [["11:40", "13:20"], ["12:30", "14:10"]]},
])
def test_invalid_work_shift_cannot_be_loaded(tmp_path, shift):
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml",
                {"sociology.work_schedule": {"workplace": "公司", "weekly": {"mon": shift}}})
    with pytest.raises(EnvironmentInputError, match=r"^sociology\.work_schedule\.weekly\.mon(\.breaks\.0)?: ") as caught:
        parse_persona_file(root / "personas" / "persona_1.toml")
    assert (caught.value.path, caught.value.code) == ("personas/persona_1.toml", "PERSONA_INVALID")


@pytest.mark.parametrize("schedule", [
    {"workplace": "公司", "weekly": {"0": {"starts": "09:00", "ends": "18:00", "breaks": []}}},
    {"workplace": "公司", "weekly": {}, "exceptions": {"20260105": []}},
    {"workplace": "公司", "weekly": {}, "exceptions": {"invalid": []}},
    {"workplace": "公司", "weekly": {},
     "exceptions": {"2026-01-05": [{"starts": "09:00", "ends": "18:00", "breaks": []}]}},
])
def test_work_schedule_has_canonical_weekdays_dates_and_one_daily_shift(tmp_path, schedule):
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", {"sociology.work_schedule": schedule})
    with pytest.raises(EnvironmentInputError, match=r"^sociology\.work_schedule: ") as caught:
        parse_persona_file(root / "personas" / "persona_1.toml")
    assert (caught.value.path, caught.value.code) == ("personas/persona_1.toml", "PERSONA_INVALID")


@pytest.mark.parametrize("shift,reason", [
    ({"starts": "10:00", "ends": "08:20", "breaks": []},
     "sociology.work_schedule.exceptions.2026-01-05: work shift must satisfy 0 <= starts < ends <= 1440"),
    ({"starts": "10:00", "ends": "15:00", "breaks": [["09:50", "11:40"]]},
     "sociology.work_schedule.exceptions.2026-01-05: work shift breaks must lie within the shift"),
    ({"starts": "10:00", "breaks": []}, "sociology.work_schedule.exceptions.2026-01-05.ends is required"),
    ({"starts": 540, "ends": "11:40", "breaks": []},
     "sociology.work_schedule.exceptions.2026-01-05.starts: Input should be a valid string"),
    ({"starts": "10:00", "ends": "11:40", "breaks": [], "overtime": True},
     "sociology.work_schedule.exceptions.2026-01-05.overtime is not a persona field"),
    ("rest", "sociology.work_schedule.exceptions.2026-01-05: Input should be a valid dictionary or instance of WorkShift"),
])
def test_a_bad_shift_in_a_date_exception_is_named_by_its_date_without_validator_tags(tmp_path, shift, reason):
    """日期例外里的班次出错时，原因的路径写到那个日期或班次里的字段为止：只由字段名、表的键和数组下标组成，
    不带校验库内部的联合分支与校验器标记。"""
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", {
        "sociology.work_schedule": {"workplace": "公司", "weekly": {}, "exceptions": {"2026-01-05": shift}},
    })
    with pytest.raises(EnvironmentInputError) as caught:
        parse_persona_file(root / "personas" / "persona_1.toml")
    assert (caught.value.path, caught.value.code, caught.value.reason) == (
        "personas/persona_1.toml", "PERSONA_INVALID", reason)


@pytest.mark.parametrize("exception", [
    {"starts": "10:00", "ends": "15:00", "breaks": [["11:40", "12:00"], ["13:20", "13:30"]]},
    [],
])
def test_nested_arrays_and_the_union_branch_load_from_toml_arrays(tmp_path, exception):
    """带 breaks 的班次，以及 exceptions 里写一个班次或写空数组，都能从 TOML 数组读入，读回的数组是元组。"""
    root = copy_environment(tmp_path / "input")
    shift = {"starts": "09:00", "ends": "18:00", "breaks": [["12:00", "13:00"]]}
    write_input(root, "personas/persona_1.toml", {
        "sociology.work_schedule": {"workplace": "公司", "weekly": {"mon": shift},
                                    "exceptions": {"2026-01-05": exception}},
    })
    persona = parse_persona_file(root / "personas" / "persona_1.toml")[0]
    schedule = persona.sociology.work_schedule
    assert schedule.weekly["mon"].breaks == (("12:00", "13:00"),)
    assert schedule.weekly["mon"].break_ranges == ((720, 780),)
    loaded = schedule.exceptions["2026-01-05"]
    assert loaded == () if exception == [] else loaded.breaks == (("11:40", "12:00"), ("13:20", "13:30"))


@pytest.mark.parametrize("value", [1, True, 1.0])
def test_clock_window_arrays_still_take_only_strict_strings(tmp_path, value):
    """容器一层不按严格模式，元素仍按严格模式校验：钟点数组里写 1、true、1.0 照旧被拒。"""
    root = copy_environment(tmp_path / "input")
    shift = {"starts": "09:00", "ends": "18:00", "breaks": [["12:00", value]]}
    write_input(root, "personas/persona_1.toml",
                {"sociology.work_schedule": {"workplace": "公司", "weekly": {"mon": shift}}})
    with pytest.raises(EnvironmentInputError) as caught:
        parse_persona_file(root / "personas" / "persona_1.toml")
    assert (caught.value.path, caught.value.code) == ("personas/persona_1.toml", "PERSONA_INVALID")
    assert caught.value.reason == "sociology.work_schedule.weekly.mon.breaks.0.1: Input should be a valid string"


@pytest.mark.parametrize("values,reason", [
    ({"physiology.lunch_window": ["12:00"]}, "physiology.lunch_window: must be two HH:MM clock times with start < end"),
    ({"physiology.dinner_window": ["12:00", "12:00"]},
     "physiology.dinner_window: must be two HH:MM clock times with start < end"),
    ({"physiology.dinner_window": ["23:00", "22:00"]},
     "physiology.dinner_window: must be two HH:MM clock times with start < end"),
    ({"physiology.lunch_window": ["24:00", "24:00"]},
     "physiology.lunch_window: must be two HH:MM clock times with start < end"),
    ({"physiology.lunch_window": ["25:00", "26:00"]},
     "physiology.lunch_window: must be two HH:MM clock times with start < end"),
    ({"physiology.dinner_window": "18:00-19:30"}, "physiology.dinner_window: Input should be a valid tuple"),
])
def test_personal_windows_need_two_clock_times_in_order(tmp_path, values, reason):
    """每个进食窗只接受两项有序 HH:MM 钟点，不成立时在纯准入阶段被拒绝并写出字段路径。"""
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", values)
    with pytest.raises(EnvironmentInputError) as caught:
        parse_persona_file(root / "personas" / "persona_1.toml")
    assert (caught.value.path, caught.value.code, caught.value.reason) == (
        "personas/persona_1.toml", "PERSONA_INVALID", reason)


@pytest.mark.parametrize("values", [
    {"physiology.lunch_window": ["12:00", "13:30"], "physiology.dinner_window": ["13:00", "14:00"]},
    {"physiology.lunch_window": ["01:00", "15:00"]},
    {"physiology.dinner_window": ["22:00", "24:00"]},
])
def test_meal_windows_that_overlap_or_span_day_load_as_written(tmp_path, values):
    """午晚餐窗之间没有互相约束检查：只要各自合法就能加载，引擎的饭点窗口按 clock_window_hours 装配。"""
    from worldmock.foundation.time.calendar import clock_window_hours
    from worldmock.simulation_engine.world.world_updates import meal_windows_by_agent

    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", values)
    loaded = load_environment(root, metadata_loader=fixture_metadata).persona_by_id[1]
    assert {key: list(getattr(loaded.physiology, key.split(".")[1])) for key in values} == values
    windows = meal_windows_by_agent(loaded)[loaded.agent_id]
    assert (windows.lunch, windows.dinner) == (
        clock_window_hours(loaded.physiology.lunch_window),
        clock_window_hours(loaded.physiology.dinner_window),
    )


@pytest.mark.parametrize("field", [
    "occupation", "routine_preference", "consumption_preference", "risk_preference",
    "background_story", "wake_window", "tastes",
])
def test_deleted_persona_fields_are_rejected_as_input(tmp_path, field):
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", {field: "obsolete"})
    with pytest.raises(EnvironmentInputError, match=f"^{field} is not a persona field$"):
        parse_persona_file(root / "personas" / "persona_1.toml")


@pytest.mark.parametrize("values,reason", [
    ({"start_time": datetime(2026, 1, 5, 8)}, "start_time must be timezone-aware"),
    ({"stop_time": datetime(2026, 1, 6, 8)}, "stop_time must be timezone-aware"),
    ({"start_time": datetime.fromisoformat("2026-01-05T08:01:00+08:00")},
     "start_time and stop_time must fall on whole hours"),
    ({"stop_time": datetime.fromisoformat("2026-01-05T08:00:00+08:00")},
     "run time interval or timezone is invalid"),
    ({"timezone": "Invalid/WorldMock"}, "run time interval or timezone is invalid"),
    ({"start_time": datetime.fromisoformat("2026-01-05T08:00:00+00:00")},
     "run time interval or timezone is invalid"),
])
def test_invalid_run_windows_fail_before_metadata_or_assets(tmp_path, values, reason):
    root = copy_environment(tmp_path / "input")
    write_input(root, "config.toml", values)
    calls = []
    with pytest.raises(EnvironmentInputError, match=reason):
        load_environment(root, metadata_loader=lambda model: calls.append(model))
    assert calls == []
    assert set(item.name for item in root.iterdir()) == {"catalog", "config.toml", "personas"}


@pytest.mark.parametrize("field,value", [
    ("spring_festival_dates", ["2026-01-05", "2026-01-05"]),
    ("makeup_work_dates", ["20260105"]), ("overtime_opportunity_dates", ["invalid"]),
    ("sick_leave_date", "invalid"), ("personal_leave_date", "2026-02-30"),
    ("social_dinner_date", "20260105"),
])
def test_run_calendar_rejects_duplicate_or_noncanonical_dates(tmp_path, field, value):
    root = copy_environment(tmp_path / "input")
    document = tomlkit.parse((root / "config.toml").read_text(encoding="utf-8"))
    document["calendar"][field] = value
    (root / "config.toml").write_text(tomlkit.dumps(document), encoding="utf-8", newline="\n")
    with pytest.raises(EnvironmentInputError, match="Run config validation failed"):
        parse_run_config_file(root / "config.toml")


@pytest.mark.parametrize("payload", [b"\xff", b"not TOML [", b"\xef\xbb\xbfkey=1\n", b"key=1\r\n"])
@pytest.mark.parametrize("name,parser", [("persona_1.toml", parse_persona_file), ("config.toml", parse_run_config_file)])
def test_input_files_reject_noncanonical_bytes(tmp_path, payload, name, parser):
    target = tmp_path / name
    target.write_bytes(payload)
    with pytest.raises(EnvironmentInputError):
        parser(target)


@pytest.mark.parametrize("field,name", [("sociology.home_location", "公司"), ("initial_state.location", "不存在的地方")])
def test_persona_references_resolve_actual_registered_locations(tmp_path, field, name):
    from worldmock.resource_engine.registration.errors import RegistrationError

    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", {field: name})
    with pytest.raises(RegistrationError):
        load_environment(root, metadata_loader=fixture_metadata)


def test_persona_values_is_required_text_without_a_minimum_length(tmp_path):
    """psychology.adaptations.values 必填且非空白，但不设最小长度上限。"""
    root = copy_environment(tmp_path / "input")
    write_input(root, "personas/persona_1.toml", {"psychology.adaptations.values": "Too short"})
    assert parse_persona_file(root / "personas" / "persona_1.toml")[0].psychology.adaptations.values == "Too short"
    write_input(root, "personas/persona_1.toml", {"psychology.adaptations.values": ""})
    with pytest.raises(EnvironmentInputError, match=r"^psychology\.adaptations\.values: String should match pattern"):
        parse_persona_file(root / "personas" / "persona_1.toml")


def test_model_metadata_rejects_output_budget_larger_than_actual_context_window():
    from pydantic import ValidationError
    from worldmock.configuration.inputs.models import ModelMetadata

    with pytest.raises(ValidationError, match="model output limit exceeds the context window"):
        ModelMetadata(requested_model="test-model", metadata_url="https://example.invalid/models",
                      context_window=8192, max_output_tokens=8193)
