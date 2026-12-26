"""@brief ask_assistant 受理、会话滑窗维护、轻量处境快照组装、双重 Fact Guard 与完成结算。"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Sequence
from typing import Any

from pydantic import ValidationError

from worldmock.configuration.inputs.models import resolve_assistant_profile_id
from worldmock.configuration.persona.role import compile_persona_role
from worldmock.configuration.persona.work_schedule import duty, tomorrow
from worldmock.exchange_engine.definitions.constants import CRAVING_SEARCH_PULSE, WEATHER_LABELS
from worldmock.exchange_engine.definitions.types import GOODS_CATEGORY_LABELS
from worldmock.foundation.errors import ProtocolError
from worldmock.foundation.randomness import random_stream
from worldmock.foundation.time.calendar import clock_window_hours
from worldmock.foundation.time.readable import duration_phrase, iso_time, local_date, money_phrase
from worldmock.recording_engine.events.models import EventDraft
from worldmock.resource_engine.catalog.travel_methods import travel_method
from worldmock.simulation_engine.actions import admission
from worldmock.simulation_engine.actions.name_resolution import resolution_data, resolve_assistant_app
from worldmock.simulation_engine.actions.start_group import ToolInvocation, frozen_observation
from worldmock.simulation_engine.activities.assistant.assistant_context import AssistantContextView
from worldmock.simulation_engine.activities.lifecycle import activity_control, sessions
from worldmock.simulation_engine.activities.lifecycle.activities import ActivityStartParams, start_activity
from worldmock.simulation_engine.activities.search.search_activity import (
    SUBSESSION_EVIDENCE_TYPES,
    answer_goods_rows,
    match_due_outcomes,
)
from worldmock.simulation_engine.activities.search.search_catalog import (
    project_place_row,
    validate_fact_ids,
)
from worldmock.simulation_engine.activities.travel.navigation_foreground import settle_navigation
from worldmock.simulation_engine.body import felt
from worldmock.simulation_engine.body.craving import craving_lists, pulse_goods_cues
from worldmock.simulation_engine.body.palate import palate_lists
from worldmock.simulation_engine.commerce.purchase.order_apps import order_app_ids
from worldmock.simulation_engine.evidence.actions import _activity_terminal_draft, require_origin_action
from worldmock.simulation_engine.observation.layers import projection
from worldmock.simulation_engine.observation.layers.environment_layer import _BODY_KEYS
from worldmock.simulation_engine.observation.layers.progress_layer import order_label
from worldmock.simulation_engine.observation.layers.todo_layer import ORDER_ROW_LIMIT, open_orders, visible_goals
from worldmock.simulation_engine.observation.wording.activity_titles import (
    activity_snapshot,
    progress_snapshot,
    title_index,
)
from worldmock.simulation_engine.observation.wording.guidance import Refusal
from worldmock.simulation_engine.scheduling.clock.weather import current_temperature_c, current_weather
from worldmock.simulation_engine.scheduling.plans import errands
from worldmock.simulation_engine.world.context import EngineContext
from worldmock.simulation_engine.world.world_updates import _activity_origin, _put_activity, place_names
from worldmock.state.decisions.barrier import (
    MAX_ASSISTANT_THREAD_TURNS,
    AssistantCommitReceipt,
    AssistantSessionOutcome,
    AssistantTaskSpec,
    AssistantThreadState,
    AssistantTurnRecord,
)
from worldmock.state.decisions.results import ActionResult
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.assistant_requests import validate_assistant_reply
from worldmock.state.interaction.request_errors import argument_report
from worldmock.state.interaction.requests import AskAssistantRequest
from worldmock.state.planning.schedule import epoch_clock
from worldmock.state.world.activity import ActivityState
from worldmock.state.world.agent import AgentState
from worldmock.state.world.kinds import ActionStatus, ActivityKind, ActivityStatus
from worldmock.state.world.world import WorldState

_LOGGER = logging.getLogger(__name__)
#: ask_assistant 个人助手咨询耗时闭区间秒数。
ASSISTANT_SECONDS_MIN = 60
ASSISTANT_SECONDS_MAX = 240


def assistant_seconds(random_state: str, action_id: str) -> int:
    """@brief 按 assistant-duration:{action_id} 随机流在 60 到 240 秒之间抽取咨询耗时。"""
    return random_stream(random_state, f"assistant-duration:{action_id}").randint(
        ASSISTANT_SECONDS_MIN, ASSISTANT_SECONDS_MAX,
    )


def due_assistant_activities(state: WorldState) -> tuple[ActivityState, ...]:
    """@brief 返回到达或超过计划结束时刻、仍在进行中等待个人助手子会话完成的活动。"""
    if state.current_time >= state.end_time:
        return ()
    return tuple(sorted(
        (
            item
            for item in state.activities.values()
            if item.kind == ActivityKind.ASSISTANT
            and item.status == ActivityStatus.ACTIVE
            and item.planned_end_at <= state.current_time
        ),
        key=lambda item: (item.planned_end_at, item.agent_id, item.activity_id),
    ))


def resolve_anchor_location(state: WorldState, agent_id: int) -> tuple[str, bool]:
    """@brief 解析个人助手目录锚点：原地停留取当前地点，出行在途取进行中行程的目的地地点。"""
    if admission.present_location(state, agent_id) is not None:
        return state.agents[agent_id].location_id, False
    travel = _active_travel(state, agent_id)
    if travel is not None and travel.destination_id is not None:
        return travel.destination_id, True
    return state.agents[agent_id].location_id, True


def _active_travel(state: WorldState, agent_id: int) -> ActivityState | None:
    """@brief 查找指定人物当前处于进行中的出行活动。"""
    return next(
        (
            item
            for item in state.activities.values()
            if item.agent_id == agent_id
            and item.kind == ActivityKind.TRAVEL
            and item.status == ActivityStatus.ACTIVE
        ),
        None,
    )


def start_assistant(
    context: EngineContext,
    state: WorldState,
    pending: ToolInvocation,
) -> tuple[WorldState, ActionResult]:
    """@brief 校验并受理 ask_assistant，维护应用会话头并建立占副槽位的个人助手活动。"""
    request = _validate_assistant_request(pending)
    agent_id = pending.agent_id
    observed = frozen_observation(pending)
    names = {row["activity_id"]: row["name"] for row in observed.get("activity_bindings", [])}
    open_acts = activity_control.open_activities(state, agent_id)
    waiting = activity_control.pending_conclusions(open_acts)
    if waiting:
        _LOGGER.error("ask_assistant rejected because pending conclusions exist for agent %d", agent_id)
        raise activity_control.conclusion_required(waiting, names)
    app_id, resolved, app_refusal = resolve_assistant_app(context.catalog, request)
    if app_refusal is not None or app_id is None:
        assert app_refusal is not None
        _LOGGER.error("ask_assistant app resolution refused: %s", app_refusal.reason)
        raise app_refusal.error()
    adm_ctx = admission.Context(state, agent_id, open_acts, place_names(context.catalog), names, context.inputs)
    slot_refusal = admission.assistant_refusal(adm_ctx)
    if slot_refusal is not None:
        _LOGGER.error("ask_assistant admission refused: %s", slot_refusal.reason)
        raise slot_refusal.error()
    return _create_assistant_activity(context, state, pending, request, (app_id, resolved))


def _validate_assistant_request(pending: ToolInvocation) -> AskAssistantRequest:
    """@brief 用严格 AskAssistantRequest 校验工具入参。"""
    try:
        return AskAssistantRequest.model_validate(pending.request)
    except ValidationError as error:
        _LOGGER.error("ask_assistant validation failed: %s", error)
        report = argument_report(ASSISTANT_TOOL, error, AskAssistantRequest, pending.request, "ACTION_REQUEST_INVALID")
        raise Refusal("ACTION_REQUEST_INVALID", report.reason, fix=report.fix or "", items=report.items).error()


def _create_assistant_activity(
    context: EngineContext,
    state: WorldState,
    pending: ToolInvocation,
    request: AskAssistantRequest,
    resolved_app: tuple[str, tuple[dict[str, str], ...]],
) -> tuple[WorldState, ActionResult]:
    """@brief 更新个人助手会话状态机、抽取咨询时长并写入活动与当前停留或路程会话。"""
    app_id, resolved = resolved_app
    agent, thread_id, thread_turn = _prepare_thread(state, state.agents[pending.agent_id], app_id, request.new_chat)
    duration = assistant_seconds(state.random_state, pending.action_id)
    data = {
        "action": "assistant",
        "app_id": app_id,
        "thread_id": thread_id,
        "thread_turn": thread_turn,
        "new_chat": request.new_chat,
        "prompt": request.prompt,
    }
    origin = _activity_origin(pending.action_id, pending.wakeup_id, pending.requested_event_id)
    agent, activity = start_activity(
        agent, ActivityStartParams("assistant", duration, data=data),
        state.current_time, origin, context.bodies[pending.agent_id],
    )
    app_name = context.catalog.apps[app_id].name
    named = activity.model_copy(
        update={"name": activity_control.activity_name(f"咨询{app_name}", "", state.current_time, state.timezone)},
        deep=True,
    )
    changed = _put_activity(state, agent, named)
    current_session = sessions.current_session(changed, pending.agent_id)
    changed = sessions.assign(changed, current_session.session_id, [named.activity_id])
    snapshot = activity_snapshot(named, title_index(context.catalog))
    result = ActionResult(
        action_id=pending.action_id,
        agent_id=pending.agent_id,
        status=ActionStatus.IN_PROGRESS,
        occurred_at=state.current_time,
        activity_id=named.activity_id,
        message="Assistant consultation started",
        data=resolution_data({"activities": [snapshot], "orders": []}, resolved, ()),
    )
    return changed, result


def _prepare_thread(
    state: WorldState,
    agent: AgentState,
    app_id: str,
    new_chat: bool,
) -> tuple[AgentState, str, int]:
    """@brief 为首次打开或显式重开对话分配确定性非十六进制会话标识，追问时沿用现有会话。"""
    existing = agent.assistant_threads.get(app_id)
    if existing is not None and not new_chat:
        return agent, existing.thread_id, existing.turn_count + 1
    seq = len(state.activities) + 1
    thread_id = f"assistant-thread:{agent.agent_id}:{app_id}:{state.current_time}:{seq}"
    fresh = AssistantThreadState(
        app_id=app_id,
        thread_id=thread_id,
        created_at=state.current_time,
        updated_at=state.current_time,
        turn_count=0,
        turns=(),
    )
    threads = {**agent.assistant_threads, app_id: fresh}
    return agent.model_copy(update={"assistant_threads": threads}, deep=True), thread_id, 1


def build_assistant_task(
    context: EngineContext,
    activity: ActivityState,
) -> tuple[AssistantTaskSpec, AssistantContextView]:
    """@brief 为到达计划终点的个人助手活动装配子会话任务规格、脱敏处境快照与只读视图。"""
    state, catalog = context.state, context.catalog
    app_id = str(activity.data["app_id"])
    profile_id = resolve_assistant_profile_id(context.config.model_routing, app_id, activity.agent_id)
    if profile_id is None or profile_id not in context.config.models:
        _LOGGER.error("No assistant model profile routed for app %s and agent %d", app_id, activity.agent_id)
        raise ProtocolError("Assistant model routing profile is missing")
    turn_budget = context.config.models[profile_id].max_react_turns
    anchor_id, in_transit = resolve_anchor_location(state, activity.agent_id)
    counts = Counter(goods.category for goods in catalog.goods.values())
    overview = {GOODS_CATEGORY_LABELS.get(cat, cat): counts[cat] for cat in sorted(counts)}
    spec = AssistantTaskSpec(
        action_id=activity.origin_action_id,
        agent_id=activity.agent_id,
        activity_id=activity.activity_id,
        origin_wakeup_id=activity.origin_wakeup_id,
        app_id=app_id,
        thread_id=str(activity.data["thread_id"]),
        anchor_location_id=anchor_id,
        in_transit=in_transit,
        app_name=catalog.apps[app_id].name,
        thread_turn=int(activity.data["thread_turn"]),
        new_chat=bool(activity.data["new_chat"]),
        turn_budget=turn_budget,
        prior_turns=_prior_turn_rows(context, state.agents[activity.agent_id], app_id, bool(activity.data["new_chat"])),
        persona_role=compile_persona_role(context.persona_by_id[activity.agent_id]),
        environment_snapshot=_environment_snapshot(context, activity.agent_id, anchor_id, in_transit),
        todo_snapshot=_todo_snapshot(context, activity),
        open_apps=tuple(catalog.apps[aid].name for aid in order_app_ids(catalog)),
        category_overview=overview,
        prompt=str(activity.data["prompt"]),
    )
    return spec, AssistantContextView(context, state, spec, context.store.last_event_seq)


def _prior_turn_rows(
    context: EngineContext,
    agent: AgentState,
    app_id: str,
    new_chat: bool,
) -> tuple[dict[str, Any], ...]:
    """@brief 构造延续对话时注入给子会话的滑窗历史问答公开记录（内部编号均转为可读显示名）。"""
    if new_chat:
        return ()
    thread = agent.assistant_threads.get(app_id)
    if thread is None or not thread.turns:
        return ()
    catalog, tz = context.catalog, context.config.timezone
    return tuple(
        {
            "turn": turn.turn_index,
            "asked_at": iso_time(turn.asked_at, tz),
            "prompt": turn.prompt,
            "reply": turn.reply,
            "referenced_goods": [catalog.goods[gid].name for gid in turn.referenced_goods_ids],
            "referenced_places": [catalog.locations[pid].display_name for pid in turn.referenced_place_ids],
        }
        for turn in thread.turns
    )


def _environment_snapshot(
    context: EngineContext,
    agent_id: int,
    anchor_id: str,
    in_transit: bool,
) -> dict[str, Any]:
    """@brief 构造不含任何观察黑名单键的即时环境、位置或行程、班次、四项体感分级与可读余额快照。"""
    state, catalog, tz = context.state, context.catalog, context.config.timezone
    agent = state.agents[agent_id]
    persona = context.persona_by_id[agent_id]
    places = place_names(catalog)
    schedule = persona.sociology.work_schedule
    windows = felt.MealWindows(
        lunch=clock_window_hours(persona.physiology.lunch_window),
        dinner=clock_window_hours(persona.physiology.dinner_window),
    )
    levels = projection.body_projection(
        agent, projection.hour_of_day(state.current_time, tz), context.bodies[agent_id], windows,
    )["levels"]
    city_id = catalog.locations[anchor_id].city_id
    return {
        "observed_at": iso_time(state.current_time, tz),
        "local_date": local_date(state.current_time, tz),
        "weather": WEATHER_LABELS[current_weather(catalog, state, city_id)],
        "temperature_c": current_temperature_c(catalog, state, city_id),
        "position": _position_snapshot(state, catalog, agent_id, anchor_id, in_transit),
        "duty": None if schedule is None else duty(schedule, state.current_time, tz, places),
        "tomorrow": tomorrow(schedule, state.current_time, tz, places),
        "body": {key: levels[key] for key in _BODY_KEYS},
        "palate": palate_lists(agent, catalog, state.current_time),
        "craving": craving_lists(state, context.inputs, agent_id),
        "balance": money_phrase(state.accounts[agent.balance_account_id]),
    }


def _position_snapshot(
    state: WorldState,
    catalog: Any,
    agent_id: int,
    anchor_id: str,
    in_transit: bool,
) -> dict[str, Any]:
    """@brief 按原地停留或出行在途生成脱敏位置摘要对象。"""
    travel = _active_travel(state, agent_id) if in_transit else None
    if travel is None or travel.destination_id is None or travel.travel_method_id is None:
        return {"mode": "stay", "place": catalog.locations[anchor_id].display_name}
    return {
        "mode": "transit",
        "origin": catalog.locations[travel.location_id].display_name,
        "destination": catalog.locations[travel.destination_id].display_name,
        "method": travel_method(catalog, travel.travel_method_id).name,
        "eta": iso_time(travel.planned_end_at, state.timezone),
        "remaining": duration_phrase(max(0, travel.planned_end_at - state.current_time)),
    }


def _todo_snapshot(context: EngineContext, activity: ActivityState) -> dict[str, Any]:
    """@brief 构造脱敏的进行中活动、暂停活动、当日计划、个人事务与在途订单快照。"""
    state, catalog, tz = context.state, context.catalog, context.config.timezone
    agent_id = activity.agent_id
    agent = state.agents[agent_id]
    goals = visible_goals(state, agent_id)
    names = activity_control.visible_names(state, agent_id, [g.goal for g in goals or ()])["activities"]
    ongoing = [
        {"name": names[item.activity_id], "progress": activity_control.objective_progress(item)}
        for item in sorted(state.activities.values(), key=lambda a: (a.started_at, a.activity_id))
        if item.agent_id == agent_id
        and item.status == ActivityStatus.ACTIVE
        and item.activity_id != activity.activity_id
    ]
    paused = [
        {
            "name": names[item.activity_id],
            "paused_at": iso_time(item.paused_at, tz),
            "place": catalog.locations[item.location_id].display_name,
            "progress": activity_control.objective_progress(item),
        }
        for item in sorted(state.activities.values(), key=lambda a: (a.paused_at or 0, a.activity_id))
        if item.agent_id == agent_id and item.status == ActivityStatus.PAUSED
    ]
    product_names = {gid: item.name for gid, item in catalog.goods.items()}
    return {
        "ongoing_activities": ongoing,
        "paused_activities": paused,
        "day_plan": _public_day_plan(state, agent_id, tz),
        "errands": errands.todo_rows(agent, product_names, tz),
        "in_transit_orders": _public_in_transit_orders(state, catalog, agent_id, tz),
    }


def _public_day_plan(state: WorldState, agent_id: int, tz: str) -> dict[str, Any] | None:
    """@brief 投影当前可见的当日目标清单，无计划或已过期时返回 None。"""
    goals = visible_goals(state, agent_id)
    plan = state.agents[agent_id].day_plan
    if goals is None or plan is None:
        return None
    rows = [
        {
            "intent_kind": goal.intent_kind,
            "goal": goal.goal,
            "remind_time": epoch_clock(goal.remind_at, tz) if goal.remind_at is not None else None,
            "around_time": epoch_clock(goal.around_at, tz) if goal.around_at is not None else None,
        }
        for goal in goals
    ]
    return {"date": local_date(plan.day_end - 1, tz), "goals": rows}


def _public_in_transit_orders(
    state: WorldState,
    catalog: Any,
    agent_id: int,
    tz: str,
) -> list[dict[str, Any]]:
    """@brief 聚合本人在途订单的公开摘要行，完全剥离内部订单标识。"""
    groups: dict[tuple[Any, ...], list[Any]] = {}
    for order in open_orders(state, agent_id):
        key = (order.goods_id, order.created_at, order.status, order.destination_id, order.expected_at)
        groups.setdefault(key, []).append(order)
    names = {gid: item.name for gid, item in catalog.goods.items()}
    rows = [
        {
            "order": order_label(
                {"goods_id": grp[0].goods_id, "quantity": len(grp), "created_at": grp[0].created_at},
                names,
                (tz, state.current_time),
            ),
            "status": grp[0].status,
            "destination": catalog.locations[grp[0].destination_id].display_name,
            "expected_at": iso_time(grp[0].expected_at, tz),
        }
        for grp in groups.values()
    ]
    if len(rows) <= ORDER_ROW_LIMIT:
        return rows
    return [*rows[:ORDER_ROW_LIMIT], {"order": f"另有 {len(rows) - ORDER_ROW_LIMIT} 笔在途"}]


def complete_assistant_activities(
    context: EngineContext,
    due: Sequence[ActivityState],
    outcomes: Sequence[AssistantSessionOutcome],
) -> AssistantCommitReceipt:
    """@brief 按双重 Fact Guard 复核全部到期个人助手结果，更新会话滑窗、导航前台并原子提交。"""
    by_activity = match_due_outcomes(due, outcomes, "assistant")
    staged = context.state.model_copy(deep=True)
    drafts: list[EventDraft] = []
    index = title_index(context.catalog)
    for activity in due:
        outcome = by_activity[activity.activity_id]
        anchor_id, _ = resolve_anchor_location(staged, activity.agent_id)
        reply_text = _validate_assistant_outcome(context, activity, outcome, anchor_id)
        staged, item_drafts = _apply_one_assistant(context, staged, activity, (outcome, reply_text, anchor_id), index)
        drafts.extend(item_drafts)
    staged, nav_drafts = settle_navigation(context.state, staged, context.catalog)
    staged.version = context.state.version + 1
    context.commit_step(staged, [*drafts, *nav_drafts])
    return AssistantCommitReceipt(
        completed_count=len(due),
        activity_ids=tuple(item.activity_id for item in due),
        event_seq_last=context.store.last_event_seq,
    )


def _validate_assistant_outcome(
    context: EngineContext,
    activity: ActivityState,
    outcome: AssistantSessionOutcome,
    anchor_id: str,
) -> str:
    """@brief 核验归属、解答正文合规性、商品与地点白名单 Fact Guard 及模型证据类型。"""
    if outcome.agent_id != activity.agent_id or outcome.action_id != activity.origin_action_id:
        _LOGGER.error("Assistant outcome ownership mismatch for activity %s", activity.activity_id)
        raise ProtocolError("Assistant outcome ownership mismatch")
    try:
        reply_text = validate_assistant_reply(outcome.reply)
    except ValueError as error:
        _LOGGER.error("Assistant outcome reply rejected by guard: %s", error)
        raise ProtocolError(f"Invalid assistant outcome reply: {error}") from error
    bad_goods, bad_places = validate_fact_ids(
        context.catalog, None, outcome.referenced_goods_ids, outcome.referenced_place_ids, anchor_id,
    )
    if bad_goods or bad_places:
        _LOGGER.error("Fact guard rejected fabricated assistant ids: goods=%s places=%s", bad_goods, bad_places)
        raise ProtocolError("Fact guard rejected assistant outcome ids")
    for draft in outcome.evidence_drafts:
        if draft.agent_id != activity.agent_id or draft.event_type not in SUBSESSION_EVIDENCE_TYPES:
            _LOGGER.error("Assistant evidence draft has invalid owner or type: %s", draft.event_type)
            raise ProtocolError("Invalid assistant evidence draft")
    return reply_text


def _apply_one_assistant(
    context: EngineContext,
    staged: WorldState,
    activity: ActivityState,
    verified: tuple[AssistantSessionOutcome, str, str],
    index: Any,
) -> tuple[WorldState, list[EventDraft]]:
    """@brief 将单条经核验的个人助手解答与权威卡片写入活动终态、追加会话轮次并重设唤醒时间。"""
    outcome, reply_text, anchor_id = verified
    now = staged.current_time
    require_origin_action(staged, activity)
    staged.agents[activity.agent_id] = pulse_goods_cues(
        staged, context.inputs, activity.agent_id, outcome.referenced_goods_ids, CRAVING_SEARCH_PULSE,
    )
    goods_rows = answer_goods_rows(
        context.inputs, staged, (activity.agent_id, anchor_id), outcome.referenced_goods_ids, None,
    )
    place_rows = [
        project_place_row(context.inputs, staged, (activity.agent_id, anchor_id), pid)
        for pid in outcome.referenced_place_ids
    ]
    answer = {"reply": reply_text, "goods_rows": goods_rows, "place_rows": place_rows}
    delta = max(0, now - activity.last_settled_at)
    completed = activity.model_copy(
        update={
            "status": ActivityStatus.COMPLETED,
            "ended_at": now,
            "concluded_at": now,
            "boundary_type": "planned_end",
            "next_interaction_at": None,
            "last_settled_at": now,
            "elapsed_seconds": activity.elapsed_seconds + delta,
            "data": {**activity.data, "answer": answer},
        },
        deep=True,
    )
    staged.activities[activity.activity_id] = completed
    staged.agents[activity.agent_id] = _updated_agent_after_assistant(
        staged.agents[activity.agent_id], completed, outcome, reply_text, now,
    )
    return staged, _assistant_completion_drafts(staged, activity, completed, outcome.evidence_drafts, index)


def _updated_agent_after_assistant(
    agent: AgentState,
    completed: ActivityState,
    outcome: AssistantSessionOutcome,
    reply_text: str,
    now: int,
) -> AgentState:
    """@brief 向人物对应个人助手会话追加已完成轮次（最多保留 12 轮）并登记 planned_end 唤醒。"""
    app_id = str(completed.data["app_id"])
    thread_turn = int(completed.data["thread_turn"])
    existing = agent.assistant_threads.get(app_id)
    created_at = completed.started_at if existing is None else existing.created_at
    prior = () if existing is None else existing.turns
    record = AssistantTurnRecord(
        turn_index=thread_turn,
        asked_at=completed.started_at,
        answered_at=now,
        prompt=str(completed.data["prompt"]),
        reply=reply_text,
        referenced_goods_ids=tuple(outcome.referenced_goods_ids),
        referenced_place_ids=tuple(outcome.referenced_place_ids),
    )
    next_turns = (*prior, record)[-MAX_ASSISTANT_THREAD_TURNS:]
    updated_thread = AssistantThreadState(
        app_id=app_id,
        thread_id=str(completed.data["thread_id"]),
        created_at=created_at,
        updated_at=now,
        turn_count=thread_turn,
        turns=next_turns,
    )
    reasons = list(agent.pending_wake_reasons)
    if "planned_end" not in reasons:
        reasons.append("planned_end")
    return agent.model_copy(
        update={
            "assistant_threads": {**agent.assistant_threads, app_id: updated_thread},
            "next_decision_at": now,
            "pending_wake_reasons": reasons,
        },
        deep=True,
    )


def _assistant_completion_drafts(
    staged: WorldState,
    before: ActivityState,
    completed: ActivityState,
    evidence_drafts: Sequence[EventDraft],
    index: Any,
) -> list[EventDraft]:
    """@brief 组装个人助手完成结算的模型证据、正秒进度与活动终态事件草稿。"""
    now = staged.current_time
    delta = max(0, now - before.last_settled_at)
    evidence = [draft.model_copy(update={"occurred_at": now}) for draft in evidence_drafts]
    extra: list[EventDraft] = []
    causes = [completed.origin_request_event_id]
    if delta > 0:
        progress = EventDraft(
            event_type="activity_progress",
            occurred_at=now,
            agent_id=completed.agent_id,
            wakeup_id=completed.origin_wakeup_id,
            action_id=completed.origin_action_id,
            activity_id=completed.activity_id,
            caused_by=causes,
            data={
                "interval_start": before.last_settled_at,
                "interval_end": now,
                "activity": progress_snapshot(completed, index),
            },
        )
        extra.append(progress)
        causes = [progress.event_id]
    terminal = _activity_terminal_draft(staged, completed, now, causes, index)
    return [*evidence, *extra, terminal]
