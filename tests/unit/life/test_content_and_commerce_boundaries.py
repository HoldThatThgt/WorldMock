"""真实推送、内容选择与订单边界的拒绝和幂等行为。"""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from tests.frozen_inputs import fixture_metadata
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.prerequisite_inputs import (
    CLOCK,
    app_content,
    dingtalk_environment,
    moment,
    silence_other_pushes,
    weekday_hours,
)
from tests.unit.life.test_environment_content import NOTICE, context_state, dingtalk_world, world_at
from tests.unit.life.test_environment_commerce import environment, finish, operate_phases, pending, runtime, world
from worldmock.foundation.errors import BusinessRuleError, IntegrityError, PreconditionError
from worldmock.state.decisions.content_filter import ContentFilterOutcome
from worldmock.state.interaction.actions import binding_action
from worldmock.simulation_engine.scheduling.callbacks.app_push import (
    _push_candidates,
    issue_app_push,
    open_app_push,
    release_app_pushes,
    validate_app_pushes,
)
from worldmock.simulation_engine.commerce.purchase.basket import activity_orders
from worldmock.simulation_engine.commerce.fulfillment.commerce import deliver_order
from worldmock.configuration.inputs.environment import load_environment
from worldmock.simulation_engine.activities.content.content_filter_recall import RecallQuery, recall_batches
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    eligible_contents,
    next_episode,
)
from worldmock.simulation_engine.activities.content.interact import InteractivityRuntime
from worldmock.simulation_engine.activities.content.location_activities import (
    consume_callback_state,
    location_units,
    unit_binding,
)
from worldmock.simulation_engine.observation.wording.content_prerequisite import unit_target_episode
from worldmock.state.world.kinds import ActivityStatus, SessionKind, SessionStatus
from worldmock.state.world.agent import AppPush, ContentProgress, SessionState
from worldmock.simulation_engine.commerce.fulfillment.parcel import require_ready_parcels
from worldmock.simulation_engine.commerce.purchase.purchase_offers import quote_goods
from worldmock.simulation_engine.commerce.purchase.purchase_phases import PAYMENT, activity_phases, advance_phases
from worldmock.simulation_engine.commerce.fulfillment.receipt import settle_receipt


def app_row(context, app_id):
    """内容 app 的绑定行（与观察的私有绑定同形），选中它唯一的 interact 行。"""
    action = binding_action("interact")
    return {"object": context.catalog.apps[app_id].name, "kind": "app", "object_id": app_id,
            "actions": [action], "selected_action": action}


def _stage_push(context, state, scheduled_id: str) -> None:
    """若有可推送候选应用，则为该推送事件暂存首条合法过滤结果。"""
    candidates = _push_candidates(state, context.catalog, 1)
    if not candidates:
        return
    app_id = sorted(candidates)[0]
    stay = state.sessions["stay"].location_id if state.sessions["stay"].kind == SessionKind.STAY else None
    batches = recall_batches(
        context.catalog, state, ContentRequest(1, app_id, stay),
        RecallQuery(channel="app_push", seed_key=f"content-filter:{scheduled_id}:{app_id}"),
    )
    if not batches:
        return
    context.staged_content_filters[f"push:{scheduled_id}"] = ContentFilterOutcome(
        task_key=f"push:{scheduled_id}", channel="app_push", agent_id=1, app_id=app_id,
        mode="push", selected_ids=(batches[0][0].content_id,), reason="测试推送选中。", batch_index=0,
    )


def _stage_interact(context, action_id: str, app_id: str, selected_ids: tuple[str, ...], *, mode: str = "browse") -> None:
    """为指定 interact 动作暂存内容过滤结果。"""
    context.staged_content_filters[f"interact:{action_id}"] = ContentFilterOutcome(
        task_key=f"interact:{action_id}", channel="interact", agent_id=1, app_id=app_id,
        mode=mode, selected_ids=selected_ids, reason="测试内容选中。", batch_index=0,
    )


def issued(context_state):
    context, state = context_state
    event = SimpleNamespace(agent_id=1, scheduled_id="actual-push", due_at=state.current_time)
    _stage_push(context, state, event.scheduled_id)
    changed, data, _ = issue_app_push(state, event, context)
    return context, changed, data


@pytest.mark.parametrize("app,content", [("unknown", "c-course"), ("bilibili", "unknown"),
                                       ("bilibili", "parcel-service"), ("bilibili", "c-long")])
def test_restore_rejects_push_without_actual_app_binding_and_eligibility(context_state, app, content):
    context, state = context_state
    if content == "c-long":
        content = next(item.content_id for item in context.catalog.contents.values()
                       if "bilibili" in item.app_ids and not item.pushable)
    state.sessions["stay"].app_pushes[app] = AppPush(push_id="broken", content_id=content,
                                                  issued_at=state.current_time, status="pending")
    with pytest.raises(IntegrityError, match="invalid app or content"):
        validate_app_pushes(state, context.catalog)


def test_push_requires_a_current_session_and_release_without_session_is_identity(context_state):
    context, state = context_state
    absent = state.model_copy(update={"sessions": {}}, deep=True)
    event = SimpleNamespace(agent_id=1, scheduled_id="actual-push", due_at=state.current_time)
    with pytest.raises(IntegrityError, match="active session"):
        issue_app_push(absent, event, context)
    assert release_app_pushes(absent, 1, "c-course") is absent
    assert open_app_push(absent, 1, "bilibili", "c-course") == (absent, None)


def test_matching_push_opens_once_and_completion_release_prevents_reopening(context_state):
    _, state, data = issued(context_state)
    app, content = data["app_id"], data["content_id"]
    assert open_app_push(state, 1, app, "unknown") == (state, None)
    opened, push = open_app_push(state, 1, app, content)
    assert push.status == "opened" and state.sessions["stay"].app_pushes[app].status == "pending"
    repeated, duplicate = open_app_push(opened, 1, app, content)
    assert repeated is opened and duplicate == push
    released = release_app_pushes(opened, 1, content)
    assert released.sessions["stay"].app_pushes[app].status == "released"
    assert open_app_push(released, 1, app, content) == (released, None)


def test_actual_interaction_starts_the_pinned_content_and_opens_its_current_push(context_state):
    context, state, data = issued(context_state)
    changed, activity, drafts = InteractivityRuntime(context).start(state, pending(), app_row(context, data["app_id"]),
                                                                    "home")
    assert activity.data["content_id"] == data["content_id"] and activity.resource_claims == {"second"}
    assert activity.data["pinned_by_push_id"] == data["push_id"]
    assert changed.sessions["stay"].app_pushes[data["app_id"]].status == "opened" and drafts == []
    assert state.sessions["stay"].app_pushes[data["app_id"]].status == "pending"


@pytest.mark.parametrize("content_id", [None, "unknown"])
def test_resume_rejects_an_activity_without_content_or_with_unknown_content(context_state, content_id):
    """每一项 interact 都有内容：用哔哩哔哩真实开始的活动把内容身份改成空或不存在的内容，恢复执行都以
    Persisted activity target is invalid 拒绝，世界状态不变。"""
    context, state = context_state
    interactivity = InteractivityRuntime(context)
    inv = pending()
    _stage_interact(context, inv.action_id, "bilibili", ("c-course",), mode="single")
    content_state, content_activity, _ = interactivity.start(state, inv, app_row(context, "bilibili"), "home")
    broken = content_activity.model_copy(update={"data": {**content_activity.data, "content_id": content_id}})
    before = content_state.model_dump(mode="json")
    with pytest.raises(IntegrityError, match="Persisted activity target is invalid"):
        interactivity.resume(content_state, broken)
    assert content_state.model_dump(mode="json") == before


@pytest.mark.parametrize("name,content_id,seconds", [("测试休息", "c-rest", 900), ("测试闲聊", "c-chat", 600)])
def test_named_location_unit_starts_exactly_that_content_in_the_first_slot(context_state, name, content_id, seconds):
    """在地点做事由人物点名单元：开始的就是这个单元的内容，引擎不替人物在地点的内容里挑选。"""
    context, state = context_state
    home = context.catalog.locations[state.agents[1].location_id]
    unit = next(unit for unit in location_units(context.catalog, home.kind) if unit.name == name)
    action = unit_binding(unit, False)
    row = {"object": home.display_name, "kind": "location", "object_id": home.location_id,
           "actions": [action], "selected_action": action}
    changed, activity, drafts = InteractivityRuntime(context).start(state, pending(), row, home.location_id)
    assert (activity.data["content_id"], activity.data["app_id"]) == (content_id, None)
    assert activity.data["pinned_by_push_id"] is None and activity.data["draw_index"] == 0
    assert activity.planned_duration_seconds == seconds and activity.resource_claims == {"first"}
    assert activity.name.startswith(f"进行{name}（") and activity.activity_id == "activity-buy"
    assert drafts == [] and changed.random_state == state.random_state and not state.activities


def test_started_series_precedes_unseen_independent_content_without_random_redraw(context_state):
    """已完成第一集的系列在粗召回中以第二集为代表集并入批次，且不改变世界随机态。"""
    context, state = context_state
    state.agents[1].content_progress["c-drama-1"] = ContentProgress(content_id="c-drama-1",
        position_seconds=0, completed_rounds=1, last_consumed_at=state.current_time)
    before = state.random_state
    batches = recall_batches(context.catalog, state, ContentRequest(1, "bilibili", "home"),
                             RecallQuery(channel="interact", seed_key="series-rep"))
    ids = [candidate.content_id for batch in batches for candidate in batch]
    assert "c-drama-2" in ids and "c-drama-1" not in ids and "c-drama-3" not in ids
    assert state.random_state == before


def test_unknown_goods_and_orders_never_change_resources(environment):
    state, commerce = world(environment), runtime(environment)
    before = state.model_dump(mode="json")
    with pytest.raises(BusinessRuleError, match="SUPPLY_NOT_FOUND"):
        quote_goods(environment, state, 1, "unknown", None)
    with pytest.raises(BusinessRuleError, match="ORDER_NOT_FOUND"):
        deliver_order(state, commerce.context, "unknown")
    with pytest.raises(BusinessRuleError, match="ORDER_NOT_FOUND"):
        settle_receipt(state, commerce.context, "unknown")
    assert state.model_dump(mode="json") == before


def test_paid_courier_rejects_early_arrival_and_repeated_station_arrival_is_identity(environment):
    commerce = runtime(environment)
    state, activity = commerce.prepare_purchase(world(environment), pending(), ("online-notebook",), None)
    state = operate_phases(state, activity)
    state, activity = finish(state, activity)
    state, _ = commerce.complete_purchase(state, activity)
    order = activity_orders(state, activity)[0]
    with pytest.raises(BusinessRuleError, match="DELIVERY_NOT_DUE"):
        deliver_order(state, commerce.context, order.order_id)
    due = state.model_copy(update={"current_time": order.expected_at}, deep=True)
    arrival = deliver_order(due, commerce.context, order.order_id)
    duplicate = deliver_order(arrival.state, commerce.context, order.order_id)
    assert duplicate.state is arrival.state and duplicate.order == arrival.order and duplicate.receipts == ()
    assert arrival.state.accounts == state.accounts and arrival.state.agents[1].body == state.agents[1].body
    assert arrival.order.status == "ready_for_pickup" and arrival.order.received_at is None


def test_paid_takeout_is_received_at_actual_arrival_with_exactly_one_goods_effect(environment):
    commerce = runtime(environment)
    state, activity = commerce.prepare_purchase(world(environment), pending(), ("lemon-tea",), None)
    state = operate_phases(state, activity)
    state, activity = finish(state, activity)
    state, _ = commerce.complete_purchase(state, activity)
    order = activity_orders(state, activity)[0]
    assert order.fulfillment == "delivery"
    due = state.model_copy(update={"current_time": order.expected_at}, deep=True)
    received = deliver_order(due, commerce.context, order.order_id)
    assert received.order.status == "delivered" and received.order.received_at == due.current_time
    assert len(received.receipts) == 1 and received.receipts[0].data["goods_id"] == "lemon-tea"
    assert received.state.agents[1].body.relaxation_need == pytest.approx(state.agents[1].body.relaxation_need - 0.1)
    assert received.state.accounts == state.accounts
    duplicate = deliver_order(received.state, commerce.context, order.order_id)
    assert duplicate.state is received.state and duplicate.receipts == ()


def test_partially_paid_purchase_is_rejected_before_any_order_is_charged(environment):
    commerce = runtime(environment)
    state, activity = commerce.prepare_purchase(world(environment, "store"), pending(),
                                                ("lemon-tea", "online-notebook"), None)
    first = activity_orders(state, activity)[0]
    state.deliveries[first.order_id] = first.model_copy(update={"paid_at": state.current_time})
    before = state.model_dump(mode="json")
    with pytest.raises(IntegrityError, match="^Purchase contains partially paid orders$"):
        commerce.complete_purchase(state, activity)
    assert state.model_dump(mode="json") == before


def test_skipped_payment_end_is_a_run_fault_that_leaves_the_orders_untouched(environment):
    commerce = runtime(environment)
    state, activity = commerce.prepare_purchase(world(environment, "store", random_state="payment-0"),
                                                pending(), ("lemon-tea", "online-notebook"), None)
    phase = next(item for item in activity_phases(state, activity) if item.step == PAYMENT)
    assert phase.started_at > state.current_time
    started = advance_phases(state.model_copy(update={"current_time": phase.started_at}, deep=True), activity,
                             state.current_time)
    paying = [order for order in started.deliveries.values() if order.payment_started_at is not None]
    assert paying and all((order.payment_started_at, order.payment_ended_at) == (phase.started_at, None)
                          for order in paying)
    skipped = started.model_copy(update={"current_time": phase.ended_at + 1}, deep=True)
    before = skipped.model_dump(mode="json")
    with pytest.raises(IntegrityError, match="^Purchase phase boundary was skipped$"):
        advance_phases(skipped, activity, phase.started_at)
    assert skipped.model_dump(mode="json") == before


def test_parcel_collection_requires_real_station_then_receives_all_once(environment):
    commerce = runtime(environment)
    state, activity = commerce.prepare_purchase(world(environment), pending(), ("online-notebook",), None)
    state = operate_phases(state, activity)
    state, activity = finish(state, activity)
    state, _ = commerce.complete_purchase(state, activity)
    order = activity_orders(state, activity)[0]
    state = deliver_order(state.model_copy(update={"current_time": order.expected_at}, deep=True),
                          commerce.context, order.order_id).state
    with pytest.raises(PreconditionError):
        require_ready_parcels(state, commerce.context, 1, "parcel-station")
    state.agents[1].location_id = "parcel-station"
    changed, receipts = commerce.collect_parcels(state, 1, "parcel-station")
    assert len(receipts) == 1 and changed.deliveries[order.order_id].status == "delivered"
    assert changed.accounts == state.accounts


OFFICE_MORNING = {"location_kinds": ["office"], "opens": weekday_hours(("08:00", "10:00"))}
MORNING = app_content("dingtalk-morning", "晨会纪要", OFFICE_MORNING, pushable=True)
REMINDER = app_content("dingtalk-reminder", "日报提醒", {"opens": weekday_hours(("17:00", "20:00"))}, pushable=True)
EPISODES = tuple(app_content(f"dingtalk-week-{number}", f"周会第{number}段", OFFICE_MORNING,
                             series={"title": "周会", "episode": number}) for number in (1, 2, 3))


def quiet_world(tmp_path, contents, when, location_id, origin_id="home"):
    """钉钉带给定内容、其他 app 的内容都不可推送的最小真实世界；location_id 为 None 时人在从 origin_id 出发的路上。"""
    root = silence_other_pushes(dingtalk_environment(tmp_path / "input", *contents))
    return world_at(root, moment(*when), location_id, origin_id)


def push(context, state):
    """在当前这一秒处理一条整点推送事件。"""
    event = SimpleNamespace(agent_id=1, scheduled_id="actual-push", due_at=state.current_time)
    _stage_push(context, state, event.scheduled_id)
    changed, data, _ = issue_app_push(state, event, context)
    return changed, data


@pytest.mark.parametrize("when,location_id,pushed", [
    ((12, 9, 0), "office", "dingtalk-morning"),
    ((12, 9, 0), "home", None),
    ((12, 10, 0), "office", None),
    ((17, 9, 0), "office", None),
], ids=["office-in-hours", "home", "hours-over", "saturday"])
def test_push_candidates_are_the_pushable_contents_eligible_at_that_second(tmp_path, when, location_id, pushed):
    """推送候选只含此刻合格且标了 pushable 的内容；没写前提但不可推送的公告从不是候选。"""
    context, state = quiet_world(tmp_path, (MORNING, NOTICE), when, location_id)
    changed, data = push(context, state)
    if pushed is None:
        assert data == {"kind": "app_push", "pushed": False, "session_id": "stay"}
        assert changed is state and not state.sessions["stay"].app_pushes
        return
    assert (data["app_id"], data["content_id"], data["title"]) == ("dingtalk", pushed, "晨会纪要")
    assert changed.sessions["stay"].app_pushes["dingtalk"].status == "pending"
    assert changed.random_state == state.random_state
    validate_app_pushes(changed, context.catalog)


@pytest.mark.parametrize("origin_id,destination_id", [("home", "office"), ("office", "home")],
                         ids=["towards-the-office", "after-leaving-the-office"])
def test_content_that_needs_a_place_is_no_push_candidate_on_the_road(tmp_path, origin_id, destination_id):
    """人在路上既不算在目的地也不算在出发地：周一 09:00 去办公室的路上，或刚离开办公室（人物记录的地点仍是办公室），
    只在办公室能开始的晨会纪要都不是候选。"""
    context, state = quiet_world(tmp_path, (MORNING, NOTICE), (12, 9, 0), None, origin_id)
    road = state.sessions["stay"]
    assert (road.kind, road.origin_id, road.destination_id) == (SessionKind.TRANSIT, origin_id, destination_id)
    assert state.agents[1].location_id == origin_id
    changed, data = push(context, state)
    assert data == {"kind": "app_push", "pushed": False, "session_id": "stay"}
    assert changed is state and not road.app_pushes


@pytest.mark.parametrize("hour,pushed", [(18, True), (16, False)])
def test_time_only_pushable_content_is_judged_by_the_clock_on_the_road(tmp_path, hour, pushed):
    """人在路上时带地点前提的内容不是候选，只带时段前提的内容照常按时刻判定。"""
    context, state = quiet_world(tmp_path, (MORNING, REMINDER), (12, hour, 0), None)
    _, data = push(context, state)
    assert data.get("content_id") == ("dingtalk-reminder" if pushed else None)
    assert data.get("pushed", True) is pushed


def finish_episode(interactivity, state, activity):
    """把活动当前这一集推进到计划结束，再交给内容结算（同系列在这里接下一集）。"""
    content = interactivity.context.catalog.contents[activity.data["content_id"]]
    end = activity.planned_end_at
    done = activity.model_copy(update={
        "media_position_seconds": float(content.duration_seconds), "last_settled_at": end, "ended_at": end,
        "elapsed_seconds": activity.elapsed_seconds + content.duration_seconds, "status": ActivityStatus.COMPLETED})
    staged = state.model_copy(update={"current_time": end, "activities": {**state.activities, done.activity_id: done}})
    changed, evidence = interactivity.advance(staged, done, end)
    return changed, changed.activities[done.activity_id], evidence


@pytest.mark.parametrize("lapse,started", [("hours", (12, 9, 59, 30)), ("road", (12, 9, 0, 0))])
def test_series_with_a_prerequisite_stops_next_episode_after_the_prerequisite_lapses(tmp_path, lapse, started):
    """前提管开始也管续集：运行中的这一集在前提失效后不中断并照常做完，但下一集接续判定前提未满足而收尾。"""
    context, state = dingtalk_world(tmp_path, EPISODES, when=started)
    interactivity = InteractivityRuntime(context)
    inv = pending()
    _stage_interact(context, inv.action_id, "dingtalk", ("dingtalk-week-1",), mode="browse")
    state, activity, _ = interactivity.start(state, inv, app_row(context, "dingtalk"), "office")
    assert activity.data["content_id"] == "dingtalk-week-1" and activity.planned_end_at == moment(*started) + 60
    activity = activity.model_copy(update={
        "data": {**activity.data, "accepted_event_id": "accepted"},
        "approved_queue": ("dingtalk-week-2",),
    })
    if lapse == "road":
        road = SessionState(session_id="stay", agent_id=1, kind=SessionKind.TRANSIT, origin_id="office",
                            destination_id="home", status=SessionStatus.ACTIVE, started_at=state.current_time,
                            name="去家的路上")
        state = state.model_copy(update={"sessions": {"stay": road}})
    request = ContentRequest(1, "dingtalk", None if lapse == "road" else "office")
    state, activity, evidence = finish_episode(interactivity, state, activity)
    # 这一集做完的那一秒，这个 app 已经没有合格内容，下一集续接同样因前提未满足而收尾
    assert eligible_contents(context.catalog, state, request) == ()
    assert evidence["completed"] is True and activity.status == ActivityStatus.COMPLETED
    assert activity.data["content_id"] == "dingtalk-week-1"
    assert state.current_time == moment(*started) + 60
    assert {key: item.completed_rounds for key, item in state.agents[1].content_progress.items()} == {
        "dingtalk-week-1": 1}


def test_restore_accepts_a_lapsed_push_and_a_running_content_whose_prerequisite_no_longer_holds(tmp_path):
    """带着不合格推送和进行中的带前提内容的世界是合法状态，恢复核对不加前提这一项。"""
    from worldmock.simulation_engine.activities.lifecycle.activity_validation import validate_activity_targets

    context, state = quiet_world(tmp_path, (CLOCK, MORNING), (12, 9, 0), "office")
    state, data = push(context, state)
    assert data["content_id"] == "dingtalk-morning"
    interactivity = InteractivityRuntime(context)
    state = state.model_copy(update={"current_time": moment(12, 9, 59)}, deep=True)
    state, activity, _ = interactivity.start(state, pending(), app_row(context, "dingtalk"), "office")
    assert activity.data["pinned_by_push_id"] == data["push_id"]
    activity = activity.model_copy(update={"data": {**activity.data, "accepted_event_id": "accepted"}})
    # 推送打开后时段结束、人回了家：进行中的晨会内容与另一条仍未打开的推送都不再满足前提
    pending_push = AppPush(push_id="later", content_id="dingtalk-morning", issued_at=moment(12, 9), status="pending")
    home = state.sessions["stay"].model_copy(update={"location_id": "home", "app_pushes": {"dingtalk": pending_push}})
    lapsed = state.model_copy(update={"current_time": moment(12, 12, 30), "sessions": {"stay": home},
                                      "activities": {activity.activity_id: activity}})
    assert eligible_contents(context.catalog, lapsed, ContentRequest(1, "dingtalk", "home")) == ()
    validate_activity_targets(lapsed, context.catalog, context.persona_by_id)
    validate_app_pushes(lapsed, context.catalog)


def test_unit_target_episode_and_next_episode_boundary_cases(tmp_path):
    """@brief 空单元与已耗尽一次性单元均返回 None；next_episode 跳过已读完的一次性后续集。"""
    assert unit_target_episode((), None) is None

    root = copy_environment(tmp_path / "once-series")
    rows = catalog_rows(root, "content-catalog.jsonl")
    for cid in ("c-drama-1", "c-drama-2", "c-drama-3"):
        row = next(item for item in rows if item["content_id"] == cid)
        row["repeatable"] = False
    write_catalog_rows(root, "content-catalog.jsonl", rows)
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    catalog = loaded.catalog

    base_state = world(loaded)
    agent_done_all = base_state.agents[1].model_copy(update={"content_progress": {
        cid: ContentProgress(content_id=cid, completed_rounds=1, position_seconds=0.0, last_consumed_at=100)
        for cid in ("c-drama-1", "c-drama-2", "c-drama-3")
    }})
    unit = tuple(catalog.contents[cid] for cid in ("c-drama-1", "c-drama-2", "c-drama-3"))
    assert unit_target_episode(unit, agent_done_all) is None

    agent_ep2_done = base_state.agents[1].model_copy(update={"content_progress": {
        "c-drama-2": ContentProgress(content_id="c-drama-2", completed_rounds=1,
                                     position_seconds=0.0, last_consumed_at=100),
    }})
    moment_now = datetime(2026, 1, 5, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert next_episode(catalog, agent_ep2_done, catalog.contents["c-drama-1"], 2,
                        (catalog.locations["home"], moment_now)) is None


def test_consume_callback_state_rejects_negative_balance(tmp_path):
    """@brief 扣减凭状态内容或边之前状态已为 0 时抛出 IntegrityError。"""
    root = copy_environment(tmp_path / "zero-cb")
    write_catalog_rows(root, "callbacks.jsonl", [
        {"cap": 2, "gain_on_goods": [], "initial": 0, "reset_on_goods": [], "state": "token"},
    ])
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    base_state = world(loaded)
    base_state = base_state.model_copy(update={
        "agents": {1: base_state.agents[1].model_copy(update={"callback_states": {"token": 0}})},
    })
    with pytest.raises(IntegrityError, match="below zero"):
        consume_callback_state(base_state, 1, "token", ("req-1", None))
