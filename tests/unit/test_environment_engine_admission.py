"""当前环境开始组的固定槽位、睡眠隔离与出发前的准入。

槽位占用与睡眠约束排在对象条件之前，用手工世界经 group_refusal 直接核对；整组成立（返回 None）与对象条件要读真实
目录，改用夹具引擎的世界、观察与共用名称解析得到的绑定行。
"""

from __future__ import annotations

import pytest

from tests.life.conftest import MAIN_TOOL, SIDE_TOOL, purchase, tool_of, travel, use_app
from tests.life.environment_runtime import act, observe_only
from worldmock.simulation_engine.activities.lifecycle.activity_control import open_activities
from worldmock.state.interaction.actions import binding_action
from worldmock.simulation_engine.actions.admission import Blocked, Call, Context, group_refusal
from worldmock.simulation_engine.observation.wording.guidance import Refusal
from worldmock.state.world.kinds import ActivityKind, ActivityStatus, SessionKind, SessionStatus
from worldmock.state.world.activity import ActivityState
from worldmock.state.world.agent import AgentState, BodyState, SessionState
from worldmock.state.world.world import WorldState, WORLD_SCHEMA_VERSION
from worldmock.simulation_engine.actions.name_resolution import name_book, resolve_start, sleep_row
from worldmock.state.planning.schedule import WakeSnapshot, evaluate_wake_reasons
from worldmock.simulation_engine.world.world_updates import place_names

_SLEEP_REASON = "Sleep requires the second activity slot to be empty."


def world() -> WorldState:
    agent = AgentState(agent_id=1, name="Test", location_id="home", balance_account_id="agent:1",
        body=BodyState(energy_kcal=1200.0, sleep_pressure=0.2, sleep_deficit_hours=0.0,
            sleep_need_hours=8.0, chronotype_midsleep=4.0, relaxation_need=0.2, social_need=0.2,
            social_need_growth_per_hour=0.06), body_settled_at=100, next_decision_at=100)
    session = SessionState(session_id="session", agent_id=1, kind=SessionKind.STAY, location_id="home",
        status=SessionStatus.ACTIVE, started_at=100, name="Home")
    return WorldState(schema_version=WORLD_SCHEMA_VERSION, version=0, current_time=100, end_time=10000,
        run_id="run", timezone="UTC", persona_sha256s={1: "a"*64}, config_sha256="b"*64,
        agents={1:agent}, accounts={"agent:1":10000,"external:scenario":-10000}, sessions={"session":session},
        random_seed=1, random_state="frozen")


def running(action: str, kind: ActivityKind, slot: str, *, presence: bool = False) -> ActivityState:
    """一项进行中的手工活动；presence 为真的 interact 是在地点做事（不带内容 app，占槽位 1）。"""
    data = {"action": action}
    if kind == ActivityKind.INTERACT:
        data["app_id"] = None if presence else "content-app"
    return ActivityState(activity_id="active", agent_id=1, location_id="home", kind=kind,
        status=ActivityStatus.ACTIVE, started_at=100, planned_end_at=1000, last_settled_at=100,
        elapsed_seconds=0, planned_duration_seconds=900, resource_claims={slot}, origin_action_id="action",
        origin_wakeup_id="wakeup", origin_request_event_id="requested", data=data, name="Activity")


def occupied(activity: ActivityState) -> WorldState:
    """只有这一项活动的手工世界。"""
    state = world()
    state.activities[activity.activity_id] = activity
    return state


def _row(kind: str, object_id: str | None, action: dict) -> dict:
    """一条选中了动作行的私有绑定行（与观察的绑定行同形）。"""
    return {"object": object_id, "kind": kind, "object_id": object_id, "actions": [action], "selected_action": action}


def travel_call(method: str = "walking") -> Call:
    """去 Store 的出行调用。"""
    action = {**binding_action("travel", method), "travel_method_id": method}
    return Call(MAIN_TOOL, "travel", (_row("location", "store", action),))


def place_call() -> Call:
    """在 Home 做一件事的调用。"""
    action = {**binding_action("interact", "Rest"), "content_ids": ["rest"], "episode_titles": []}
    return Call(MAIN_TOOL, "interact", (_row("location", "home", action),))


def sleep_call() -> Call:
    """睡 450 分钟的调用。"""
    return Call(MAIN_TOOL, "sleep", (sleep_row(450),))


def purchase_call(*goods: str) -> Call:
    """一条购买调用，每份商品一行。"""
    return Call(SIDE_TOOL, "purchase", tuple(_row("supply", name, binding_action("purchase")) for name in goods))


def app_call() -> Call:
    """用内容 app 的调用。"""
    return Call(SIDE_TOOL, "interact", (_row("app", "content-app", binding_action("interact")),))


def refusal(state: WorldState, calls: list[Call], names: dict | None = None) -> Blocked | None:
    """手工世界不带环境输入：只有排在对象条件之前的槽位与睡眠核验能给出结论。"""
    return group_refusal(Context(state, 1, open_activities(state, 1), {"home": "Home", "store": "Store"}, names or {}), calls)


def conflict(slot: str, step: str, name: str = "Activity") -> Refusal:
    """同槽位占用的拒绝：点名占用者，下一步按占用者能否暂停写。"""
    return Refusal("RESOURCE_CONFLICT", f"The {slot} activity slot is occupied by {name}.", f"{step} {name} first.",
                   ("resource_claims",))


def test_each_call_claims_the_slot_given_by_its_action_and_object():
    assert [call.slot for call in (travel_call(), place_call(), sleep_call())] == ["first", "first", "first"]
    assert [call.slot for call in (purchase_call("Bread"), app_call())] == ["second", "second"]
    assert purchase_call("Bread", "Coffee", "Bread").goods_ids == ("Bread", "Coffee", "Bread")


@pytest.mark.parametrize("call", [purchase_call("Bread"), purchase_call("Bread", "Coffee"), app_call()])
def test_running_purchase_blocks_every_second_slot_start(call):
    state = occupied(running("purchase", ActivityKind.PURCHASE, "second"))
    assert refusal(state, [call]) == Blocked(conflict("second", "Conclude"), (SIDE_TOOL,))


@pytest.mark.parametrize("call", [purchase_call("Bread"), app_call()])
def test_running_app_interaction_blocks_every_second_slot_start_and_can_be_paused(call):
    state = occupied(running("interact", ActivityKind.INTERACT, "second"))
    assert refusal(state, [call]) == Blocked(conflict("second", "Conclude or pause"), (SIDE_TOOL,))


@pytest.mark.parametrize("call", [travel_call("walking"), travel_call("driving"), travel_call("taxi"),
                                  travel_call("bus"), place_call(), sleep_call()])
def test_running_location_interaction_blocks_every_first_slot_start(call):
    """在地点做事占槽位 1：出行、睡眠和另一件在地点做的事都按同槽位占用拒绝，不再有「出发前先结束」的说法。"""
    state = occupied(running("interact", ActivityKind.INTERACT, "first", presence=True))
    assert refusal(state, [call]) == Blocked(conflict("first", "Conclude or pause"), (MAIN_TOOL,))
    named = refusal(state, [call], {"active": "进行测试休息（1月5日 08:00 起）"})
    assert named == Blocked(conflict("first", "Conclude or pause", "进行测试休息（1月5日 08:00 起）"), (MAIN_TOOL,))


def test_running_travel_blocks_a_first_slot_start_and_cannot_be_paused():
    state = occupied(running("travel", ActivityKind.TRAVEL, "first"))
    assert refusal(state, [place_call()]) == Blocked(conflict("first", "Conclude"), (MAIN_TOOL,))


@pytest.mark.parametrize("reverse", [False, True])
def test_occupied_slot_names_only_the_responsible_call_of_a_group(reverse):
    """一组两条调用里只有占了槽位的那条负责；两个槽位都被占时先报主调用。"""
    calls = [travel_call(), app_call()]
    calls = list(reversed(calls)) if reverse else calls
    second = occupied(running("interact", ActivityKind.INTERACT, "second"))
    assert refusal(second, calls) == Blocked(conflict("second", "Conclude or pause"), (SIDE_TOOL,))
    first = occupied(running("interact", ActivityKind.INTERACT, "first", presence=True))
    assert refusal(first, calls) == Blocked(conflict("first", "Conclude or pause"), (MAIN_TOOL,))
    both = occupied(running("interact", ActivityKind.INTERACT, "first", presence=True))
    both.activities["other"] = running("purchase", ActivityKind.PURCHASE, "second").model_copy(
        update={"activity_id": "other", "name": "Other"})
    assert refusal(both, calls) == Blocked(conflict("first", "Conclude or pause"), (MAIN_TOOL,))


@pytest.mark.parametrize("side", [app_call(), purchase_call("Bread")])
@pytest.mark.parametrize("reverse", [False, True])
def test_sleep_and_second_slot_are_rejected_in_any_call_order(side, reverse):
    calls = [sleep_call(), side]
    rejected = refusal(world(), list(reversed(calls)) if reverse else calls)
    assert rejected == Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_REASON,
                                       fix="Submit start_main_activity alone to sleep."), (MAIN_TOOL, SIDE_TOOL))


@pytest.mark.parametrize("action,kind,step", [("interact", ActivityKind.INTERACT, "Conclude or pause"),
                                              ("purchase", ActivityKind.PURCHASE, "Conclude")])
def test_sleep_requires_an_empty_second_slot(action, kind, step):
    """槽位 2 被占时去睡觉：下一步按占用者能否暂停写，用内容 app 写结束或暂停，购买只写结束。"""
    state = occupied(running(action, kind, "second"))
    assert refusal(state, [sleep_call()]) == Blocked(
        Refusal("RESOURCE_CONFLICT", _SLEEP_REASON, f"{step} the second activity first."), (MAIN_TOOL,))


@pytest.mark.parametrize("call", [app_call(), purchase_call("Bread")])
def test_sleep_blocks_second_slot_start_until_its_own_end(call):
    state = occupied(running("sleep", ActivityKind.SLEEP, "first"))
    from worldmock.simulation_engine.actions.admission import _sleep_refusal

    current = Context(state, 1, open_activities(state, 1), {"home": "Home"})
    assert _sleep_refusal(current, None, call) == Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_REASON), (SIDE_TOOL,))
    assert refusal(state, [call]) == Blocked(Refusal("RESOURCE_CONFLICT", _SLEEP_REASON), (SIDE_TOOL,))


def test_slot_occupancy_is_checked_before_the_sleep_constraint():
    """睡着时主调用撞上槽位 1：先按同槽位占用点名睡眠活动，不走睡眠约束那一句。"""
    state = occupied(running("sleep", ActivityKind.SLEEP, "first"))
    assert refusal(state, [travel_call(), app_call()]) == Blocked(conflict("first", "Conclude"), (MAIN_TOOL,))


def at_store(persona, config):
    """人物从四季便利开始：这里的购买是到店购买。"""
    persona["initial_state"]["location"] = "四季便利"


def observed_call(observed: dict, request) -> Call:
    """经宿主与环境共用的名称解析，把一条请求换成冻结观察里的绑定行。"""
    tool = tool_of(request)
    outcome = resolve_start(name_book(observed), tool, request)
    assert not outcome.failures and all(row["object_id"] is not None for row in outcome.rows)
    return Call(tool, request.action, outcome.rows)


def engine_refusal(engine, observed: dict, calls: list[Call]) -> Blocked | None:
    """按引擎受理时的同一份上下文（真实世界、地点名、本轮活动名与环境输入）核验一组调用。"""
    names = {row["activity_id"]: row["name"] for row in observed["activity_bindings"]}
    current = Context(engine.context.state, 1, open_activities(engine.context.state, 1), place_names(engine.context.catalog), names, engine.context.inputs)
    return group_refusal(current, calls)


@pytest.mark.parametrize("method", ["步行", "驾车", "打车", "公共交通"])
def test_app_interaction_and_each_travel_can_share_distinct_slots(engine_factory, method):
    engine = engine_factory()
    _, watching = act(engine, "watch", use_app("哔哩哔哩"))
    assert watching.status == "in_progress"
    assert engine.context.state.activities[watching.activity_id].resource_claims == {"second"}
    observed = observe_only(engine, "leave")
    call = observed_call(observed, travel("公司", method))
    assert call.slot == "first"
    assert engine_refusal(engine, observed, [call]) is None


def test_several_goods_in_one_purchase_call_share_the_second_slot(engine_factory):
    engine = engine_factory(mutate=at_store)
    observed = observe_only(engine, "basket")
    call = observed_call(observed, purchase("柠檬茶", "纸巾", "柠檬茶"))
    assert call.slot == "second" and call.goods_ids == ("lemon-tea", "tissue", "lemon-tea")
    assert engine_refusal(engine, observed, [call]) is None


def test_only_an_in_store_purchase_blocks_departure(engine_factory):
    """出发前要先结束的只剩进行中的到店购买：在地点做事按槽位冲突，用内容 app 可以带着走。"""
    engine = engine_factory(mutate=at_store)
    _, buying = act(engine, "buy", purchase("柠檬茶"))
    assert buying.status == "in_progress"
    name = engine.context.state.activities[buying.activity_id].name
    observed = observe_only(engine, "leave")
    assert engine_refusal(engine, observed, [observed_call(observed, travel("公司"))]) == Blocked(
        Refusal("ACTIVITY_PRECONDITION_UNMET", f"Conclude {name} before departure.", f"Conclude {name}.",
                ("activities_before_departure",)), (MAIN_TOOL,))


@pytest.mark.parametrize("reverse", [False, True])
def test_in_store_purchase_cannot_start_in_the_same_group_as_departure(engine_factory, reverse):
    engine = engine_factory(mutate=at_store)
    observed = observe_only(engine, "group")
    calls = [observed_call(observed, travel("公司")), observed_call(observed, purchase("柠檬茶"))]
    assert engine_refusal(engine, observed, list(reversed(calls)) if reverse else calls) == Blocked(
        Refusal("ACTIVITY_PRECONDITION_UNMET", "A local purchase cannot start with departure.",
                "Complete or conclude the local purchase before leaving."), (SIDE_TOOL,))


@pytest.mark.parametrize("flags",[
    {"delivery_arrived":True},{"reminder_due":True},{"duty_boundary":True},{"app_push_arrived":True},
    {"last_decision_time":0,"reconsideration_interval_seconds":60},{"progress_report_due":True},
])
def test_external_events_never_wake_sleep(flags):
    result=evaluate_wake_reasons(WakeSnapshot(now=100,is_asleep=True,planned_end=500,
        planned_end_is_sleep=True,**flags))
    assert result.decision_offered is False
    assert result.wake_reasons == []


def test_sleep_ends_only_at_its_real_planned_end():
    result=evaluate_wake_reasons(WakeSnapshot(now=500,is_asleep=True,planned_end=500,
        planned_end_is_sleep=True,delivery_arrived=True,reminder_due=True,duty_boundary=True))
    assert result.wake_reasons == ["planned_end"]


def test_assistant_call_claims_second_slot_and_allows_in_transit_or_departure(engine_factory):
    """@brief ask_assistant 占用槽位 2、在途允许发起且不阻断出发，与睡眠或已有副槽位活动互斥且不可暂停。"""
    from tests.data_paths import MULTI_AGENT_ENVIRONMENT_ROOT
    from tests.life.conftest import ask_assistant, sleep, submit_barrier
    from worldmock.simulation_engine.actions.admission import assistant_refusal, present_location
    from worldmock.state.interaction.actions import ASSISTANT_TOOL

    assert WORLD_SCHEMA_VERSION == 22
    assistant_call = Call(ASSISTANT_TOOL, "assistant")
    assert assistant_call.slot == "second"

    idle = world()
    idle_ctx = Context(idle, 1, open_activities(idle, 1), {"home": "Home", "store": "Store"}, {})
    assert assistant_refusal(idle_ctx) is None

    in_transit = occupied(running("travel", ActivityKind.TRAVEL, "first"))
    in_transit.sessions["session"] = SessionState(
        session_id="session", agent_id=1, kind=SessionKind.TRANSIT, location_id=None,
        origin_id="home", destination_id="store",
        status=SessionStatus.ACTIVE, started_at=100, name="去公司的路上",
    )
    assert present_location(in_transit, 1) is None
    transit_ctx = Context(in_transit, 1, open_activities(in_transit, 1), {"home": "Home", "store": "Store"}, {})
    assert assistant_refusal(transit_ctx) is None

    busy_assistant = occupied(running("assistant", ActivityKind.ASSISTANT, "second"))
    busy_ctx = Context(busy_assistant, 1, open_activities(busy_assistant, 1), {"home": "Home", "store": "Store"}, {})
    assert assistant_refusal(busy_ctx) == conflict("second", "Conclude")
    assert refusal(busy_assistant, [purchase_call("Bread")]) == Blocked(conflict("second", "Conclude"), (SIDE_TOOL,))
    assert refusal(busy_assistant, [app_call()]) == Blocked(conflict("second", "Conclude"), (SIDE_TOOL,))
    assert refusal(busy_assistant, [sleep_call()]) == Blocked(
        Refusal("RESOURCE_CONFLICT", _SLEEP_REASON, "Conclude the second activity first."), (MAIN_TOOL,))

    eng = engine_factory(MULTI_AGENT_ENVIRONMENT_ROOT)
    submit_barrier(eng, {
        1: (ASSISTANT_TOOL, ask_assistant("ChatGPT", "出发前顺手问一句")),
        2: (MAIN_TOOL, sleep(60)),
    })
    observed = observe_only(eng, "leave-while-asking")
    leave_call = observed_call(observed, travel("公司", "步行"))
    assert leave_call.slot == "first"
    assert engine_refusal(eng, observed, [leave_call]) is None

    asleep = occupied(running("sleep", ActivityKind.SLEEP, "first"))
    asleep_ctx = Context(asleep, 1, open_activities(asleep, 1), {"home": "Home", "store": "Store"}, {})
    assert assistant_refusal(asleep_ctx) == Refusal("RESOURCE_CONFLICT", _SLEEP_REASON)


def test_personal_assistant_dynamic_hiding_and_system_rule_toggle():
    """@brief 无个人助手环境彻底隐藏 ask_assistant 工具与第 24 条系统规则，启用后同步暴露。"""
    from worldmock.agents.life_agent import _models_for_mode, life_action_tool_names
    from worldmock.agents.prompt.life_prompt import ASSISTANT_SYSTEM_RULE, life_system_layer
    from worldmock.state.interaction.actions import ASSISTANT_TOOL

    assert ASSISTANT_TOOL not in _models_for_mode(False)
    assert ASSISTANT_TOOL in _models_for_mode(True)
    assert ASSISTANT_TOOL not in life_action_tool_names(False)
    assert ASSISTANT_TOOL in life_action_tool_names(True)

    hidden_rules = life_system_layer(False)["rules"]
    enabled_rules = life_system_layer(True)["rules"]
    assert len(hidden_rules) == 23 and ASSISTANT_SYSTEM_RULE not in hidden_rules
    assert len(enabled_rules) == 24 and enabled_rules[-1] == ASSISTANT_SYSTEM_RULE


def test_due_assistant_blocks_engine_clock_advance_and_host_step(engine_factory):
    """@brief 存在到期未结算的个人助手活动时，引擎时钟推进直接以 ProtocolError 拒绝。"""
    from tests.data_paths import MULTI_AGENT_ENVIRONMENT_ROOT
    from tests.life.conftest import ASSISTANT_TOOL, advance_next, ask_assistant, sleep, submit_barrier
    from worldmock.foundation.errors import ProtocolError

    engine = engine_factory(MULTI_AGENT_ENVIRONMENT_ROOT)
    receipt, _ = submit_barrier(engine, {
        1: (ASSISTANT_TOOL, ask_assistant("ChatGPT", "帮我看看今天上午怎么安排")),
        2: (MAIN_TOOL, sleep(60)),
    })
    assert receipt.committed_agent_ids == (1, 2)
    while not engine.due_assistants():
        advance_next(engine)
    assert engine.scheduling_state().ready_agent_ids == ()
    next_at = engine.scheduling_state().next_event_at
    assert next_at is not None
    tick = int(next_at.timestamp()) - engine.context.state.current_time
    with pytest.raises(ProtocolError, match="World time cannot advance while a due assistant is pending"):
        engine.advance(tick, next_at)


def test_assistant_fact_guard_footprint_isolation_and_quality_classification(engine_factory):
    """@brief 个人助手足迹查询严格按人物隔离并剥离内部标识，Fact Guard 拦截越界编号，质量报告单列 assistant_session。"""
    from tests.data_paths import MULTI_AGENT_ENVIRONMENT_ROOT
    from tests.life.conftest import (
        ASSISTANT_TOOL,
        advance_next,
        ask_assistant,
        conclude_request,
        do_at,
        pending_names,
        sleep,
        stub_day_session,
        submit_barrier,
    )
    from worldmock.foundation.errors import ProtocolError
    from worldmock.recording_engine.reports.quality import CALL_CLASSES, _call_class
    from worldmock.state.decisions.barrier import AssistantSessionOutcome

    assert "assistant_session" in CALL_CLASSES
    assert _call_class({"purpose": "assistant_session", "request": {}}) == "assistant_session"

    engine = engine_factory(MULTI_AGENT_ENVIRONMENT_ROOT)
    submit_barrier(engine, {
        1: (MAIN_TOOL, do_at("家", "测试休息")),
        2: (SIDE_TOOL, purchase("柠檬茶")),
    })
    while 1 not in engine.scheduling_state().ready_agent_ids:
        ready = engine.scheduling_state().ready_agent_ids
        if ready == (2,):
            [w2] = engine.prepare_barrier((2,))
            sb2 = engine.open_sandbox(w2)
            pending = pending_names(w2.observation)
            if pending:
                sb2.dispatch_world_tool("conclude_activity", conclude_request(*pending), f"{w2.wakeup_id}:action:0001")
            sb2.dispatch_world_tool(MAIN_TOOL, sleep(60), f"{w2.wakeup_id}:action:0002")
            engine.commit_barrier([sb2.finish_wakeup(None, stub_day_session(w2))])
        else:
            advance_next(engine)

    ready_now = engine.scheduling_state().ready_agent_ids
    wakeups = engine.prepare_barrier(ready_now)
    outcomes = []
    from worldmock.state.decisions.suspended import SuspendedLoopState

    for w in wakeups:
        sb = engine.open_sandbox(w)
        pending = pending_names(w.observation)
        if pending:
            sb.dispatch_world_tool("conclude_activity", conclude_request(*pending), f"{w.wakeup_id}:action:0001")
        if w.agent_id == 1:
            aid = f"{w.wakeup_id}:action:0002"
            res = sb.dispatch_world_tool(ASSISTANT_TOOL, ask_assistant("ChatGPT", "查一下我的消费并推荐饮品"), aid)
            suspended = SuspendedLoopState(
                kind="assistant", wakeup_id=w.wakeup_id, action_id=aid, activity_id=res.activity_id,
                pending_tool_call_id="call-1", turn_used=1, memory_search_count=0,
                accepted_action_ids=(aid,), pending_memories=(), verified_experiences=(),
                local_rejection_counts={}, observation_event_id=w.observation["observation_event_id"],
                observation_parts=dict(w.observation_parts), suspended_at=w.observed_at,
            )
            outcomes.append(sb.finish_wakeup(suspended, stub_day_session(w)))
        else:
            sb.dispatch_world_tool(MAIN_TOOL, sleep(60), f"{w.wakeup_id}:action:0002")
            outcomes.append(sb.finish_wakeup(None, stub_day_session(w)))
    engine.commit_barrier(outcomes)

    while not engine.due_assistants():
        advance_next(engine)
    [(task, view)] = engine.due_assistants()

    purchases_a1 = view.query_footprints({
        "domain": "purchases", "start_date": None, "end_date": None, "keyword": None, "limit": 10, "offset": 0,
    })
    assert purchases_a1["total"] == 0 and purchases_a1["items"] == []

    activities_a1 = view.query_footprints({
        "domain": "activities", "start_date": None, "end_date": None, "keyword": None, "limit": 10, "offset": 0,
    })
    assert activities_a1["total"] >= 1
    for item in activities_a1["items"]:
        assert not ({"activity_id", "order_id", "payment_app_id", "data"} & set(item))

    invalid_sub = view.validate_submission({
        "reply": "可以试试。",
        "referenced_goods_ids": ["ghost-goods"],
        "referenced_place_ids": ["ghost-place"],
    })
    assert invalid_sub["valid"] is False and invalid_sub["error_code"] == "ASSISTANT_FACT_INVALID"

    valid_sub = view.validate_submission({
        "reply": "可以试试三杯咖啡的柠檬茶。",
        "referenced_goods_ids": ["lemon-tea"],
        "referenced_place_ids": ["cafe"],
    })
    assert valid_sub["valid"] is True

    with pytest.raises(ProtocolError, match="Fact guard rejected assistant outcome ids"):
        engine.complete_assistants([
            AssistantSessionOutcome(
                action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
                reply="可以试试。", referenced_goods_ids=("ghost-goods",), referenced_place_ids=(),
            )
        ])

    receipt = engine.complete_assistants([
        AssistantSessionOutcome(
            action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
            reply="可以试试三杯咖啡的柠檬茶。",
            referenced_goods_ids=("lemon-tea",), referenced_place_ids=("cafe",),
        )
    ])
    assert receipt.completed_count == 1
    completed = engine.context.state.activities[task.activity_id]
    assert completed.status == "completed" and completed.concluded_at == engine.context.state.current_time
    assert len(completed.data["answer"]["goods_rows"]) == 1
    assert len(completed.data["answer"]["place_rows"]) == 1
    assert engine.context.state.agents[1].assistant_threads["chatgpt"].turn_count == 1
