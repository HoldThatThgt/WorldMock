"""分城气象与昼夜气温在运行期环境层、子会话、午夜事件与正式导出认证中的端到端集成测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import tomlkit

from tests.footprints.recording import final_checkpoint, read_export, write_manifest, write_rows
from tests.integration.runtime.current_contract_fixtures import ScriptedModel, ToolResponse, resolved_binding
from tests.life.conftest import (
    advance_next,
    conclude_request,
    do_at,
    purchase,
    search_world,
    sleep,
    stage_day_plan,
    travel,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import (
    _settle_due_assistants,
    act,
    events,
    finish_activity,
    observe_only,
    run_to_end,
)
from worldmock.agents.life_agent import LifeAgent, person_inputs
from worldmock.agents.search.search_prompt import search_user_message
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.export.export import EXPORT_SCHEMA_VERSION, export_run
from worldmock.recording_engine.projections.weather import WEATHER_ARTIFACT_FIELDS
from worldmock.recording_engine.validation.validation import validate_export
from worldmock.simulation_engine.observation.layers.observe import _environment_changes
from worldmock.simulation_engine.scheduling.clock.weather import current_temperature_c
from worldmock.state.interaction.actions import ASSISTANT_TOOL


def _weather_table(city_specs: dict[str, tuple[str, float, float]]) -> list[dict]:
    days = ("2026-01-04", "2026-01-05", "2026-01-06", "2026-01-07")
    return [
        {
            "city_id": cid,
            "local_date": day,
            "condition": cond,
            "min_temp_c": min_t,
            "max_temp_c": max_t,
        }
        for cid, (cond, min_t, max_t) in sorted(city_specs.items())
        for day in days
    ]


def _declared_weather_env(tmp_path: Path, name: str, city_specs: dict[str, tuple[str, float, float]]) -> Path:
    root = copy_environment(tmp_path / name)
    write_catalog_rows(root, "weather.jsonl", _weather_table(city_specs))
    return root


def test_declared_temperature_updates_environment_layer_delta_without_altering_body(engine_factory, tmp_path):
    """环境层暴露整数 temperature_c 且升温触发差量，极端冷热温度不改变人体四维结算。"""
    def two_hours(_persona, config):
        config["stop_time"] = datetime.fromisoformat("2026-01-05T13:00:00+08:00")

    cold_root = _declared_weather_env(tmp_path, "cold", {"test-city": ("sunny", -35.0, -25.0)})
    hot_root = _declared_weather_env(tmp_path, "hot", {"test-city": ("sunny", 35.0, 45.0)})
    cold = engine_factory(cold_root, mutate=two_hours)
    hot = engine_factory(hot_root, mutate=two_hours)

    obs_cold_08 = observe_only(cold, "cold-08")
    obs_hot_08 = observe_only(hot, "hot-08")
    assert obs_cold_08["environment_layer"]["weather"] == "晴"
    assert isinstance(obs_cold_08["environment_layer"]["temperature_c"], int)
    assert obs_cold_08["environment_layer"]["temperature_c"] == current_temperature_c(
        cold.context.catalog, cold.context.state, "test-city")
    assert obs_hot_08["environment_layer"]["temperature_c"] == current_temperature_c(
        hot.context.catalog, hot.context.state, "test-city")
    assert obs_cold_08["environment_layer"]["temperature_c"] < 0 < obs_hot_08["environment_layer"]["temperature_c"]

    # 两边执行完全一致的两段 120 分钟小憩推进至 12:00，天气字符串同为“晴”，仅气温上升产生 environment_layer 差量。
    for idx in range(2):
        _, res_cold = act(cold, f"cold-nap-{idx}", sleep(120))
        _, res_hot = act(hot, f"hot-nap-{idx}", sleep(120))
        finish_activity(cold, res_cold, f"cold-wake-{idx}")
        finish_activity(hot, res_hot, f"hot-wake-{idx}")

    obs_cold_12 = observe_only(cold, "cold-12")
    obs_hot_12 = observe_only(hot, "hot-12")
    delta_cold = _environment_changes(obs_cold_08["environment_layer"], obs_cold_12["environment_layer"])
    assert "weather" not in delta_cold and "temperature_c" in delta_cold
    assert delta_cold["temperature_c"] == obs_cold_12["environment_layer"]["temperature_c"]

    assert cold.context.state.agents[1].body.model_dump(mode="json") == hot.context.state.agents[1].body.model_dump(
        mode="json")


def _multicity_assistant_env(tmp_path: Path) -> Path:
    root = copy_environment(tmp_path / "multi-assist")
    locs = catalog_rows(root, "location.jsonl")
    locs.extend([
        {"app_ids": [], "city_id": "test-city", "kind": "park", "location_id": "station-a", "name": "甲城北站"},
        {"app_ids": [], "city_id": "city-b", "kind": "park", "location_id": "hub-b", "name": "乙城中心站"},
    ])
    write_catalog_rows(root, "location.jsonl", sorted(locs, key=lambda r: r["location_id"]))
    methods = catalog_rows(root, "travel-method.jsonl")
    methods.append({
        "city_wide": False, "exertion": "light", "name": "高铁",
        "price_per_km_fen": 0, "speed_meters_per_second": 50,
        "start_price_fen": 1000, "travel_method_id": "hsr",
    })
    write_catalog_rows(root, "travel-method.jsonl", sorted(methods, key=lambda r: r["travel_method_id"]))
    apps = catalog_rows(root, "app-catalog.jsonl")
    amap = next(r for r in apps if r["app_id"] == "amap")
    amap["travel_method_ids"] = sorted([*amap["travel_method_ids"], "hsr"])
    apps.append({"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"})
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda r: r["app_id"]))
    map_path = root / "catalog" / "map.jsonl"
    edges = catalog_rows(root, "map.jsonl") if map_path.exists() else []
    edges.append({"a": "hub-b", "b": "station-a", "length_m": 100000, "travel_method_ids": ["hsr"]})
    write_catalog_rows(root, "map.jsonl", sorted(edges, key=lambda r: (r["a"], r["b"])))
    write_catalog_rows(root, "weather.jsonl", _weather_table({
        "test-city": ("sunny", 10.0, 22.0),
        "city-b": ("heavy_rain", -4.0, 4.0),
    }))
    cfg_path = root / "config.toml"
    doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    doc["model_routing"]["assistant"] = "reasoner"
    doc["model_routing"]["assistant_apps"] = {"chatgpt": "reasoner"}
    cfg_path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")
    return root


@pytest.mark.asyncio
async def test_search_and_assistant_contexts_track_stay_and_intercity_destination_weather(engine_factory, tmp_path):
    """search_world 与 ask_assistant 注入整数气温；跨城在途时助手快照按目的城市报天气与气温。"""
    root = _multicity_assistant_env(tmp_path)

    def setup(_persona, config):
        config["reconsideration_interval_seconds"] = 300
        config["stop_time"] = config["start_time"] + timedelta(hours=6)

    engine = engine_factory(root, mutate=setup)
    stage_day_plan(engine, submitted=True)

    # 1. 在家搜索：SearchTaskSpec 与 search_user_message 均含当前城市实时气温。
    _, qres = act(engine, "q-home", search_world("找杯热饮"))
    assert qres.status == "in_progress"
    advance_next(engine)
    [(search_task, _view)] = engine.due_searches()
    expected_home_temp = current_temperature_c(engine.context.catalog, engine.context.state, "test-city")
    assert search_task.temperature_c == expected_home_temp
    decoded_msg = json.loads(search_user_message(search_task)["content"])
    assert decoded_msg["temperature_c"] == expected_home_temp

    # 2. 在家停留与跨城高铁在途各发起 ask_assistant：停留用所在城 test-city，在途切换为目的城 city-b。
    engine_stay = engine_factory(root, mutate=setup)
    stage_day_plan(engine_stay, submitted=True)
    frozen = engine_stay.context.inputs
    agent = LifeAgent(person_inputs(frozen.persona_by_id[1], has_assistant=True))

    async def ask(call_id: str, question: str) -> None:
        [wakeup] = engine_stay.prepare_barrier((1,))
        sb = engine_stay.open_sandbox(wakeup)
        model = ScriptedModel([ToolResponse(
            ASSISTANT_TOOL, {"app": "ChatGPT", "prompt": question, "new_chat": True}, call_id=call_id)])
        out = await agent.decide_wakeup(wakeup, sb, resolved_binding(model, frozen=frozen, stage="action", agent_id=1))
        engine_stay.commit_barrier([out])

    await ask("a-stay", "今天适合穿什么？")
    advance_next(engine_stay)
    [(stay_task, _)] = engine_stay.due_assistants()
    assert stay_task.environment_snapshot["weather"] == "晴"
    assert stay_task.environment_snapshot["temperature_c"] == current_temperature_c(
        engine_stay.context.catalog, engine_stay.context.state, "test-city")
    assert _settle_due_assistants(engine_stay)
    while not engine_stay.scheduling_state().ready_agent_ids:
        advance_next(engine_stay)

    _, to_station = act(engine_stay, "go-st", travel("甲城北站", "驾车"))
    finish_activity(engine_stay, to_station, "at-station")
    _, hsr = act(engine_stay, "go-b", travel("乙城中心站", "高铁"))
    assert hsr.status == "in_progress"
    advance_next(engine_stay)
    await ask("a-transit", "下车后那边天气如何？")
    advance_next(engine_stay)
    assist_tasks = [t for t, _ in engine_stay.due_assistants()]
    assert len(assist_tasks) == 1
    assert assist_tasks[0].environment_snapshot["weather"] == "大雨"
    assert assist_tasks[0].environment_snapshot["temperature_c"] == current_temperature_c(
        engine_stay.context.catalog, engine_stay.context.state, "city-b")


@pytest.mark.parametrize("use_declared", [True, False])
def test_midnight_weather_events_and_weather_jsonl_export_roundtrip(engine_factory, tmp_path, use_declared):
    """实况与合成双路径均在零点按城市升序发射 8 字段天气事件，导出 7 字段扩窗 weather.jsonl 且可检错拒绝。"""
    root = _multicity_assistant_env(tmp_path)
    if not use_declared:
        (root / "catalog" / "weather.jsonl").unlink()
        from worldmock.resource_engine.catalog.identity import refresh_manifest_identity
        refresh_manifest_identity(root / "catalog")

    def overnight(_persona, config):
        config["start_time"] = datetime.fromisoformat("2026-01-05T22:00:00+08:00")
        config["stop_time"] = datetime.fromisoformat("2026-01-06T06:00:00+08:00")

    engine = engine_factory(root, mutate=overnight)
    _, slept = act(engine, "sleep-night", sleep(480))
    finish_activity(engine, slept, "woke-up")
    run_to_end(engine)
    point = final_checkpoint(engine)

    midnight_events = [
        ev for ev in events(engine, "environment_event")
        if ev.data.get("kind") == "weather" and ev.data.get("local_date") == "2026-01-06"
    ]
    assert [ev.data["city_id"] for ev in midnight_events] == ["city-b", "test-city"]
    for ev in midnight_events:
        assert set(ev.data) == {
            "kind", "city_id", "local_date", "condition", "speed_factor", "min_temp_c", "max_temp_c", "scheduled_id",
        }
        daily = engine.context.catalog.daily_weather(ev.data["city_id"], "2026-01-06")
        assert (ev.data["condition"], ev.data["min_temp_c"], ev.data["max_temp_c"]) == (
            daily.condition, daily.min_temp_c, daily.max_temp_c)

    export_dir = tmp_path / "export-out"
    manifest = export_run(engine.context.store, point.last_event_seq, export_dir)
    assert manifest["schema_version"] == EXPORT_SCHEMA_VERSION == 13
    assert "weather" in manifest["artifacts"]
    validate_export(export_dir)

    exp_manifest, rows_by_name = read_export(export_dir)
    weather_rows = [json.loads(line) for line in (export_dir / "weather.jsonl").read_text(encoding="utf-8").splitlines()]
    expected_days = ["2026-01-04", "2026-01-05", "2026-01-06", "2026-01-07"]
    assert [(r["city_id"], r["local_date"]) for r in weather_rows] == [
        (cid, day) for cid in ("city-b", "test-city") for day in expected_days
    ]
    assert all(set(row) == WEATHER_ARTIFACT_FIELDS for row in weather_rows)

    # 篡改 weather.jsonl 一行并重新签名后 validate_export 仍按冻结资产不符拒绝。
    tampered = [*weather_rows]
    tampered[0] = {**tampered[0], "max_temp_c": tampered[0]["max_temp_c"] + 1.0}
    write_rows(export_dir, exp_manifest, "weather", tampered)
    write_manifest(export_dir, exp_manifest)
    with pytest.raises(IntegrityError, match="weather"):
        validate_export(export_dir)


def test_weather_model_and_projection_error_branches_cover_public_interfaces(engine_factory):
    """覆盖 WeatherRow.require_canonical_date、Catalog.daily_weather 与 validate_weather_events 的异常分支。"""
    from pydantic import ValidationError
    from worldmock.recording_engine.projections.weather import validate_weather_events
    from worldmock.resource_engine.catalog.models import WeatherRow

    for bad_date in (20260105, "2026-13-01"):
        with pytest.raises(ValidationError):
            WeatherRow(city_id="test-city", local_date=bad_date, condition="sunny", min_temp_c=1.0, max_temp_c=10.0)

    engine = engine_factory()
    with pytest.raises(KeyError):
        engine.context.catalog.daily_weather("unknown-city", "2026-01-05")

    valid_row = {
        "city_id": "test-city", "local_date": "2026-01-06", "condition": "sunny",
        "weather_label": "晴", "speed_factor": 1.0, "min_temp_c": 2.0, "max_temp_c": 12.0,
    }
    valid_event = {
        "event_type": "environment_event",
        "data": {
            "kind": "weather", "city_id": "test-city", "local_date": "2026-01-06",
            "condition": "sunny", "speed_factor": 1.0, "min_temp_c": 2.0, "max_temp_c": 12.0,
        },
    }
    validate_weather_events([valid_row], [{"event_type": "observation", "data": {}}, valid_event])
    with pytest.raises(IntegrityError):
        validate_weather_events([{**valid_row, "extra": 1}], [valid_event])
    with pytest.raises(IntegrityError):
        validate_weather_events([{**valid_row, "weather_label": "雪"}], [valid_event])
    with pytest.raises(IntegrityError):
        validate_weather_events([valid_row], [{**valid_event, "data": {**valid_event["data"], "min_temp_c": 99.0}}])
