"""内容 app 已审队列顺播、随时可暂停的判定、「结束使用」的唯一判定与进度快照的形状，直接调用生产函数。"""

from __future__ import annotations

import pytest

from tests.life.environment_inputs import bilibili_series_rows, second_series_environment, set_content
from tests.life.prerequisite_inputs import add_rows
from tests.unit.life.test_environment_content import world_at
from tests.unit.test_environment_engine_admission import occupied, running
from worldmock.simulation_engine.activities.content import content_select
from worldmock.simulation_engine.activities.content.interact import InteractivityRuntime, _content_data
from worldmock.simulation_engine.activities.lifecycle import activity_control
from worldmock.simulation_engine.activities.lifecycle.activities import (
    ActivityOrigin,
    ActivityStartParams,
    start_activity,
)
from worldmock.simulation_engine.evidence.activity import OUTCOME_APP_USE_ENDED, app_use_ended, conclusion_outcome
from worldmock.simulation_engine.observation.wording.activity_titles import (
    TitleIndex,
    activity_snapshot,
    progress_snapshot,
)
from worldmock.state.world.agent import AppPush, ContentProgress
from worldmock.state.world.kinds import ActivityKind, ActivityStatus


@pytest.fixture(scope="module")
def catalogs(tmp_path_factory):
    """带扩展哔哩哔哩系列内容的测试目录副本。"""
    root = second_series_environment(tmp_path_factory.mktemp("plain") / "environment")
    add_rows(root, "content-catalog.jsonl", "content_id", *bilibili_series_rows("c-doc", "测试纪录片", "low"))
    set_content(root, "c-doc-2", pushable=False)
    return root


def test_approved_queue_continuation_and_autoplay_disabled_stop(catalogs):
    """已审短队列按序消费并跳过被推送/暂停活动预留的内容，不盲抽新内容；autoplay_enabled=False 时播完即停。"""
    assert not hasattr(content_select, "autoplay_content")
    assert not hasattr(content_select, "select_content")
    context, state = world_at(catalogs)
    first = context.catalog.contents["c-image"]
    state.sessions["stay"].app_pushes["bilibili"] = AppPush(
        push_id="push-res", content_id="c-article", issued_at=state.current_time, status="pending",
    )
    data = {**_content_data(first, "bilibili", 0, None), "accepted_event_id": "evt-1"}
    _, activity = start_activity(
        state.agents[1], ActivityStartParams("interact", first.duration_seconds, data=data),
        state.current_time, ActivityOrigin("action", "wakeup", "event"), context.bodies[1],
    )
    done = activity.model_copy(update={
        "media_position_seconds": float(first.duration_seconds),
        "elapsed_seconds": first.duration_seconds,
        "last_settled_at": state.current_time + first.duration_seconds,
        "ended_at": state.current_time + first.duration_seconds,
        "status": ActivityStatus.COMPLETED,
        "approved_queue": ("c-article", "c-long"),
        "autoplay_enabled": True,
    })
    staged = state.model_copy(update={
        "current_time": done.ended_at,
        "activities": {done.activity_id: done},
    })
    changed, evidence = InteractivityRuntime(context).advance(staged, done, staged.current_time)
    assert evidence["completed"] is True
    continued = changed.activities[done.activity_id]
    assert continued.status == ActivityStatus.ACTIVE
    assert continued.data["content_id"] == "c-long"
    assert continued.data["draw_index"] == 1
    assert continued.approved_queue == ()
    assert changed.random_state == staged.random_state

    # autoplay_enabled=False 时播完首条直接 COMPLETED 停止
    single_done = done.model_copy(update={"approved_queue": (), "autoplay_enabled": False})
    staged_single = state.model_copy(update={
        "current_time": single_done.ended_at,
        "activities": {single_done.activity_id: single_done},
    })
    stopped, _ = InteractivityRuntime(context).advance(staged_single, single_done, staged_single.current_time)
    assert stopped.activities[single_done.activity_id].status == ActivityStatus.COMPLETED
    assert stopped.activities[single_done.activity_id].data["content_id"] == "c-image"


def _app_use(seconds: int, *, app: bool):
    """一项进行中的 interact，离计划结束还有给定秒数；app 为真是一次 app 使用，否则是在地点做的事。"""
    activity = running("interact", ActivityKind.INTERACT, "second" if app else "first", presence=not app)
    return activity.model_copy(update={"planned_end_at": 100 + seconds, "planned_duration_seconds": seconds})


@pytest.mark.parametrize("seconds", [1, 60, 179, 180])
def test_an_app_use_is_pausable_however_little_is_left(seconds):
    """一次 app 使用离这一条结束剩 1、60、179、180 秒都可以暂停；在地点做的事只有剩 180 秒那一档可以。"""
    app_use, location = _app_use(seconds, app=True), _app_use(seconds, app=False)
    assert activity_control.pausable(occupied(app_use), app_use) is True
    assert activity_control.pausable(occupied(location), location) is (seconds >= 180)


@pytest.mark.parametrize("status", [ActivityStatus.PAUSED, ActivityStatus.COMPLETED, ActivityStatus.CANCELLED,
                                    ActivityStatus.FAILED, ActivityStatus.TRUNCATED])
def test_a_paused_or_ended_app_use_is_never_pausable(status):
    """「随时可以暂停」只对进行中的 app 使用成立：暂停中或已结束（完成、收尾、失败、截断）的 app 使用离计划结束还剩
    900 秒也不可暂停。"""
    app_use = _app_use(900, app=True).model_copy(update={"status": status})
    assert activity_control.pausable(occupied(app_use), app_use) is False


#: 「收尾的说法」一表：（状态，是不是 app 使用）→（settled 句的终局，收尾结果的 outcome；截断不收尾为 None）。
_ENDINGS = {
    (ActivityStatus.CANCELLED, True): ("结束使用", "结束使用"),
    (ActivityStatus.COMPLETED, True): ("按计划结束", "完成"),
    (ActivityStatus.TRUNCATED, True): ("提前结束", None),
    (ActivityStatus.FAILED, True): ("失败", "失败"),
    (ActivityStatus.CANCELLED, False): ("提前结束", "提前结束"),
    (ActivityStatus.COMPLETED, False): ("按计划结束", "完成"),
    (ActivityStatus.TRUNCATED, False): ("提前结束", None),
    (ActivityStatus.FAILED, False): ("失败", "失败"),
}


@pytest.mark.parametrize("status,app", list(_ENDINGS))
def test_one_predicate_words_the_ending_and_the_outcome(status, app):
    """settled 句的终局与收尾结果的 outcome 逐格照「收尾的说法」一表；app_use_ended 只对被收尾的 app 使用为真。"""
    boundary = {ActivityStatus.COMPLETED: "planned_end", ActivityStatus.CANCELLED: "cancelled"}.get(status, status.value)
    activity = _app_use(900, app=app).model_copy(update={"status": status, "ended_at": 400, "boundary_type": boundary})
    phrase, outcome = _ENDINGS[(status, app)]
    assert activity_control.ending_phrase(activity) == phrase
    if outcome is not None:
        assert conclusion_outcome(activity, "活动") == {"activity": "活动", "outcome": outcome}
    assert app_use_ended(activity) is (status == ActivityStatus.CANCELLED and app)
    assert OUTCOME_APP_USE_ENDED == "结束使用"


def test_progress_snapshot_counts_played_items_only_for_interactions():
    """进度快照：interact 活动（app 使用与在地点做的事都是）不带 played、带条数 played_count，其余与 activity_snapshot
    相同；出行活动与它完全相同。"""
    index = TitleIndex(contents={"c-run": "测试慢跑", "c-rest": "测试休息"})
    played = [{"content_id": "c-run", "from_position": 0.0, "to_position": 1200},
              {"content_id": "c-run", "from_position": 0.0, "to_position": 1200}]
    activity = _app_use(900, app=True)
    activity = activity.model_copy(update={"data": {**activity.data, "content_id": "c-run", "played": played}})
    full, counted = activity_snapshot(activity, index), progress_snapshot(activity, index)
    assert "played" not in counted["data"] and counted["data"]["played_count"] == 2
    assert {key: value for key, value in counted["data"].items() if key != "played_count"} == {
        key: value for key, value in full["data"].items() if key != "played"}
    assert {key: value for key, value in counted.items() if key != "data"} == {
        key: value for key, value in full.items() if key != "data"}
    unit = _app_use(900, app=False)
    rested = [{"content_id": "c-rest", "from_position": 0.0, "to_position": 900} for _ in range(2)]
    unit = unit.model_copy(update={"data": {**unit.data, "content_id": "c-rest", "played": rested}})
    counted = progress_snapshot(unit, index)
    assert "played" not in counted["data"] and counted["data"]["played_count"] == 2
    assert {key: value for key, value in counted["data"].items() if key != "played_count"} == {
        key: value for key, value in activity_snapshot(unit, index)["data"].items() if key != "played"}
    trip = running("travel", ActivityKind.TRAVEL, "first")
    assert progress_snapshot(trip, index) == activity_snapshot(trip, index)


@pytest.mark.parametrize("status", [ActivityStatus.ACTIVE, ActivityStatus.PAUSED, ActivityStatus.CANCELLED,
                                    ActivityStatus.TRUNCATED, ActivityStatus.COMPLETED])
def test_app_use_progress_counts_the_item_in_hand_unless_the_use_completed(status):
    """放完两条、已用 10 分钟的一次 app 使用：进行中、暂停中、被收尾结束、被截断都还有一条正放着或停在半截，写「放到第 3 条」；
    放完一条后没有能接的而停下（completed）的写「放到第 2 条」。同样状态的地点单元照旧写已做时长，进行或暂停中另写剩余。"""
    played = [{"content_id": "c-run", "from_position": 0.0, "to_position": 1200},
              {"content_id": "c-long", "from_position": 0.0, "to_position": 1800}]
    app_use, location = (_app_use(900, app=app).model_copy(update={"status": status, "elapsed_seconds": 600})
                         for app in (True, False))
    app_use = app_use.model_copy(update={"data": {**app_use.data, "played": played}})
    count = 2 if status == ActivityStatus.COMPLETED else 3
    assert activity_control.objective_progress(app_use) == f"已用约 10 分钟，放到第 {count} 条"
    remaining = "，还剩约 5 分钟" if status in {ActivityStatus.ACTIVE, ActivityStatus.PAUSED} else ""
    assert activity_control.objective_progress(location) == f"已做约 10 分钟{remaining}"
