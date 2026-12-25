"""@brief RunHost 双向屏障内容过滤、stage_content_filters 校验、单条停播、队列顺播、钉住推送直通、空结果保真与失败存证集成测试。"""

from __future__ import annotations

import copy
from datetime import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from tests.frozen_inputs import fixture_metadata
from tests.integration.runtime_fixtures import current_run_identity
from tests.life.conftest import (
    MAIN_TOOL,
    SIDE_TOOL,
    StubContentFilterClient,
    StubMemoryDigestClient,
    StubPlanDayClient,
    action_identity,
    conclude_request,
    content_filter_response,
    do_at,
    drive,
    sleep,
    stage_day_plan,
    stage_routing_registry,
    stub_day_session,
    travel,
    use_app,
    wakeup_for,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import make_engine
from worldmock.agents.life_agent import person_inputs
from worldmock.configuration.inputs.environment import load_environment
from worldmock.exchange_engine.definitions.constants import CONTENT_FILTER_QUEUE_MAX_ITEMS
from worldmock.foundation.errors import ProtocolError
from worldmock.recording_engine.export.export import export_run
from worldmock.recording_engine.storage.store import FootprintStore
from worldmock.runtime.lifecycle.run_host import RunHost
from worldmock.simulation_engine.activities.content.interact import InteractivityRuntime
from worldmock.state.decisions.content_filter import ContentFilterOutcome
from worldmock.state.model.exchange import CONTENT_FILTER_PURPOSE
from worldmock.state.planning.events import ScheduledKind
from worldmock.state.world.kinds import ActivityStatus


def _short_row(content_id: str, app_id: str, title: str, *, pushable: bool = True) -> dict[str, Any]:
    """@brief 构造 120 秒短内容目录 JSONL 行。"""
    return {
        "app_ids": [app_id],
        "content_id": content_id,
        "duration_seconds": 120,
        "exertion": "light",
        "pushable": pushable,
        "relaxation_relief": "medium",
        "social_relief": "none",
        "summary": f"{title}的测试摘要。",
        "summary_source": {"kind": "synthetic", "notice": "测试用合成摘要", "url": None},
        "title": title,
    }


def _replace_app_contents(root: Path, app_rows: list[dict[str, Any]]) -> None:
    """@brief 保留地点内容条目并为未覆盖内容 app 保留一条非推送占位条目，其余替换为给定 app_rows 并刷新清单。"""
    existing = catalog_rows(root, "content-catalog.jsonl")
    location_rows = [row for row in existing if row.get("location_kinds")]
    covered_apps = {aid for row in app_rows for aid in row.get("app_ids", ())}
    placeholders: list[dict[str, Any]] = []
    seen_apps: set[str] = set(covered_apps)
    for row in existing:
        app_ids = row.get("app_ids") or ()
        if not app_ids or any(aid in seen_apps for aid in app_ids):
            continue
        placeholders.append({**row, "pushable": False})
        seen_apps.update(app_ids)
    merged = sorted([*location_rows, *placeholders, *app_rows], key=lambda item: item["content_id"])
    write_catalog_rows(root, "content-catalog.jsonl", merged)
    for persona_file in (root / "personas").glob("*.toml"):
        raw = persona_file.read_text(encoding="utf-8")
        persona_file.write_text(
            raw.replace("sleep_debt_hours = 0.0", "sleep_debt_hours = 10.0"), encoding="utf-8", newline="\n",
        )


def _tool_reply(tool_calls: list[tuple[str, str, Any]], *, model: str = "test-model") -> Any:
    """@brief 构造包含一条或多条原生工具调用的 LiteLLM 样式确定性模型响应。"""
    from types import SimpleNamespace

    calls = [
        SimpleNamespace(
            id=cid,
            type="function",
            function=SimpleNamespace(
                name=name,
                arguments=json.dumps(
                    args.model_dump(mode="json") if hasattr(args, "model_dump") else args,
                    ensure_ascii=False,
                ),
            ),
        )
        for cid, name, args in tool_calls
    ]
    message = SimpleNamespace(
        role="assistant",
        content="",
        reasoning_content="执行预定脚本动作。",
        tool_calls=calls,
    )
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(finish_reason="tool_calls", message=message)],
        usage={
            "prompt_tokens": 120,
            "completion_tokens": 20,
            "total_tokens": 140,
            "prompt_cache_hit_tokens": 60,
            "prompt_cache_miss_tokens": 60,
        },
    )


class _ScriptedActionClient:
    """@brief 按脚本序列返回主行动工具调用，用尽后默认发送 continue_activity 并记录全部请求。"""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []
        self._fallback_idx = 0

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        """@brief 记录请求并返回脚本响应或兜底 continue_activity。"""
        self.calls.append(copy.deepcopy(request))
        if self._script:
            return self._script.pop(0)
        self._fallback_idx += 1
        return _tool_reply([(f"cont-{self._fallback_idx}", "continue_activity", {"reason": "继续当前活动"})])

    async def close(self) -> None:
        """@brief 空关闭接口。"""


def _start_host(
    tmp_path: Path,
    env_root: Path,
    action_client: _ScriptedActionClient,
    filter_client: StubContentFilterClient,
    *,
    run_name: str = "host-run",
) -> tuple[RunHost, Path]:
    """@brief 用真实 RunHost 启动新建运行并注册分阶段模型客户端。"""
    loaded = load_environment(env_root, metadata_loader=fixture_metadata)
    run_dir = tmp_path / run_name
    registry = stage_routing_registry(
        loaded.config,
        loaded.model_metadata,
        action_client,
        stage_clients={
            "plan_day": StubPlanDayClient({"requested_model": "test-model"}),
            "digest": StubMemoryDigestClient({"requested_model": "test-model"}),
            "content_filter": filter_client,
        },
    )
    has_assistant = bool(loaded.catalog.assistant_app_ids)
    agents = {
        aid: person_inputs(loaded.persona_by_id[aid], has_assistant=has_assistant)
        for aid in sorted(loaded.persona_by_id)
    }
    host = RunHost(run_dir, loaded, registry, agents, {aid: () for aid in agents})
    identity = current_run_identity(loaded, run_id=f"run-{run_name}")
    drive(host.start_new(identity, {}))
    return host, run_dir


def test_stage_content_filters_validation_missing_and_fact_guard_fail_closed(tmp_path: Path) -> None:
    """@brief 验证 stage_content_filters 全部非法输入拒绝、缺暂存 fail-closed 与 Fact Guard 越界失配拒绝。"""
    root = copy_environment(tmp_path / "validation-env")
    _replace_app_contents(root, [
        _short_row("c-bili-1", "bilibili", "哔哩内容一"),
        _short_row("c-dy-1", "douyin", "抖音内容一"),
    ])
    engine = make_engine(tmp_path / "run", root)
    try:
        stage_day_plan(engine)

        # 1. stage_content_filters 非法参数与重复键校验。
        with pytest.raises(ProtocolError, match="task_key must not be empty"):
            engine.stage_content_filters([ContentFilterOutcome(
                task_key="   ", channel="interact", agent_id=1, app_id="bilibili",
                mode="empty", selected_ids=(), reason="空键", batch_index=0,
            )])
        with pytest.raises(ProtocolError, match="must not contain duplicates"):
            engine.stage_content_filters([ContentFilterOutcome(
                task_key="interact:dup-ids", channel="interact", agent_id=1, app_id="bilibili",
                mode="browse", selected_ids=("c-bili-1", "c-bili-1"), reason="重选", batch_index=0,
            )])
        with pytest.raises(ProtocolError, match="selected_ids must be empty when mode is empty"):
            engine.stage_content_filters([ContentFilterOutcome(
                task_key="interact:bad-empty", channel="interact", agent_id=1, app_id="bilibili",
                mode="empty", selected_ids=("c-bili-1",), reason="空但非空", batch_index=0,
            )])
        with pytest.raises(ProtocolError, match="exactly one item when mode is single"):
            engine.stage_content_filters([ContentFilterOutcome(
                task_key="interact:bad-single", channel="interact", agent_id=1, app_id="bilibili",
                mode="single", selected_ids=("c-bili-1", "c-dy-1"), reason="单选多条", batch_index=0,
            )])
        too_many = tuple(f"c-{i}" for i in range(CONTENT_FILTER_QUEUE_MAX_ITEMS + 1))
        with pytest.raises(ProtocolError, match=f"1 to {CONTENT_FILTER_QUEUE_MAX_ITEMS} items when mode is browse"):
            engine.stage_content_filters([ContentFilterOutcome(
                task_key="interact:bad-browse", channel="interact", agent_id=1, app_id="bilibili",
                mode="browse", selected_ids=too_many, reason="超长队列", batch_index=0,
            )])

        valid_item = ContentFilterOutcome(
            task_key="interact:dup-key", channel="interact", agent_id=1, app_id="bilibili",
            mode="single", selected_ids=("c-bili-1",), reason="有效", batch_index=0,
        )
        with pytest.raises(ProtocolError, match="Duplicate staged content filter task_key"):
            engine.stage_content_filters([valid_item, valid_item])
        engine.stage_content_filters([valid_item])
        with pytest.raises(ProtocolError, match="Duplicate staged content filter task_key"):
            engine.stage_content_filters([valid_item])
        engine.context.staged_content_filters.clear()

        # 2. interact 缺暂存结果时 commit_barrier 必须 fail-closed 抛 ProtocolError。
        wake = wakeup_for(engine)
        sb = engine.open_sandbox(wake)
        act_id = action_identity("missing-stage", 1)
        sb.dispatch_world_tool(SIDE_TOOL, use_app("哔哩哔哩", detail="找视频"), act_id)
        outcome = sb.finish_wakeup(None, stub_day_session(wake))
        with pytest.raises(ProtocolError, match="Missing staged content filter outcome"):
            engine.commit_barrier([outcome])

        # 3. Fact Guard 拦截：越界 ID、错误 app_id、有 detail 时返回 browse 全部拒绝。
        tasks = engine.prepare_interact_filters([outcome])
        assert len(tasks) == 1
        key = tasks[0].task_key
        bad_cases = (
            ContentFilterOutcome(
                task_key=key, channel="interact", agent_id=1, app_id="bilibili",
                mode="single", selected_ids=("c-dy-1",), reason="跨应用越界", batch_index=0,
            ),
            ContentFilterOutcome(
                task_key=key, channel="interact", agent_id=1, app_id="douyin",
                mode="single", selected_ids=("c-bili-1",), reason="app_id 失配", batch_index=0,
            ),
            ContentFilterOutcome(
                task_key=key, channel="interact", agent_id=1, app_id="bilibili",
                mode="browse", selected_ids=("c-bili-1",), reason="有 detail 禁 browse", batch_index=0,
            ),
            ContentFilterOutcome(
                task_key=key, channel="interact", agent_id=1, app_id="bilibili",
                mode="push", selected_ids=("c-bili-1",), reason="interact 禁 push 模式", batch_index=0,
            ),
        )
        for bad in bad_cases:
            engine.stage_content_filters([bad])
            with pytest.raises(ProtocolError):
                engine.commit_barrier([outcome])

        # 4. app_push 缺暂存直接 advance 必须 fail-closed 抛 ProtocolError。
        wake_slp = wakeup_for(engine)
        sb_slp = engine.open_sandbox(wake_slp)
        sb_slp.dispatch_world_tool(MAIN_TOOL, sleep(65), action_identity("sleep-to-push", 1))
        engine.commit_barrier([sb_slp.finish_wakeup(None, stub_day_session(wake_slp))])
        push_event = next(
            ev for ev in engine.context.state.pending_events if ev.kind == ScheduledKind.APP_PUSH
        )
        while int(engine.scheduling_state().next_event_at.timestamp()) < push_event.due_at:
            nxt = engine.scheduling_state().next_event_at
            engine.advance(int(nxt.timestamp()) - engine.context.state.current_time, nxt)
        due_dt = datetime.fromtimestamp(push_event.due_at, engine.scheduling_state().next_event_at.tzinfo)
        assert len(engine.prepare_push_filters(due_dt)) == 1
        tick = push_event.due_at - engine.context.state.current_time
        with pytest.raises(ProtocolError, match="Missing staged content filter outcome for push"):
            engine.advance(tick, due_dt)
    finally:
        engine.close()


def test_single_intent_interact_stops_without_autoplay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """@brief 验证携带 detail 打开内容 app 返回 mode=single、autoplay_enabled=False，放完即停且绝不调用 _autoplay。"""
    root = copy_environment(tmp_path / "single-intent-env")
    _replace_app_contents(root, [
        _short_row("c-future-1", "bilibili", "下月未来日程一"),
        _short_row("c-future-2", "bilibili", "下月未来日程二"),
        _short_row("c-week-cal", "bilibili", "本周飞书日历核对"),
    ])

    autoplay_calls: list[str] = []
    real_autoplay = InteractivityRuntime._autoplay

    def _spy_autoplay(self, state, activity):
        autoplay_calls.append(activity.activity_id)
        return real_autoplay(self, state, activity)

    monkeypatch.setattr(InteractivityRuntime, "_autoplay", _spy_autoplay)

    action_client = _ScriptedActionClient([
        _tool_reply([("tc-open-single", SIDE_TOOL, use_app("哔哩哔哩", detail="查看本周飞书日历"))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("single", ["c-week-cal"], "命中明确意图，仅单条播放。"),
    ])
    host, _ = _start_host(tmp_path, root, action_client, filter_client, run_name="single-run")
    try:
        drive(host.step())
        activities = list(host.engine.context.state.activities.values())
        assert len(activities) == 1
        act_obj = activities[0]
        assert act_obj.autoplay_enabled is False
        assert act_obj.approved_queue == ()
        assert act_obj.data["content_id"] == "c-week-cal"

        # 推进至该 120 秒内容自然播完。
        while host.engine.context.state.activities[act_obj.activity_id].status == ActivityStatus.ACTIVE:
            drive(host.step())

        finished = host.engine.context.state.activities[act_obj.activity_id]
        assert finished.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in finished.data["played"]] == ["c-week-cal"]
        assert autoplay_calls == []
        assert len(filter_client.calls) == 1
    finally:
        drive(host.close())


def test_casual_browse_approved_queue_autoplays_with_zero_extra_filter_calls(tmp_path: Path) -> None:
    """@brief 验证休闲浏览（detail=None）返回 mode=browse 短队列并零额外过滤调用顺播全部三条内容。"""
    root = copy_environment(tmp_path / "browse-queue-env")
    _replace_app_contents(root, [
        _short_row("c-q-1", "bilibili", "休闲视频一"),
        _short_row("c-q-2", "bilibili", "休闲视频二"),
        _short_row("c-q-3", "bilibili", "休闲视频三"),
    ])
    action_client = _ScriptedActionClient([
        _tool_reply([("tc-browse", SIDE_TOOL, use_app("哔哩哔哩", detail=None))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("browse", ["c-q-1", "c-q-2", "c-q-3"], "休闲浏览三连短队列。"),
    ])
    host, _ = _start_host(tmp_path, root, action_client, filter_client, run_name="browse-run")
    try:
        drive(host.step())
        act_id = next(iter(host.engine.context.state.activities))
        mid = host.engine.context.state.activities[act_id]
        assert mid.autoplay_enabled is True
        # 首步内完成 c-q-1 并由 _autoplay 无调用弹入 c-q-2，此时剩余队列为 ("c-q-3",)。
        assert mid.approved_queue == ("c-q-3",)

        while host.engine.context.state.activities[act_id].status == ActivityStatus.ACTIVE:
            drive(host.step())

        done = host.engine.context.state.activities[act_id]
        assert done.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in done.data["played"]] == ["c-q-1", "c-q-2", "c-q-3"]
        assert len(filter_client.calls) == 1
    finally:
        drive(host.close())


def test_pinned_push_fast_path_bypasses_content_filter(tmp_path: Path) -> None:
    """@brief 验证 app_push 钉住推送后，人物不带 detail 打开同应用走直通路径且零额外过滤调用。"""
    root = copy_environment(tmp_path / "pinned-push-env")
    _replace_app_contents(root, [_short_row("c-dy-pin", "douyin", "热点短视频", pushable=True)])

    action_client = _ScriptedActionClient([
        # 先睡 65 分钟跨过 09:00 app_push。
        _tool_reply([("tc-sleep", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("push", ["c-dy-pin"], "推送热门短视频。"),
    ])
    host, _ = _start_host(tmp_path, root, action_client, filter_client, run_name="pinned-run")
    try:
        # 步进到 09:00 推送已发出并写入当前会话。
        while len(filter_client.calls) == 0:
            drive(host.step())
        assert len(filter_client.calls) == 1

        # 继续推进直到睡眠结束，收尾后再打开抖音（直接经引擎沙盒发起以便精准校验直通）。
        sleep_id = next(iter(host.engine.context.state.activities))
        while host.engine.context.state.activities[sleep_id].status == ActivityStatus.ACTIVE:
            drive(host.step())
        sleep_name = host.engine.context.state.activities[sleep_id].name

        # 替换下一回合脚本：先收尾睡眠，再不带 detail 打开抖音。
        action_client._script = [
            _tool_reply([(
                "tc-conc", "conclude_activity",
                {"items": [{"activity_name": sleep_name, "summary": "睡醒了", "memories": [], "views": []}],
                 "errands": []},
            )]),
            _tool_reply([("tc-open-dy-2", SIDE_TOOL, use_app("抖音", detail=None))]),
        ]
        drive(host.step())

        dy_acts = [
            item for item in host.engine.context.state.activities.values()
            if item.data.get("app_id") == "douyin"
        ]
        assert len(dy_acts) == 1
        assert dy_acts[0].data["content_id"] == "c-dy-pin"
        assert dy_acts[0].data["pinned_by_push_id"] is not None
        assert dy_acts[0].autoplay_enabled is False
        assert dy_acts[0].approved_queue == ()
        # 整个过程仅 09:00 推送时调用过 1 次 content_filter，打开抖音未再调用。
        assert len(filter_client.calls) == 1
    finally:
        drive(host.close())


def test_opening_pending_push_with_detail_recalls_consumes_and_certifies_push_opened(tmp_path: Path) -> None:
    """@brief Issue #26：带非空 detail 打开存在未释放推送的应用时，本应用推送不被 reserved 剔除，选中后标记 opened、播完释放并通过导出认证。"""
    from worldmock.recording_engine.projections.activities.app_usage import project_app_usage
    from worldmock.recording_engine.validation.invariants import validate_footprint_facts
    from worldmock.simulation_engine.activities.lifecycle.sessions import current_session

    root = copy_environment(tmp_path / "detail-push-env")
    _replace_app_contents(root, [
        _short_row("c-dy-pin", "douyin", "75mm中长焦校园扫街构图教学", pushable=True),
        _short_row("c-dy-other", "douyin", "日常随手拍合集", pushable=True),
    ])

    action_client = _ScriptedActionClient([
        _tool_reply([("tc-sleep", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("push", ["c-dy-pin"], "推送校园扫街构图教学。"),
        content_filter_response("single", ["c-dy-pin"], "命中人物指定的推送构图教学。"),
    ])
    host, run_dir = _start_host(tmp_path, root, action_client, filter_client, run_name="detail-push-run")
    try:
        while len(filter_client.calls) == 0:
            drive(host.step())
        assert len(filter_client.calls) == 1
        sleep_id = next(iter(host.engine.context.state.activities))
        while host.engine.context.state.activities[sleep_id].status == ActivityStatus.ACTIVE:
            drive(host.step())
        sleep_name = host.engine.context.state.activities[sleep_id].name

        # 带着非空 detail 去点开刚收到的抖音推送，验证不会因 reserved 自锁失败。
        action_client._script = [
            _tool_reply([(
                "tc-conc", "conclude_activity",
                {"items": [{"activity_name": sleep_name, "summary": "睡醒了", "memories": [], "views": []}],
                 "errands": []},
            )]),
            _tool_reply([("tc-open-dy-detail", SIDE_TOOL, use_app("抖音", detail="看推送里的75mm中长焦校园扫街构图教学"))]),
        ]
        drive(host.step())

        assert len(filter_client.calls) == 2
        interact_payload = json.loads(filter_client.calls[1]["messages"][1]["content"])
        assert interact_payload["candidates"][0]["content_id"] == "c-dy-pin"
        dy_acts = [
            item for item in host.engine.context.state.activities.values()
            if item.data.get("app_id") == "douyin"
        ]
        assert len(dy_acts) == 1
        assert dy_acts[0].data["content_id"] == "c-dy-pin"
        assert dy_acts[0].data["pinned_by_push_id"] is not None
        assert dy_acts[0].autoplay_enabled is False
        assert dy_acts[0].approved_queue == ()

        # 播完该条后推送释放（单步推进可能已自动播完），导出 app_usage 必含 push_opened 且通过 validate_export 认证。
        while host.engine.context.state.activities[dy_acts[0].activity_id].status == ActivityStatus.ACTIVE:
            drive(host.step())
        sess_after = current_session(host.engine.context.state, 1)
        assert sess_after is not None and sess_after.app_pushes["douyin"].status == "released"

        export_dir = tmp_path / "exported-detail-push"
        export_run(host.engine.context.store, host.engine.context.store.last_event_seq, export_dir)
        events = [json.loads(line) for line in (export_dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        activities = [json.loads(line) for line in (export_dir / "activities.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        purchases = [json.loads(line) for line in (export_dir / "purchases.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        usage_rows = [json.loads(line) for line in (export_dir / "app-usage.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        assert project_app_usage(events) == usage_rows
        validate_footprint_facts(
            events, activities, purchases, usage_rows, host.engine.context.state.model_dump(mode="json"),
        )
        assert any(row["fact_kind"] == "push_opened" and row["content_id"] == "c-dy-pin" for row in usage_rows)
    finally:
        drive(host.close())


def test_app_push_empty_silent_no_push_and_quality_v14_classification(tmp_path: Path) -> None:
    """@brief 验证 app_push 空结果静默不推、落库正确时间戳证据并在 quality.json v14 归入 content_filter 类。"""
    root = copy_environment(tmp_path / "empty-push-env")
    _replace_app_contents(root, [_short_row("c-push-only", "douyin", "主动工具查询条目", pushable=True)])

    action_client = _ScriptedActionClient([
        _tool_reply([("tc-sleep", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("empty", [], "该条目属主动操作，不推送。"),
    ])
    host, run_dir = _start_host(tmp_path, root, action_client, filter_client, run_name="empty-push-run")
    try:
        push_event = next(
            ev for ev in host.engine.context.state.pending_events if ev.kind == ScheduledKind.APP_PUSH
        )
        push_epoch = push_event.due_at
        while len(filter_client.calls) == 0:
            drive(host.step())

        store = host.engine.context.store
        push_evts = [
            ev for ev in store.iter_events(store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1
        assert push_evts[0].data["pushed"] is False
        assert push_evts[0].occurred_at == push_epoch

        filter_reqs = [
            ev for ev in store.iter_events(store.last_event_seq)
            if ev.event_type == "model_request" and ev.data.get("purpose") == CONTENT_FILTER_PURPOSE
        ]
        assert len(filter_reqs) == 1
        assert filter_reqs[0].occurred_at == push_epoch
        assert filter_reqs[0].wakeup_id is None

        # 导出并验证 quality.json v14 将该次过滤归类为 content_filter。
        export_dir = tmp_path / "exported-empty-push"
        export_run(store, store.last_event_seq, export_dir)
        quality = json.loads((export_dir / "quality.json").read_text(encoding="utf-8"))
        assert quality["schema_version"] == 14
        by_class = {row["call_class"]: row for row in quality["model_usage"]["by_call_class"]}
        assert "content_filter" in by_class
        assert by_class["content_filter"]["request_events"] == 1
        assert by_class["content_filter"]["provider_responses"] == 1
    finally:
        drive(host.close())


def test_app_push_filter_failure_flushes_wakeup_none_evidence_without_order_error(tmp_path: Path) -> None:
    """@brief 验证 app_push 过滤失败时无损补写 wakeup_id=None 失败证据、不触发时序错乱并登记 run_failed。"""
    root = copy_environment(tmp_path / "fail-push-env")
    _replace_app_contents(root, [_short_row("c-push-fail", "douyin", "待筛推送", pushable=True)])

    action_client = _ScriptedActionClient([
        _tool_reply([("tc-sleep", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(raises=ConnectionError("content filter transport down"))
    host, run_dir = _start_host(tmp_path, root, action_client, filter_client, run_name="fail-push-run")
    try:
        with pytest.raises(ConnectionError, match="content filter transport down"):
            drive(host.run())
    finally:
        drive(host.close())

    store = FootprintStore(run_dir)
    try:
        all_events = list(store.iter_events(store.last_event_seq))
        cf_reqs = [
            ev for ev in all_events
            if ev.event_type == "model_request" and ev.data.get("purpose") == CONTENT_FILTER_PURPOSE
        ]
        cf_resps = [
            ev for ev in all_events
            if ev.event_type == "model_response" and ev.data.get("purpose") == CONTENT_FILTER_PURPOSE
        ]
        failed_evts = [ev for ev in all_events if ev.event_type == "run_failed"]
        assert len(cf_reqs) == 1 and cf_reqs[0].wakeup_id is None
        assert len(cf_resps) == 1 and cf_resps[0].wakeup_id is None and cf_resps[0].data["phase"] == "failure"
        assert len(failed_evts) == 1
    finally:
        store.close()


@pytest.mark.parametrize("paired_group", [False, True])
def test_empty_interact_filter_preserves_control_ops_and_day_session(
    tmp_path: Path, paired_group: bool,
) -> None:
    """@brief 验证单条与成组开始 interact 过滤空结果均保留前序控制动作与 day_session，并经 role=tool 交付 ok=False。"""
    root = copy_environment(tmp_path / f"empty-interact-{paired_group}")
    _replace_app_contents(root, [
        _short_row("c-bili-filtered", "bilibili", "不符合当前语境条目"),
    ])

    revise_args = {
        "goals": [{
            "intent_kind": "休息",
            "goal": "保留的当日修订目标",
            "remind_time": None,
            "around_time": None,
        }],
    }
    if paired_group:
        start_calls = [
            ("tc-main", MAIN_TOOL, do_at("家", "测试休息")),
            ("tc-side", SIDE_TOOL, use_app("哔哩哔哩", detail="查根本不契合的内容")),
        ]
    else:
        start_calls = [
            ("tc-side", SIDE_TOOL, use_app("哔哩哔哩", detail="查根本不契合的内容")),
        ]

    action_client = _ScriptedActionClient([
        # 唤醒 1 第 1 轮：先执行零耗时控制动作 revise_day_plan。
        _tool_reply([("tc-revise", "revise_day_plan", revise_args)]),
        # 唤醒 1 第 2 轮：发起单条或成组 interact，被 content_filter 判定 empty。
        _tool_reply(start_calls),
        # 唤醒 2（同秒 rejection_feedback）：收到 role=tool 拒绝回执后改选睡觉收口。
        _tool_reply([("tc-recover", MAIN_TOOL, sleep(30))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("empty", [], "当前没有合适的新内容。"),
    ])
    host, _ = _start_host(tmp_path, root, action_client, filter_client, run_name=f"empty-int-{paired_group}")
    try:
        start_epoch = host.engine.context.state.current_time
        # 步进 1：revise_day_plan 保留，interact 返回 empty 拒绝，不推进时钟且安排同秒重入。
        drive(host.step())
        agent = host.engine.context.state.agents[1]
        assert host.engine.context.state.current_time == start_epoch
        assert agent.day_plan is not None
        assert [g.goal for g in agent.day_plan.goals] == ["保留的当日修订目标"]
        assert agent.day_session is not None
        assert "rejection_feedback" in agent.pending_wake_reasons
        assert agent.next_decision_at == start_epoch
        assert not any(act.status == ActivityStatus.ACTIVE for act in host.engine.context.state.activities.values())

        # 验证过滤模型证据已随同本次提交落盘。
        store = host.engine.context.store
        cf_reqs = [
            ev for ev in store.iter_events(store.last_event_seq)
            if ev.event_type == "model_request" and ev.data.get("purpose") == CONTENT_FILTER_PURPOSE
        ]
        assert len(cf_reqs) == 1 and cf_reqs[0].occurred_at == start_epoch

        # 步进 2：同秒再次唤醒，核验通过配对 role=tool 交付了 ok=False 与固定公开拒绝原因。
        drive(host.step())
        assert len(action_client.calls) == 3
        resume_messages = action_client.calls[2]["messages"]
        tool_msgs = [msg for msg in resume_messages if msg.get("role") == "tool"]
        assert tool_msgs
        rejection_payload = json.loads(tool_msgs[-1]["content"])
        assert rejection_payload["ok"] is False
        assert (
            "No content in 哔哩哔哩 currently matches this specific detail; "
            "other content in 哔哩哔哩 remains available."
        ) in rejection_payload["result"]["message"]
        assert rejection_payload["result"]["details"]["next_step"] == (
            "Browse 哔哩哔哩 with detail=null, try a broader topic, or choose another action."
        )
        # 保留前序修订目标未丢失，且成功改选了睡眠。
        assert [g.goal for g in host.engine.context.state.agents[1].day_plan.goals] == ["保留的当日修订目标"]
    finally:
        drive(host.close())


def test_empty_browse_interact_filter_without_detail_uses_generic_empty_message(tmp_path: Path) -> None:
    """@brief 验证 detail=None 的普通浏览过滤返回 empty 时维持原有兜底拒绝文案与默认下一步。"""
    root = copy_environment(tmp_path / "empty-browse-interact")
    _replace_app_contents(root, [
        _short_row("c-bili-browse", "bilibili", "普通视频条目"),
    ])
    action_client = _ScriptedActionClient([
        _tool_reply([("tc-side-browse", SIDE_TOOL, use_app("哔哩哔哩", detail=None))]),
        _tool_reply([("tc-recover-browse", MAIN_TOOL, sleep(30))]),
    ])
    filter_client = StubContentFilterClient(responses=[
        content_filter_response("empty", [], "暂无合适内容。"),
    ])
    host, _ = _start_host(tmp_path, root, action_client, filter_client, run_name="empty-browse")
    try:
        drive(host.step())
        drive(host.step())
        assert len(action_client.calls) == 2
        tool_msgs = [msg for msg in action_client.calls[1]["messages"] if msg.get("role") == "tool"]
        payload = json.loads(tool_msgs[-1]["content"])
        assert payload["ok"] is False
        assert "No suitable new content is currently available in 哔哩哔哩." in payload["result"]["message"]
        assert payload["result"]["details"]["next_step"] == "Choose another action."
    finally:
        drive(host.close())


def test_prepare_interact_filters_replays_preceding_conclude_travel_and_interact(tmp_path: Path) -> None:
    """@brief 验证同唤醒先取消在途出行（含真实路上推送）或成组出发+打开内容 app，过滤预览与重放完全一致。"""
    from worldmock.recording_engine.events.models import EventDraft
    from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
    from worldmock.simulation_engine.scheduling.callbacks.app_push import issue_app_push
    from worldmock.state.planning.events import ScheduledEvent
    from worldmock.state.world.agent import AppPush

    root = copy_environment(tmp_path / "preview-replay-env")
    home_only = {
        **_short_row("c-home-only", "bilibili", "仅在家可看的内容", pushable=True),
        "prerequisite": {"location_kinds": ["home"]},
    }
    anywhere = _short_row("c-anywhere", "bilibili", "随处可看的内容", pushable=True)
    _replace_app_contents(root, [home_only, anywhere])
    engine = make_engine(tmp_path / "run-preview", root)
    try:
        stage_day_plan(engine)
        push_events = [
            ev for ev in engine.context.state.pending_events if ev.kind == ScheduledKind.APP_PUSH
        ]
        first_push, second_push = push_events[0], push_events[1]

        # 场景 1：睡至首个整点推送前 60 秒醒来，步行出发跨过整点推送，使 TRANSIT 会话真实落盘一条待打开推送。
        wake0 = wakeup_for(engine)
        sb0 = engine.open_sandbox(wake0)
        sleep_mins = (first_push.due_at - 60 - engine.context.state.current_time) // 60
        sb0.dispatch_world_tool(MAIN_TOOL, sleep(sleep_mins), action_identity("slp-to-transit", 1))
        engine.commit_barrier([sb0.finish_wakeup(None, stub_day_session(wake0))])
        while engine.context.state.current_time < first_push.due_at - 60:
            nxt = engine.scheduling_state().next_event_at
            engine.advance(int(nxt.timestamp()) - engine.context.state.current_time, nxt)
        slp_act = next(iter(engine.context.state.activities.values()))

        wake1 = wakeup_for(engine)
        sb1 = engine.open_sandbox(wake1)
        sb1.dispatch_world_tool("conclude_activity", conclude_request(slp_act.name, summary="醒来"),
                                action_identity("end-slp1", 1))
        sb1.dispatch_world_tool(MAIN_TOOL, travel("五里公园", "步行"), action_identity("go-park", 2))
        engine.commit_barrier([sb1.finish_wakeup(None, stub_day_session(wake1))])
        transit = current_session(engine.context.state, 1)
        assert transit is not None and transit.kind.value == "transit"
        travel_act = next(
            act for act in engine.context.state.activities.values() if act.status == ActivityStatus.ACTIVE
        )

        # 推进至整点推送：在 TRANSIT 会话上真实发出 c-anywhere 推送并唤醒人物。
        while engine.context.state.current_time < first_push.due_at:
            nxt = engine.scheduling_state().next_event_at
            ptasks = engine.prepare_push_filters(nxt)
            if ptasks:
                engine.stage_content_filters([ContentFilterOutcome(
                    task_key=ptasks[0].task_key, channel="app_push", agent_id=1, app_id="bilibili",
                    mode="push", selected_ids=("c-anywhere",), reason="路上推送", batch_index=0,
                )])
            engine.advance(int(nxt.timestamp()) - engine.context.state.current_time, nxt)
        transit_now = current_session(engine.context.state, 1)
        assert transit_now is not None and transit_now.kind.value == "transit"
        assert "bilibili" in transit_now.app_pushes

        # 同唤醒先取消在途出行，再以 detail=None 打开哔哩哔哩。
        wake2 = wakeup_for(engine)
        sb2 = engine.open_sandbox(wake2)
        sb2.dispatch_world_tool(
            "conclude_activity",
            conclude_request(travel_act.name, summary="临时取消出行回到原地"),
            action_identity("cancel-travel", 1),
        )
        sb2.dispatch_world_tool(SIDE_TOOL, use_app("哔哩哔哩", detail=None), action_identity("open-after-cancel", 2))
        outcome2 = sb2.finish_wakeup(None, stub_day_session(wake2))

        tasks2 = engine.prepare_interact_filters([outcome2])
        # 取消出行后 TRANSIT 会话结束，其推送已失效，不得被误判为钉住推送跳过；且停留点恢复为家，含 c-home-only。
        assert len(tasks2) == 1
        assert tasks2[0].in_transit is False
        assert tasks2[0].location_name == "家"
        recalled_ids = {item.content_id for batch in tasks2[0].candidate_batches for item in batch}
        assert "c-home-only" in recalled_ids
        engine.stage_content_filters([ContentFilterOutcome(
            task_key=tasks2[0].task_key, channel="interact", agent_id=1, app_id="bilibili",
            mode="single", selected_ids=("c-home-only",), reason="回到家后看居家内容", batch_index=0,
        )])
        engine.commit_barrier([outcome2])
        bili_act = next(
            act for act in engine.context.state.activities.values() if act.data.get("app_id") == "bilibili"
        )
        assert bili_act.data["content_id"] == "c-home-only"

        # 场景 2：放完 c-home-only 并留在家里等到下一个整点推送，使当前 STAY 会话拥有真实待打开推送，
        # 再同组提交 travel + interact(detail=None)：begin_transit 清空停留推送，prepare_interact_filters 必须生成过滤任务。
        while engine.context.state.activities[bili_act.activity_id].status == ActivityStatus.ACTIVE:
            nxt = engine.scheduling_state().next_event_at
            engine.advance(int(nxt.timestamp()) - engine.context.state.current_time, nxt)
        wake_rest = wakeup_for(engine)
        sb_rest = engine.open_sandbox(wake_rest)
        sb_rest.dispatch_world_tool("conclude_activity", conclude_request(bili_act.name, summary="结束上一条"),
                                    action_identity("end-bili-1", 1))
        sb_rest.dispatch_world_tool(MAIN_TOOL, do_at("家", "测试休息"), action_identity("rest-home", 2))
        engine.commit_barrier([sb_rest.finish_wakeup(None, stub_day_session(wake_rest))])
        while engine.context.state.current_time < second_push.due_at:
            nxt = engine.scheduling_state().next_event_at
            if engine.scheduling_state().ready_agent_ids:
                wk = wakeup_for(engine)
                sb_k = engine.open_sandbox(wk)
                for act in list(engine.context.state.activities.values()):
                    if act.status == ActivityStatus.COMPLETED:
                        sb_k.dispatch_world_tool(
                            "conclude_activity", conclude_request(act.name, summary="收尾"),
                            action_identity(f"c-{act.activity_id}", 1),
                        )
                sb_k.dispatch_world_tool(MAIN_TOOL, do_at("家", "测试休息"),
                                         action_identity(f"r-{wk.observed_at}", 2))
                engine.commit_barrier([sb_k.finish_wakeup(None, stub_day_session(wk))])
                nxt = engine.scheduling_state().next_event_at
            ptasks = engine.prepare_push_filters(nxt)
            if ptasks:
                engine.stage_content_filters([ContentFilterOutcome(
                    task_key=ptasks[0].task_key, channel="app_push", agent_id=1, app_id="bilibili",
                    mode="push", selected_ids=("c-anywhere",), reason="在家停留推送", batch_index=0,
                )])
            engine.advance(int(nxt.timestamp()) - engine.context.state.current_time, nxt)
        stay = current_session(engine.context.state, 1)
        assert stay is not None and stay.kind.value == "stay" and "bilibili" in stay.app_pushes

        wake3 = wakeup_for(engine)
        sb3 = engine.open_sandbox(wake3)
        for act in list(engine.context.state.activities.values()):
            if act.status in (ActivityStatus.ACTIVE, ActivityStatus.COMPLETED):
                sb3.dispatch_world_tool(
                    "conclude_activity", conclude_request(act.name, summary="准备出门"),
                    action_identity(f"pre-pair-{act.activity_id}", 1),
                )
        sb3.dispatch_world_tool(MAIN_TOOL, travel("三杯咖啡", "步行"), action_identity("pair-travel", 2))
        sb3.dispatch_world_tool(SIDE_TOOL, use_app("哔哩哔哩", detail=None), action_identity("pair-bili", 3))
        outcome3 = sb3.finish_wakeup(None, stub_day_session(wake3))
        tasks3 = engine.prepare_interact_filters([outcome3])
        assert len(tasks3) == 1
        assert tasks3[0].location_name == "家"
        engine.stage_content_filters([ContentFilterOutcome(
            task_key=tasks3[0].task_key, channel="interact", agent_id=1, app_id="bilibili",
            mode="single", selected_ids=("c-anywhere",), reason="出发时非钉住过滤", batch_index=0,
        )])
        engine.commit_barrier([outcome3])

        # 顺带验证 issue_app_push 在无候选应用时仍弹出并保留已暂存过滤草稿，不静默丢弃证据。
        dummy_draft = EventDraft(
            event_type="model_request", occurred_at=0, agent_id=1, wakeup_id=None,
            visibility="system", source_kind="model",
            data={"phase": "request", "purpose": CONTENT_FILTER_PURPOSE, "call_id": "push-empty-keep"},
        )
        engine.stage_content_filters([ContentFilterOutcome(
            task_key="push:sched-empty-keep", channel="app_push", agent_id=1, app_id="bilibili",
            mode="empty", selected_ids=(), reason="无候选保留草稿", batch_index=0,
            evidence_drafts=(dummy_draft,),
        )])
        cur_sess = current_session(engine.context.state, 1)
        assert cur_sess is not None
        occupied = {
            aid: AppPush(push_id=f"occ-{aid}", content_id="c-anywhere",
                         issued_at=engine.context.state.current_time, status="pending")
            for aid in engine.context.catalog.apps
        }
        empty_state = engine.context.state.model_copy(
            update={"sessions": {
                **engine.context.state.sessions,
                cur_sess.session_id: cur_sess.model_copy(update={"app_pushes": occupied}, deep=True),
            }},
            deep=True,
        )
        sched = ScheduledEvent(
            scheduled_id="sched-empty-keep", due_at=empty_state.current_time,
            kind=ScheduledKind.APP_PUSH, data={}, agent_id=1, sequence=999,
        )
        _, push_data, preserved = issue_app_push(empty_state, sched, engine.context)
        assert push_data["pushed"] is False
        assert len(preserved) == 1 and preserved[0].data["call_id"] == "push-empty-keep"
        assert "push:sched-empty-keep" not in engine.context.staged_content_filters
    finally:
        engine.close()


def test_prepare_push_filters_previews_completing_and_autoplaying_interact(tmp_path: Path) -> None:
    """@brief 验证到期 APP_PUSH 恰与 INTERACT 完成或队列顺播重合时，推送预览与 advance 结算完全一致。"""
    # 分支 1：单条可推送内容正被 INTERACT 占用，恰在 APP_PUSH 整点完成并释放预留 -> 预览识别释放并成功推送。
    root1 = copy_environment(tmp_path / "push-preview-release")
    _replace_app_contents(root1, [_short_row("c-sole", "bilibili", "唯一可推送条目", pushable=True)])
    engine1 = make_engine(tmp_path / "run-release", root1)
    try:
        stage_day_plan(engine1)
        push_ev = next(ev for ev in engine1.context.state.pending_events if ev.kind == ScheduledKind.APP_PUSH)
        # 睡到距离 push_ev 恰好 120 秒处醒来并开启 120 秒单条 interact，使其 planned_end_at == push_ev.due_at。
        wake0 = wakeup_for(engine1)
        sb0 = engine1.open_sandbox(wake0)
        sleep_mins = (push_ev.due_at - 120 - engine1.context.state.current_time) // 60
        sb0.dispatch_world_tool(MAIN_TOOL, sleep(sleep_mins), action_identity("slp-align", 1))
        engine1.commit_barrier([sb0.finish_wakeup(None, stub_day_session(wake0))])
        while engine1.context.state.current_time < push_ev.due_at - 120:
            nxt = engine1.scheduling_state().next_event_at
            engine1.advance(int(nxt.timestamp()) - engine1.context.state.current_time, nxt)
        slp_act = next(iter(engine1.context.state.activities.values()))
        wake1 = wakeup_for(engine1)
        sb1 = engine1.open_sandbox(wake1)
        sb1.dispatch_world_tool("conclude_activity", conclude_request(slp_act.name, summary="醒来"), action_identity("c-slp", 1))
        sb1.dispatch_world_tool(SIDE_TOOL, use_app("哔哩哔哩", detail="看唯一条目"), action_identity("open-sole", 2))
        out1 = sb1.finish_wakeup(None, stub_day_session(wake1))
        t1 = engine1.prepare_interact_filters([out1])
        engine1.stage_content_filters([ContentFilterOutcome(
            task_key=t1[0].task_key, channel="interact", agent_id=1, app_id="bilibili",
            mode="single", selected_ids=("c-sole",), reason="单条播放", batch_index=0,
        )])
        engine1.commit_barrier([out1])
        # 在 push_ev.due_at 时刻，c-sole 完成并释放预留 -> prepare_push_filters 必须发现候选并生成任务。
        due_dt = datetime.fromtimestamp(push_ev.due_at, engine1.scheduling_state().next_event_at.tzinfo)
        push_tasks = engine1.prepare_push_filters(due_dt)
        assert len(push_tasks) == 1
        assert [c.content_id for c in push_tasks[0].candidate_batches[0]] == ["c-sole"]
        engine1.stage_content_filters([ContentFilterOutcome(
            task_key=push_tasks[0].task_key, channel="app_push", agent_id=1, app_id="bilibili",
            mode="push", selected_ids=("c-sole",), reason="完成释放后可推送", batch_index=0,
        )])
        engine1.advance(push_ev.due_at - engine1.context.state.current_time, due_dt)
        push_evts = [
            ev for ev in engine1.context.store.iter_events(engine1.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1 and push_evts[0].data["content_id"] == "c-sole"
    finally:
        engine1.close()

    # 分支 2：browse 队列 [c-1, c-2]（c-1 不可推，c-2 为唯一可推条目）在 APP_PUSH 整点顺播到 c-2 ->
    # 预览必须识别 c-2 被顺播占用而返回空推送任务，随后 advance 静默不推且不触发 Fact Guard 崩溃。
    root2 = copy_environment(tmp_path / "push-preview-autoplay")
    _replace_app_contents(root2, [
        _short_row("c-1", "bilibili", "首条不可推条目", pushable=False),
        _short_row("c-2", "bilibili", "次条唯一可推条目", pushable=True),
    ])
    engine2 = make_engine(tmp_path / "run-autoplay", root2)
    try:
        stage_day_plan(engine2)
        push_ev = next(ev for ev in engine2.context.state.pending_events if ev.kind == ScheduledKind.APP_PUSH)
        wake0 = wakeup_for(engine2)
        sb0 = engine2.open_sandbox(wake0)
        sleep_mins = (push_ev.due_at - 120 - engine2.context.state.current_time) // 60
        sb0.dispatch_world_tool(MAIN_TOOL, sleep(sleep_mins), action_identity("slp-align2", 1))
        engine2.commit_barrier([sb0.finish_wakeup(None, stub_day_session(wake0))])
        while engine2.context.state.current_time < push_ev.due_at - 120:
            nxt = engine2.scheduling_state().next_event_at
            engine2.advance(int(nxt.timestamp()) - engine2.context.state.current_time, nxt)
        slp_act = next(iter(engine2.context.state.activities.values()))
        wake1 = wakeup_for(engine2)
        sb1 = engine2.open_sandbox(wake1)
        sb1.dispatch_world_tool("conclude_activity", conclude_request(slp_act.name, summary="醒来"), action_identity("c-slp2", 1))
        sb1.dispatch_world_tool(SIDE_TOOL, use_app("哔哩哔哩", detail=None), action_identity("open-browse", 2))
        out1 = sb1.finish_wakeup(None, stub_day_session(wake1))
        t1 = engine2.prepare_interact_filters([out1])
        engine2.stage_content_filters([ContentFilterOutcome(
            task_key=t1[0].task_key, channel="interact", agent_id=1, app_id="bilibili",
            mode="browse", selected_ids=("c-1", "c-2"), reason="两连顺播", batch_index=0,
        )])
        engine2.commit_barrier([out1])
        due_dt = datetime.fromtimestamp(push_ev.due_at, engine2.scheduling_state().next_event_at.tzinfo)
        # c-2 将在推进瞬间被 _autoplay 弹出进入 ACTIVE 预留，因此无候选推送，不得发起过滤任务也不得崩溃。
        assert engine2.prepare_push_filters(due_dt) == ()
        engine2.advance(push_ev.due_at - engine2.context.state.current_time, due_dt)
        push_evts = [
            ev for ev in engine2.context.store.iter_events(engine2.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1 and push_evts[0].data["pushed"] is False
    finally:
        engine2.close()
