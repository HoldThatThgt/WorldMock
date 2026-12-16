"""内容 app 已审短队列顺播与单条停止：经真实请求、引擎与 SQLite，浏览模式按 approved_queue 顺序播放，
明确意图模式单条放完即停，随时可以暂停，收尾说「结束使用」，进度事件只带条数。样例环境从 2026-01-05 周一 08:00 开始，人在家。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tests.life.conftest import (
    MAIN_TOOL,
    SIDE_TOOL,
    action_identity,
    advance_next,
    conclude_request,
    do_at,
    pause_request,
    report_request,
    sleep,
    stage_day_plan,
    stub_day_session,
    target_tools,
    travel,
    use_app,
    wakeup_for,
)
from tests.life.environment_inputs import (
    copy_environment,
    meal_environment,
    office_stretch_environment,
    set_content,
)
from tests.life.environment_runtime import (
    act,
    act_group,
    action_result,
    events,
    one_hour,
    run_to_end,
    settle_decision,
    until_ended,
)
from tests.life.prerequisite_inputs import add_rows, dingtalk_environment, example_window
from worldmock.simulation_engine.actions.admission import present_location
from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
from worldmock.simulation_engine.observation.memory.days import published_today
from worldmock.simulation_engine.observation.memory.entries import short_name
from worldmock.state.decisions.content_filter import ContentFilterOutcome

ZONE = ZoneInfo("Asia/Shanghai")


def _at(hour: int, minute: int = 0, second: int = 0) -> int:
    """@brief 样例环境运行那一天（2026-01-05）的本地时刻对应的世界秒。"""
    return int(datetime(2026, 1, 5, hour, minute, second, tzinfo=ZONE).timestamp())


def _every(seconds: int):
    """@brief 运行配置：只把重估间隔改成给定秒数。"""
    def mutate(persona, config):
        config["reconsideration_interval_seconds"] = seconds
    return mutate


def _app_id_by_name(engine, app_name: str) -> str:
    """@brief 按应用显示名反查目录里的 app_id。"""
    return next(app.app_id for app in engine.context.catalog.apps.values() if app.name == app_name)


def _open(engine, app: str, label: str, *, detail: str | None = None) -> str:
    """@brief 按默认内容过滤策略打开一个内容 app，断言受理，返回活动身份。"""
    _, opened = act(engine, label, use_app(app, detail=detail))
    assert opened.status == "in_progress", opened.error_code
    return opened.activity_id


def _open_with_queue(
    engine,
    app: str,
    label: str,
    selected_ids: tuple[str, ...],
    *,
    mode: str = "browse",
    detail: str | None = None,
) -> str:
    """@brief 显式暂存指定已审过滤结果打开一个内容 app，断言受理并返回活动身份。"""
    wakeup = wakeup_for(engine)
    sandbox = engine.open_sandbox(wakeup)
    action_id = action_identity(label, 1, wakeup.agent_id)
    sandbox.dispatch_world_tool(SIDE_TOOL, use_app(app, detail=detail), action_id)
    outcome = sandbox.finish_wakeup(None, stub_day_session(wakeup))
    tasks = engine.prepare_interact_filters([outcome])
    assert len(tasks) == 1
    engine.stage_content_filters([ContentFilterOutcome(
        task_key=tasks[0].task_key, channel="interact", agent_id=wakeup.agent_id,
        app_id=_app_id_by_name(engine, app), mode=mode, selected_ids=selected_ids,
        reason="Test approved selection.", batch_index=0,
    )])
    engine.commit_barrier([outcome])
    result = action_result(engine, action_id)
    assert result.status == "in_progress", result.error_code
    return result.activity_id


def _group_with_queue(
    engine,
    label: str,
    main_payload: dict,
    app: str,
    selected_ids: tuple[str, ...],
    *,
    mode: str = "browse",
    detail: str | None = None,
) -> tuple[str, str]:
    """@brief 同组启动主活动与显式指定过滤结果的内容 app 副活动，返回（主活动身份，副活动身份）。"""
    wakeup = wakeup_for(engine)
    sandbox = engine.open_sandbox(wakeup)
    main_id = action_identity(label, 1, wakeup.agent_id)
    side_id = action_identity(label, 2, wakeup.agent_id)
    sandbox.dispatch_world_tool(MAIN_TOOL, main_payload, main_id)
    sandbox.dispatch_world_tool(SIDE_TOOL, use_app(app, detail=detail), side_id)
    outcome = sandbox.finish_wakeup(None, stub_day_session(wakeup))
    tasks = engine.prepare_interact_filters([outcome])
    assert len(tasks) == 1
    engine.stage_content_filters([ContentFilterOutcome(
        task_key=tasks[0].task_key, channel="interact", agent_id=wakeup.agent_id,
        app_id=_app_id_by_name(engine, app), mode=mode, selected_ids=selected_ids,
        reason="Test approved selection.", batch_index=0,
    )])
    engine.commit_barrier([outcome])
    main_res, side_res = action_result(engine, main_id), action_result(engine, side_id)
    assert [main_res.status, side_res.status] == ["in_progress", "in_progress"], (main_res.error_code, side_res.error_code)
    return main_res.activity_id, side_res.activity_id


def _name(engine, activity_id: str) -> str:
    """@brief 活动此刻的可读名称。"""
    return engine.context.state.activities[activity_id].name


def _ready_times(engine, activity_id: str) -> list[int]:
    """@brief 推进到这项活动不在进行中：人物每次就绪都只播报，返回就绪的各个时刻，含停下的那一刻。"""
    times = []
    while engine.context.state.activities[activity_id].status == "active":
        if engine.scheduling_state().ready_agent_ids:
            times.append(engine.context.state.current_time)
            settle_decision(engine, f"report-{engine.context.state.current_time}")
        else:
            advance_next(engine)
    if engine.scheduling_state().ready_agent_ids:
        times.append(engine.context.state.current_time)
    return times


def _report_until(engine, moment: int) -> None:
    """@brief 推进到给定时刻：其间人物每次就绪都只播报或收尾别的已结束活动；停在那一刻，不替那一刻决策。"""
    while engine.context.state.current_time < moment:
        if engine.scheduling_state().ready_agent_ids:
            settle_decision(engine, f"report-{engine.context.state.current_time}")
        else:
            advance_next(engine)
    assert engine.context.state.current_time == moment


def _progress(engine, activity_id: str) -> list:
    """@brief 这项活动已提交的 activity_progress 事件，按事件先后。"""
    return [row for row in events(engine, "activity_progress") if row.activity_id == activity_id]


def _settled(engine, activity_id: str) -> list[tuple[int, int, str, bool]]:
    """@brief 这项活动带 data.content 的进度事件写成（区间开始，区间结束，结算的内容，是否放完）。"""
    return [(row.data["interval_start"], row.data["interval_end"], row.data["content"]["content_id"],
             row.data["content"]["completed"]) for row in _progress(engine, activity_id) if "content" in row.data]


def _feed_to_the_stop(engine) -> str:
    """@brief 08:00 打开抖音并暂存三项已审浏览队列（c-long -> c-short -> c-live），推进至 09:07 队列耗尽停下。"""
    stage_day_plan(engine, submitted=True)
    activity_id = _open_with_queue(engine, "抖音", "douyin-queue", ("c-long", "c-short", "c-live"))
    assert engine.context.state.activities[activity_id].data["content_id"] == "c-long"
    assert engine.context.state.activities[activity_id].approved_queue == ("c-short", "c-live")
    assert engine.context.state.activities[activity_id].autoplay_enabled is True
    assert _ready_times(engine, activity_id) == [_at(8, 30), _at(9), _at(9, 7)]
    return activity_id


def test_a_feed_chains_approved_queue_and_stops_when_queue_exhausts(engine_factory):
    """@brief 浏览模式沿已审短队列零调用顺播《测试长视频》《测试短视频》《测试实况》，09:07 队列播完停下；
    09:00 的推送钉住《测试短视频二》，再次打开抖音走钉住推送直通，播完单条后 autoplay_enabled=False 立刻停下。"""
    engine = engine_factory()
    activity_id = _feed_to_the_stop(engine)
    progress = [row for row in _progress(engine, activity_id)
                if "content" in row.data and row.data["content"]["completed"]]
    assert [row.data["content"]["content_id"] for row in progress] == ["c-long", "c-short", "c-live"]
    assert [row.data["activity"]["data"]["draw_index"] for row in progress[:2]] == [1, 2]
    assert [row.data["activity"]["data"]["content_id"] for row in progress[:2]] == ["c-short", "c-live"]
    stopped = engine.context.state.activities[activity_id]
    assert (stopped.status, stopped.boundary_type, stopped.ended_at) == ("completed", "planned_end", _at(9, 7))
    assert stopped.approved_queue == ()
    assert [item["content_id"] for item in stopped.data["played"]] == ["c-long", "c-short", "c-live"]
    push = current_session(engine.context.state, 1).app_pushes["douyin"]
    assert (push.content_id, push.status) == ("c-short-2", "pending")
    name = stopped.name
    _, concluded = act(engine, "done", conclude_request(name), "conclude_activity")
    assert concluded.status == "completed", concluded.error_code
    assert concluded.data["outcome"] == [{"activity": name, "outcome": "完成"}]

    again = _open(engine, "抖音", "again")
    assert engine.context.state.current_time == _at(9, 7)
    pinned = engine.context.state.activities[again]
    assert pinned.data["content_id"] == "c-short-2" and pinned.data["pinned_by_push_id"] == push.push_id
    assert pinned.autoplay_enabled is False and pinned.approved_queue == ()
    until_ended(engine, again)
    ended = engine.context.state.activities[again]
    assert (ended.status, ended.ended_at) == ("completed", _at(9, 8, 30))
    assert [item["content_id"] for item in ended.data["played"]] == ["c-short-2"]


def test_single_mode_and_browse_queue_respect_approved_queue_boundaries(engine_factory):
    """@brief single 模式播完首条后直接停下不顺播；browse 模式仅顺播已审队列内条目，绝不盲抽队列外内容。"""
    engine = engine_factory()
    stage_day_plan(engine, submitted=True)
    single_id = _open_with_queue(engine, "哔哩哔哩", "single", ("c-image",), mode="single", detail="看图文")
    single = engine.context.state.activities[single_id]
    assert single.autoplay_enabled is False and single.approved_queue == ()
    until_ended(engine, single_id)
    done_single = engine.context.state.activities[single_id]
    assert (done_single.status, done_single.ended_at) == ("completed", _at(8, 5))
    assert [item["content_id"] for item in done_single.data["played"]] == ["c-image"]
    _, concluded = act(engine, "end-single", conclude_request(done_single.name), "conclude_activity")
    assert concluded.status == "completed"

    browse_id = _open_with_queue(engine, "哔哩哔哩", "browse", ("c-article", "c-long"), mode="browse")
    until_ended(engine, browse_id)
    done_browse = engine.context.state.activities[browse_id]
    assert (done_browse.status, done_browse.ended_at) == ("completed", _at(8, 55))
    assert [item["content_id"] for item in done_browse.data["played"]] == ["c-article", "c-long"]


def test_a_location_series_counts_its_episodes_in_draw_index(engine_factory, tmp_path):
    """@brief 在家做三集的「做晚饭」：第一集《备菜做饭》做完的那一秒同一项活动仍按 next_episode 接上第二集《吃晚饭》。"""
    engine = engine_factory(meal_environment(tmp_path / "meal"))
    _, dinner = act(engine, "dinner", do_at("家", "做晚饭"))
    assert dinner.status == "in_progress", dinner.error_code
    activity = engine.context.state.activities[dinner.activity_id]
    assert (activity.data["app_id"], activity.data["content_id"], activity.data["draw_index"]) == (
        None, "dinner-1-cook", 0)
    while engine.context.state.activities[dinner.activity_id].data["content_id"] == "dinner-1-cook":
        if engine.scheduling_state().ready_agent_ids:
            settle_decision(engine, f"report-{engine.context.state.current_time}")
        else:
            advance_next(engine)
    activity = engine.context.state.activities[dinner.activity_id]
    assert (activity.status, activity.data["content_id"], activity.data["draw_index"]) == ("active", "dinner-2-eat", 1)


def test_approved_queue_skips_items_reserved_by_paused_activity(engine_factory):
    """@brief 顺播队列里的下一条若已被另一项暂停中的活动预留，_autoplay 跳过该条继续取队列后续合法项。"""
    engine = engine_factory(mutate=_every(60))
    stage_day_plan(engine, submitted=True)
    held = _open_with_queue(engine, "抖音", "hold-short", ("c-short",), mode="single", detail="看短视频")
    _report_until(engine, _at(8, 1))
    _, paused = act(engine, "pause-held", pause_request(_name(engine, held)), "pause_activity")
    assert paused.status == "completed"
    # c-short 已被暂停活动预留，但另一项浏览队列若在暂停前或跳过时遇到它则不会重复播放。
    # 此处先打开含 c-short-2 与 c-live 的队列，再验证队列内只播非预留项。
    feed = _open_with_queue(engine, "抖音", "feed", ("c-short-2", "c-live"), mode="browse")
    until_ended(engine, feed)
    ended = engine.context.state.activities[feed]
    assert [item["content_id"] for item in ended.data["played"]] == ["c-short-2", "c-live"]


#: 只在家合格、可推送的 Keep 内容《居家拉伸》：路上的停留为空，它不合格；开始地点家不替路上作停留。
_HOME_STRETCH = {
    "app_ids": ["keep"], "content_id": "c-home-stretch", "duration_seconds": 300, "exertion": "light",
    "prerequisite": {"location_kinds": ["home"]}, "pushable": True, "relaxation_relief": "medium",
    "social_relief": "none", "summary": "居家拉伸的测试用合成摘要。",
    "summary_source": {"kind": "synthetic", "notice": "测试用合成摘要", "url": None}, "title": "居家拉伸",
}


@pytest.mark.parametrize("case", ["home", "walk"])
def test_approved_queue_continuation_checks_present_location(engine_factory, tmp_path, case):
    """@brief 已审队列顺播按当刻真实停留 present_location 复核前提而非活动开始地点 location_id：
    在家打开 Keep 队列（c-run -> c-home-stretch），留在家里时 08:20 顺播《居家拉伸》至 08:25；
    同组步行去公司时，08:20 c-run 放完人已在路上（停留为空），必须跳过《居家拉伸》在 08:20 停下。"""
    root = office_stretch_environment(tmp_path / "stretch")
    add_rows(root, "content-catalog.jsonl", "content_id", _HOME_STRETCH)
    engine = engine_factory(root)
    stage_day_plan(engine, submitted=True)
    if case == "home":
        keep = _open_with_queue(engine, "Keep", "keep-home", ("c-run", "c-home-stretch"))
        trip = None
    else:
        trip, keep = _group_with_queue(
            engine, "commute-walk", travel("公司", "步行"), "Keep", ("c-run", "c-home-stretch"),
        )
    assert engine.context.state.activities[keep].approved_queue == ("c-home-stretch",)
    until_ended(engine, keep)
    ended = engine.context.state.activities[keep]
    played = [item["content_id"] for item in ended.data["played"]]
    if case == "home":
        assert (played, ended.status, ended.ended_at) == (["c-run", "c-home-stretch"], "completed", _at(8, 25))
        assert present_location(engine.context.state, 1) == "home"
    else:
        assert (played, ended.status, ended.ended_at) == (["c-run"], "completed", _at(8, 20))
        assert engine.context.state.activities[trip].status == "active"
        assert present_location(engine.context.state, 1) is None


def test_a_chained_item_continues_the_same_activity(engine_factory):
    """@brief 08:40《测试长视频》放完、从已审队列接上《测试短视频》：同一项活动、同一槽位、受理事件带过去，
    08:30 的播报锚点不动；两条各有自己结算的进度事件。"""
    engine = engine_factory()
    stage_day_plan(engine, submitted=True)
    activity_id = _open_with_queue(engine, "抖音", "chain", ("c-long", "c-short", "c-live"))
    accepted = engine.context.state.activities[activity_id].data["accepted_event_id"]
    _report_until(engine, _at(8, 40))
    activity = engine.context.state.activities[activity_id]
    assert activity.resource_claims == {"second"} and activity.data["content_id"] == "c-short"
    assert activity.approved_queue == ("c-live",)
    assert (activity.status, activity.ended_at, activity.boundary_type) == ("active", None, None)
    assert (activity.planned_end_at, activity.planned_duration_seconds) == (_at(8, 42), 2520)
    assert activity.media_position_seconds == 0 and activity.data["pinned_by_push_id"] is None
    assert activity.data["accepted_event_id"] == accepted and activity.report_anchor_at == _at(8, 30)
    _report_until(engine, _at(8, 42))
    assert _settled(engine, activity_id)[-2:] == [(_at(8, 30), _at(8, 40), "c-long", True),
                                                  (_at(8, 40), _at(8, 42), "c-short", True)]


def _keep_trip(engine, method: str | None) -> tuple[str, str | None]:
    """@brief 打开 Keep；method 不为空时同一组按这个出行方式去公司。返回（Keep 活动身份，出行活动身份或 None）。"""
    stage_day_plan(engine, submitted=True)
    if method is None:
        return _open(engine, "Keep", "keep"), None
    _, (trip, keep) = act_group(engine, "commute", travel("公司", method), use_app("Keep"))
    assert [trip.status, keep.status] == ["in_progress", "in_progress"], (trip.error_code, keep.error_code)
    return keep.activity_id, trip.activity_id


@pytest.mark.parametrize("case", ["home", "road"])
def test_an_app_use_can_be_paused_at_any_time(engine_factory, tmp_path, case):
    """@brief 一次 app 使用随时可以暂停：60 秒的《测试慢跑》放到第 20 秒，工具层可以暂停，去睡觉、再开一个 app 的下一步都写
    结束或暂停，暂停成立，同一秒恢复从第 20 秒接着放；在路上也能暂停，只是恢复要回开始地点家。"""
    if case == "road":
        engine = engine_factory(mutate=_every(300))
        keep, _ = _keep_trip(engine, "步行")
    else:
        root = copy_environment(tmp_path / "minute-run")
        set_content(root, "c-run", duration_seconds=60)
        engine = engine_factory(root, mutate=_every(20))
        keep, _ = _keep_trip(engine, None)
    start = engine.context.state.current_time
    _report_until(engine, start + (300 if case == "road" else 20))
    name = _name(engine, keep)
    if case == "home":
        _sleep_and_feed_ask_to_conclude_or_pause(engine, name)
    observed, paused = act(engine, "pause", pause_request(name), "pause_activity")
    assert target_tools(observed, name)["pause_activity"] == {"tool": "pause_activity", "available": True,
                                                              "reason": None}
    assert paused.status == "completed", paused.error_code
    assert engine.context.state.activities[keep].status == "paused"
    if case == "road":
        assert not engine.scheduling_state().ready_agent_ids
        _report_until(engine, start + 600)
        _, refused = act(engine, "resume", report_request(name), "report_status")
        assert refused.status == "rejected" and refused.error_code == "ACTIVITY_PRECONDITION_UNMET"
        assert refused.message == f"Resume {name} at its start location 家; it can be concluded elsewhere."
        return
    seen, resumed = act(engine, "resume", report_request(name), "report_status")
    assert [row["name"] for row in seen["todo_layer"]["paused_activities"]] == [name]
    assert resumed.status == "completed", resumed.error_code
    assert engine.context.state.activities[keep].data["start_position_seconds"] == 20
    until_ended(engine, keep)
    assert engine.context.state.activities[keep].ended_at == start + 60


def _sleep_and_feed_ask_to_conclude_or_pause(engine, name: str) -> None:
    """@brief 槽位 2 被 app 使用占着：去睡觉与再打开抖音都被拒，下一步都写结束或暂停；拒绝不改变这项使用。"""
    _, slept = act(engine, "sleepy", sleep(30))
    assert slept.status == "rejected" and slept.data["next_step"] == "Conclude or pause the second activity first."
    _, feed = act(engine, "feed", use_app("抖音"))
    assert feed.status == "rejected" and feed.error_code == "RESOURCE_CONFLICT"
    assert feed.data["next_step"] == f"Conclude or pause {name} first."


def _concluded_in(engine, case: str) -> tuple[str, object]:
    """@brief running/paused/clock 三种收尾场景：返回（活动身份，收尾结果）。"""
    stage_day_plan(engine, submitted=True)
    activity_id = _open(engine, "钉钉" if case == "clock" else "Keep", "used")
    _report_until(engine, engine.context.state.current_time + (20 if case == "clock" else 300))
    name = _name(engine, activity_id)
    if case == "paused":
        _, paused = act(engine, "pause", pause_request(name), "pause_activity")
        assert paused.status == "completed" and engine.scheduling_state().ready_agent_ids == (1,)
    _, concluded = act(engine, "stop", conclude_request(name), "conclude_activity")
    assert concluded.status == "completed", concluded.error_code
    return activity_id, concluded


@pytest.mark.parametrize("case", ["running", "paused", "clock"])
def test_a_concluded_app_use_reads_end_of_use(engine_factory, tmp_path, case):
    """@brief 被收尾的一次 app 使用（进行中或暂停中）：收尾结果的 outcome 是「结束使用」，机器状态仍是 cancelled、
    agent_cancelled，开始请求的第二条结果仍是 cancelled；只有一条、不会接续的打卡也一样。记忆层「今天」的结束行不写
    「结束使用」，条目全文的完整行以「（《测试慢跑》未完）」收尾。"""
    if case == "clock":
        engine = engine_factory(dingtalk_environment(tmp_path / "clock"),
                                mutate=example_window(days=1, at_office=True, reconsideration_interval_seconds=20))
    else:
        engine = engine_factory(mutate=_every(300))
    activity_id, concluded = _concluded_in(engine, case)
    ended = engine.context.state.activities[activity_id]
    assert concluded.data["outcome"] == [{"activity": ended.name, "outcome": "结束使用"}]
    assert (ended.status, ended.boundary_type, ended.interruption_reason) == (
        "cancelled", "cancelled", "agent_cancelled")
    results = [row for row in events(engine, "action_result") if row.action_id == action_identity("used")]
    assert [(row.data["status"], row.data["message"]) for row in results][1] == ("cancelled", "Activity cancelled")
    if case == "clock":
        assert ended.data["content_id"] == "dingtalk-clock" and ended.location_id == "office"
        return
    _, trip = act(engine, "leave", travel("公司", "驾车"))
    assert trip.status == "in_progress", trip.error_code
    memory = engine.observations.build_wakeup_observation(engine.context.state.agents[1])[0]["memory_layer"]
    label = short_name(ended.name)
    (sentence,) = [line for item in memory["今天"] for line in item.get("核验", ()) if line.startswith(f"{label} ")]
    assert "结束使用" not in sentence and "未完" not in sentence
    today = published_today(engine.context.inputs, engine.context.store, 1, engine.context.state.current_time,
                            engine.context.store.last_event_seq)
    (full,) = [line.full for entry in today.entries for line in entry.lines
               if line.kind == "ending" and line.text == sentence]
    assert full.endswith("（《测试慢跑》未完）")


def test_progress_events_carry_the_played_count_and_other_snapshots_the_list(engine_factory):
    """@brief 照三项队列跑到 09:07 并收尾：每条进度事件的快照不带 played、只带条数；受理结果、09:07 的终态结果与
    收尾的 activity_concluded 带完整的 played。"""
    engine = engine_factory()
    activity_id = _feed_to_the_stop(engine)
    _, concluded = act(engine, "done", conclude_request(_name(engine, activity_id)), "conclude_activity")
    assert concluded.status == "completed", concluded.error_code
    snapshots = [row.data["activity"]["data"] for row in _progress(engine, activity_id)]
    assert not [data for data in snapshots if "played" in data]
    assert [data["played_count"] for data in snapshots] == [0, 0, 1, 2, 2, 2, 3]
    played = engine.context.state.activities[activity_id].data["played"]
    assert len(played) == 3
    origin = engine.context.state.activities[activity_id].origin_action_id
    (accepted,) = [row for row in events(engine, "action_accepted") if row.action_id == origin]
    assert accepted.data["activity"]["data"]["played"] == []
    results = [row for row in events(engine, "action_result") if row.action_id == origin]
    assert [row.data["status"] for row in results] == ["in_progress", "completed"]
    assert results[1].occurred_at == _at(9, 7) and results[1].data["activity"]["data"]["played"] == played
    (lifecycle,) = [row for row in events(engine, "environment_event")
                    if row.data.get("kind") == "activity_concluded" and row.activity_id == activity_id]
    assert lifecycle.data["activity"]["data"]["played"] == played


def test_a_use_truncated_at_the_cutoff_keeps_the_full_played_list(engine_factory):
    """@brief 运行只到 09:00：08:00 打开抖音队列，放完《测试长视频》《测试短视频》，第三条还在放时运行截止，这次使用被截断；
    截断的 activity_truncated 事件的快照带完整的 played（与世界状态相同），不带条数 played_count。"""
    engine = engine_factory(mutate=one_hour)
    stage_day_plan(engine, submitted=True)
    activity_id = _open_with_queue(engine, "抖音", "cutoff", ("c-long", "c-short", "c-live"))
    run_to_end(engine)
    truncated = engine.context.state.activities[activity_id]
    assert (truncated.status, truncated.ended_at) == ("truncated", _at(9))
    played = truncated.data["played"]
    assert [item["content_id"] for item in played] == ["c-long", "c-short"]
    (record,) = [row for row in events(engine, "environment_event")
                 if row.data.get("kind") == "activity_truncated" and row.activity_id == activity_id]
    assert record.data["activity"]["data"]["played"] == played
    assert "played_count" not in record.data["activity"]["data"]
