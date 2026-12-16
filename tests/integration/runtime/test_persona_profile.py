"""统一静态 Role 由三维本体直接确定性编译：人设层、记忆工作区、零点计划、身体与评估读到同一份真实输入，新建运行不为它调用模型。"""

from __future__ import annotations

import json
import os

import pytest
from pydantic import ValidationError

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from tests.data_paths import ENVIRONMENT_ROOT
from tests.integration.runtime.current_contract_fixtures import inputs, profile as current_profile
from tests.integration.runtime.native_runtime_fixtures import native_runtime  # noqa: F401
from worldmock.configuration.inputs.models import PersonaConfig
from worldmock.configuration.persona.role import (
    FAMILIAR_ATTACHMENT_TEXTS,
    PERSONA_ROLE_HANZI_BUDGET,
    REPEAT_FATIGUE_TEXTS,
    compile_persona_role,
    compile_sleep_style,
    format_role_markdown,
    role_hanzi_count,
)
from worldmock.runtime.framework.setup import creation_inputs

SCENARIO = ENVIRONMENT_ROOT

#: 与夹具不同的三维本体字段覆盖（午饭 11:45–12:45、晚饭 19:00–20:00、生理超参和应对方式）。
DECLARED = {
    "physiology.chronotype_midsleep": 4.1,
    "physiology.sleep_need_hours": 7.6,
    "physiology.lunch_window": ["11:45", "12:45"],
    "physiology.dinner_window": ["19:00", "20:00"],
    "psychology.drives.social_need_growth_per_hour": 0.09,
    "psychology.adaptations.coping": "去江边散步",
    "initial_state.prior_facts": ["昨天刚完成阶段汇报，今天准备复盘。"],
    "initial_state.current_goals": "把本周需求评审收尾。",
}


def _declared_environment(tmp_path, **values):
    """@brief 夹具环境的副本，按点分路径覆盖人设表字段。"""
    from tests.life.environment_inputs import copy_environment
    from tests.life.persona_inputs import declare

    root = copy_environment(tmp_path / "declared-environment")
    declare(root, **values)
    return root


def _loaded(root):
    """@brief 按真实完整环境加载一个环境根。"""
    from tests.frozen_inputs import fixture_metadata
    from worldmock.configuration.inputs.environment import load_environment

    return load_environment(root, metadata_loader=fixture_metadata)


def _declared_inputs(tmp_path, **values):
    """@brief 按真实完整环境加载改过人设表的环境副本。"""
    return _loaded(_declared_environment(tmp_path, **values))


def test_frozen_persona_role_reaches_the_native_agent_prompt_as_the_persona_layer():
    """@brief 夹具人设表经统一 Role 编译与提示组装进入人设层，不含任何已退役字段或数值超参。"""
    from worldmock.agents.prompt.life_persona import persona_layer
    from worldmock.agents.prompt.life_prompt import life_user_layers, system_message

    frozen = inputs()
    persona_cfg = frozen.persona_by_id[1]
    role = compile_persona_role(persona_cfg)
    specification = creation_inputs(frozen)[0][0]
    profile = specification["profile"]
    persona = persona_layer(profile["persona_role"])
    layer_names = (("tool_layer", "工具层"), ("memory_layer", "记忆层"), ("todo_layer", "待办层"),
                   ("environment_layer", "环境层"), ("progress_layer", "进度层"))
    observation = {key: {"layer": name} for key, name in layer_names}
    user = json.dumps(life_user_layers(observation, persona), ensure_ascii=False)
    system = system_message()["content"]
    assert persona == role
    assert persona["name"] == persona_cfg.name
    assert persona["physiology"] == {
        "age": 32,
        "constitution": persona_cfg.physiology.constitution,
        "sleep_style": compile_sleep_style(
            persona_cfg.physiology.chronotype_midsleep,
            persona_cfg.physiology.sleep_need_hours,
        ),
    }
    assert persona["sociology"]["occupation"] == "产品经理"
    assert persona["sociology"]["living_arrangement"] == "与伴侣合租两居室"
    assert [(row["person"], row["role"], row["closeness"]) for row in persona["sociology"]["relationships"]] == [
        ("母亲", "家人", "很亲近"), ("老周", "老友", "一般"),
    ]
    assert [list(row) for row in persona["sociology"]["relationships"]] == [["person", "role", "closeness", "channels"]] * 2
    assert "你不是AI助手" not in system and persona_cfg.name not in system
    assert profile["role_markdown"] == "\n".join(format_role_markdown(role))
    palate = persona["psychology"]["palate_style"]
    assert palate == {
        "repeat_fatigue": REPEAT_FATIGUE_TEXTS[persona_cfg.psychology.drives.repeat_fatigue],
        "familiar_attachment": FAMILIAR_ATTACHMENT_TEXTS[persona_cfg.psychology.drives.familiar_attachment],
    }
    for stale in ('"profile"', '"trait_source_kind"', '"persona_card"', '"persona_card_struct"', '"situation"',
                  '"taste_weights"', '"attention_prior"', '"background_story"', '"time_anchors"', '"rhythm"', '"habits"'):
        assert stale not in user


def test_relationship_channels_reach_the_persona_layer_as_the_dataset_wrote_them(tmp_path):
    """@brief 联系渠道不设闭集：数据集写「飞书」「邮件」「写信」，新建运行的人设层与 Markdown 行保留原文不去重。"""
    from tests.life.environment_inputs import copy_environment
    from tests.life.persona_inputs import edit_persona
    from worldmock.agents.prompt.life_persona import persona_layer

    def mutate(document):
        document["sociology"]["relationships"][0]["channels"] = ["飞书", "邮件", "飞书"]
        document["sociology"]["relationships"][1]["channels"] = ["写信"]

    root = copy_environment(tmp_path / "channels-environment")
    edit_persona(root, mutate)
    loaded = _loaded(root)
    profile = creation_inputs(loaded)[0][0]["profile"]
    persona = persona_layer(profile["persona_role"])
    assert [(row["person"], row["channels"]) for row in persona["sociology"]["relationships"]] == [
        ("母亲", ["飞书", "邮件", "飞书"]), ("老周", ["写信"]),
    ]
    assert "母亲（家人，很亲近，飞书、邮件、飞书联系）" in profile["role_markdown"]
    assert "老周（老友，一般，写信联系）" in profile["role_markdown"]


@pytest.mark.parametrize("field", ("occupation", "routine_preference", "consumption_preference",
                                   "risk_preference", "background_story", "wake_window", "tastes"))
def test_deleted_v5_fields_stay_out_of_documents(field):
    """@brief 已退役顶层字段被封闭模型直接拒绝。"""
    value = inputs().persona_by_id[1].model_dump(mode="json")
    value[field] = "legacy"
    with pytest.raises(ValidationError):
        PersonaConfig.model_validate(value)


def test_initial_agent_state_and_profile_do_not_keep_numeric_tastes():
    """@brief 真实初态与工作区输入均无口味权重；口味档位仅留在配置与编译后的定性句中，不进世界状态。"""
    from worldmock.simulation_engine.world.world_setup import _initial_agent, _initial_state
    from worldmock.state.world.agent import AgentState

    frozen = inputs()
    state = _initial_agent(frozen, frozen.persona_by_id[1], int(frozen.config.start_time.timestamp()))
    profile = current_profile()
    assert "taste_weights" not in state.model_dump(mode="json") and "taste_weights" not in profile
    assert "attention_prior" not in json.dumps(profile)
    assert (state.taste_table.goods, state.taste_table.contents, state.taste_table.stores) == ({}, {}, {})
    assert state.kit_resets == {}
    world = json.dumps(_initial_state(frozen, "persona-tastes").model_dump(mode="json"), ensure_ascii=False)
    assert '"repeat_fatigue"' not in world and '"familiar_attachment"' not in world
    drives = frozen.persona_by_id[1].psychology.drives
    assert profile["persona_role"]["psychology"]["palate_style"] == {
        "repeat_fatigue": REPEAT_FATIGUE_TEXTS[drives.repeat_fatigue],
        "familiar_attachment": FAMILIAR_ATTACHMENT_TEXTS[drives.familiar_attachment],
    }
    with pytest.raises(ValidationError, match="taste_weights"):
        AgentState.model_validate({**state.model_dump(mode="python"), "taste_weights": {"content": 1.0}})


async def _created_run(tmp_path, native_runtime, run_id: str, **declared):
    """@brief 经真实运行创建路径用改过人设表的环境新建一次运行。"""
    from tests.life.persona_inputs import declare
    from worldmock.recording_engine.storage.store import FootprintStore
    from worldmock.runtime.lifecycle.runner import RunRequest, run_world

    root, _, models = native_runtime
    declare(root, **declared)
    result = await run_world(RunRequest(root, tmp_path / run_id, run_id, run_id))
    store = FootprintStore(result.run_dir)
    try:
        events = list(store.iter_events(store.last_event_seq))
        manifest = store.manifest
    finally:
        store.close()
    assert not any(event.event_type == "run_failed" for event in events)
    workspace = result.run_dir / "agents" / "agent_0001"
    assert sorted(path.relative_to(workspace).as_posix() for path in workspace.rglob("*") if path.is_file()) == [
        "MEMORY.md", "memory/episodes.jsonl"]
    plan = next(event.data["request"] for event in events
                if event.event_type == "model_request" and event.data.get("purpose") == "plan_day")
    return {"root": root, "result": result, "events": events, "manifest": manifest,
            "plan": json.loads(plan["messages"][1]["content"]), "models": models,
            "persona_layer": _sent_persona_layer(models[0].requests[0])}


def _sent_persona_layer(request: dict) -> dict:
    """@brief 第一次生活决策实际发给模型的人设层。"""
    for message in request["messages"]:
        if message["role"] == "user" and isinstance(message["content"], str):
            for layer in json.loads(message["content"]):
                if isinstance(layer, dict) and layer.get("layer") == "人设层":
                    return layer
    raise AssertionError("The first life decision request carries no persona layer")


@pytest.mark.asyncio
async def test_new_run_makes_no_model_request_for_the_persona_and_shares_compiled_role(
        tmp_path, native_runtime, monkeypatch):
    """@brief 真实新建运行不为人物调用模型，动作阶段人设层与零点计划人设层逐字节一致，运行清单不含已退役键。"""
    from worldmock.configuration.model import model_metadata as model_endpoint
    from worldmock.runtime.lifecycle.runner import ResumeRequest, resume_world

    def refuse(*arguments, **keywords):
        raise AssertionError("No model request may be made for the persona role")

    monkeypatch.setattr(model_endpoint.IndependentModelClient, "__init__", refuse)
    monkeypatch.setattr(model_endpoint.IndependentModelClient, "call", refuse)
    run = await _created_run(tmp_path, native_runtime, "persona-parent", **DECLARED)
    loaded = _loaded(run["root"])
    expected_role = compile_persona_role(loaded.persona_by_id[1])
    assert run["persona_layer"] == expected_role
    assert run["plan"]["人设层"] == expected_role
    assert run["plan"]["既往事实"] == ["昨天刚完成阶段汇报，今天准备复盘。"]
    assert run["plan"]["当前阶段目标"] == "把本周需求评审收尾。"
    assert "persona_habit_responses" not in run["manifest"]
    assert "world_dynamics" not in run["manifest"] and run["manifest"]["input_warnings"] == []
    requests = [event for event in run["events"] if event.event_type == "model_request"]
    assert requests and requests[0].data.get("purpose") == "plan_day"
    assert all(event.data.get("purpose") in {"plan_day", "content_filter"} or event.wakeup_id for event in requests)
    first = run["models"][0].requests[0]
    assert {"start_main_activity", "start_side_activity"} <= {tool["function"]["name"] for tool in first["tools"]}

    checkpoint = next(event.data["checkpoint_id"] for event in run["events"]
                      if event.event_type == "checkpoint_created")
    restored = await resume_world(ResumeRequest(run["root"], run["result"].run_dir, checkpoint,
                                                tmp_path / "persona-child"))
    assert restored.current_time == loaded.config.stop_time


@pytest.mark.asyncio
async def test_the_persona_layer_name_is_the_persona_table_name_on_new_and_resumed_runs(tmp_path, native_runtime):
    """@brief persona.toml 写首尾带空格的名字，新建与恢复运行的人设层 name 均保留原字符串。"""
    from worldmock.runtime.lifecycle.runner import ResumeRequest, resume_world

    run = await _created_run(tmp_path, native_runtime, "named-parent", name=" 林舟 ")
    assert run["persona_layer"]["name"] == " 林舟 "
    checkpoint = next(event.data["checkpoint_id"] for event in run["events"]
                      if event.event_type == "checkpoint_created")
    await resume_world(ResumeRequest(run["root"], run["result"].run_dir, checkpoint, tmp_path / "named-child"))
    assert len(run["models"]) == 2
    assert _sent_persona_layer(run["models"][1].requests[0])["name"] == " 林舟 "


def test_memory_view_identity_is_the_role_markdown_rendered_from_the_persona_table(tmp_path):
    """@brief MEMORY.md 的「## 身份」段逐行引用 format_role_markdown(compile_persona_role(persona))。"""
    from datetime import datetime, timezone
    from worldmock.agents.life_agent import person_inputs
    from worldmock.agents.memory.life_memory import MemoryStep, save_step
    from worldmock.agents.memory.life_memory_store import WorldMockMemoryStore

    declared = _declared_inputs(tmp_path, **DECLARED)
    declared_persona = declared.persona_by_id[1]
    frozen = person_inputs(declared_persona)
    store = WorldMockMemoryStore(tmp_path / "memory", 1, ())
    moment = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
    save_step(store, MemoryStep(frozen.role_markdown.strip(), (), "observation-identity", (), moment))
    expected_md = "\n".join(format_role_markdown(compile_persona_role(declared_persona)))
    assert frozen.role_markdown == expected_md
    view = store.memory_md_path.read_text(encoding="utf-8")
    identity = view.split("## 身份\n", 1)[1].split("\n\n## 已核验经历", 1)[0]
    assert identity == "\n".join("> " + line for line in expected_md.splitlines())
    assert "压力时去江边散步" in expected_md and "压力时去江边散步" in identity


def test_midnight_plan_input_reads_compiled_role_and_initial_state(tmp_path, engine_factory):
    """@brief 零点计划载荷包含统一「人设层」「既往事实」与可选「当前阶段目标」，不再含已退役的「人物」与时钟段。"""
    from worldmock.simulation_engine.scheduling.plans.day_plan_inputs import plan_inputs

    engine = engine_factory(environment_root=_declared_environment(tmp_path, **DECLARED))
    payload = plan_inputs(engine.context, engine.observations, engine.midnight_rhythm_pending, 1).payload
    assert "人物" not in payload
    assert payload["人设层"] == compile_persona_role(engine.context.persona_by_id[1])
    assert payload["既往事实"] == ["昨天刚完成阶段汇报，今天准备复盘。"]
    assert payload["当前阶段目标"] == "把本周需求评审收尾。"

    plain = engine_factory()
    plain_payload = plan_inputs(plain.context, plain.observations, plain.midnight_rhythm_pending, 1).payload
    assert plain_payload["人设层"] == compile_persona_role(plain.context.persona_by_id[1])
    assert plain_payload["既往事实"] == []
    assert "当前阶段目标" not in plain_payload


def test_body_reads_meal_windows_sleep_rhythm_and_social_growth_from_the_persona_table(tmp_path, engine_factory):
    """@brief 真实引擎的饭点窗口、睡眠中点、睡眠需要与社交增长率全部读自三维本体超参。"""
    from worldmock.simulation_engine.body.body import felt, last_flows, settle_shared_body

    engine = engine_factory(environment_root=_declared_environment(tmp_path, **DECLARED))
    windows = engine.meal_windows_by_agent()[1]
    assert (windows.lunch, windows.dinner) == ((11.75, 12.75), (19.0, 20.0))
    hungry = {hour: felt.compute_appetite(1000.0, hour, windows) - felt.compute_appetite(1000.0, hour)
              for hour in (11.74, 11.75, 12.74, 12.75, 18.99, 19.0, 19.99, 20.0)}
    assert [round(value, 9) for value in hungry.values()] == [0.0, 0.15, 0.15, 0.0, 0.0, 0.15, 0.15, 0.0]
    body = engine.context.state.agents[1].body
    assert (body.chronotype_midsleep, body.sleep_need_hours, body.social_need_growth_per_hour) == (4.1, 7.6, 0.09)
    settled = settle_shared_body(body, (), 3600, engine.context.bodies[1]).after
    last_flows()
    assert settled.social_need == pytest.approx(body.social_need + 0.09)
    assert settled.sleep_deficit_hours == pytest.approx(body.sleep_deficit_hours + 7.6 / (24 - 7.6))


def test_evaluation_reads_work_schedule_from_sociology(tmp_path):
    """@brief 评估读取 sociology.work_schedule，不再产出已退役的下班或到家窗口偏离字段。"""
    from tests.integration.evaluation.test_workload_metrics import CODE, ZONE, _Events, _at
    from tools.analysis.behavior.metrics import behavior_metrics_report
    from tools.analysis.behavior.workday import workday_inputs

    loaded = _declared_inputs(tmp_path, **DECLARED)
    workday = workday_inputs(loaded)
    assert workday.agents[1].work_schedule == loaded.persona_by_id[1].sociology.work_schedule
    events = _Events()
    events.body(1, _at(0, "07:00"), _at(0, "22:00"))
    events.trip(1, _at(0, "08:20"), _at(0, "08:50"), ("home", "office"))
    events.trip(1, _at(0, "18:10"), _at(0, "18:40"), ("office", "home"))
    reports = behavior_metrics_report(events.rows, timezone=ZONE, workday=workday)[CODE]["reports"]
    [day] = reports["routine_deviation"]["agents"]["1"]["days"]
    assert day["leave_vs_shift_end_minutes"] == 10.0
    assert "leave_vs_window_minutes" not in day and "arrive_home_vs_window_minutes" not in day


@pytest.mark.asyncio
async def test_a_table_whose_role_exceeds_the_budget_is_refused_before_a_run_is_created(tmp_path):
    """@brief 2000 汉字预算在加载人设表时检查，不截断：完整环境加载、纯校验和新建运行均以 PERSONA_INVALID 拒绝。"""
    from tests.frozen_inputs import fixture_metadata
    from worldmock.configuration.inputs.validation import validate_environment
    from worldmock.foundation.errors import EnvironmentInputError
    from worldmock.runtime.lifecycle.runner import RunRequest, run_world

    base_persona = inputs().persona_by_id[1]
    base_count = role_hanzi_count(compile_persona_role(base_persona))
    extra_needed = PERSONA_ROLE_HANZI_BUDGET - base_count + 50
    long_content = ["纪" * (extra_needed // 2), "录" * (extra_needed - extra_needed // 2 + 2)]
    root = _declared_environment(tmp_path, **{"psychology.preferences.content": long_content})
    expected_match = f"persona role render exceeds budget: .* > {PERSONA_ROLE_HANZI_BUDGET}"
    with pytest.raises(EnvironmentInputError, match=expected_match) as caught:
        _loaded(root)
    reason = caught.value.reason
    assert (caught.value.path, caught.value.code) == ("personas/persona_1.toml", "PERSONA_INVALID")
    assert validate_environment(root, metadata_loader=fixture_metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": reason}],
    }
    with pytest.raises(EnvironmentInputError) as refused:
        await run_world(RunRequest(root, tmp_path / "over-budget", "over-budget", "over-budget"))
    assert (refused.value.code, refused.value.reason) == ("PERSONA_INVALID", reason)
    assert not (tmp_path / "over-budget").exists()
