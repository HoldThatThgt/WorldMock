"""@brief 零点计划只读人物声明、当前上班安排、真实经历与结果、主观收尾、个人事务和本人在途订单。回顾时段按左闭右开的本地日窗口取（docs/design/04-simulation-engine.md「归日」）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.recording_engine.projections.activities.experiences import project_verified_experiences
from worldmock.recording_engine.events.models import Event
from worldmock.foundation.time.readable import local_date
from worldmock.simulation_engine.observation.memory.days import DayWindow, day_window
from worldmock.simulation_engine.scheduling.plans import errands
from worldmock.simulation_engine.observation.layers import progress_layer
from worldmock.simulation_engine.observation.layers import todo_layer
from worldmock.configuration.persona import work_schedule
from worldmock.state.interaction.control_items import control_items
from worldmock.simulation_engine.scheduling.plans.day_planning import SELF_REPORT_NOTE, plan_date
from worldmock.simulation_engine.observation.wording.settled_text import (
    ActivityFacts,
    activity_endings,
    app_progress,
    ending_lines,
    experience_sentence,
    pause_intervals,
    record_lines,
    tool_record,
)

@dataclass(frozen=True, slots=True)
class PlanInputs:
    """@brief 一次零点计划的输入：除经历外的载荷、按时间顺序的经历句子及其来源、其余来源事件身份。"""

    payload: dict[str, Any]
    experiences: tuple[tuple[str, str], ...]
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _AgentHistory:
    """@brief 一次零点计划读到的本人四类事件，各读一次、按事件序号，几个部分共用。"""

    #: 本人全部 activity_progress。
    progress: tuple[Event, ...]
    #: 本人全部 environment_event。
    environment: tuple[Event, ...]
    #: 本人全部 action_result。
    results: tuple[Event, ...]
    #: 本人全部 action_requested。
    requests: tuple[Event, ...]


def _agent_history(store: Any, agent_id: int) -> _AgentHistory:
    """@brief 本人四类事件各读一次（不加时间界：恢复、暂停和结束可能跨日）。"""
    return _AgentHistory(*(tuple(store.read_agent_events(event_type, agent_id)) for event_type in
                           ("activity_progress", "environment_event", "action_result", "action_requested")))


def plan_inputs(context: Any, observations: Any, midnight_pending: bool, agent_id: int) -> PlanInputs:
    """@brief 为一个人物装配零点计划输入（只读引擎的世界状态、场景与足迹库，不产生任何事件）。"""
    state, zone = context.state, context.config.timezone
    window = _review_window(state.current_time, zone, midnight_pending)
    agent = state.agents[agent_id]
    history = _agent_history(context.store, agent_id)
    experiences = _experience_sentences(context, observations, agent_id, history, window)
    results, result_sources = _result_sentences(context, observations, agent_id, history, window)
    conclusions, conclusion_sources = _conclusion_records(history, window)
    goals, goal_sources = _previous_goals(history, window)
    local = datetime.fromtimestamp(state.current_time, ZoneInfo(zone))
    payload = {
        "计划日期": plan_date(state.current_time, zone),
        "生成时刻": f"{_when(window, state.current_time)}（{work_schedule.WEEKDAY_NAMES[local.weekday()]}）",
        "回顾时段": f"{_when(window, window.start)} 至 {_when(window, window.end)}",
        "人物": _persona(context, agent_id),
        "上班安排": _duty_arrangement(context, agent_id),
        "动作结果": results,
        "收尾记录": conclusions,
        "个人事务": errands.plan_rows(agent, _product_names(context), zone),
        "在途订单": _open_order_rows(context, agent_id, window),
        "上一天的目标": goals,
    }
    return PlanInputs(payload, experiences, (*result_sources, *conclusion_sources, *goal_sources))


def _review_window(now: int, timezone_name: str, midnight_boundary: bool) -> DayWindow:
    """@brief 回顾时段：零点边界回顾刚结束的前一日，运行开始、恢复与分支回顾生成时刻所在本地日中生成时刻之前的部分；
    都是左闭右开的本地日窗口（docs/design/04-simulation-engine.md「归日」），起点恰为零点时为空时段。"""
    day = local_date(now - 1 if midnight_boundary else now, timezone_name)
    return DayWindow(day, day_window(day, timezone_name).start, now, timezone_name)


def _clock(window: DayWindow, epoch: int) -> str:
    """@brief 本地时刻 HH:MM。"""
    return f"{datetime.fromtimestamp(epoch, ZoneInfo(window.timezone)):%H:%M}"


def _when(window: DayWindow, epoch: int) -> str:
    """@brief 人读日期时刻「M月D日 HH:MM」。"""
    local = datetime.fromtimestamp(epoch, ZoneInfo(window.timezone))
    return f"{local.month}月{local.day}日 {local:%H:%M}"


def _persona(context: Any, agent_id: int) -> dict[str, Any]:
    """@brief 人设表里的人物档案、当下处境、日常习惯、常用媒介与背景原文。"""
    config = context.persona_by_id[agent_id]
    habits = [f"{item.trigger}：{item.response}（{_hours(item.time_window)}）" for item in config.habits]
    media = list(config.tastes.media)
    fields = {
        "名字": config.name,
        "背景": config.background_story,
        "本周事务": config.situation.busy_this_week,
        "近期关注": config.situation.cares_about,
        "日常习惯": habits or None,
        "常用媒介": media or None,
        "健康习惯": config.health_habits,
        "社交风格": config.social_style,
        "午饭时段": _hours(config.lunch_window),
        "下班时段": _hours(config.leave_work_window),
        "到家时段": _hours(config.arrive_home_window),
        "晚饭时段": _hours(config.dinner_window),
        "就寝时段": _hours(config.bedtime_window),
    }
    return {key: value for key, value in fields.items() if value is not None}


def _hours(window: tuple[float, float] | None) -> str | None:
    """@brief 自午夜起的小时数窗口写成「HH:MM–HH:MM」（按钟面读，大于 24 的小时数对一天取模）；人设表的值不取整，
    分钟的取整规则与人设层的时刻写法相同，两处显示同一分钟。"""
    if window is None:
        return None
    parts = []
    for value in window:
        minutes = round(value * 60) % (24 * 60)
        parts.append(f"{minutes // 60:02d}:{minutes % 60:02d}")
    return "–".join(parts)


def _duty_arrangement(context: Any, agent_id: int) -> dict[str, Any] | None:
    """@brief 计划日期当天的上班安排（与环境层 duty 同源，不含 status）；没有工作安排为 None。"""
    config = context.persona_by_id[agent_id]
    day = date.fromisoformat(plan_date(context.state.current_time, context.config.timezone))
    places = {key: item.display_name for key, item in context.catalog.locations.items()}
    return work_schedule.day_arrangement(config.work_schedule, day, places)


def _experience_sentences(
    context: Any, observations: Any, agent_id: int, history: _AgentHistory, window: DayWindow
) -> tuple[tuple[str, str], ...]:
    """@brief 回顾时段里已核验经历的确定性句子（settled_text 的共享写法），按时间顺序，带来源事件身份；
    事件取自本次计划共用的一次读取。"""
    events = [*history.progress, *history.environment]
    events.sort(key=lambda event: event.event_seq)
    facts = project_verified_experiences(events, agent_id=agent_id, cutoff_seq=context.store.last_event_seq)
    context = observations._layer_context(context.state.agents[agent_id], [])
    facts.sort(key=lambda item: (item["event_seq"], item["kind"], item.get("goods_id", "")))
    return tuple(
        (experience_sentence(context, fact), fact["source_event_id"])
        for fact in facts
        if window.contains(fact["occurred_at"])
    )


def _result_sentences(
    context: Any, observations: Any, agent_id: int, history: _AgentHistory, window: DayWindow
) -> tuple[list[str], list[str]]:
    """@brief 本人已结算的公开动作结果与送达，写成 settled 句（与记忆层同一共享句式，不含身份）：下单、
    送达，以及在回顾时段内结束的活动（按结束事件，起止含已恢复的暂停区间，存着所用的食材包的带完整式食材包句）；
    失败的请求与其余工具不写。
    事件取自本次计划共用的一次读取。"""
    context = observations._layer_context(context.state.agents[agent_id], [])
    outcomes = history.results
    environment = history.environment
    results: dict[str, Any] = {}
    for event in outcomes:
        results.setdefault(event.action_id, event)
    rows: list[tuple[int, str, str]] = []
    for request in history.requests:
        result = results.get(request.action_id)
        if result is None or result.visibility != "agent" or not window.contains(result.occurred_at):
            continue
        rows.extend(
            (result.event_seq, text, result.event_id)
            for text in record_lines(context, tool_record(context, request), [request, result])
        )
    for event in environment:
        if event.data.get("kind") == "delivery_arrival" and window.contains(event.occurred_at):
            rows.extend(
                (event.event_seq, line, event.event_id)
                for item in progress_layer._delivery_records(context, event)
                for line in record_lines(context, item.record, [event])
            )
    progress = history.progress
    endings = activity_endings([*progress, *environment, *outcomes])
    facts = ActivityFacts(pause_intervals(environment), endings, app_progress(progress, {}))
    rows.extend(
        (event.event_seq, text, event.event_id)
        for event, text in ending_lines(context, facts, lambda event: window.contains(event.occurred_at))
    )
    rows.sort(key=lambda item: item[0])
    return [text for _, text, _ in rows], [source for _, _, source in rows]


def _place(context: Any, location_id: str) -> str:
    """@brief 地点名称。"""
    return context.catalog.locations[location_id].display_name


def _conclusion_records(history: _AgentHistory, window: DayWindow) -> tuple[list[dict], list[str]]:
    """@brief 回顾时段里已受理的 conclude_activity 请求逐项记下的 summary 与记忆原文（人物自述，未经核验；经 control_items
    读出，每项先普通记忆、后看法与偏好）。

    只取结果为 completed 的首次请求：被拒的请求不列，与动作结果的口径一致。事件取自本次计划共用的一次读取。
    """
    completed = {
        event.action_id
        for event in history.results
        if event.data.get("status") == "completed"
    }
    records, sources = [], []
    for event in history.requests:
        if (
            event.data.get("tool_name") != "conclude_activity"
            or event.action_id not in completed
            or not window.contains(event.occurred_at)
        ):
            continue
        for item in control_items("conclude_activity", event.data["request"]):
            records.append(
                {
                    "时间": _clock(window, event.occurred_at),
                    "活动": item.activity_name,
                    "收尾说明": item.summary,
                    "想记住的": [memory["text"] for memory in item.memories],
                    "说明": SELF_REPORT_NOTE,
                }
            )
        sources.append(event.event_id)
    return records, sources




def _product_names(context: Any) -> dict[str, str]:
    """@brief 冻结目录里商品的商品身份 → 商品名（个人事务「要办成什么」按它写商品名，与待办层同一张表）。"""
    return {product_id: item.name for product_id, item in context.catalog.goods.items()}




def _open_order_rows(context: Any, agent_id: int, window: DayWindow) -> list[dict[str, Any]]:
    """@brief 在途订单及预计送达：本人已付款、还没收到的订单（含已到驿站待领取的），与待办层 orders 同一个选择。"""
    return [
        {
            "商品": context.catalog.goods[item.goods_id].name,
            "数量": item.quantity,
            "预计送达": _when(window, item.expected_at),
            "送到": _place(context, item.destination_id),
        }
        for item in todo_layer.open_orders(context.state, agent_id)
    ]


def _previous_goals(history: _AgentHistory, window: DayWindow) -> tuple[list[dict], list[str]]:
    """@brief 上一天目标的推进情况：回顾时段结束于本次零点时，取该日计划最后一份快照（含末段推进）；
    事件取自本次计划共用的一次读取。"""
    snapshots = []
    for event_type, events in (("environment_event", history.environment), ("action_result", history.results),
                               ("activity_progress", history.progress)):
        for event in events:
            plan = (
                event.data.get("day_plan")
                if event_type != "action_result"
                else event.data.get("data", {}).get("day_plan")
            )
            if isinstance(plan, dict) and plan.get("day_end") == window.end:
                snapshots.append((event.event_seq, plan, event.event_id))
    if not snapshots:
        return [], []
    _, plan, source = max(snapshots, key=lambda item: item[0])
    return [
        {
            "意图": goal["intent_kind"],
            "目标": goal["goal"],
        }
        for goal in plan["goals"]
    ], [source]
