"""当前冻结环境的真实提交、逐边界推进与只读观察的帮助函数，以及几种常用的运行配置。"""

from datetime import timedelta
from pathlib import Path

from tests import data_paths
from tests.frozen_inputs import fixture_metadata
from tests.life.conftest import (
    ASSISTANT_TOOL,
    action_identity,
    advance_next,
    advance_next_async,
    conclude_request,
    report_request,
    sleep,
    stage_default_content_filters,
    stub_day_session,
    tool_of,
    travel,
)
from worldmock.simulation_engine.body.sleep import AWAKE_NAP_MAX_MINUTES, long_sleep_allowed, sleepiness
from worldmock.simulation_engine.observation.layers.projection import hour_of_day
from worldmock.state.decisions.barrier import AssistantSessionOutcome, SearchSessionOutcome
from worldmock.state.decisions.suspended import SuspendedLoopState


def _suspended_for(wakeup, action_id: str, activity_id: str, kind: str = "search") -> SuspendedLoopState:
    """@brief 为测试挂起分支构造确定性 SuspendedLoopState。"""
    return SuspendedLoopState(
        kind=kind, wakeup_id=wakeup.wakeup_id, action_id=action_id, activity_id=activity_id,
        pending_tool_call_id="call-1", turn_used=1, memory_search_count=0,
        accepted_action_ids=(action_id,), pending_memories=(), verified_experiences=(),
        local_rejection_counts={}, observation_event_id=wakeup.observation["observation_event_id"],
        observation_parts=dict(wakeup.observation_parts), suspended_at=wakeup.observed_at,
    )


def make_engine(run_dir: Path, environment_root: Path | None = None, *,
                run_id: str = "test-0", create_options: dict | None = None):
    """@brief 从指定环境目录快速构造单次真实生活引擎，供单元与集成测试直接驱动。"""
    from tests.integration.runtime_fixtures import current_run_identity
    from worldmock.configuration.inputs.environment import load_environment
    from worldmock.runtime.framework.setup import model_identity
    from worldmock.simulation_engine.engine import LifeEngine

    source = Path(environment_root) if environment_root is not None else data_paths.ENVIRONMENT_ROOT
    inputs = load_environment(source, metadata_loader=fixture_metadata)
    identity = current_run_identity(inputs, run_id)
    return LifeEngine.create(
        inputs, Path(run_dir), identity,
        model_identity(inputs.config, inputs.model_metadata), dict(create_options or {}),
    )


def act(engine, label, request, tool=None, action_id=None, *, filter_selector=None):
    """从当前观察登记一项真实请求并原子结算；工具名缺省由请求模型给出。"""
    [wakeup] = engine.prepare_barrier((1,))
    sandbox = engine.open_sandbox(wakeup)
    identity = action_id or action_identity(label, 1, wakeup.agent_id)
    tool_name = tool or tool_of(request)
    res = sandbox.dispatch_world_tool(tool_name, request, identity)
    kind = "assistant" if tool_name == ASSISTANT_TOOL else "search"
    suspended = _suspended_for(wakeup, identity, res.activity_id, kind) if res.suspended else None
    outcome = sandbox.finish_wakeup(suspended, stub_day_session(wakeup))
    filter_tasks = engine.prepare_interact_filters([outcome])
    if filter_tasks:
        stage_default_content_filters(engine, filter_tasks, selector=filter_selector)
    engine.commit_barrier([outcome])
    return wakeup.observation, action_result(engine, identity)


def act_group(engine, label, *requests):
    """同一唤醒里按给定先后在沙盒登记多条请求并整组原子提交。"""
    from worldmock.state.interaction.actions import START_TOOLS

    [wakeup] = engine.prepare_barrier((1,))
    sandbox = engine.open_sandbox(wakeup)
    identities = [action_identity(label, index, wakeup.agent_id) for index, _ in enumerate(requests, start=1)]
    if len(requests) == 2 and {tool_of(request) for request in requests} == set(START_TOOLS):
        sandbox._dispatch_start_group([
            (tool_of(request), request, identity, None)
            for identity, request in zip(identities, requests, strict=True)
        ])
    else:
        for identity, request in zip(identities, requests, strict=True):
            sandbox.dispatch_world_tool(tool_of(request), request, identity)
    outcome = sandbox.finish_wakeup(None, stub_day_session(wakeup))
    filter_tasks = engine.prepare_interact_filters([outcome])
    if filter_tasks:
        stage_default_content_filters(engine, filter_tasks)
    engine.commit_barrier([outcome])
    return wakeup.observation, [action_result(engine, identity) for identity in identities]


def action_result(engine, action_id):
    """一条动作第一次写下的结果事件（受理或拒绝那一刻）的结果对象。"""
    from worldmock.state.decisions.results import ActionResult

    row = next(event for event in events(engine, "action_result") if event.action_id == action_id)
    return ActionResult.model_validate({key: row.data[key] for key in ActionResult.model_fields if key in row.data})


def events(engine, kind=None):
    """只读取已提交的真实事实。"""
    rows = list(engine.context.store.iter_events(engine.context.store.last_event_seq))
    return rows if kind is None else [row for row in rows if row.event_type == kind]


def _default_sleep(state, agent_id: int, timezone_name: str):
    """@brief 按人物当前困意与跨日净欠觉选择整夜睡或清醒期小憩请求。"""
    hour = hour_of_day(state.current_time, timezone_name)
    body = state.agents[agent_id].body
    current = sleepiness(body.sleep_pressure, hour, body.chronotype_midsleep)
    if long_sleep_allowed(current, body.sleep_deficit_hours, body.sleep_need_hours, hour, body.chronotype_midsleep):
        return sleep()
    return sleep(AWAKE_NAP_MAX_MINUTES)


def settle_decision(engine, label):
    """按本轮实际活动完成收尾、播报；没有活动时在本人的家按困意睡一夜或小憩，不在家就步行回家。"""
    state = engine.context.state
    pending = [item.name for item in state.activities.values()
               if item.status not in {"active", "paused"} and item.concluded_at is None]
    if pending:
        return act(engine, label, conclude_request(*pending), "conclude_activity")
    active = [item.name for item in state.activities.values() if item.status == "active"]
    if active:
        return act(engine, label, report_request(*active), "report_status")
    person = state.agents[1]
    home = engine.context.catalog.locations[engine.context.inputs.home_location_ids[1]].display_name
    at_home = person.location_id == engine.context.inputs.home_location_ids[1]
    return act(engine, label, _default_sleep(state, 1, engine.context.config.timezone) if at_home else travel(home))


def _settle_due_searches(engine) -> bool:
    """若有到期搜索活动，提交零结果搜索完成以释放副槽位。"""
    due = engine.due_searches()
    if not due:
        return False
    engine.complete_searches([
        SearchSessionOutcome(action_id=task.action_id, agent_id=task.agent_id,
                             activity_id=task.activity_id, goods_ids=(), place_ids=(), summary="测试完成")
        for task, _ in due
    ])
    return True


def _settle_due_assistants(engine) -> bool:
    """若有到期个人助手活动，提交确定性回复以释放副槽位。"""
    due = engine.due_assistants()
    if not due:
        return False
    engine.complete_assistants([
        AssistantSessionOutcome(
            action_id=task.action_id, agent_id=task.agent_id,
            activity_id=task.activity_id, reply="测试完成。",
            referenced_goods_ids=(), referenced_place_ids=(),
        )
        for task, _ in due
    ])
    return True


def reach(engine, target):
    """逐边界推进并处理实际决策机会，不跳过付款或内容边界。"""
    counter = 0
    while engine.context.state.current_time < target:
        if _settle_due_searches(engine) or _settle_due_assistants(engine):
            continue
        if engine.scheduling_state().ready_agent_ids:
            counter += 1
            settle_decision(engine, f"reach-report-{counter}-{engine.context.state.current_time}")
            continue
        next_event = engine.scheduling_state().next_event_at
        assert next_event is not None
        assert int(next_event.timestamp()) <= target
        advance_next(engine)


def finish_activity(engine, result, label):
    """推进原始活动到真实终局，再按本人活动名称收尾。"""
    identity = result.activity_id
    while engine.context.state.activities[identity].status == "active":
        if _settle_due_searches(engine) or _settle_due_assistants(engine):
            continue
        if engine.scheduling_state().ready_agent_ids:
            settle_decision(engine, f"{label}-report-{engine.context.state.current_time}")
        else:
            advance_next(engine)
    current = engine.context.state.activities[identity]
    if current.concluded_at is None and engine.scheduling_state().ready_agent_ids:
        return act(engine, f"{label}-conclude", conclude_request(current.name), "conclude_activity")[1]
    return current


def _step_to_end(engine, counter: int) -> bool:
    """@brief 处理当前时刻的到期搜索、到期个人助手或就绪决策，需要推进时间边界时返回 False。"""
    assert counter < 2000
    if _settle_due_searches(engine) or _settle_due_assistants(engine):
        return True
    if engine.scheduling_state().ready_agent_ids:
        _, result = settle_decision(engine, f"finish-{counter}")
        assert result.status in {"in_progress", "completed"}, result.error_code
        return True
    assert engine.scheduling_state().next_event_at is not None
    return False


def run_to_end(engine):
    """一直处理真实活动和决策，直到运行正常截止。"""
    counter = 0
    while engine.context.state.current_time < engine.context.state.end_time:
        counter += 1
        if not _step_to_end(engine, counter):
            advance_next(engine)
    return events(engine)


async def run_to_end_async(engine):
    """@brief 异步一直处理真实活动与零点后台任务，直到运行正常截止。"""
    counter = 0
    while engine.context.state.current_time < engine.context.state.end_time:
        counter += 1
        if not _step_to_end(engine, counter):
            await advance_next_async(engine)
    return events(engine)


def until_ended(engine, activity_id):
    """推进到这项活动终结：其间的决策机会只播报进行中的活动、给别的已结束活动收尾，不替这项活动收尾。

    不要用在会自动接续的 app 使用上，它会把整个可推送的内容放完；那种用 conclude_app_use。
    """
    while engine.context.state.activities[activity_id].status == "active":
        if _settle_due_searches(engine) or _settle_due_assistants(engine):
            continue
        if engine.scheduling_state().ready_agent_ids:
            settle_decision(engine, f"settle-{engine.context.state.current_time}")
        else:
            advance_next(engine)


def conclude_app_use(engine, activity_id, label, items=1):
    """推进一次 app 使用，等它放到至少 items 条、并且人物就绪时收尾它，返回这次收尾的动作结果。

    其间人物就绪而条数不够时用 settle_decision 处理这次决策（照旧收尾别的待收尾活动、播报进行中的活动，包括这次使用），
    不就绪时 advance_next。条数不够而这项活动已不在进行中（自己停下了或被暂停），或这项活动已经收尾，都断言失败并点名
    活动。条件满足后在同一次 conclude_activity 里点名这项活动和此刻全部别的待收尾活动：同一秒还有活动在进行时不会再有
    同秒决策，所以要一次点全。

    :param items: 收尾之前至少放过的条数（data.played 的项数）。
    """
    while True:
        activity = engine.context.state.activities[activity_id]
        played = len(activity.data["played"])
        assert activity.concluded_at is None, f"{activity.name} was already concluded"
        assert played >= items or activity.status == "active", f"{activity.name} stopped after {played} items"
        ready = engine.scheduling_state().ready_agent_ids
        if played >= items and ready:
            break
        if ready:
            settle_decision(engine, f"{label}-report-{engine.context.state.current_time}")
        else:
            advance_next(engine)
    others = [item.name for item in engine.context.state.activities.values() if item.activity_id != activity_id
              and item.status not in {"active", "paused"} and item.concluded_at is None]
    return act(engine, f"{label}-conclude", conclude_request(activity.name, *others), "conclude_activity")[1]


def observe_only(engine, label=None, loaded_target_keys=()):
    """人物此刻的一次只读观察（不写任何事件）。"""
    from worldmock.foundation.time.readable import local_date

    agent = engine.context.state.agents[1]
    today = local_date(engine.context.state.current_time, engine.context.config.timezone)
    session = agent.day_session
    base_loaded = session.loaded_target_keys if session is not None and session.local_date == today else ()
    loaded = tuple(dict.fromkeys((*base_loaded, *loaded_target_keys)))
    obs = engine.observations.build_wakeup_observation(agent, loaded)[0]
    obs.setdefault("observation_event_id", f"readonly-{label or 'obs'}")
    return obs


def check_every_step(monkeypatch, engine, check) -> None:
    """在引擎实例上包住 commit_barrier、advance 与 decide_midnight_rhythm。"""
    origins = [frozenset()]

    def wrapped(name):
        """包住引擎实例上的一个方法。"""
        original = getattr(engine, name)

        def step(*args, **kwargs):
            """推进之前记下 origins，调用原方法后核对。"""
            if name == "advance":
                origins[0] = _unfinished_origins(engine.context.state)
            result = original(*args, **kwargs)
            if not engine.midnight_rhythm_pending:
                check(engine, origins[0])
            return result

        return step

    for name in ("commit_barrier", "advance", "decide_midnight_rhythm"):
        monkeypatch.setattr(engine, name, wrapped(name))


def ledger_holds_only_readable_entries(state, origins: frozenset[str]) -> None:
    """processed_actions 只含规则还会读的条目：本秒结算的结果与最近一次推进前未终结活动的开始动作。"""
    keys = set(state.processed_actions)
    for key in keys:
        assert key in origins or state.processed_actions[key].result["occurred_at"] == state.current_time, key
    assert origins <= keys, sorted(origins - keys)
    live = _unfinished_origins(state)
    assert live <= keys, sorted(live - keys)


def _unfinished_origins(state) -> frozenset[str]:
    """此刻进行中或暂停的活动的 origin_action_id。"""
    return frozenset(activity.origin_action_id for activity in state.activities.values()
                     if activity.status in {"active", "paused"})


def every_five_minutes(persona, config):
    """运行配置：每五分钟到一次重估间隔，人物在路上、在一件事做到一半时都有决策机会。"""
    config["reconsideration_interval_seconds"] = 300


def one_hour(persona, config):
    """运行配置：一小时的运行（运行窗口必须落在整点上）。"""
    config["stop_time"] = config["start_time"] + timedelta(hours=1)


def one_hour_every_five_minutes(persona, config):
    """运行配置：一小时的运行，每五分钟到一次重估间隔。"""
    one_hour(persona, config)
    every_five_minutes(persona, config)
