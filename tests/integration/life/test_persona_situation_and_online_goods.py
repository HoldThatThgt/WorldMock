"""人设当下处境入零点计划、工具层线上货架索引、纯地点搜索去伪造归因与商品摘要透传的集成测试。"""

from __future__ import annotations

import copy
from datetime import datetime
from pathlib import Path

import pytest
import tomlkit

from tests.footprints.recording import artifact_rows, final_checkpoint
from tests.life.conftest import advance_next, conclude_request, do_at, search_world, stage_day_plan, stub_day_session, travel
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import (
    _suspended_for,
    act,
    finish_activity,
    observe_only,
    run_to_end,
)
from tests.life.persona_inputs import declare
from worldmock.agents.prompt.prompt_schemas import PROGRESS_LAYER_SCHEMA, validate_layer
from worldmock.agents.prompt.tool_groups import compact_tool_layer
from worldmock.configuration.persona.persona_card import persona_card, persona_card_struct
from worldmock.recording_engine.export.export import export_run
from worldmock.recording_engine.validation.validation import validate_export
from worldmock.resource_engine.catalog.loader import load_catalog
from worldmock.resource_engine.registration.errors import RegistrationError
from worldmock.simulation_engine.activities.search.search_catalog import SearchCatalogView
from worldmock.simulation_engine.observation.layers.assistant_projection import (
    assistant_details,
    format_card_lines,
)
from worldmock.simulation_engine.observation.layers.observe import ObservationBuilder
from worldmock.simulation_engine.observation.layers.search_projection import search_details
from worldmock.simulation_engine.observation.memory.days import published_today
from worldmock.simulation_engine.scheduling.plans.day_plan_inputs import plan_inputs
from worldmock.simulation_engine.scheduling.plans.day_planning import PLAN_DAY_PROMPT
from worldmock.state.decisions.barrier import AssistantSessionOutcome, SearchSessionOutcome
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.search_requests import InspectGoodsOffersRequest, SearchGoodsRequest


def _multicity_online_env(tmp_path: Path) -> Path:
    """@brief 构建含跨城可达与线上多 app 货架（含普通快递与即时到账）及商品 summary 的环境副本。"""
    root = copy_environment(tmp_path / "online-goods-env")
    locs = catalog_rows(root, "location.jsonl")
    locs.append({
        "app_ids": [],
        "branch_label": "甲站",
        "city_id": "test-city",
        "kind": "station",
        "location_id": "station-a",
        "name": "测试车站",
    })
    locs.append({
        "app_ids": [],
        "branch_label": "乙城总站",
        "city_id": "city-b",
        "kind": "station",
        "location_id": "station-b",
        "name": "乙城总站",
    })
    locs.append({
        "app_ids": ["eleme"],
        "branch_label": "乙城店",
        "city_id": "city-b",
        "kind": "b_beverage",
        "location_id": "b-shop",
        "name": "海风饮品",
        "rating": 4.6,
    })
    write_catalog_rows(root, "location.jsonl", sorted(locs, key=lambda r: r["location_id"]))
    write_catalog_rows(root, "map.jsonl", [{
        "a": "station-a",
        "b": "station-b",
        "length_m": 10000,
        "travel_method_ids": ["bus"],
    }])

    goods = [r for r in catalog_rows(root, "merchant-catalog.jsonl")]
    goods.extend([
        {
            "app_ids": ["bilibili"],
            "category": "goods",
            "goods_id": "bili-handbook",
            "name": "B站联名手账本",
            "price_fen": 3900,
            "summary": "A5 活页 80 张装",
        },
        {
            "app_ids": ["meituan"],
            "category": "goods",
            "goods_id": "bike-tube",
            "name": "公路车内胎",
            "price_fen": 4500,
            "summary": "700x25C 法嘴 60mm 两条装",
        },
        {
            "app_ids": ["meituan"],
            "category": "goods",
            "goods_id": "livehouse-pass",
            "instant": True,
            "name": "摇滚现场电子票",
            "price_fen": 18000,
            "summary": "5月1日 19:30 OMNI SPACE 站票",
        },
        {
            "category": "drink",
            "goods_id": "city-b-drink",
            "name": "乙城海盐冰茶",
            "price_fen": 1600,
            "store_kinds": ["b_beverage"],
        },
        {
            "category": "snack",
            "goods_id": "walkin-bun",
            "name": "现烤黄油餐包",
            "price_fen": 800,
            "store_kinds": ["convenience_store"],
            "summary": "每日现烤 到店即取",
        },
    ])
    write_catalog_rows(root, "merchant-catalog.jsonl", sorted(goods, key=lambda r: r["goods_id"]))
    return root


def _with_assistant_env(tmp_path: Path) -> Path:
    """@brief 为多城线上环境补充一名个人助手 app（chatgpt）及路由配置，供助手卡片测试。"""
    root = _multicity_online_env(tmp_path)
    apps = catalog_rows(root, "app-catalog.jsonl")
    apps.append({"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"})
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda row: row["app_id"]))

    cfg_path = root / "config.toml"
    doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    doc["models"]["assistant_default"] = copy.deepcopy(doc["models"]["fast_search"])
    doc["model_routing"]["assistant"] = "assistant_default"
    doc["model_routing"]["assistant_apps"] = tomlkit.table()
    doc["model_routing"]["assistant_apps"]["chatgpt"] = "assistant_default"
    cfg_path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")
    return root


def test_midnight_plan_carries_situation_habits_and_media_while_persona_layer_stays_static(tmp_path, engine_factory):
    """@brief 零点计划人物段注入非空习惯与常用媒介并省去空列表，不再携带已移除的本周事务与近期关注，日内人设层也不含 situation。"""
    assert "本周事务" not in PLAN_DAY_PROMPT and "近期关注" not in PLAN_DAY_PROMPT

    engine = engine_factory()
    planned = plan_inputs(engine.context, engine.observations, engine.midnight_rhythm_pending, 1).payload["人物"]
    assert "本周事务" not in planned and "近期关注" not in planned
    assert planned["日常习惯"] == [
        "下班到家：公园慢跑半小时（19:00–20:00）",
        "睡前：读几页小说（22:30–23:00）",
    ]
    assert planned["常用媒介"] == ["长视频", "短视频"]

    persona = engine.context.inputs.persona_by_id[1]
    struct = persona_card_struct(persona_card(persona))
    assert "situation" not in struct and "本周事务" not in struct

    empty_root = copy_environment(tmp_path / "empty-habits-media")
    declare(
        empty_root,
        habits=[],
        tastes={
            "content_genres": ["纪实"],
            "food_preferences": ["清淡"],
            "media": [],
            "repeat_fatigue": persona.tastes.repeat_fatigue,
            "familiar_attachment": persona.tastes.familiar_attachment,
        },
    )
    empty_engine = engine_factory(environment_root=empty_root)
    empty_planned = plan_inputs(
        empty_engine.context, empty_engine.observations, empty_engine.midnight_rhythm_pending, 1,
    ).payload["人物"]
    assert "本周事务" not in empty_planned and "近期关注" not in empty_planned
    assert "日常习惯" not in empty_planned
    assert "常用媒介" not in empty_planned


def test_callable_index_online_goods_summarizes_app_shelves_and_is_invariant_across_cities(tmp_path, engine_factory):
    """@brief callable_index.online_goods 静态汇总线上各 app 货架品类与例名，过 Schema 且跨唤醒与跨城恒定。"""
    engine = engine_factory(environment_root=_multicity_online_env(tmp_path))
    stage_day_plan(engine)

    obs_a = observe_only(engine, "obs-city-a")
    tool_layer_a = obs_a["tool_layer"]
    validate_layer(tool_layer_a)
    validate_layer(compact_tool_layer(tool_layer_a))

    online_a = tool_layer_a["callable_index"]["online_goods"]
    assert online_a == [
        {
            "app": "哔哩哔哩",
            "count": "2 个",
            "categories": ["商品"],
            "examples": ["B站联名手账本", "平台笔记本"],
        },
        {
            "app": "美团",
            "count": "2 个",
            "categories": ["商品"],
            "examples": ["公路车内胎", "摇滚现场电子票"],
        },
    ]

    # 同一城市睡眠再醒：online_goods 不变，不触发 callable_index 差量。
    _, slept = act(engine, "sleep-a", do_at("家", "测试休息"))
    finish_activity(engine, slept, "wake-a")
    obs_a2 = observe_only(engine, "obs-city-a-2")
    delta_same_city = ObservationBuilder.layer_changes(obs_a, obs_a2)
    assert "callable_index" not in delta_same_city.get("工具层", {})

    # 跨城去到乙城总站：goods 切换至乙城门店，但 online_goods 逐字节不变。
    _, go_station = act(engine, "go-station-a", travel("测试车站（甲站）", "公共交通"))
    finish_activity(engine, go_station, "arrived-station-a")
    _, cross_city = act(engine, "go-city-b", travel("乙城总站（乙城总站）", "公共交通"))
    finish_activity(engine, cross_city, "arrived-city-b")
    obs_b = observe_only(engine, "obs-city-b")
    validate_layer(obs_b["tool_layer"])
    assert obs_b["tool_layer"]["callable_index"]["online_goods"] == online_a
    assert obs_b["tool_layer"]["callable_index"]["goods"] != tool_layer_a["callable_index"]["goods"]


def test_unscoped_place_or_walkin_search_emits_no_app_usage_footprint(tmp_path, engine_factory):
    """@brief 未设 prefer 的纯地点搜索与纯到店商品搜索不伪造下单 app 归因，导出 app-usage.jsonl 零 app_use 行。"""
    def stop_soon(_persona, config):
        config["stop_time"] = datetime.fromisoformat("2026-01-05T12:00:00+08:00")

    root = _multicity_online_env(tmp_path)
    engine = engine_factory(environment_root=root, mutate=stop_soon)
    stage_day_plan(engine)

    # 1. 纯地点搜索（goods_ids 为空）
    _, res_place = act(engine, "place-only", search_world("附近公园"))
    advance_next(engine)
    [(spec_place, _)] = engine.due_searches()
    engine.complete_searches([SearchSessionOutcome(
        action_id=spec_place.action_id,
        agent_id=1,
        activity_id=spec_place.activity_id,
        goods_ids=(),
        place_ids=("park",),
        summary="街心公园全天开放",
    )])
    done_place = engine.context.state.activities[spec_place.activity_id]
    assert done_place.data["app_id"] is None and done_place.data["app_use"] is None
    proj_place = search_details(done_place.model_dump(mode="json"), engine.context.inputs)
    assert proj_place["app"] is None and proj_place["scope"] == "列出全部途径"
    validate_layer(observe_only(engine, "after-place-search")["progress_layer"])

    # 2. 未设 prefer 且仅命中纯到店无 app 售卖商品（walkin-bun 仅绑定 convenience_store，store.app_ids=[]）
    _, res_walkin = act(engine, "walkin-only", search_world("现烤黄油餐包"))
    advance_next(engine)
    [(spec_walkin, _)] = engine.due_searches()
    engine.complete_searches([SearchSessionOutcome(
        action_id=spec_walkin.action_id,
        agent_id=1,
        activity_id=spec_walkin.activity_id,
        goods_ids=("walkin-bun",),
        place_ids=(),
        summary="楼下便利店到店购买",
    )])
    done_walkin = engine.context.state.activities[spec_walkin.activity_id]
    assert done_walkin.data["app_id"] is None and done_walkin.data["app_use"] is None

    run_to_end(engine)
    final_checkpoint(engine)
    export_dir = tmp_path / "export-unscoped"
    export_run(engine.context.store, engine.context.store.last_event_seq, export_dir)
    manifest, _ = validate_export(export_dir)
    assert manifest["experiment_completed"] is True

    app_uses = [
        row for row in artifact_rows(export_dir, "app_usage")
        if row["fact_kind"] == "app_use" and row["activity_id"] in {spec_place.activity_id, spec_walkin.activity_id}
    ]
    assert app_uses == []


def test_goods_summary_validation_keyword_matching_and_card_passthrough(tmp_path, engine_factory):
    """@brief Goods.summary 严格校验省略与长度、支持检索关键词命中并原样透传搜索/助手卡片与记忆全文。"""
    for idx, bad_val in enumerate((None, "   ", 123, "x" * 201)):
        bad_root = copy_environment(tmp_path / f"bad-summary-{idx}")
        rows = catalog_rows(bad_root, "merchant-catalog.jsonl")
        rows[0] = {**rows[0], "summary": bad_val}
        write_catalog_rows(bad_root, "merchant-catalog.jsonl", rows)
        with pytest.raises(RegistrationError) as exc:
            load_catalog(bad_root / "catalog", seed=7)
        assert exc.value.code == "ENVIRONMENT_KIND_INVALID"

    engine = engine_factory(environment_root=_with_assistant_env(tmp_path))
    stage_day_plan(engine)

    # 1. lookup_targets 经 summary 关键词命中无线上 app 的线下商店商品；无 summary 商品省略键。
    [wakeup0] = engine.prepare_barrier((1,))
    sandbox = engine.open_sandbox(wakeup0)
    lookup_hit = sandbox.lookup_targets({"kind": "product", "keyword": "每日现烤", "limit": 10, "offset": 0})
    assert [row["name"] for row in lookup_hit["result"]["targets"]] == ["现烤黄油餐包"]

    # 2. search_world 子会话检索 summary 关键词「法嘴」命中「公路车内胎」与未配 summary 的「牛肉面」
    search_call = f"{wakeup0.wakeup_id}:action:0001"
    res = sandbox.dispatch_world_tool("search_world", {"query": "公路车内胎法嘴与牛肉面", "prefer": None}, search_call)
    assert res.accepted is True
    engine.commit_barrier([sandbox.finish_wakeup(
        _suspended_for(wakeup0, search_call, res.activity_id, "search"), stub_day_session(wakeup0),
    )])
    advance_next(engine)
    [(spec, view)] = engine.due_searches()
    assert isinstance(view, SearchCatalogView)

    matched = view.search_goods(SearchGoodsRequest(
        keywords=["法嘴"], category=None, app=None, store=None,
        max_price_yuan=None, open_only=False, limit=10, offset=0,
    ))
    assert [row["goods_id"] for row in matched["items"]] == ["bike-tube"]
    assert matched["items"][0]["summary"] == "700x25C 法嘴 60mm 两条装"

    inspected = view.inspect_goods_offers(InspectGoodsOffersRequest(goods_ids=["bike-tube", "beef-noodles"]))
    assert inspected["items"][0]["summary"] == "700x25C 法嘴 60mm 两条装"
    assert "summary" not in inspected["items"][1]

    engine.complete_searches([SearchSessionOutcome(
        action_id=spec.action_id,
        agent_id=1,
        activity_id=spec.activity_id,
        goods_ids=("bike-tube", "beef-noodles"),
        place_ids=(),
        summary="找到法嘴内胎和牛肉面",
    )])
    done_search = engine.context.state.activities[spec.activity_id]
    search_proj = search_details(done_search.model_dump(mode="json"), engine.context.inputs)
    assert search_proj["goods_rows"][0]["summary"] == "700x25C 法嘴 60mm 两条装"
    assert "summary" not in search_proj["goods_rows"][1]
    assert "（700x25C 法嘴 60mm 两条装）" in format_card_lines(
        done_search.data["answer"]["goods_rows"], done_search.data["answer"]["place_rows"],
    )[0]
    validate_layer(observe_only(engine, "after-search")["progress_layer"])

    # 3. 个人助手卡片同样透传 summary 并进今天记忆卡片全文
    _, ask_res = act(engine, "ask-1", {"app": "ChatGPT", "prompt": "推荐自行车内胎", "new_chat": True}, ASSISTANT_TOOL)
    assert ask_res.status == "in_progress"
    advance_next(engine)
    [(asst_spec, _)] = engine.due_assistants()
    engine.complete_assistants([AssistantSessionOutcome(
        action_id=asst_spec.action_id,
        agent_id=1,
        activity_id=asst_spec.activity_id,
        reply="可以选择公路车内胎。",
        referenced_goods_ids=("bike-tube",),
        referenced_place_ids=(),
    )])
    done_asst = engine.context.state.activities[asst_spec.activity_id]
    asst_proj = assistant_details(done_asst.model_dump(mode="json"), engine.context.inputs)
    assert asst_proj["goods_rows"][0]["summary"] == "700x25C 法嘴 60mm 两条装"
    validate_layer(observe_only(engine, "after-asst")["progress_layer"])

    act(engine, "flush-today", do_at("家", "测试休息"))
    today = published_today(
        engine.context.inputs, engine.context.store, 1,
        engine.context.state.current_time, engine.context.store.last_event_seq,
    )
    search_entry = [line for entry in today.entries for line in entry.lines if line.kind == "search"][0]
    asst_entry = [line for entry in today.entries for line in entry.lines if line.kind == "assistant"][0]
    assert any("（700x25C 法嘴 60mm 两条装）" in item for item in search_entry.answers)
    assert any("（700x25C 法嘴 60mm 两条装）" in item for item in asst_entry.answers)
