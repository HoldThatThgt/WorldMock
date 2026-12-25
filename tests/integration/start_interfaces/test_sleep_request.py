"""睡眠请求经真实请求、引擎与存储：写的分钟数、可睡的地点、关门不能开始睡、槽位规则与睡前提示。"""

from __future__ import annotations

from datetime import datetime
import json
from zoneinfo import ZoneInfo

import pytest

from tests.frozen_inputs import fixture_metadata
from tests.integration.runtime.current_contract_fixtures import ToolResponse, decide
from tests.life.conftest import (
    MAIN_TOOL,
    action_identity,
    advance_next,
    advance_until_ready,
    conclude_request,
    do_at,
    main_arguments,
    sleep,
    stage_day_plan,
    travel,
    use_app,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, events, finish_activity, observe_only
from worldmock.resource_engine.registration.errors import RegistrationError
from worldmock.resource_engine.catalog.loader import validate_catalog_files
from worldmock.configuration.inputs.environment import load_environment
from worldmock.simulation_engine.body.felt import sleep_debt_phrase
from worldmock.simulation_engine.body.sleep import (
    biological_night_onset_clock,
    in_biological_night,
    long_sleep_allowed,
    sleepiness,
)
from worldmock.simulation_engine.observation.layers.observe import ObservationBuilder
from worldmock.simulation_engine.observation.layers.projection import hour_of_day
from worldmock.state.interaction.requests import StartMainActivityRequest
from worldmock.agents.prompt.narration import render_layer_json
from worldmock.state.interaction.sleep import (
    SLEEP_MINUTES_REASON,
)


def _edit_locations(root, updates: dict[str, dict], removed: dict[str, tuple[str, ...]] | None = None):
    """改写夹具副本里给定地点行的字段并刷新清单。"""
    rows = catalog_rows(root, "location.jsonl")
    for row in rows:
        row.update(updates.get(row["location_id"], {}))
        for key in (removed or {}).get(row["location_id"], ()):
            row.pop(key, None)
    write_catalog_rows(root, "location.jsonl", rows)
    return root


def _sleep_row(observed: dict, name: str) -> dict | None:
    """工具层某个地点下的 sleep 动作行，没有时为 None。"""
    target = next(row for row in observed["tool_layer"]["targets"] if row["name"] == name)
    return next((row for row in target["actions"] if row["action"] == "sleep"), None)


def _local(engine) -> datetime:
    """当前模拟时刻在运行时区的本地时刻。"""
    return datetime.fromtimestamp(engine.context.state.current_time, ZoneInfo(engine.context.config.timezone))


def _go(engine, place: str) -> None:
    """驾车到给定地点并收尾。"""
    _, trip = act(engine, f"go-{engine.context.state.current_time}", travel(place, "驾车"))
    assert trip.status == "in_progress", trip.error_code
    finish_activity(engine, trip, f"arrive-{engine.context.state.current_time}")


def test_persona_home_must_be_marked_sleepable(tmp_path):
    """家没标 sleepable 时环境加载失败并给出规定的码、原因与详情；只做目录登记校验时不查。"""
    root = _edit_locations(copy_environment(tmp_path / "plain-home"), {}, {"home": ("sleepable",)})
    with pytest.raises(RegistrationError) as failure:
        load_environment(root, metadata_loader=fixture_metadata)
    assert failure.value.code == "HOME_NOT_SLEEPABLE" and failure.value.detail == "persona.home_location"
    assert failure.value.message == "The persona home must be marked sleepable."
    assert str(failure.value) == "HOME_NOT_SLEEPABLE: The persona home must be marked sleepable. persona.home_location"
    validate_catalog_files(root / "catalog")
    explicit = _edit_locations(copy_environment(tmp_path / "false-home"), {"home": {"sleepable": False}})
    with pytest.raises(RegistrationError, match="HOME_NOT_SLEEPABLE"):
        load_environment(explicit, metadata_loader=fixture_metadata)


def test_other_home_locations_need_not_be_sleepable(tmp_path):
    """只查人物自己的家：目录里别的 is_home 地点没标 sleepable 不报，sleepable 与 is_home 互不推导。"""
    root = _edit_locations(copy_environment(tmp_path / "second-home"), {"park": {"is_home": True}},
                           {"office": ("sleepable",)})
    inputs = load_environment(root, metadata_loader=fixture_metadata)
    locations = inputs.catalog.locations
    assert locations["park"].is_home and not locations["park"].sleepable
    assert locations["home"].sleepable and not locations["office"].sleepable
    assert inputs.home_location_ids[1] == "home"


def test_sleeping_sixty_minutes_at_the_sleepable_office(engine_factory):
    """在标了 sleepable 的办公室小憩 45 分钟：活动记在办公室，到点才醒，其间不提供决策。"""
    engine = engine_factory()
    _go(engine, "公司")
    observed, result = act(engine, "nap", sleep(45))
    assert result.status == "in_progress", result.error_code
    row = _sleep_row(observed, "公司")
    assert row["available"] is True and row["detail"] is None and row["duration"] is None
    started = engine.context.state.current_time
    activity = engine.context.state.activities[result.activity_id]
    assert activity.kind == "sleep" and activity.location_id == "office" and activity.resource_claims == {"first"}
    assert activity.planned_duration_seconds == 2700 and activity.planned_end_at == started + 2700
    assert activity.data["action"] == "sleep" and activity.data["declared_duration_seconds"] == 2700
    assert activity.data["oversleep_seconds"] == 0
    assert activity.name == f"睡觉（1月5日 {_local(engine):%H:%M} 起）"
    while engine.context.state.current_time < started + 2700:
        assert engine.scheduling_state().ready_agent_ids == ()
        advance_next(engine)
    assert engine.context.state.current_time == started + 2700
    woke = engine.context.state.activities[result.activity_id]
    assert woke.status == "completed" and woke.ended_at == started + 2700 and woke.elapsed_seconds == 2700
    assert engine.scheduling_state().ready_agent_ids == (1,)
    assert "planned_end" in engine.context.state.agents[1].pending_wake_reasons


@pytest.mark.parametrize("minutes,seconds,with_debt", [
    ("10", 600, False),
    ("45", 2700, False),
    ("０４５", 2700, False),
    ("720", 43200, True),
])
def test_minutes_from_ten_to_seven_hundred_twenty_are_accepted_as_written(engine_factory, minutes, seconds, with_debt):
    """时长范围的两端都能取到（非生物夜清醒且无跨日欠觉时 10..45，有跨日欠觉、犯困或生物夜迟滞带内开放至 720）；全角与前导零归一后受理。"""
    mutate = (lambda persona, _cfg: persona["initial_state"].__setitem__("sleep_debt_hours", 8.0)) if with_debt else None
    engine = engine_factory(mutate=mutate)
    _, result = act(engine, "sleep", sleep(minutes))
    assert result.status == "in_progress", result.error_code
    activity = engine.context.state.activities[result.activity_id]
    assert activity.planned_duration_seconds == activity.data["declared_duration_seconds"] == seconds
    assert activity.location_id == "home"
    expected = [] if minutes == str(seconds // 60) else [{"written": minutes, "as": str(seconds // 60)}]
    assert result.data.get("resolved", []) == expected


@pytest.mark.parametrize("target", ["9", "721", "0", "7.5", "470分钟", "8h"])
def test_minutes_outside_the_range_are_refused_without_clamping(engine_factory, target):
    """越界或带单位的写法：请求模型拒绝；绕过宿主时环境以 ACTION_REQUEST_INVALID 拒绝，不截到范围内。"""
    with pytest.raises(ValueError, match="whole number of minutes from 10 to 720"):
        sleep(target)
    engine = engine_factory()
    bad = StartMainActivityRequest.model_construct(action="sleep", target=target, detail=None)
    _, result = act(engine, "bad", bad, MAIN_TOOL)
    assert result.status == "rejected" and result.error_code == "ACTION_REQUEST_INVALID"
    assert not engine.context.state.activities
    assert result.data["items"] == [{
        "path": ["tool_calls", 0, "function", "arguments", "target"], "written": target,
        "error_code": "ACTION_REQUEST_INVALID", "allowed_values": [], "why": SLEEP_MINUTES_REASON,
        "expected": result.data["items"][0]["expected"], "candidates": []}]
    assert result.data["reason"] == SLEEP_MINUTES_REASON and result.data["fix"] == "Correct every reported parameter."
    assert result.data["unmet"] == []


def test_invalid_minutes_and_non_null_detail_are_both_reported(engine_factory):
    """detail 非空与 target 非法同时出现时两条都报，原因以分号相连。"""
    engine = engine_factory()
    bad = StartMainActivityRequest.model_construct(action="sleep", target="八小时", detail="家")
    _, result = act(engine, "bad", bad, MAIN_TOOL)
    assert result.error_code == "ACTION_REQUEST_INVALID"
    assert [(item["path"][-1], item["why"]) for item in result.data["items"]] == [
        ("target", SLEEP_MINUTES_REASON), ("detail", "detail must be null when action is sleep")]
    assert result.data["reason"] == f"{SLEEP_MINUTES_REASON}; detail must be null when action is sleep"


def test_sleeping_where_it_is_not_possible_points_home(engine_factory):
    """在没标 sleepable 的地点被拒绝，原因和下一步逐字相符；那里的工具层没有 sleep 行。"""
    engine = engine_factory()
    _go(engine, "五里公园")
    observed, result = act(engine, "nap", sleep(60))
    assert _sleep_row(observed, "五里公园") is None and _sleep_row(observed, "家") is None
    assert result.status == "rejected" and result.error_code == "ACTIVITY_PRECONDITION_UNMET"
    assert result.message == "Sleeping is not possible at 五里公园."
    assert result.data["next_step"] == "Go to 家." and result.data["fix"] is None
    assert result.data["unmet"] == ["sleepable_location"]
    assert result.data["items"] == [{
        "path": ["tool_calls", 0, "function", "arguments", "target"], "written": "60",
        "error_code": "ACTIVITY_PRECONDITION_UNMET", "allowed_values": [],
        "expected": "Sleeping is not possible at 五里公园.", "why": "Sleeping is not possible at 五里公园.",
        "candidates": []}]
    assert not [item for item in engine.context.state.activities.values() if item.kind == "sleep"]


def test_sleep_on_the_road_is_refused_by_the_occupied_slot(engine_factory):
    """人在路上时槽位 1 被出行占着：按同槽位占用拒绝，不是名称解析的错误。"""
    def attentive(persona, config):
        config["reconsideration_interval_seconds"] = 300

    engine = engine_factory(mutate=attentive)
    _, trip = act(engine, "go", travel("公司", "步行"))
    assert advance_until_ready(engine)
    name = engine.context.state.activities[trip.activity_id].name
    _, result = act(engine, "nap", sleep(30))
    assert result.status == "rejected" and result.error_code == "RESOURCE_CONFLICT"
    assert result.message == f"The first activity slot is occupied by {name}."
    assert result.data["next_step"] == f"Conclude {name} first." and result.data["unmet"] == ["resource_claims"]


def test_closed_location_cannot_start_sleep_but_does_not_wake_a_sleeper(engine_factory, tmp_path):
    """sleepable 但关门时不能开始睡，工具层同样标注且提示照常显示；睡着后地点到了关门时刻照常睡到计划结束。"""
    hours = {"weekly": {"mon": [["08:20", "09:00"]]}}
    root = _edit_locations(copy_environment(tmp_path / "hours"), {"office": {"opens": hours}})
    engine = engine_factory(environment_root=root)
    _go(engine, "公司")
    assert _local(engine).strftime("%H:%M") < "08:20"
    observed, closed = act(engine, "early", sleep(60))
    assert closed.status == "rejected" and closed.error_code == "LOCATION_CLOSED"
    assert closed.message == "The location is closed at the current time."
    assert closed.data["fix"] is None and closed.data["next_step"] is None and closed.data["unmet"] == []
    row = _sleep_row(observed, "公司")
    assert (row["available"], row["reason"]) == (False, "The location is closed at the current time.")
    body = engine.context.state.agents[1].body
    hour = hour_of_day(engine.context.state.current_time, engine.context.config.timezone)
    current = sleepiness(body.sleep_pressure, hour, body.chronotype_midsleep)
    allow = long_sleep_allowed(current, body.sleep_deficit_hours, body.sleep_need_hours, hour, body.chronotype_midsleep)
    in_night = in_biological_night(hour, body.sleep_need_hours, body.chronotype_midsleep)
    onset = None if allow or in_night else biological_night_onset_clock(body.sleep_need_hours, body.chronotype_midsleep)
    assert row["note"] == sleep_debt_phrase(body.sleep_deficit_hours, body.sleep_need_hours, allow, onset)
    counter = 0
    while _local(engine).strftime("%H:%M") < "08:20":
        counter += 1
        _, video = act(engine, f"wait-{counter}", use_app("Keep"))
        assert video.status == "in_progress", video.error_code
        finish_activity(engine, video, f"wait-{counter}")
    assert _local(engine).strftime("%H:%M") < "09:00"
    observed, result = act(engine, "open", sleep(45))
    assert _sleep_row(observed, "公司")["available"] is True
    assert result.status == "in_progress", result.error_code
    activity = engine.context.state.activities[result.activity_id]
    closing = int(_local(engine).replace(hour=9, minute=0, second=0).timestamp())
    assert activity.planned_end_at > closing
    while engine.context.state.current_time < activity.planned_end_at:
        assert engine.scheduling_state().ready_agent_ids == ()
        advance_next(engine)
    woke = engine.context.state.activities[result.activity_id]
    assert woke.status == "completed" and woke.ended_at == activity.planned_end_at and woke.elapsed_seconds == 2700


def test_pre_sleep_hint_follows_the_body_and_never_shows_raw_numbers(engine_factory):
    """sleep 行的 duration 为空，note 按跨日净欠觉提示：常规日内清醒期保持不欠觉与小憩上限，跨日欠觉按半小时取整且不泄原值。"""
    engine = engine_factory()
    first = observe_only(engine, "morning")
    row = _sleep_row(first, "家")
    expected_pre_night = "现在不欠觉；此刻清醒，23:00 前至多小憩 45 分钟（到 23:00 或困意升至有点乏后可长睡）"
    assert row == {"action": "sleep", "detail": None, "available": True, "reason": None, "price": None,
                   "duration": None, "quantity": None, "note": expected_pre_night}
    _, work = act(engine, "chat", do_at("家", "测试闲聊"))
    finish_activity(engine, work, "chat")
    for index in range(6):
        _, rest = act(engine, f"rest-{index}", do_at("家", "测试休息"))
        assert rest.status == "in_progress", rest.error_code
        finish_activity(engine, rest, f"rest-{index}")
    later = engine.observations.build_wakeup_observation(engine.context.state.agents[1])[0]
    body = engine.context.state.agents[1].body
    assert 0.25 < body.sleep_deficit_hours < body.sleep_need_hours
    assert _sleep_row(later, "家")["note"] == expected_pre_night

    debt_engine = engine_factory(mutate=lambda persona, _cfg: persona["initial_state"].__setitem__("sleep_debt_hours", 7.5))
    for index in range(6):
        _, rest = act(debt_engine, f"debt-rest-{index}", do_at("家", "测试休息"))
        finish_activity(debt_engine, rest, f"debt-rest-{index}")
    debt_obs = debt_engine.observations.build_wakeup_observation(debt_engine.context.state.agents[1])[0]
    debt_body = debt_engine.context.state.agents[1].body
    hour = hour_of_day(debt_engine.context.state.current_time, debt_engine.context.config.timezone)
    current = sleepiness(debt_body.sleep_pressure, hour, debt_body.chronotype_midsleep)
    debt_allow = long_sleep_allowed(
        current, debt_body.sleep_deficit_hours, debt_body.sleep_need_hours, hour, debt_body.chronotype_midsleep,
    )
    note = _sleep_row(debt_obs, "家")["note"]
    assert debt_body.sleep_deficit_hours - debt_body.sleep_need_hours >= 0.25
    assert note == sleep_debt_phrase(debt_body.sleep_deficit_hours, debt_body.sleep_need_hours, debt_allow)
    assert "除日常睡眠外" in note
    rendered = render_layer_json(debt_obs["tool_layer"])
    assert "sleep_deficit" not in rendered and str(debt_body.sleep_deficit_hours) not in rendered
    assert "sleep_pressure" not in rendered


def test_uid25_early_evening_awake_blocks_long_sleep_allows_nap_and_unlocks_at_tired_or_debt(engine_factory):
    """Issue #25 & #26：晚睡型 uid_25（midsleep=5.2, need=7.5，生物夜窗 [00:12, 08:57]）在 20:00 与 22:30 禁睡维持带均拒绝超 45 分钟长睡、放行 45 分钟小憩；小憩后跨入 00:12+ 生物夜迟滞维持带即可正常长睡，不再锁死成 2 小时碎片。"""
    def uid25_at(start_iso: str, debt_hours: float = 0.0):
        def mutate(persona, config):
            persona["physiology"]["chronotype_midsleep"] = 5.2
            persona["physiology"]["sleep_need_hours"] = 7.5
            persona["initial_state"]["sleep_debt_hours"] = debt_hours
            config["start_time"] = datetime.fromisoformat(start_iso)
            config["stop_time"] = datetime.fromisoformat("2025-04-09T12:00:00+08:00")
        return mutate

    # 1. 20:00 非生物夜清醒且无跨日欠觉：sleep 行仍可用并披露 00:12 开窗钟点；540/120/46 分钟被拒，45 分钟受理。
    early = engine_factory(mutate=uid25_at("2025-04-08T20:00:00+08:00", 0.0))
    early_obs = observe_only(early, "early-check")
    assert early_obs["environment_layer"]["body"]["sleepiness"] == "清醒"
    expected_uid25_note = "现在不欠觉；此刻清醒，00:12 前至多小憩 45 分钟（到 00:12 或困意升至有点乏后可长睡）"
    row = _sleep_row(early_obs, "家")
    assert row["available"] is True and row["note"] == expected_uid25_note
    for too_long in (540, 120, 46):
        _, refused = act(early, f"refuse-{too_long}", sleep(too_long))
        assert refused.status == "rejected" and refused.error_code == "ACTIVITY_PRECONDITION_UNMET"
        assert refused.data["unmet"] == ["sleepiness"]
        assert "00:12" in refused.message and "00:12" in (refused.data["next_step"] or "")
        assert "45" in refused.message and "45" in (refused.data["next_step"] or "")
    _, nap = act(early, "short-nap", sleep(45))
    assert nap.status == "in_progress", nap.error_code
    finish_activity(early, nap, "short-nap")
    # 推进至 22:30（仍在 uid_25 禁睡维持带，尚未到 00:12 生物夜起点）：480 分钟长睡必须继续被拒。
    for index in range(7):
        _, rest = act(early, f"evening-rest-{index}", do_at("家", "测试休息"))
        finish_activity(early, rest, f"evening-rest-{index}")
    assert "22:15" <= _local(early).strftime("%H:%M") <= "22:45"
    late_eve_obs = observe_only(early, "late-eve-check")
    assert _sleep_row(late_eve_obs, "家")["note"] == expected_uid25_note
    _, refused_2230 = act(early, "refuse-2230", sleep(480))
    assert refused_2230.status == "rejected" and refused_2230.error_code == "ACTIVITY_PRECONDITION_UNMET"
    assert "opens at 00:12" in refused_2230.message
    # 继续推进跨过 00:12（进入生物夜 [00:12, 08:57]）：尽管此前小憩拉低压力且仍清醒，迟滞维持带放行 480 分钟长睡，
    # 且工具层差量自动发出 group_deltas.updated。
    stage_day_plan(early, submitted=True)
    for index in range(7):
        _, rest = act(early, f"midnight-rest-{index}", do_at("家", "测试休息"))
        finish_activity(early, rest, f"midnight-rest-{index}")
    assert _local(early).strftime("%H:%M") >= "00:12"
    night_obs = observe_only(early, "night-check")
    assert _sleep_row(night_obs, "家")["note"] == "现在不欠觉"
    tool_delta = ObservationBuilder.layer_changes(late_eve_obs, night_obs)["工具层"]
    assert any(item["name"] == "家" for item in tool_delta["group_deltas"]["updated"])
    _, night_after_nap = act(early, "night-after-nap", sleep(480))
    assert night_after_nap.status == "in_progress", night_after_nap.error_code

    # 2. 01:00 生物夜核心时段：note 为「现在不欠觉」，放开 420 分钟夜间长睡。
    tired = engine_factory(mutate=uid25_at("2025-04-09T01:00:00+08:00", 0.0))
    tired_obs = observe_only(tired, "tired-check")
    assert _sleep_row(tired_obs, "家")["note"] == "现在不欠觉"
    _, night = act(tired, "night-sleep", sleep(420))
    assert night.status == "in_progress", night.error_code

    # 3. 20:00 清醒但存在 0.5h 跨日净欠觉（sleep_debt_hours=8.0）：提示补觉并放开 420 分钟长睡。
    indebted = engine_factory(mutate=uid25_at("2025-04-08T20:00:00+08:00", 8.0))
    indebted_obs = observe_only(indebted, "debt-check")
    assert indebted_obs["environment_layer"]["body"]["sleepiness"] == "清醒"
    assert _sleep_row(indebted_obs, "家")["note"] == "除日常睡眠外，多睡约半小时可补齐往日欠的觉"
    _, catchup = act(indebted, "catchup-sleep", sleep(420))
    assert catchup.status == "in_progress", catchup.error_code


def test_uid06_pre_night_vs_post_nap_inside_biological_night_wording_and_refusal(engine_factory):
    """Issue #27：晚睡型 uid_06（midsleep=5.5, need=7.0，生物夜 [00:45, 09:00]）在 23:00 披露 00:45 窗口起点，
    在 01:00 生物夜内因刚睡醒无睡意（sleepiness < 0.15）改走刚睡过文案与拒绝原因，不再把已过去的 00:45 写成未来时间。"""
    from worldmock.recording_engine.events.models import EventDraft

    def uid06_at(start_iso: str):
        def mutate(persona, config):
            persona["physiology"]["chronotype_midsleep"] = 5.5
            persona["physiology"]["sleep_need_hours"] = 7.0
            persona["initial_state"]["sleep_debt_hours"] = 0.0
            config["start_time"] = datetime.fromisoformat(start_iso)
            config["stop_time"] = datetime.fromisoformat("2025-04-09T12:00:00+08:00")
        return mutate

    pre_night = engine_factory(mutate=uid06_at("2025-04-08T23:00:00+08:00"))
    pre_obs = observe_only(pre_night, "uid06-2300")
    assert _sleep_row(pre_obs, "家")["note"] == (
        "现在不欠觉；此刻清醒，00:45 前至多小憩 45 分钟（到 00:45 或困意升至有点乏后可长睡）"
    )
    _, pre_ref = act(pre_night, "uid06-ref-2300", sleep(420))
    assert pre_ref.status == "rejected" and pre_ref.error_code == "ACTIVITY_PRECONDITION_UNMET"
    assert "opens at 00:45" in pre_ref.message and "until 00:45" in (pre_ref.data["next_step"] or "")

    # 已进入生物夜（01:00）但刚睡醒毫无睡意（sleep_pressure 压至醒来阈值附近，sleepiness < 0.15）。
    inside = engine_factory(mutate=uid06_at("2025-04-09T01:00:00+08:00"))
    staged = inside.context.state.model_copy(deep=True)
    agent = staged.agents[1]
    staged.agents[1] = agent.model_copy(
        update={"body": agent.body.model_copy(update={"sleep_pressure": 0.08, "sleep_deficit_hours": 0.0})},
    )
    staged.version += 1
    inside.context.store.commit(
        inside.context.state.model_dump(mode="json"),
        staged.model_dump(mode="json"),
        [EventDraft(event_type="environment_event", occurred_at=staged.current_time,
                    visibility="system", data={"kind": "test_world_staged"})],
    )
    inside.context.state = staged
    inside_obs = observe_only(inside, "uid06-0100")
    note_0100 = _sleep_row(inside_obs, "家")["note"]
    assert note_0100 == "现在不欠觉；刚睡过此刻毫无睡意，至多小憩 45 分钟（稍作活动恢复睡意后可长睡）"
    assert "00:45" not in note_0100
    _, inside_ref = act(inside, "uid06-ref-0100", sleep(420))
    assert inside_ref.status == "rejected" and inside_ref.error_code == "ACTIVITY_PRECONDITION_UNMET"
    assert "recently slept and are already near wakefulness" in inside_ref.message
    assert "00:45" not in inside_ref.message and "00:45" not in (inside_ref.data["next_step"] or "")
    assert "rebuild sleepiness" in (inside_ref.data["next_step"] or "")


def test_sleep_requires_slot_two_and_leaves_the_world_unchanged_when_refused(engine_factory):
    """槽位 2 有活动时睡眠被拒，世界与事件里没有任何睡眠活动；收尾后才能睡。"""
    engine = engine_factory()
    _, video = act(engine, "video", use_app("哔哩哔哩"))
    assert advance_until_ready(engine)
    before = {key: (item.status, item.planned_end_at) for key, item in engine.context.state.activities.items()}
    _, refused = act(engine, "sleepy", sleep(45))
    assert refused.status == "rejected" and refused.message == "Sleep requires the second activity slot to be empty."
    after = {key: (item.status, item.planned_end_at) for key, item in engine.context.state.activities.items()}
    assert after == before and all(item.kind != "sleep" for item in engine.context.state.activities.values())
    accepted = [row for row in events(engine, "action_accepted") if row.action_id == action_identity("sleepy")]
    assert accepted == []
    current = engine.context.state.activities[video.activity_id]
    if current.status == "active":
        act(engine, "stop", conclude_request(current.name), "conclude_activity")
    else:
        finish_activity(engine, video, "video")
    _, result = act(engine, "sleep", sleep(45))
    assert result.status == "in_progress", result.error_code


@pytest.mark.asyncio
async def test_host_corrects_a_malformed_sleep_request_with_the_environment_items_and_no_round(engine_factory):
    """宿主与环境对同一份坏睡眠请求（分钟数带单位、detail 非空）给出相同的两条明细；宿主在本次决策内纠错，
    不登记世界请求、不计同刻轮数，改正后只登记那一条合法请求。"""
    bad = {"action": "sleep", "target": "8h", "detail": "家"}
    engine = engine_factory()
    stage_day_plan(engine, submitted=True)
    _, requests, _, results = await decide(engine, "nap", [
        ToolResponse(MAIN_TOOL, bad), ToolResponse(MAIN_TOOL, main_arguments("sleep", "45"), "call-valid")])
    message = requests[1]["messages"][-1]
    assert message["role"] == "tool"
    feedback = json.loads(message["content"])
    whys = [SLEEP_MINUTES_REASON, "detail must be null when action is sleep"]
    assert feedback["error_code"] == "ARGUMENTS_INVALID" and feedback["reason"] == "; ".join(whys)
    assert feedback["fix"] == "Correct every reported parameter." and feedback["unmet"] == []
    assert [(item["path"], item["written"], item["why"], item["allowed_values"], item["candidates"])
            for item in feedback["items"]] == [
        (["tool_calls", 0, "function", "arguments", "target"], "8h", whys[0], [], []),
        (["tool_calls", 0, "function", "arguments", "detail"], "家", whys[1], [], [])]
    assert results[0].status == "in_progress", results[0].error_code
    registered = [row.data["request"] for row in events(engine, "action_requested")]
    assert registered == [main_arguments("sleep", "45")] and not events(engine, "action_rejected")
    bypass = engine_factory()
    _, refused = act(bypass, "bypass", StartMainActivityRequest.model_construct(**bad), MAIN_TOOL)
    assert refused.status == "rejected" and refused.error_code == "ACTION_REQUEST_INVALID"
    assert refused.data["reason"] == feedback["reason"] and refused.data["fix"] == feedback["fix"]
    shared = ("path", "written", "why", "expected", "allowed_values", "candidates")
    assert [{key: item[key] for key in shared} for item in refused.data["items"]] == [
        {key: item[key] for key in shared} for item in feedback["items"]]
    assert ({item["error_code"] for item in feedback["items"]}, {item["error_code"] for item in refused.data["items"]}) == (
        {"ARGUMENTS_INVALID"}, {"ACTION_REQUEST_INVALID"})
