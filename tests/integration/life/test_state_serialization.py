"""生活状态规范序列化的跨进程回归。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from worldmock.foundation.serialization import canonical_json
from worldmock.recording_engine.storage.store import FootprintStore
from worldmock.state.planning.errands import ErrandState
from worldmock.state.world.world import WORLD_SCHEMA_VERSION, WorldState
from worldmock.state.world.activity import ActivityState, KitUse
from worldmock.state.world.agent import AgentState, BodyState, TasteRow, TasteTable


def _world_state() -> WorldState:
    """构造覆盖全部持久字符串集合的最小世界。"""
    agent = AgentState(
        agent_id=1,
        name="Alice",
        location_id="home",
        balance_account_id="agent:1",
        body=BodyState(energy_kcal=500, sleep_pressure=0.0, sleep_deficit_hours=1, sleep_need_hours=7.5,
                       chronotype_midsleep=4.0, relaxation_need=0.5, social_need=0.5,
                       social_need_growth_per_hour=0.06),
        callback_once_keys={"fuel:2026-01-06", "fuel:2026-01-05"},
        body_settled_at=1,
        next_decision_at=1,
    )
    activity = ActivityState(
        activity_id="activity-1",
        agent_id=1,
        location_id="home",
        kind="interact",
        status="active",
        started_at=1,
        planned_end_at=10,
        last_settled_at=1,
        elapsed_seconds=0,
        planned_duration_seconds=9,
        resource_claims={"first"},
        origin_action_id="action-1",
        origin_wakeup_id="wakeup-1",
        origin_request_event_id="request-1",
        data={"action": "interact"},
    )
    return WorldState(
        schema_version=WORLD_SCHEMA_VERSION,
        version=1,
        current_time=1,
        end_time=10,
        run_id="run-1",
        timezone="Asia/Shanghai",
        persona_sha256s={1: "a" * 64},
        config_sha256="b" * 64,
        agents={1: agent},
        accounts={"agent:1": 0, "external:scenario": 0},
        activities=[activity],
        random_seed=1,
        random_state="random-state",
    )


def _set_arrays(payload: dict) -> list[list[str]]:
    """按模型声明顺序取得全部持久集合的 JSON 数组。"""
    agent = payload["agents"]["1"]
    activity = payload["activities"][0]
    return [
        agent["callback_once_keys"],
        activity["resource_claims"],
    ]


def _subprocess_env(root: Path, seed: int) -> dict[str, str]:
    """绑定隔离 checkout 和明确 Python 哈希种子。"""
    environment = dict(os.environ)
    environment.update(
        PYTHONHASHSEED=str(seed),
        PYTHONPATH=os.pathsep.join((str(root / "src"), str(root))),
        LITELLM_LOCAL_MODEL_COST_MAP="True",
    )
    return environment


def _commit_readonly_in_subprocess(root: Path, run_dir: Path, seed: int) -> str:
    """在真实独立解释器中打开状态并执行同版本事件提交。"""
    script = '\nimport json\nimport sys\nfrom worldmock.recording_engine.events.models import EventDraft; from worldmock.foundation.serialization import canonical_json\nfrom worldmock.recording_engine.storage.store import FootprintStore\nfrom worldmock.state.world.world import WorldState\n\nstore = FootprintStore(sys.argv[1])\nstate = WorldState.model_validate(store.state)\npayload = state.model_dump(mode="json")\nstore.require_committed(payload)\nstore.append_evidence([EventDraft(event_type="environment_event", occurred_at=1,\n                                  visibility="system", data={"kind": "readonly_probe"})])\nsys.stdout.buffer.write(canonical_json(payload))\nstore.close()\n'
    result = subprocess.run(
        [sys.executable, "-c", script, str(run_dir)],
        cwd=root,
        env=_subprocess_env(root, seed),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def test_json_mode_sorts_every_persisted_string_set() -> None:
    """全部当前持久集合保留数组形状并按元素排序。"""
    state = _world_state()
    payload = state.model_dump(mode="json")

    for values in _set_arrays(payload):
        assert isinstance(values, list)
        assert values == sorted(values)
    assert isinstance(state.model_dump()["agents"][1]["callback_once_keys"], set)
    assert isinstance(state.model_dump()["activities"]["activity-1"]["resource_claims"], set)
    assert "presentation_state" not in payload


def _errand(errand_id: str, registered_at: int, progress: float) -> ErrandState:
    """一条未完成事务（取得两份商品，带部分进展与已交付的提醒）。"""
    return ErrandState(errand_id=errand_id, name=f"事务 {errand_id}", product_id="product-a",
                       quantity=2, progress=progress, memo="下班顺路买", registered_at=registered_at, remind_at=5,
                       reminded_at=6, origin_action_id=errand_id.split(":")[0], origin_event_id="request-1")


def test_open_errands_round_trip_through_json_with_a_byte_stable_encoding(tmp_path: Path) -> None:
    """人物的未完成事务随世界状态往返（docs/design/04-simulation-engine.md 「存放」、2.7）：JSON 模式按事务身份为键写出
    完整快照，读回逐值相等；规范编码不随字典插入顺序变化；经 FootprintStore 落盘再打开后状态字节相同。"""
    first, second = _errand("action-2:errand:0", 3, 0.1 + 0.2), _errand("action-1:errand:1", 2, 1.0)
    forward, backward = _world_state(), _world_state()
    forward.agents[1] = forward.agents[1].model_copy(update={"errands": {item.errand_id: item for item in (first, second)}})
    backward.agents[1] = backward.agents[1].model_copy(update={"errands": {item.errand_id: item for item in (second, first)}})
    payload = forward.model_dump(mode="json")
    assert payload["agents"]["1"]["errands"]["action-2:errand:0"] == {
        "errand_id": "action-2:errand:0", "name": "事务 action-2:errand:0", "product_id": "product-a",
        "quantity": 2, "progress": 0.3, "memo": "下班顺路买", "registered_at": 3, "remind_at": 5, "reminded_at": 6,
        "origin_action_id": "action-2", "origin_event_id": "request-1"}
    assert WorldState.model_validate(payload) == forward
    assert WorldState.model_validate_json(json.dumps(payload)).agents[1].errands == {
        "action-2:errand:0": first, "action-1:errand:1": second}
    assert canonical_json(payload) == canonical_json(backward.model_dump(mode="json"))
    store = FootprintStore.create(tmp_path / "run", {"run_id": "run-1", "agent_ids": [1]}, payload)
    store.close()
    reopened = FootprintStore(tmp_path / "run")
    assert canonical_json(WorldState.model_validate(reopened.state).model_dump(mode="json")) == canonical_json(payload)
    reopened.close()


def test_readonly_commit_is_identical_across_python_hash_seeds(tmp_path: Path) -> None:
    """不同哈希种子的独立进程可对同一状态提交只读事件。"""
    root = Path(__file__).resolve().parents[3]
    base = tmp_path / "base"
    state = _world_state().model_dump(mode="json")
    store = FootprintStore.create(base, {"run_id": "run-1", "agent_ids": [1]}, state)
    store.close()
    first = tmp_path / "seed-1"
    second = tmp_path / "seed-2"
    shutil.copytree(base, first)
    shutil.copytree(base, second)

    first_payload = _commit_readonly_in_subprocess(root, first, 1)
    second_payload = _commit_readonly_in_subprocess(root, second, 2)

    assert first_payload == second_payload
    assert _set_arrays(json.loads(first_payload)) == _set_arrays(state)


def test_world_state_schema_is_twenty_three_and_the_previous_version_is_refused() -> None:
    """世界状态结构版本是 23；结构号 22 及更旧的世界状态与已删除字段 weather_by_date 均被拒绝。"""
    import pytest
    from pydantic import ValidationError

    assert WORLD_SCHEMA_VERSION == 23
    payload = _world_state().model_dump(mode="json")
    payload["agents"]["1"]["lodging_stays"] = {"hotel-1": 1767672000}
    payload["activities"][0]["approved_queue"] = ["c-short", "c-live"]
    payload["activities"][0]["autoplay_enabled"] = True
    validated = WorldState.model_validate(payload)
    assert validated.schema_version == 23
    assert validated.agents[1].lodging_stays == {"hotel-1": 1767672000}
    assert validated.activities["activity-1"].approved_queue == ("c-short", "c-live")
    assert validated.activities["activity-1"].autoplay_enabled is True
    with pytest.raises(ValidationError, match="weather_by_date"):
        WorldState.model_validate({**payload, "weather_by_date": {"2026-01-05": {"test-city": "sunny"}}})
    for retired in (22, 21, 20, 19, 18, 17, "23", None):
        with pytest.raises(ValidationError, match="schema_version"):
            WorldState.model_validate({**payload, "schema_version": retired})
    missing = {key: value for key, value in payload.items() if key != "schema_version"}
    with pytest.raises(ValidationError, match="schema_version"):
        WorldState.model_validate(missing)


def _tasted_world() -> WorldState:
    """人物的口味表三类行各一（存量是非整齐浮点）、食材包重置记录一条；两项 interact 活动所用的食材包一为收到的商品、
    一为家里原有的食材。"""
    state = _world_state()
    table = TasteTable(
        goods={"beef-noodles": TasteRow(fatigue_stock=0.1 + 0.2, habit_stock=1.4 * 2 ** (-1 / 3),
                                        last_eaten_at=5)},
        contents={"home-breakfast": TasteRow(fatigue_stock=2.2 * 2 ** (-2 / 3), habit_stock=0.15, last_eaten_at=3)},
        stores={"noodle-1": TasteRow(fatigue_stock=0.7, habit_stock=0.1 + 0.05, last_eaten_at=5)})
    state.agents[1] = state.agents[1].model_copy(update={
        "taste_table": table, "kit_resets": {"groceries": KitUse(goods_id="playing-cards", received_at=2)}})
    payload = state.model_dump(mode="json")
    received = {**payload["activities"][0], "activity_id": "activity-kit",
                "kit": {"goods_id": "playing-cards", "received_at": 2}}
    at_home = {**payload["activities"][0], "activity_id": "activity-home", "status": "paused",
               "kit": {"goods_id": None, "received_at": None}}
    return WorldState.model_validate({**payload, "activities": [received, at_home]})


def test_taste_table_and_kit_records_round_trip_through_json_with_a_byte_stable_encoding(tmp_path: Path) -> None:
    """口味表、食材包重置记录与活动所用的食材包随世界状态往返（docs/design/09-io-formats.md「世界、人物与活动」）：
    经规范 JSON 与 WorldState.model_validate 往返后模型相等、第二次转储与第一次逐字节相同，浮点存量逐位相同；经存储
    提交与重开后也相同。"""
    state = _tasted_world()
    payload = state.model_dump(mode="json")
    assert payload["agents"]["1"]["taste_table"]["goods"]["beef-noodles"]["fatigue_stock"] == 0.30000000000000004
    assert payload["agents"]["1"]["kit_resets"] == {"groceries": {"goods_id": "playing-cards", "received_at": 2}}
    assert [row["kit"] for row in payload["activities"]] == [
        {"goods_id": "playing-cards", "received_at": 2}, {"goods_id": None, "received_at": None}]
    encoded = canonical_json(payload)
    restored = WorldState.model_validate(json.loads(encoded))
    assert restored == state
    assert canonical_json(restored.model_dump(mode="json")) == encoded
    restored_row = restored.agents[1].taste_table.goods["beef-noodles"]
    assert restored_row.fatigue_stock.hex() == (0.1 + 0.2).hex()
    assert restored.activities["activity-kit"].kit == KitUse(goods_id="playing-cards", received_at=2)
    assert restored.activities["activity-home"].kit == KitUse(goods_id=None, received_at=None)
    store = FootprintStore.create(tmp_path / "run", {"run_id": "run-1", "agent_ids": [1]}, payload)
    store.close()
    reopened = FootprintStore(tmp_path / "run")
    try:
        assert canonical_json(WorldState.model_validate(reopened.state).model_dump(mode="json")) == encoded
    finally:
        reopened.close()


def test_taste_table_refuses_impossible_rows() -> None:
    """口味表的存量为负或非有限、时刻为负、行或表带未知字段时，WorldState.model_validate 拒绝。"""
    import pytest
    from pydantic import ValidationError

    payload = _tasted_world().model_dump(mode="json")
    assert WorldState.model_validate(payload).agents[1].taste_table.goods
    for kind, change in (("goods", {"fatigue_stock": -0.1}), ("contents", {"habit_stock": float("nan")}),
                         ("stores", {"last_eaten_at": -1}), ("goods", {"eaten_by": "agent:1"})):
        broken = json.loads(json.dumps(payload))
        rows = broken["agents"]["1"]["taste_table"][kind]
        key = next(iter(rows))
        rows[key] = {**rows[key], **change}
        with pytest.raises(ValidationError):
            WorldState.model_validate(broken)
    broken = json.loads(json.dumps(payload))
    broken["agents"]["1"]["taste_table"]["apps"] = {}
    with pytest.raises(ValidationError):
        WorldState.model_validate(broken)


def test_day_session_round_trips_through_world_state_and_store(tmp_path: Path) -> None:
    """AgentState.day_session 随 WorldState v18 与 FootprintStore 往返且规范 JSON 编码逐字节稳定。"""
    from worldmock.state.decisions.day_session import DaySessionState

    session = DaySessionState(
        local_date="2026-01-05",
        system_prompt='{"layer":"系统层"}',
        tools_digest="a" * 64,
        messages=(
            {"role": "system", "content": '{"layer":"系统层"}'},
            {"role": "user", "content": "[]"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c-1", "type": "function", "function": {"name": "continue_activity", "arguments": '{"reason":null}'}},
            ]},
        ),
        pending_boundary_calls=("c-1",),
        last_observed_layers={"todo_layer": {"layer": "待办层"}},
        loaded_target_keys=(("product", "lemon-tea"),),
        compaction_count=1,
        compacted_through_seq=12,
        last_prompt_tokens=4500,
    )
    state = _world_state()
    state.agents[1] = state.agents[1].model_copy(update={"day_session": session})
    payload = state.model_dump(mode="json")
    assert WorldState.model_validate(payload) == state
    store = FootprintStore.create(tmp_path / "run", {"run_id": "run-1", "agent_ids": [1]}, payload)
    store.close()
    reopened = FootprintStore(tmp_path / "run")
    try:
        assert canonical_json(WorldState.model_validate(reopened.state).model_dump(mode="json")) == canonical_json(payload)
    finally:
        reopened.close()


def test_world_state_with_a_running_search_round_trips(engine_factory, tmp_path: Path) -> None:
    """真实引擎开始一次搜索后写共同检查点：恢复出的世界里搜索活动与挂起对话逐值相等，世界状态能写入能读回；重开的引擎把它
    做完时时长与 app 不重抽，答案与不中断的父运行逐值相同（docs/design/09-io-formats.md）。"""
    from tests.integration.runtime_fixtures import branch_of
    from tests.life.conftest import advance_next, search_world
    from tests.life.environment_runtime import act
    from worldmock.state.decisions.barrier import SearchSessionOutcome

    parent = engine_factory()
    observed, result = act(parent, "search", search_world("柠檬茶", prefer="饿了么"))
    assert result.status == "in_progress", result.error_code
    running = parent.context.state.activities[result.activity_id]
    assert (running.kind, running.resource_claims) == ("search", {"second"})
    assert running.data["app_id"] == "eleme"
    assert parent.context.state.agents[1].suspended_loop is not None
    payload = parent.context.state.model_dump(mode="json")
    assert WorldState.model_validate(payload).model_dump(mode="json") == payload
    child = branch_of(parent, tmp_path, "resume", observed["observation_event_id"])
    try:
        restored = child.context.state.activities[result.activity_id]
        assert restored == running and restored.data["app_id"] == "eleme"
        assert child.context.state.agents[1].suspended_loop == parent.context.state.agents[1].suspended_loop
        for engine in (parent, child):
            while not engine.due_searches():
                advance_next(engine)
            [(task, _)] = engine.due_searches()
            engine.complete_searches([SearchSessionOutcome(
                action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
                goods_ids=("lemon-tea",), place_ids=(), summary="找到柠檬茶",
            )])
        done, again = (engine.context.state.activities[result.activity_id] for engine in (parent, child))
        assert (again.planned_duration_seconds, again.data["app_id"]) == (
            running.planned_duration_seconds, running.data["app_id"])
        assert again.data["answer"] == done.data["answer"] and done.data["answer"]["goods_rows"]
    finally:
        child.close()


def _two_activities() -> WorldState:
    """先加入 activity-z（进行中）、再加入 activity-a（暂停）的世界：身份的字典序与加入先后相反。"""
    payload = _world_state().model_dump(mode="json")
    first = {**payload["activities"][0], "activity_id": "activity-z"}
    second = {**payload["activities"][0], "activity_id": "activity-a", "status": "paused"}
    return WorldState.model_validate({**payload, "activities": [first, second]})


def test_activities_are_an_array_in_insertion_order() -> None:
    """活动在 JSON 里是按加入世界的先后排列的数组：Python 与 JSON 两条读回路径都按数组先后还原映射，规范 JSON 只给对象的
    键排序、不改数组次序；Python 模式的导出仍是以身份为键的映射。"""
    state = _two_activities()
    payload = state.model_dump(mode="json")
    assert isinstance(payload["activities"], list)
    assert [row["activity_id"] for row in payload["activities"]] == ["activity-z", "activity-a"]
    assert list(WorldState.model_validate(payload).activities) == ["activity-z", "activity-a"]
    assert list(WorldState.model_validate_json(json.dumps(payload)).activities) == ["activity-z", "activity-a"]
    encoded = json.loads(canonical_json(payload))
    assert [row["activity_id"] for row in encoded["activities"]] == ["activity-z", "activity-a"]
    python_mode = state.model_dump()["activities"]
    assert isinstance(python_mode, dict) and list(python_mode) == ["activity-z", "activity-a"]


def test_repeated_or_malformed_activity_arrays_are_refused(caplog) -> None:
    """活动只接受活动对象的数组：两项身份相同、以身份为键的映射、缺 activity_id 的一项和不是对象的一项都拒绝，并写英文
    错误日志。"""
    import logging

    import pytest
    from pydantic import ValidationError

    payload = _world_state().model_dump(mode="json")
    activity = payload["activities"][0]
    caplog.set_level(logging.ERROR)
    with pytest.raises(ValidationError, match="world activities repeat an activity identity"):
        WorldState.model_validate({**payload, "activities": [activity, dict(activity)]})
    assert "World activities repeat the activity identity activity-1" in caplog.text
    malformed = ({activity["activity_id"]: activity},
                 [{key: value for key, value in activity.items() if key != "activity_id"}],
                 ["activity-1"])
    for value in malformed:
        caplog.clear()
        with pytest.raises(ValidationError, match="world activities must be an array of activity objects"):
            WorldState.model_validate({**payload, "activities": value})
        assert "World activities are not an array of activity objects" in caplog.text


def _stored_activity_ids(run_dir: Path) -> list[str]:
    """运行库 world_state 行里活动数组的身份，按存储先后。"""
    import sqlite3

    with sqlite3.connect(run_dir / "footprints.sqlite") as connection:
        body = connection.execute("SELECT body FROM world_state WHERE singleton=1").fetchone()[0]
    return [row["activity_id"] for row in json.loads(body)["activities"]]


def _started_pair(engine) -> list[str]:
    """同一决策里在家开始「测试休息」并打开哔哩哔哩，返回两项活动的身份（主、副）。"""
    from tests.life.conftest import do_at, use_app
    from tests.life.environment_runtime import act_group

    _, results = act_group(engine, "pair", do_at("家", "测试休息"), use_app("哔哩哔哩"))
    assert [item.status for item in results] == ["in_progress", "in_progress"]
    return [item.activity_id for item in results]


def test_restored_world_keeps_the_live_activity_order(engine_factory, tmp_path: Path) -> None:
    """开始组先开始副活动、再开始主活动，所以活动先后与身份的字典序不同；从检查点恢复的分支世界保持不中断运行的先后，
    分支库里的世界行也按这个先后存数组。"""
    from tests.integration.runtime_fixtures import branch_of

    parent = engine_factory()
    main, side = _started_pair(parent)
    live = list(parent.context.state.activities)
    assert live == [side, main] and live != sorted(live)
    child = branch_of(parent, tmp_path, "resume", "-")
    try:
        assert list(child.context.state.activities) == live
        assert _stored_activity_ids(tmp_path / "branch") == live
    finally:
        child.close()


def test_same_version_commit_after_an_activity_update_keeps_the_stored_order(engine_factory) -> None:
    """开始组之后用 report_status 播报主活动（这一步原位换掉主活动的条目），再取一次观察：观察之前与已提交世界的逐字节
    比较通过，世界行里活动的先后与引擎世界相同。"""
    from tests.life.conftest import advance_until_ready, report_request
    from tests.life.environment_runtime import act, every_five_minutes

    engine = engine_factory(mutate=every_five_minutes)
    main, side = _started_pair(engine)
    assert advance_until_ready(engine)
    name = engine.context.state.activities[main].name
    _, reported = act(engine, "report", report_request(name), "report_status")
    assert reported.status == "completed", reported.error_code
    assert list(engine.context.state.activities) == [side, main]
    engine.observations.build_wakeup_observation(engine.context.state.agents[1])
    assert _stored_activity_ids(engine.context.store.run_dir) == list(engine.context.state.activities)
