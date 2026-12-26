"""@brief 真实容器互动、按需内容过滤提交、共享内容进度与已审短队列零调用顺播。"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.foundation.errors import BusinessRuleError, IntegrityError, ProtocolError
from worldmock.recording_engine.events.models import EventDraft, validate_resource_flows
from worldmock.simulation_engine.actions.admission import present_location
from worldmock.simulation_engine.activities.content.completion_effects import settle_completion_effects
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    _position,
    _rounds,
    eligible_contents,
    next_episode,
    pinned_push_content,
    reserved_content_ids,
)
from worldmock.simulation_engine.activities.content.location_activities import (
    consume_callback_state,
    next_content,
)
from worldmock.simulation_engine.activities.lifecycle.activities import (
    ActivityStartParams,
    schedule_feedback,
    start_activity,
)
from worldmock.simulation_engine.activities.lifecycle.activity_control import activity_name
from worldmock.simulation_engine.body.craving import pulse_content_cues
from worldmock.simulation_engine.body.palate import Portion, settle_portion
from worldmock.simulation_engine.observation.wording.content_prerequisite import (
    content_units,
    prerequisite_unmet,
    unit_target_episode,
)
from worldmock.simulation_engine.scheduling.callbacks.app_push import open_app_push, release_app_pushes
from worldmock.simulation_engine.world.world_updates import _activity_origin, _put_activity, _put_agent
from worldmock.state.decisions.content_filter import ContentFilterOutcome
from worldmock.state.interaction.content_filter_requests import validate_content_filter_selection
from worldmock.state.world.activity import ActivityState, KitUse
from worldmock.state.world.agent import ContentProgress
from worldmock.state.world.kinds import ActivityStatus
from worldmock.state.world.world import WorldState

_LOGGER = logging.getLogger(__name__)
#: 内容缓解档位每实际小时减少的放松或社交需要；地点内容完成效果的一次缓解等于同一档一小时的量，
#: 由 settle_completion 原样交给完成效果结算。
RELIEF_PER_HOUR = {"none": 0.0, "low": 0.10, "medium": 0.30, "high": 0.50}


class ContentFilterEmptyError(BusinessRuleError):
    """@brief 内容过滤重抽耗尽后无合格内容可播放时的专用业务拒绝异常。"""

    def __init__(self, app_name: str, *, has_detail: bool = False) -> None:
        """@brief 绑定被拒绝的内容应用显示名，并按是否带细分意图区分公开原因与下一步引导。"""
        super().__init__("CONTENT_PREREQUISITE_UNMET")
        self.app_name = app_name
        self.has_detail = has_detail
        if has_detail:
            self.public_reason = (
                f"No content in {app_name} currently matches this specific detail; "
                f"other content in {app_name} remains available."
            )
            self.suggested = {
                "next_step": f"Browse {app_name} with detail=null, try a broader topic, or choose another action.",
            }
        else:
            self.public_reason = f"No suitable new content is currently available in {app_name}."
            self.suggested = None


@dataclass(frozen=True)
class InteractivityRuntime:
    """@brief 内容状态只保存在世界活动与人物共享进度中。"""

    #: 唯一引擎上下文。
    context: Any

    def start(
        self,
        state: WorldState,
        pending: Any,
        row: dict,
        stay_location_id: str | None,
    ) -> tuple[WorldState, ActivityState, list[EventDraft]]:
        """@brief 整组已准入后开始一项 interact：内容 app 消费已审过滤结果或钉住推送，地点按点名单元开始。

        @param state 当前世界状态副本。
        @param pending 当前工具调用（含 sandbox_preview 标志）。
        @param row 名称解析出的绑定行（内容 app 或带单元动作行的当前地点）。
        @param stay_location_id 本轮请求生效之前的停留地点，内容前提按它筛选；路上为 None。
        @return (新世界状态, 刚创建的活动, 附带收货与消耗草稿列表)。
        """
        agent = state.agents[pending.agent_id]
        origin = _activity_origin(pending.action_id, pending.wakeup_id, pending.requested_event_id)
        if row["kind"] == "app":
            request = ContentRequest(agent.agent_id, row["object_id"], stay_location_id, f"activity-{origin.action_id}")
            label, duration, data, queue, autoplay = self._app_plan(state, agent, request, pending)
        else:
            label, duration, data = self._unit_plan(agent, row["selected_action"])
            queue, autoplay = (), True
        params = ActivityStartParams("interact", duration, data=data)
        agent, activity = start_activity(agent, params, state.current_time, origin, self.context.bodies[agent.agent_id])
        activity = activity.model_copy(
            update={
                "name": activity_name("进行", label, state.current_time, state.timezone),
                "media_position_seconds": data.get("start_position_seconds", 0.0),
                "approved_queue": queue,
                "autoplay_enabled": autoplay,
            },
            deep=True,
        )
        activity = schedule_feedback(activity, state.current_time, self.context.config.activity_feedback_seconds)
        changed = _put_activity(state, agent, activity)
        if data.get("pinned_by_push_id") is not None:
            changed, _ = open_app_push(changed, agent.agent_id, data["app_id"], data["content_id"])
        changed, activity, receipts = self._collect(changed, activity, row)
        changed, consumed = self._consume(changed, activity)
        return changed, changed.activities[activity.activity_id], [*receipts, *consumed]

    def _app_plan(
        self,
        state: WorldState,
        agent: Any,
        request: ContentRequest,
        pending: Any,
    ) -> tuple[str, int, dict, tuple[str, ...], bool]:
        """@brief 构造内容 app 的启动计划：钉住推送直通、沙盒预览占位，或权威消费过滤结果并执行 Fact Guard。"""
        app_id, catalog = request.app_id, self.context.catalog
        app = catalog.apps[app_id]
        contents = eligible_contents(catalog, state, request)
        pinned = pinned_push_content(contents, state, request)
        if pending.request.get("detail") is None and pinned is not None:
            content, push_id = pinned
            position = _position(agent, content)
            return (
                app.name, _remaining(content, position),
                _content_data(content, app_id, position, push_id), (), False,
            )
        reps = _eligible_representatives(contents, agent)
        if pending.sandbox_preview:
            if not reps:
                _LOGGER.error("No eligible content representative in app %s during sandbox preview", app_id)
                raise ContentFilterEmptyError(app.name)
            first = reps[0]
            position = _position(agent, first)
            return app.name, _remaining(first, position), _content_data(first, app_id, position, None), (), False
        label, duration, data, queue, autoplay = self._staged_app_plan(agent, app, reps, pending)
        if pinned is not None and data["content_id"] == pinned[0].content_id:
            data = {**data, "pinned_by_push_id": pinned[1]}
        return label, duration, data, queue, autoplay

    def _staged_app_plan(
        self,
        agent: Any,
        app: Any,
        reps: list[Any],
        pending: Any,
    ) -> tuple[str, int, dict, tuple[str, ...], bool]:
        """@brief 权威重放阶段弹出并核验暂存的内容过滤结论，构建首条播放与已审顺播队列。"""
        key = f"interact:{pending.action_id}"
        staged = self.context.staged_content_filters.pop(key, None)
        if staged is None:
            _LOGGER.error("Missing staged content filter outcome for action %s", pending.action_id)
            raise ProtocolError(f"Missing staged content filter outcome for action {pending.action_id}")
        if staged.mode == "empty" or not staged.selected_ids:
            _LOGGER.error("Content filter returned empty outcome for app %s action %s", app.app_id, pending.action_id)
            has_detail = bool((pending.request.get("detail") or "").strip())
            raise ContentFilterEmptyError(app.name, has_detail=has_detail)
        reps_by_id = {item.content_id: item for item in reps}
        _verify_staged_interact(staged, app.app_id, agent.agent_id, reps_by_id, pending.request.get("detail"))
        first = reps_by_id[staged.selected_ids[0]]
        position = _position(agent, first)
        approved_queue = () if staged.mode == "single" else tuple(staged.selected_ids[1:])
        autoplay_enabled = staged.mode == "browse"
        return (
            app.name,
            _remaining(first, position),
            _content_data(first, app.app_id, position, None),
            approved_queue,
            autoplay_enabled,
        )

    def _unit_plan(self, agent: Any, action: dict) -> tuple[str, int, dict]:
        """@brief 地点单元的活动名、计划时长与活动数据：活动名用单元名，从单元的下一条内容的共享位置开始，不抽随机数。"""
        contents = [self.context.catalog.contents[key] for key in action["content_ids"]]
        content, position = next_content(contents, agent)
        return action["detail"], _remaining(content, position), _content_data(content, None, position, None)

    def _collect(self, state: WorldState, activity: ActivityState, row: dict) -> tuple:
        """@brief 驿站收货与人物点名的地点单元在同次受理中完成。"""
        place = self.context.catalog.locations.get(row["object_id"]) if row["kind"] == "location" else None
        if place is None or not place.accepts_parcels:
            return state, activity, []
        from worldmock.simulation_engine.commerce.purchase.storefront_runtime import StorefrontRuntime

        changed, receipts = StorefrontRuntime(self.context).collect_parcels(
            state, activity.agent_id, place.location_id,
        )
        return changed, activity, receipts

    def _consume(self, state: WorldState, activity: ActivityState) -> tuple[WorldState, list[EventDraft]]:
        """@brief 凭状态的地点内容开始时把本人这个回调状态减 1，写一条 consume_on_start 草稿；不凭状态的原样返回。"""
        content = self.context.catalog.contents[activity.data["content_id"]]
        if content.consumes_state is None:
            return state, []
        changed, draft = consume_callback_state(
            state, activity.agent_id, content.consumes_state,
            (activity.origin_request_event_id, content.content_id),
        )
        if content.consumes_state in self.context.catalog.kit_states():
            changed = _use_kit(changed, activity.activity_id, content.consumes_state)
        return changed, [draft]

    def advance(self, state: WorldState, activity: ActivityState, target: int) -> tuple[WorldState, dict | None]:
        """@brief 泛型游标已推进后保存实际内容区间，不再另加心理效果；一条放完时按队列或同系列下一集接续。"""
        content_id = activity.data["content_id"]
        content = self.context.catalog.contents[content_id]
        changed = state.model_copy(deep=True)
        agent = changed.agents[activity.agent_id]
        previous = agent.content_progress.get(content_id)
        before = activity.data["start_position_seconds"] if previous is None else previous.position_seconds
        rounds = 0 if previous is None else previous.completed_rounds
        after = min(float(content.duration_seconds), activity.media_position_seconds)
        if after <= before:
            return state, None
        completed = after >= content.duration_seconds
        progress = ContentProgress(
            content_id=content_id,
            position_seconds=0.0 if completed else after,
            completed_rounds=rounds + int(completed),
            last_consumed_at=target,
        )
        agent = agent.model_copy(
            update={"content_progress": {**agent.content_progress, content_id: progress}}, deep=True,
        )
        changed.agents[activity.agent_id] = agent
        evidence = {
            "content_id": content_id,
            "app_id": activity.data["app_id"],
            "position_before_seconds": before,
            "position_after_seconds": after,
            "completed": completed,
            "completed_rounds_after": progress.completed_rounds,
            "completion_effects": None,
        }
        if completed:
            changed = release_app_pushes(changed, agent.agent_id, content_id)
            activity = self._complete_content(changed, activity, content, progress.completed_rounds)
            changed.activities[activity.activity_id] = activity
        return changed, evidence

    def settle_completion(
        self,
        state: WorldState,
        activity: ActivityState,
        evidence: dict | None,
    ) -> tuple[WorldState, dict | None, list[dict]]:
        """@brief 刚做完的内容先触发内容线索蓄能，地点内容写了 completion_effects 时再结算完成效果与口味。"""
        if evidence is None or not evidence["completed"]:
            return state, evidence, []
        content_item = self.context.catalog.contents[evidence["content_id"]]
        pulsed = pulse_content_cues(state, self.context.inputs, activity.agent_id, content_item)
        state = _put_agent(state, pulsed)
        effects = content_item.completion_effects
        if effects is None:
            return state, evidence, []
        agent = state.agents[activity.agent_id]
        body, settled, entries = settle_completion_effects(
            agent.body, effects, self.context.bodies[agent.agent_id], RELIEF_PER_HOUR,
        )
        agent = agent.model_copy(update={"body": body}, deep=True)
        flows = [
            {
                "resource": entry.resource,
                "owner": f"agent:{agent.agent_id}",
                "direction": entry.direction,
                "amount": entry.amount,
                "cause": entry.cause,
            }
            for entry in entries
        ]
        palate = None
        if effects.food is not None:
            drives = self.context.persona_by_id[agent.agent_id].psychology.drives
            agent, palate, eaten = settle_portion(
                agent, drives, _meal_portion(activity, evidence["content_id"]), state.current_time,
            )
            flows.extend(eaten)
        content = {**evidence, "completion_effects": {**settled, "palate": palate}}
        return _put_agent(state, agent), content, validate_resource_flows(flows)

    def _complete_content(self, state: WorldState, activity: ActivityState, content: Any, rounds: int) -> ActivityState:
        """@brief 一条放完：记进 played；地点内容续播同系列下一集，内容 app 按 autoplay_enabled 与 approved_queue 顺播。"""
        played = [
            *activity.data["played"],
            {
                "content_id": content.content_id,
                "from_position": activity.data["start_position_seconds"],
                "to_position": content.duration_seconds,
            },
        ]
        activity = activity.model_copy(update={"data": {**activity.data, "played": played}}, deep=True)
        agent = state.agents[activity.agent_id]
        index = activity.data["draw_index"] + 1
        if activity.data["app_id"] is None:
            stay_id = present_location(state, activity.agent_id)
            stay = None if stay_id is None else self.context.catalog.locations[stay_id]
            local_moment = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone))
            upcoming = next_episode(self.context.catalog, agent, content, rounds, (stay, local_moment))
            return activity if upcoming is None else self._continue(activity, upcoming, agent, index)
        if not activity.autoplay_enabled:
            return activity
        upcoming, remaining_queue = self._autoplay(state, activity)
        if upcoming is None:
            return activity.model_copy(update={"approved_queue": ()}, deep=True)
        continued = self._continue(activity, upcoming, agent, index)
        return continued.model_copy(update={"approved_queue": remaining_queue}, deep=True)

    def _autoplay(self, state: WorldState, activity: ActivityState) -> tuple[Any | None, tuple[str, ...]]:
        """@brief 沿已审顺播队列顺序弹出下一条仍满足当刻停留前提、未耗尽且未预留的内容，不盲抽新条目。"""
        stay = present_location(state, activity.agent_id)
        stay_loc = None if stay is None else self.context.catalog.locations[stay]
        local_moment = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone))
        request = ContentRequest(activity.agent_id, activity.data["app_id"], stay, activity.activity_id)
        reserved = reserved_content_ids(state, request)
        agent = state.agents[activity.agent_id]
        queue = list(activity.approved_queue)
        while queue:
            cid = queue.pop(0)
            item = self.context.catalog.contents.get(cid)
            if item is None or cid in reserved:
                continue
            if not item.repeatable and _rounds(agent, item) >= 1:
                continue
            if prerequisite_unmet(item, stay_loc, local_moment):
                continue
            return item, tuple(queue)
        return None, ()

    def _continue(self, activity: ActivityState, upcoming: Any, agent: Any, index: int) -> ActivityState:
        """@brief 接上下一条：同一项活动回到进行中，从这一条保存的位置接着放，played 与受理事件带过去，反馈重排。"""
        previous = agent.content_progress.get(upcoming.content_id)
        position = 0.0 if previous is None else previous.position_seconds
        data = _content_data(upcoming, activity.data["app_id"], position, None)
        data.update(
            draw_index=index,
            played=activity.data["played"],
            accepted_event_id=activity.data["accepted_event_id"],
        )
        remaining = _remaining(upcoming, position)
        result = activity.model_copy(
            update={
                "data": {"action": "interact", **data},
                "media_position_seconds": position,
                "status": ActivityStatus.ACTIVE,
                "ended_at": None,
                "planned_end_at": activity.last_settled_at + remaining,
                "planned_duration_seconds": activity.elapsed_seconds + remaining,
                "boundary_type": None,
            },
            deep=True,
        )
        return schedule_feedback(result, result.last_settled_at, self.context.config.activity_feedback_seconds)

    def resume(self, state: WorldState, activity: ActivityState) -> WorldState:
        """@brief 恢复实际共享位置，不抽取另一条内容。"""
        content_id = activity.data["content_id"]
        content = self.context.catalog.contents.get(content_id)
        if content is None:
            _LOGGER.error("Persisted activity target is invalid")
            raise IntegrityError("Persisted activity target is invalid")
        progress = state.agents[activity.agent_id].content_progress.get(content_id)
        position = 0.0 if progress is None else progress.position_seconds
        remaining = _remaining(content, position)
        data = {**activity.data, "start_position_seconds": position}
        result = activity.model_copy(
            update={
                "data": data,
                "media_position_seconds": position,
                "planned_duration_seconds": activity.elapsed_seconds + remaining,
                "planned_end_at": state.current_time + remaining,
            },
            deep=True,
        )
        return state.model_copy(update={"activities": {**state.activities, activity.activity_id: result}}, deep=True)


def _eligible_representatives(contents: tuple[Any, ...], agent: Any) -> list[Any]:
    """@brief 提取按内容身份升序排列的未耗尽合格代表集列表。"""
    found = [target for unit in content_units(contents) if (target := unit_target_episode(unit, agent)) is not None]
    return sorted(found, key=lambda item: item.content_id)


def _verify_staged_interact(
    staged: ContentFilterOutcome,
    app_id: str,
    agent_id: int,
    reps_by_id: dict[str, Any],
    detail: str | None,
) -> None:
    """@brief 主线程 Fact Guard 二次核验：校验通道、归属、模式与全部 selected_ids 属于当刻合法代表集。"""
    if staged.channel != "interact" or staged.agent_id != agent_id or staged.app_id != app_id:
        _LOGGER.error("Staged interact filter outcome target mismatch for app %s agent %d", app_id, agent_id)
        raise ProtocolError("Staged interact filter outcome target mismatch")
    if staged.mode not in ("single", "browse"):
        _LOGGER.error("Staged interact filter outcome has invalid mode %r for app %s", staged.mode, app_id)
        raise ProtocolError("Staged interact filter outcome mode is invalid")
    if detail is not None and staged.mode != "single":
        _LOGGER.error("Staged interact filter outcome returned %r for purposeful intent in app %s", staged.mode, app_id)
        raise ProtocolError("Purposeful interact filter outcome must use single mode")
    try:
        validate_content_filter_selection(staged.mode, staged.selected_ids)
    except ValueError as error:
        _LOGGER.error("Staged interact filter selection invalid for app %s: %s", app_id, error)
        raise ProtocolError(str(error)) from error
    missing = [cid for cid in staged.selected_ids if cid not in reps_by_id]
    if missing:
        _LOGGER.error("Fact guard rejected ineligible interact content ids %s for app %s", missing, app_id)
        raise ProtocolError("Fact guard rejected ineligible interact content ids")


def _remaining(content: Any, position: float) -> int:
    """@brief 内容余量按整秒向上取整，不添加目录没有声明的上限。"""
    return math.ceil(content.duration_seconds - position)


def _content_data(content: Any, app_id: str | None, position: float, pinned: str | None) -> dict:
    """@brief 内容快照只携带实际容器、进度、强度与独立效果。"""
    return {
        "app_id": app_id,
        "content_id": content.content_id,
        "start_position_seconds": position,
        "pinned_by_push_id": pinned,
        "draw_index": 0,
        "played": [],
        "exertion": content.exertion,
        "relaxation_relief_per_hour": RELIEF_PER_HOUR[content.relaxation_relief],
        "social_relief_per_hour": RELIEF_PER_HOUR[content.social_relief],
    }


def _use_kit(state: WorldState, activity_id: str, kit_state: str) -> WorldState:
    """@brief 开始凭食材包状态的事：把本人这个状态最近一次被商品重置的记录抄一份存进活动；从没被重置过时存家里原有的食材。"""
    activity = state.activities[activity_id]
    record = state.agents[activity.agent_id].kit_resets.get(kit_state)
    kit = KitUse(goods_id=None, received_at=None) if record is None else record.model_copy()
    used = activity.model_copy(update={"kit": kit})
    return state.model_copy(update={"activities": {**state.activities, activity_id: used}}, deep=True)


def _meal_portion(activity: ActivityState, content_id: str) -> Portion:
    """@brief 做完供餐的事吃下的一份：活动存着收到的食材包时记在那件食材包商品头上，否则记在刚做完的这条内容头上。"""
    kit = activity.kit
    if kit is not None and kit.goods_id is not None:
        return Portion(kind="goods", key=kit.goods_id, store_id=None, quality=None)
    return Portion(kind="contents", key=content_id, store_id=None, quality=None)
