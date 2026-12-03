"""@brief 个人助手第六类活动导出认证、app_use 前台互斥、quality v13 与评测工具排除回归测试。"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
import tomlkit

from tests.engine_fixture import engine_factory_at
from tests.footprints.recording import (
    artifact_rows,
    export_completed,
    read_export,
    write_manifest,
    write_rows,
)
from tests.integration.runtime.current_contract_fixtures import ScriptedModel, ToolResponse, resolved_binding
from tests.life.conftest import (
    MAIN_TOOL,
    SIDE_TOOL,
    advance_next,
    conclude_request,
    do_at,
    main_arguments,
    report_request,
    side_arguments,
    stage_day_plan,
    travel,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, events
from tools.analysis.behavior.metrics import _decision_model_requests, behavior_metrics_report
from tools.analysis.memory_pilot import load_export, pilot_report
from worldmock.agents.assistant.assistant_session import AssistantSessionRunner
from worldmock.agents.life_agent import LifeAgent, person_inputs
from worldmock.agents.prompt import prompt_capacity
from worldmock.configuration.model.model_registry import ModelRegistry
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.export.export import EXPORT_SCHEMA_VERSION
from worldmock.recording_engine.projections.presentation.display_wording import activity_phrase, display_names
from worldmock.recording_engine.reports.quality import CALL_CLASSES
from worldmock.recording_engine.validation.validation import validate_export
from worldmock.simulation_engine.activities.assistant.assistant_activity import (
    ASSISTANT_SECONDS_MAX,
    ASSISTANT_SECONDS_MIN,
    assistant_seconds,
)
from worldmock.simulation_engine.activities.lifecycle.activity_control import is_pending_conclusion
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.interaction.requests import AskAssistantRequest


def _single_person_assistant_env(root: Path) -> Path:
    """@brief 复制单人环境并注册 ChatGPT 与 Claude 两个个人助手应用及模型路由。"""
    copy_environment(root)
    apps = catalog_rows(root, "app-catalog.jsonl")
    apps.extend([
        {"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"},
        {"app_id": "claude", "name": "Claude", "role": "assistant"},
    ])
    write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda row: row["app_id"]))

    cfg_path = root / "config.toml"
    doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    doc["model_routing"]["assistant"] = "reasoner"
    doc["model_routing"]["assistant_apps"] = {"chatgpt": "reasoner", "claude": "fast_search"}
    cfg_path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")
    return root


def _one_hour_window(_persona, config) -> None:
    """@brief 设定一小时运行窗口与 60 秒重估间隔，便于覆盖在途咨询、提前取消与截止截断。"""
    config["stop_time"] = config["start_time"] + timedelta(hours=1)
    config["reconsideration_interval_seconds"] = 60


class _UsageReply:
    """@brief 携带标准 usage 令牌统计的工具调用响应对象，用于核对 quality.json 的 assistant_session 归集。"""

    def __init__(self, call_id: str, name: str, arguments: dict, *, model: str, prompt_tokens: int,
                 completion_tokens: int) -> None:
        inner = ToolResponse(name, arguments, call_id=call_id)
        self.choices = inner.choices
        self._doc = {
            **inner.model_dump(mode="json"),
            "model": model,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }

    def model_dump(self, *, mode: str) -> dict:
        assert mode == "json"
        return json.loads(json.dumps(self._doc, ensure_ascii=False))


async def _run_assistant_hour(engine) -> dict[str, str]:
    """@brief 在一小时窗口内完成停留咨询接同秒购买、驾车途中咨询、提前收尾取消与运行截止截断四类场景。"""
    stage_day_plan(engine, submitted=True)
    frozen = engine.context.inputs
    agent = LifeAgent(person_inputs(frozen.persona_by_id[1], has_assistant=True))

    async def _agent_wakeup(*responses: ToolResponse) -> list[str]:
        [wakeup] = engine.prepare_barrier((1,))
        sb = engine.open_sandbox(wakeup)
        model = ScriptedModel(list(responses))
        out = await agent.decide_wakeup(wakeup, sb, resolved_binding(model, frozen=frozen, stage="action", agent_id=1))
        engine.commit_barrier([out])
        return list(out.accepted_action_ids)

    async def _settle_due_assistant(reply_text: str, goods_ids: list[str], place_ids: list[str],
                                    prompt_tokens: int, completion_tokens: int) -> None:
        [(task, view)] = engine.due_assistants()
        prof_model = "test-model" if task.app_id == "chatgpt" else "test-search-model"
        sub_model = ScriptedModel([
            _UsageReply("sub-q", "search_goods", {
                "keywords": ["柠檬茶"], "category": None, "app": None, "store": None,
                "max_price_yuan": None, "open_only": False, "limit": 10, "offset": 0,
            }, model=prof_model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
            _UsageReply("sub-done", "submit_assistant_reply", {
                "reply": reply_text,
                "referenced_goods_ids": goods_ids,
                "referenced_place_ids": place_ids,
            }, model=prof_model, prompt_tokens=prompt_tokens + 20, completion_tokens=completion_tokens),
        ])
        binding = ModelRegistry(
            frozen.config, frozen.model_metadata, client_factory=lambda _p: sub_model,
        ).resolve_assistant(task.app_id, 1)
        outcome = await AssistantSessionRunner().run(task, view, binding)
        engine.complete_assistants([outcome])

    # 1. 在家开始「测试休息」，下一重估点在休息进行中打开 ChatGPT 并行咨询，到期交卷后在同一秒立即经美团下单购买柠檬茶。
    [rest_action] = await _agent_wakeup(
        ToolResponse(MAIN_TOOL, main_arguments("interact", "家", "测试休息"), call_id="c-rest"),
    )
    advance_next(engine)
    [ask_home_action] = await _agent_wakeup(
        ToolResponse(ASSISTANT_TOOL, {
            "app": "ChatGPT",
            "prompt": "推荐一款下午提神的饮品并看看哪家店能买",
            "new_chat": True,
        }, call_id="c-ask-home"),
    )
    step_seq = 0

    def _settle_mid_wakeup() -> None:
        nonlocal step_seq
        acts_now = list(engine.context.state.activities.values())
        pend_now = [item.name for item in acts_now if is_pending_conclusion(item)]
        if pend_now:
            step_seq += 1
            act(engine, f"mid-end-{step_seq}", conclude_request(*pend_now), "conclude_activity")
        if engine.scheduling_state().ready_agent_ids:
            step_seq += 1
            act(engine, f"mid-cont-{step_seq}", {"reason": "继续等待个人助手回复"}, "continue_activity")

    rest_id = f"activity-{rest_action}"
    ask_home_id = f"activity-{ask_home_action}"
    while not engine.due_assistants():
        if engine.scheduling_state().ready_agent_ids:
            _settle_mid_wakeup()
        else:
            advance_next(engine)
    await _settle_due_assistant("推荐三杯咖啡的柠檬茶。", ["lemon-tea"], ["cafe"], 300, 40)

    buy_action = (await _agent_wakeup(
        ToolResponse(SIDE_TOOL, side_arguments("purchase", "柠檬茶", prefer="美团"), call_id="c-buy-tea"),
    ))[-1]
    bought_id = next(a.activity_id for a in engine.context.state.activities.values() if a.kind == "purchase")

    # 推进直到测试休息与购买都完成并收尾，释放两个槽位。
    while True:
        acts = list(engine.context.state.activities.values())
        if all(item.status != "active" for item in acts) and engine.scheduling_state().ready_agent_ids:
            pend = [item.name for item in acts if is_pending_conclusion(item)]
            await _agent_wakeup(
                *(
                    [ToolResponse("conclude_activity", conclude_request(*pend).model_dump(mode="json"), call_id="c-end-1")]
                    if pend else []
                ),
                ToolResponse(MAIN_TOOL, main_arguments("travel", "公司", "驾车"), call_id="c-drive"),
            )
            break
        if engine.scheduling_state().ready_agent_ids:
            pend = [item.name for item in acts if is_pending_conclusion(item)]
            active = [item.name for item in acts if item.status == "active"]
            step_seq += 1
            if pend:
                act(engine, f"end-{step_seq}", conclude_request(*pend), "conclude_activity")
            else:
                act(engine, f"rep-{step_seq}", report_request(*active), "report_status")
        else:
            advance_next(engine)

    trip_id = next(a.activity_id for a in engine.context.state.activities.values() if a.kind == "travel")
    # 2. 驾车途中到重估间隔后发起 Claude 咨询，使高德地图导航在咨询前后切成不重叠的前台区间。
    while not engine.scheduling_state().ready_agent_ids:
        advance_next(engine)
    assert engine.context.state.activities[trip_id].status == "active"
    ask_transit_action = (await _agent_wakeup(
        ToolResponse(ASSISTANT_TOOL, {
            "app": "Claude",
            "prompt": "到公司附近有什么可以休息的地方",
            "new_chat": True,
        }, call_id="c-ask-transit"),
    ))[-1]
    ask_transit_id = f"activity-{ask_transit_action}"
    while not engine.due_assistants():
        if engine.scheduling_state().ready_agent_ids:
            _settle_mid_wakeup()
        else:
            advance_next(engine)
    await _settle_due_assistant("公司附近交通便利，先安心办完手头工作。", [], ["office"], 240, 30)

    # 恢复后若行程仍在进行，则继续当前行程直到抵达公司并收尾行程。
    if engine.context.state.activities[trip_id].status == "active":
        await _agent_wakeup(ToolResponse("continue_activity", {"reason": "继续开车去公司"}, call_id="c-cont-drive"))
    while engine.context.state.activities[trip_id].status == "active":
        if engine.scheduling_state().ready_agent_ids:
            step_seq += 1
            pend_t = [item.name for item in engine.context.state.activities.values() if is_pending_conclusion(item)]
            if pend_t:
                act(engine, f"trip-end-{step_seq}", conclude_request(*pend_t), "conclude_activity")
            else:
                act(engine, f"trip-rep-{step_seq}",
                    report_request(engine.context.state.activities[trip_id].name), "report_status")
        else:
            advance_next(engine)
    while not engine.scheduling_state().ready_agent_ids:
        advance_next(engine)

    # 3. 收尾待收尾行程（若未收尾）的同时发起一次 ChatGPT 追问，并在下一重估点提前用 conclude_activity 取消它。
    pend_after_trip = [item.name for item in engine.context.state.activities.values() if is_pending_conclusion(item)]
    ask_cancel_action = (await _agent_wakeup(
        *(
            [ToolResponse("conclude_activity", conclude_request(*pend_after_trip).model_dump(mode="json"),
                          call_id="c-end-trip")]
            if pend_after_trip else []
        ),
        ToolResponse(ASSISTANT_TOOL, {
            "app": "ChatGPT",
            "prompt": "帮我列个下午工作提纲但马上取消",
            "new_chat": False,
        }, call_id="c-ask-cancel"),
    ))[-1]
    ask_cancel_id = f"activity-{ask_cancel_action}"
    while not engine.scheduling_state().ready_agent_ids:
        advance_next(engine)
    assert engine.context.state.activities[ask_cancel_id].status == "active"
    cancel_names = [
        *(item.name for item in engine.context.state.activities.values() if is_pending_conclusion(item)),
        engine.context.state.activities[ask_cancel_id].name,
    ]
    await _agent_wakeup(
        ToolResponse("conclude_activity", conclude_request(*cancel_names).model_dump(mode="json"), call_id="c-do-cancel"),
        ToolResponse(MAIN_TOOL, main_arguments("interact", "公司", "季度销售数据整理"), call_id="c-work"),
    )

    # 4. 推进到距离运行截止不足 60 秒时发起一次 Claude 咨询，使其在 end_time 被截断为 truncated。
    while True:
        remaining = engine.context.state.end_time - engine.context.state.current_time
        acts = list(engine.context.state.activities.values())
        side_busy = any(item.status == "active" and "second" in item.resource_claims for item in acts)
        pend = [item.name for item in acts if is_pending_conclusion(item)]
        if engine.scheduling_state().ready_agent_ids and not side_busy and 0 < remaining <= 60:
            if pend:
                step_seq += 1
                act(engine, f"pre-cut-end-{step_seq}", conclude_request(*pend), "conclude_activity")
            step_seq += 1
            _, cut_res = act(
                engine, f"cut-ask-{step_seq}",
                AskAssistantRequest(app="Claude", prompt="临近截止来不及答完的提问", new_chat=False),
                ASSISTANT_TOOL,
            )
            ask_cut_id = cut_res.activity_id
            break
        if engine.scheduling_state().ready_agent_ids:
            active = [item.name for item in acts if item.status == "active"]
            step_seq += 1
            if pend:
                act(engine, f"end-w-{step_seq}", conclude_request(*pend), "conclude_activity")
            elif active:
                act(engine, f"rep-w-{step_seq}", report_request(*active), "report_status")
            else:
                act(engine, f"do-w-{step_seq}", do_at("公司", "季度销售数据整理"))
        else:
            advance_next(engine)

    return {
        "rest": rest_id,
        "ask_home": ask_home_id,
        "bought": bought_id,
        "trip": trip_id,
        "ask_transit": ask_transit_id,
        "ask_cancel": ask_cancel_id,
        "ask_cut": ask_cut_id,
    }


@pytest.fixture(scope="module")
def assistant_export(tmp_path_factory, frozen_inputs):
    """@brief 运行完整一小时个人助手场景并导出认证一次，供各导出契约测试只读复用。"""
    import asyncio

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(prompt_capacity, "model_context_length", lambda model, metadata: metadata.context_window)
    root = tmp_path_factory.mktemp("assistant-export")
    env_dir = _single_person_assistant_env(root / "env")
    try:
        with engine_factory_at(root, frozen_inputs) as create:
            engine = create(env_dir, mutate=_one_hour_window)
            ids = asyncio.run(_run_assistant_hour(engine))
            manifest, exported_events, rows = export_completed(engine, root / "export")
            recorded = events(engine)
            catalog = engine.context.catalog
            random_state = engine.context.state.random_state
    finally:
        monkeypatch.undo()
    return {
        "directory": root / "export",
        "ids": ids,
        "manifest": manifest,
        "events": exported_events,
        "rows": {row["activity_id"]: row for row in rows},
        "recorded": recorded,
        "catalog": catalog,
        "random_state": random_state,
    }


def test_assistant_activities_export_v11_with_verified_answers_and_clean_unfinished_states(assistant_export) -> None:
    """@brief EXPORT_SCHEMA_VERSION=12：完成态 assistant 带 answer，提前取消与截止截断均不带 answer 且耗时符合随机流。"""
    assert EXPORT_SCHEMA_VERSION == 12
    assert assistant_export["manifest"]["schema_version"] == 12
    rows, ids = assistant_export["rows"], assistant_export["ids"]
    assistant_rows = [row for row in rows.values() if row["activity_type"] == "assistant"]
    assert len(assistant_rows) == 4

    home_row = rows[ids["ask_home"]]
    assert (home_row["status"], home_row["resource_claims"]) == ("completed", ["second"])
    assert ASSISTANT_SECONDS_MIN <= home_row["elapsed_seconds"] <= ASSISTANT_SECONDS_MAX
    assert home_row["elapsed_seconds"] == assistant_seconds(
        assistant_export["random_state"], home_row["origin_action_id"],
    )
    assert home_row["data"]["app_id"] == "chatgpt"
    assert home_row["data"]["answer"]["reply"] == "推荐三杯咖啡的柠檬茶。"
    assert [g["goods_id"] for g in home_row["data"]["answer"]["goods_rows"]] == ["lemon-tea"]
    assert [p["location_id"] for p in home_row["data"]["answer"]["place_rows"]] == ["cafe"]

    transit_row = rows[ids["ask_transit"]]
    assert transit_row["status"] == "completed" and transit_row["data"]["app_id"] == "claude"
    assert [p["location_id"] for p in transit_row["data"]["answer"]["place_rows"]] == ["office"]

    assert rows[ids["ask_cancel"]]["status"] == "cancelled"
    assert "answer" not in rows[ids["ask_cancel"]]["data"]
    assert rows[ids["ask_cut"]]["status"] == "truncated"
    assert "answer" not in rows[ids["ask_cut"]]["data"]

    sub_reqs = [
        ev for ev in assistant_export["events"]
        if ev["event_type"] == "model_request" and ev["data"].get("purpose") == "assistant_session"
    ]
    assert len(sub_reqs) == 4
    assert {ev["activity_id"] for ev in sub_reqs} == {ids["ask_home"], ids["ask_transit"]}


def test_assistant_app_usage_is_disjoint_from_navigation_and_purchase_and_emits_no_side_facts(
    assistant_export, tmp_path: Path,
) -> None:
    """@brief app-usage.jsonl 为 chatgpt/claude 生成精确区间，切开导航且与同秒购买零重叠，不产生前台或消费副产物。"""
    directory, ids, rows = assistant_export["directory"], assistant_export["ids"], assistant_export["rows"]
    usage = artifact_rows(directory, "app_usage")
    uses = [row for row in usage if row["fact_kind"] == "app_use"]
    by_act = {row["activity_id"]: row for row in uses if row["activity_id"] in {
        ids["ask_home"], ids["ask_transit"], ids["ask_cancel"], ids["ask_cut"],
    }}

    assert by_act[ids["ask_home"]]["app_id"] == "chatgpt"
    assert by_act[ids["ask_home"]]["segments"] == rows[ids["ask_home"]]["segments"]
    assert by_act[ids["ask_transit"]]["app_id"] == "claude"
    assert by_act[ids["ask_transit"]]["segments"] == rows[ids["ask_transit"]]["segments"]
    assert by_act[ids["ask_cancel"]]["status"] == "cancelled"

    # 在途咨询关闭高德地图导航前台（结束后按 50% 随机位可选回切），与 Claude 前台区间首尾相接而不重叠。
    nav = next(row for row in uses if row["activity_id"] == ids["trip"] and row["app_id"] == "amap")
    claude_seg = by_act[ids["ask_transit"]]["segments"][0]
    assert len(nav["segments"]) in (1, 2)
    assert nav["segments"][0]["ended_at"] == claude_seg["started_at"]
    if len(nav["segments"]) == 2:
        assert nav["segments"][1]["started_at"] == claude_seg["ended_at"]

    # 咨询完成同秒发起购买：咨询终点等于购买前台起点，全天全部前台区间严格互不重叠。
    bought_uses = [row for row in uses if row["activity_id"] == ids["bought"]]
    first_buy_start = min(seg["started_at"] for row in bought_uses for seg in row["segments"])
    assert by_act[ids["ask_home"]]["segments"][-1]["ended_at"] == first_buy_start
    all_spans = sorted((seg["started_at"], seg["ended_at"]) for row in uses for seg in row["segments"])
    assert all(left[1] <= right[0] for left, right in zip(all_spans, all_spans[1:]))

    # 个人助手活动不写 app_foreground 事件、不进 purchases.jsonl、不进 verified-experiences.jsonl、不算 content_consumed。
    assistant_ids = {ids["ask_home"], ids["ask_transit"], ids["ask_cancel"], ids["ask_cut"]}
    assert not [
        ev for ev in assistant_export["events"]
        if ev["data"].get("kind") == "app_foreground" and ev["data"].get("activity_id") in assistant_ids
    ]
    assert not [row for row in artifact_rows(directory, "purchases") if row.get("activity_id") in assistant_ids]
    assert not [row for row in artifact_rows(directory, "verified_experiences")
                if row.get("activity_id") in assistant_ids]
    assert not [row for row in usage if row["fact_kind"] == "content_consumed"
                and row.get("activity_id") in assistant_ids]

    # 篡改 app_usage 中个人助手行后重签清单，validate_export 必须拒绝。
    tampered = tmp_path / "tampered-export"
    import shutil
    shutil.copytree(directory, tampered)
    manifest_copy, _ = read_export(tampered)
    dropped = [row for row in usage if row.get("activity_id") != ids["ask_home"]]
    write_rows(tampered, manifest_copy, "app_usage", dropped)
    write_manifest(tampered, manifest_copy)
    with pytest.raises(IntegrityError, match="disagree"):
        validate_export(tampered)


def test_quality_v13_display_wording_and_evaluation_tools_handle_assistant_cleanly(assistant_export) -> None:
    """@brief quality.json(v13) 独立统计 assistant_session，时间线零英文泄漏，metrics 与 memory_pilot 排除子会话污染。"""
    directory = assistant_export["directory"]
    quality = json.loads((directory / "quality.json").read_text(encoding="utf-8"))
    assert quality["schema_version"] == 13
    assert "assistant_session" in CALL_CLASSES

    by_class = {row["call_class"]: row for row in quality["model_usage"]["by_call_class"]}
    assert "assistant_session" in by_class
    sub_bucket = by_class["assistant_session"]
    assert sub_bucket["request_events"] == 4 and sub_bucket["provider_responses"] == 4
    # ChatGPT 两轮 (300+40)+(320+40)=700，Claude 两轮 (240+30)+(260+30)=560，合计输入 1120、输出 140、总计 1260。
    tok = sub_bucket["token_usage"]["known_tokens"]
    assert (tok["input_tokens"], tok["output_tokens"], tok["total_tokens"]) == (1120, 140, 1260)

    # display_wording 与导出时间线均使用「咨询<应用名>：<24字摘要>」，无英文种类名或内部 ID。
    cat = assistant_export["catalog"]
    names = display_names(
        cat.apps.values(), cat.contents.values(), cat.locations.values(),
        cat.goods.values(), cat.travel_methods.values(),
    )
    home_snap = {
        "kind": "assistant", "location_id": "home",
        "data": assistant_export["rows"][assistant_export["ids"]["ask_home"]]["data"],
    }
    assert activity_phrase(names, home_snap, [None], {}) == "咨询ChatGPT：推荐一款下午提神的饮品并看看哪家店能买"
    timeline_md = "".join(p.read_text(encoding="utf-8") for p in sorted((directory / "timeline").glob("*.md")))
    assert "咨询ChatGPT：" in timeline_md and "咨询Claude：" in timeline_md
    assert "assistant" not in timeline_md
    assert quality["timeline_labels"]["english_kind_names"] == 0
    assert quality["timeline_labels"]["internal_ids"] == 0

    # behavior_metrics_report：_decision_model_requests 排除 purpose=="assistant_session"，观察重复门禁保持 0 通过。
    decision_reqs = _decision_model_requests(assistant_export["events"])
    assert decision_reqs
    assert all(req["data"].get("purpose") is None for req in decision_reqs)
    metrics_by_code = behavior_metrics_report(
        assistant_export["events"],
        locations=assistant_export["catalog"].locations,
    )
    [code_report] = metrics_by_code.values()
    assert code_report["gates"]["observation_repetition"]["pass"] is True
    assert code_report["gates"]["observation_repetition"]["duplicated_observation_count"] == 0

    # memory_pilot：通过 v11 导出认证并正常产出分层记忆试点报告，不把子会话计入主决策回合。
    loaded = load_export(directory)
    assert loaded.manifest["schema_version"] == 12
    pilot = pilot_report(directory)
    assert pilot["schema_version"] == "memory-pilot-1"
    assert pilot["metrics"]["M9"]["run_failures"] == 0
    assert pilot["metrics"]["M9"]["turns"]["exhausted"] == 0
