"""@brief 真实容器互动、共享内容进度与自动接续：系列接下一集，内容 app 的一次使用另按接续顺序接着放。"""
from __future__ import annotations
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
from worldmock.foundation.errors import BusinessRuleError, IntegrityError
from worldmock.recording_engine.events.models import EventDraft, validate_resource_flows
from worldmock.simulation_engine.activities.lifecycle.activities import (
    ActivityStartParams,
    start_activity,
    schedule_feedback,
)
from worldmock.simulation_engine.activities.lifecycle.activity_control import activity_name
from worldmock.simulation_engine.actions.admission import present_location
from worldmock.simulation_engine.scheduling.callbacks.app_push import open_app_push, release_app_pushes
from worldmock.simulation_engine.activities.content.completion_effects import settle_completion_effects
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    autoplay_content,
    next_episode,
    select_content,
)
from worldmock.simulation_engine.activities.content.location_activities import (
    consume_callback_state,
    next_content,
)
from worldmock.simulation_engine.body.palate import Portion, settle_portion
from worldmock.state.world.activity import ActivityState, KitUse
from worldmock.state.world.kinds import ActivityStatus
from worldmock.state.world.agent import ContentProgress
from worldmock.state.world.world import WorldState
from worldmock.foundation.randomness import random_stream
from worldmock.simulation_engine.world.world_updates import _activity_origin, _put_activity, _put_agent

#: 内容缓解档位每实际小时减少的放松或社交需要；地点内容完成效果的一次缓解等于同一档一小时的量，
#: 由 settle_completion 原样交给完成效果结算。
RELIEF_PER_HOUR = {"none": 0.0, "low": 0.10, "medium": 0.30, "high": 0.50}

@dataclass(frozen=True)
class InteractivityRuntime:
    """@brief 内容状态只保存在世界活动与人物共享进度中。"""
    #: 唯一引擎上下文。
    context: object

    def start(self, state: WorldState, pending, row,
              stay_location_id: str | None) -> tuple[WorldState, ActivityState, list[EventDraft]]:
        """@brief 整组已准入后开始一项 interact：内容 app 由引擎在合格内容里推荐一次并打开真实钉住推送，地点按人物
        点名的单元开始。活动放进世界之后先在驿站取件，再为凭状态的单元把本人这个状态减 1；凭的是食材包状态时，同时把
        所用的食材包存进活动。

        :param row: 名称解析出的绑定行（内容 app，或带单元动作行 selected_action 的当前地点）。
        :param stay_location_id: 本轮请求生效之前的停留地点，内容前提按它筛选；与出发同组时是出发地，路上为 None。
        :returns: （世界，开始后世界里的这项活动（凭食材包状态时已存所用的食材包 kit），取件的收货草稿与减 1 的 consume_on_start 草稿）。
        """
        agent = state.agents[pending.agent_id]
        origin = _activity_origin(pending.action_id, pending.wakeup_id, pending.requested_event_id)
        if row["kind"] == "app":
            request = ContentRequest(agent.agent_id, row["object_id"], stay_location_id,
                                     f"activity-{origin.action_id}")
            label, duration, data = self._app_plan(state, agent, request)
        else:
            label, duration, data = self._unit_plan(agent, row["selected_action"])
        params = ActivityStartParams("interact", duration, data=data)
        agent, activity = start_activity(agent, params, state.current_time, origin,
                                         self.context.bodies[agent.agent_id])
        activity = activity.model_copy(update={"name": activity_name("进行", label, state.current_time,
            state.timezone), "media_position_seconds": data.get("start_position_seconds", 0.0)}, deep=True)
        activity = schedule_feedback(activity, state.current_time, self.context.config.activity_feedback_seconds)
        changed = _put_activity(state, agent, activity)
        if data.get("pinned_by_push_id") is not None:
            changed, _ = open_app_push(changed, agent.agent_id, data["app_id"], data["content_id"])
        changed, activity, receipts = self._collect(changed, activity, row)
        changed, consumed = self._consume(changed, activity)
        return changed, changed.activities[activity.activity_id], [*receipts, *consumed]

    def _app_plan(self, state: WorldState, agent, request: ContentRequest) -> tuple[str, int, dict]:
        """@brief 内容 app 的活动名、计划时长与活动数据：在合格内容里抽取一次并从共享位置继续。"""
        app_id, catalog = request.app_id, self.context.catalog
        app = catalog.apps[app_id]
        content, pinned = select_content(catalog, state, request,
                                         random_stream(state.random_state, f"{request.activity_id}:0"))
        progress = agent.content_progress.get(content.content_id)
        position = 0.0 if progress is None else progress.position_seconds
        return app.name, _remaining(content, position), _content_data(content, app_id, position, pinned)

    def _unit_plan(self, agent, action: dict) -> tuple[str, int, dict]:
        """@brief 地点单元的活动名、计划时长与活动数据：活动名用单元名，从单元的下一条内容的共享位置开始，不抽随机数。"""
        contents = [self.context.catalog.contents[key] for key in action["content_ids"]]
        content, position = next_content(contents, agent)
        return action["detail"], _remaining(content, position), _content_data(content, None, position, None)

    def _collect(self, state: WorldState, activity: ActivityState, row) -> tuple:
        """@brief 驿站收货与人物点名的地点单元在同次受理中完成。"""
        place = self.context.catalog.locations.get(row["object_id"]) if row["kind"] == "location" else None
        if place is None or not place.accepts_parcels:
            return state, activity, []
        from worldmock.simulation_engine.commerce.purchase.storefront_runtime import StorefrontRuntime

        changed, receipts = StorefrontRuntime(self.context).collect_parcels(state, activity.agent_id,
                                                                           place.location_id)
        return changed, activity, receipts

    def _consume(self, state: WorldState, activity: ActivityState) -> tuple[WorldState, list[EventDraft]]:
        """@brief 凭状态的地点内容开始时把本人这个回调状态减 1，写一条 consume_on_start 草稿；不凭状态的原样返回。
        凭的是食材包状态时，同时把所用的食材包存进活动（_use_kit）。

        受理已保证减之前不小于 1，不钳位；减后小于 0 是运行故障。只在开始时调用：恢复暂停的活动、自动接续的下一条、
        提前结束与运行截止都不经过这里。回调效果的草稿构造时就要恰一个起因，所以先回链这次开始调用的请求事件，
        受理时由决策协调改指主调用的受理结果（docs/design/04-simulation-engine.md「出行、内容与查询」）。
        """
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
        """@brief 泛型游标已推进后保存实际内容区间，不再另加心理效果；一条放完时按接续顺序接着放或停下。"""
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
        progress = ContentProgress(content_id=content_id, position_seconds=0.0 if completed else after,
            completed_rounds=rounds + int(completed), last_consumed_at=target)
        agent = agent.model_copy(
            update={"content_progress": {**agent.content_progress, content_id: progress}}, deep=True)
        changed.agents[activity.agent_id] = agent
        evidence = {"content_id": content_id, "app_id": activity.data["app_id"],
            "position_before_seconds": before, "position_after_seconds": after,
            "completed": completed, "completed_rounds_after": progress.completed_rounds, "completion_effects": None}
        if completed:
            changed = release_app_pushes(changed, agent.agent_id, content_id)
            activity = self._complete_content(changed, activity, content, progress.completed_rounds)
            changed.activities[activity.activity_id] = activity
        return changed, evidence

    def settle_completion(self, state: WorldState, activity: ActivityState,
                          evidence: dict | None) -> tuple[WorldState, dict | None, list[dict]]:
        """@brief 刚做完的地点内容写了 completion_effects 时，在这一秒共同身体结算之后结算一次完成效果；写了 food 的内容
        另吃下一份（_meal_portion 决定记在谁头上），胃口结论作为第四个成员 palate 写进 completion_effects，那一笔的分录
        接在完成效果分录之后。

        读冻结目录里 evidence 指的那条内容（系列是刚做完的那一集，不是接下来那一集）；evidence 为空、completed 不为真
        或这条内容没有声明时原样返回。结算的身体写回人物，证据写进内容证据的 completion_effects，分录已由结算自己取走，
        盖上人物身份后返回，由时间推进排在这条 activity_progress 的 resource_flows 最前
        （docs/design/04-simulation-engine.md「出行、内容与查询」）。

        :param evidence: advance 返回的内容证据。
        :returns: （世界，内容证据，分录字典列表）。
        """
        if evidence is None or not evidence["completed"]:
            return state, evidence, []
        effects = self.context.catalog.contents[evidence["content_id"]].completion_effects
        if effects is None:
            return state, evidence, []
        agent = state.agents[activity.agent_id]
        body, settled, entries = settle_completion_effects(
            agent.body, effects, self.context.bodies[agent.agent_id], RELIEF_PER_HOUR)
        agent = agent.model_copy(update={"body": body}, deep=True)
        flows = [{"resource": entry.resource, "owner": f"agent:{agent.agent_id}", "direction": entry.direction,
                  "amount": entry.amount, "cause": entry.cause} for entry in entries]
        palate = None
        if effects.food is not None:
            agent, palate, eaten = settle_portion(agent, self.context.persona_by_id[agent.agent_id].tastes,
                                                  _meal_portion(activity, evidence["content_id"]),
                                                  state.current_time)
            flows.extend(eaten)
        content = {**evidence, "completion_effects": {**settled, "palate": palate}}
        return _put_agent(state, agent), content, validate_resource_flows(flows)

    def _complete_content(self, state: WorldState, activity: ActivityState, content, rounds: int) -> ActivityState:
        """@brief 一条放完：记进 played，再按接续顺序找下一条，接上时同一项活动继续，找不到时照旧停下等收尾。

        先找同一系列的下一集（app 使用与在地点做的事都这样）；没有下一集时，只有一次 app 使用另按接续顺序挑同一 app 的
        另一部开始了的系列或没看过的单条（_autoplay）。接上任何一条都把 draw_index 加一。
        """
        played = [*activity.data["played"], {"content_id": content.content_id,
            "from_position": activity.data["start_position_seconds"], "to_position": content.duration_seconds}]
        activity = activity.model_copy(update={"data": {**activity.data, "played": played}}, deep=True)
        agent = state.agents[activity.agent_id]
        index = activity.data["draw_index"] + 1
        stay_id = present_location(state, activity.agent_id)
        stay = None if stay_id is None else self.context.catalog.locations[stay_id]
        local_moment = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone))
        upcoming = next_episode(self.context.catalog, agent, content, rounds, (stay, local_moment))
        if upcoming is None and activity.data["app_id"] is not None:
            upcoming = self._autoplay(state, activity, content, index)
        if upcoming is None:
            return activity
        return self._continue(activity, upcoming, agent, index)

    def _autoplay(self, state: WorldState, activity: ActivityState, content, index: int):
        """@brief 一次 app 使用的接续抽取：按这一秒本人的停留判定合格，随机流键是活动身份加加一后的 draw_index。

        停留在这一秒结算活动的过程中求值，到达那一秒仍是路上（会话在活动结算之后才切换）。
        :param content: 刚放完的那一条，写进请求的 previous_content_id。
        :param index: 加一之后的 draw_index。
        :returns: 接着放的那一条，没有可接的时为 None。
        """
        stay = present_location(state, activity.agent_id)
        request = ContentRequest(activity.agent_id, activity.data["app_id"], stay, activity.activity_id,
                                 content.content_id)
        stream = random_stream(state.random_state, f"{activity.activity_id}:{index}")
        return autoplay_content(self.context.catalog, state, request, stream)

    def _continue(self, activity: ActivityState, upcoming, agent, index: int) -> ActivityState:
        """@brief 接上下一条：同一项活动回到进行中，从这一条保存的位置接着放，played 与受理事件带过去，反馈重排。

        :param upcoming: 接着放的那一条。
        :param index: 加一之后的 draw_index。
        """
        previous = agent.content_progress.get(upcoming.content_id)
        position = 0.0 if previous is None else previous.position_seconds
        data = _content_data(upcoming, activity.data["app_id"], position, None)
        data.update(draw_index=index, played=activity.data["played"],
                    accepted_event_id=activity.data["accepted_event_id"])
        remaining = _remaining(upcoming, position)
        result = activity.model_copy(update={"data": {"action": "interact", **data},
            "media_position_seconds": position, "status": ActivityStatus.ACTIVE, "ended_at": None,
            "planned_end_at": activity.last_settled_at + remaining,
            "planned_duration_seconds": activity.elapsed_seconds + remaining, "boundary_type": None}, deep=True)
        return schedule_feedback(result, result.last_settled_at, self.context.config.activity_feedback_seconds)

    def resume(self, state: WorldState, activity: ActivityState) -> WorldState:
        """@brief 恢复实际共享位置，不抽取另一条内容。"""
        content_id = activity.data["content_id"]
        content = self.context.catalog.contents.get(content_id)
        if content is None:
            logging.error("Persisted activity target is invalid")
            raise IntegrityError("Persisted activity target is invalid")
        progress = state.agents[activity.agent_id].content_progress.get(content_id)
        position = 0.0 if progress is None else progress.position_seconds
        remaining = _remaining(content, position)
        data = {**activity.data, "start_position_seconds": position}
        result = activity.model_copy(update={"data": data, "media_position_seconds": position,
            "planned_duration_seconds": activity.elapsed_seconds + remaining,
            "planned_end_at": state.current_time + remaining}, deep=True)
        return state.model_copy(update={"activities": {**state.activities, activity.activity_id: result}}, deep=True)

def _remaining(content, position: float) -> int:
    """@brief 内容余量按整秒向上取整，不添加目录没有声明的上限。"""
    return math.ceil(content.duration_seconds - position)

def _content_data(content, app_id: str | None, position: float, pinned: str | None) -> dict:
    """@brief 内容快照只携带实际容器、进度、强度与独立效果。"""
    return {"app_id": app_id, "content_id": content.content_id, "start_position_seconds": position,
        "pinned_by_push_id": pinned, "draw_index": 0, "played": [], "exertion": content.exertion,
        "relaxation_relief_per_hour": RELIEF_PER_HOUR[content.relaxation_relief],
        "social_relief_per_hour": RELIEF_PER_HOUR[content.social_relief]}

def _use_kit(state: WorldState, activity_id: str, kit_state: str) -> WorldState:
    """@brief 开始凭食材包状态的事：把本人这个状态最近一次被商品重置的记录抄一份存进活动；从没被重置过时存家里原有的食材。"""
    activity = state.activities[activity_id]
    record = state.agents[activity.agent_id].kit_resets.get(kit_state)
    kit = KitUse(goods_id=None, received_at=None) if record is None else record.model_copy()
    used = activity.model_copy(update={"kit": kit})
    return state.model_copy(update={"activities": {**state.activities, activity_id: used}}, deep=True)

def _meal_portion(activity: ActivityState, content_id: str) -> Portion:
    """@brief 做完供餐的事吃下的一份：活动存着收到的食材包时记在那件食材包商品头上，否则记在刚做完的这条内容头上；
    没有卖出商铺，没有品质（按中计）。"""
    kit = activity.kit
    if kit is not None and kit.goods_id is not None:
        return Portion(kind="goods", key=kit.goods_id, store_id=None, quality=None)
    return Portion(kind="contents", key=content_id, store_id=None, quality=None)
