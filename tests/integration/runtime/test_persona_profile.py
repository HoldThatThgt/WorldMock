"""人物卡片由 persona.toml 直接构造：人设层、记忆提示、零点计划、身体和评估读到同一份值，新建运行不为它调用模型。"""

from tests.data_paths import ENVIRONMENT_ROOT
import json
import os

import pytest
from pydantic import ValidationError

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from worldmock.configuration.inputs.models import PersonaConfig
from tests.integration.runtime.current_contract_fixtures import inputs, profile as current_profile
from tests.integration.runtime.native_runtime_fixtures import native_runtime  # noqa: F401
from worldmock.runtime.framework.setup import creation_inputs


SCENARIO = ENVIRONMENT_ROOT

#: 人设表里与夹具不同、都不在格点上的作息和卡片字段（到家 18:15–18:45，就寝越过午夜）。
DECLARED = {"chronotype_midsleep": 4.1, "sleep_need_hours": 7.6, "social_need_growth_per_hour": 0.09,
            "wake_window": (6.75, 7.25), "leave_home_window": (8.1, 8.4), "lunch_window": (11.75, 12.75),
            "leave_work_window": (18.0, 18.5), "arrive_home_window": (18.25, 18.75),
            "dinner_window": (19.0, 20.0), "bedtime_window": (23.5, 24.5), "coping": "去江边散步"}
#: 上面这份人设表写到分钟的作息。
DECLARED_RHYTHM = {"wake": "6点三刻到7点一刻", "leave_home": "8点6分到8点24分", "lunch": "11点三刻到12点三刻",
                   "leave_work": "18点到18点半", "arrive_home": "18点一刻到18点三刻", "dinner": "19点到20点",
                   "bedtime": "23点半到0点半", "sleep_midpoint": "4点6分", "sleep_need": "7.6 小时"}


def _declared_environment(tmp_path, **values):
    """夹具环境的副本，人设表换上给定的顶层字段。"""
    from tests.life.environment_inputs import copy_environment
    from tests.life.persona_inputs import declare

    root = copy_environment(tmp_path / "declared-environment")
    declare(root, **values)
    return root


def _loaded(root):
    """按真实完整环境加载一个环境根。"""
    from tests.frozen_inputs import fixture_metadata
    from worldmock.configuration.inputs.environment import load_environment

    return load_environment(root, metadata_loader=fixture_metadata)


def _declared_inputs(tmp_path, **values):
    """按真实完整环境加载改过人设表的环境副本。"""
    return _loaded(_declared_environment(tmp_path, **values))


def test_frozen_persona_identity_reaches_the_native_agent_prompt_as_the_persona_layer():
    """@brief 夹具人设表经宿主人设层与提示组装保留散文，不依赖其他用例的旧世界观察。"""
    from worldmock.agents.prompt.life_persona import persona_layer
    from worldmock.agents.prompt.life_prompt import life_user_layers, system_message
    from worldmock.configuration.persona.persona_card import persona_card
    from worldmock.configuration.persona.persona_text import (
        FAMILIAR_ATTACHMENT_TEXTS, REPEAT_FATIGUE_TEXTS, render_card)

    frozen = inputs()
    persona_cfg = frozen.persona_by_id[1]
    card = persona_card(persona_cfg)
    specification = creation_inputs(frozen)[0][0]
    profile = specification["profile"]
    person = persona_cfg
    persona = persona_layer(profile["persona_card_struct"], person.name)
    layer_names = (("tool_layer", "工具层"), ("memory_layer", "记忆层"), ("todo_layer", "待办层"),
                   ("environment_layer", "环境层"), ("progress_layer", "进度层"))
    observation = {key: {"layer": name} for key, name in layer_names}
    user = json.dumps(life_user_layers(observation, persona), ensure_ascii=False)
    system = system_message()["content"]
    assert persona["identity"] == {"name": person.name, "age": 32, "occupation": "产品经理",
                                   "living_arrangement": "与伴侣合租两居室"}
    assert [(row["person"], row["role"]) for row in persona["relationships"]] == [("母亲", "家人"), ("老周", "老友")]
    assert [list(row) for row in persona["relationships"]] == [["person", "role", "closeness", "channels"]] * 2
    assert "你不是AI助手" not in system and person.name not in system
    assert profile["persona_card"] == render_card(card)
    assert render_card(card) not in user and card.situation.busy_this_week not in user
    tastes = card.tastes.model_dump(mode="json")
    assert list(persona["tastes"]) == ["content_genres", "food_preferences", "media", "repeat_fatigue",
                                       "familiar_attachment"]
    assert {key: persona["tastes"][key] for key in ("content_genres", "food_preferences", "media")} == {
        key: tastes[key] for key in ("content_genres", "food_preferences", "media")}
    assert (persona["tastes"]["repeat_fatigue"], persona["tastes"]["familiar_attachment"]) == (
        REPEAT_FATIGUE_TEXTS[tastes["repeat_fatigue"]], FAMILIAR_ATTACHMENT_TEXTS[tastes["familiar_attachment"]])
    for stale in ('"profile"', '"trait_source_kind"', '"persona_card"', '"persona_card_struct"', '"situation"',
                  '"taste_weights"', '"attention_prior"', '"background_story"'):
        assert stale not in user


def test_relationship_channels_reach_the_persona_layer_as_the_dataset_wrote_them(tmp_path):
    """@brief 联系渠道不设闭集：数据集写「飞书」「邮件」「写信」这样的词，新建运行的人设层和卡片文本里就是这几个词，
    重复的词不去重。"""
    from tests.life.environment_inputs import copy_environment
    from tests.life.persona_inputs import edit_persona
    from worldmock.agents.prompt.life_persona import persona_layer

    def mutate(document):
        document["relationships"][0]["channels"] = ["飞书", "邮件", "飞书"]
        document["relationships"][1]["channels"] = ["写信"]

    root = copy_environment(tmp_path / "channels-environment")
    edit_persona(root, mutate)
    loaded = _loaded(root)
    profile = creation_inputs(loaded)[0][0]["profile"]
    persona = persona_layer(profile["persona_card_struct"], loaded.persona_by_id[1].name)
    assert [(row["person"], row["channels"]) for row in persona["relationships"]] == [
        ("母亲", ["飞书", "邮件", "飞书"]), ("老周", ["写信"])]
    assert "母亲（家人，很亲近，飞书、邮件、飞书联系）" in profile["persona_card"]
    assert "老周（老友，较亲近，写信联系）" in profile["persona_card"]


@pytest.mark.parametrize('field', ('occupation', 'routine_preference',
                                   'consumption_preference', 'risk_preference'))
def test_deleted_template_fields_stay_out_of_documents(field):
    """docs/design/06-agent.md「人物身份与画像」：四个顶层模板字段删除；文档中再次出现即被封闭模型拒绝。"""
    value = inputs().persona_by_id[1].model_dump(mode="json")
    value[field] = 'legacy'
    with pytest.raises(ValidationError):
        PersonaConfig.model_validate(value)


def test_initial_agent_state_and_profile_do_not_keep_numeric_tastes():
    """@brief 真实初态与工作区输入均无口味权重；严格模型也拒绝重新注入旧字段。初始人物的口味表三类行都是空的、
    没有记下任何食材包；两个口味档位只在人设表与运行档案里（档位名，不是数值），不进世界。"""
    from worldmock.state.world.agent import AgentState
    from worldmock.simulation_engine.world.world_setup import _initial_agent, _initial_state

    frozen = inputs()
    state = _initial_agent(frozen, frozen.persona_by_id[1], int(frozen.config.start_time.timestamp()))
    profile = current_profile()
    assert "taste_weights" not in state.model_dump(mode="json") and "taste_weights" not in profile
    assert "attention_prior" not in json.dumps(profile)
    assert (state.taste_table.goods, state.taste_table.contents, state.taste_table.stores) == ({}, {}, {})
    assert state.kit_resets == {}
    world = json.dumps(_initial_state(frozen, "persona-tastes").model_dump(mode="json"), ensure_ascii=False)
    assert '"repeat_fatigue"' not in world and '"familiar_attachment"' not in world
    levels = {"repeat_fatigue": frozen.persona_by_id[1].tastes.repeat_fatigue,
              "familiar_attachment": frozen.persona_by_id[1].tastes.familiar_attachment}
    assert {key: profile["tastes"][key] for key in levels} == levels
    assert {key: profile["persona_card_struct"]["tastes"][key] for key in levels} == levels
    with pytest.raises(ValidationError, match="taste_weights"):
        AgentState.model_validate({**state.model_dump(mode="python"), "taste_weights": {"content": 1.0}})


async def _created_run(tmp_path, native_runtime, run_id: str, **declared):
    """经真实的运行创建路径（run_world、运行宿主与人物工作区）用改过人设表的环境新建一次运行。"""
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
            "plan": json.dumps(plan, ensure_ascii=False), "models": models,
            "persona_layer": _sent_persona_layer(models[0].requests[0])}


def _sent_persona_layer(request: dict) -> dict:
    """第一次生活决策实际发给模型的人设层（用户消息里的那一层 JSON）。"""
    def layers(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from layers(child)
        elif isinstance(value, list):
            for child in value:
                yield from layers(child)

    for message in request["messages"]:
        if message["role"] == "user" and isinstance(message["content"], str):
            for layer in layers(json.loads(message["content"])):
                if layer.get("layer") == "人设层":
                    return layer
    raise AssertionError("The first life decision request carries no persona layer")


@pytest.mark.asyncio
async def test_new_run_makes_no_model_request_for_the_persona_and_shows_the_table_in_the_persona_layer(
        tmp_path, native_runtime, monkeypatch):
    """@brief 人设层这一处：真实新建运行里第一次决策发给模型的人设层，就是 persona.toml 里写的作息、身份、习惯、口味和
    应对方式。新建运行不为人物卡片调用模型：独立模型客户端一旦被构造或调用就让运行失败，落库的模型请求只有零点计划和
    人物自己的决策；落库的零点计划请求里午饭、到家、就寝时段是人设表写的同一分钟；工作区里的卡片、清单的习惯反应文本
    都来自人设表，运行能从检查点恢复。"""
    from worldmock.configuration.model import model_metadata as model_endpoint
    from worldmock.runtime.lifecycle.runner import ResumeRequest, resume_world

    def refuse(*arguments, **keywords):
        raise AssertionError("No model request may be made for the persona card")

    monkeypatch.setattr(model_endpoint.IndependentModelClient, "__init__", refuse)
    monkeypatch.setattr(model_endpoint.IndependentModelClient, "call", refuse)
    run = await _created_run(tmp_path, native_runtime, "persona-parent", **DECLARED)
    loaded = _loaded(run["root"])
    layer = run["persona_layer"]
    assert layer["rhythm"] == DECLARED_RHYTHM and layer["coping"] == "去江边散步"
    assert layer["identity"] == {"name": "林舟", "age": 32, "occupation": "产品经理",
                                 "living_arrangement": "与伴侣合租两居室"}
    assert [row["response"] for row in layer["habits"]] == ["公园慢跑半小时", "读几页小说"]
    assert layer["tastes"] == {"content_genres": ["悬疑", "纪录片"], "food_preferences": ["川菜", "面食"],
                               "media": ["长视频", "短视频"], "repeat_fatigue": "天天吃也不腻",
                               "familiar_attachment": "吃多少回都不算常吃的"}
    assert list(layer["tastes"]) == ["content_genres", "food_preferences", "media", "repeat_fatigue",
                                     "familiar_attachment"]
    assert run["manifest"]["persona_habit_responses"] == {"1": ["公园慢跑半小时", "读几页小说"]}
    assert "world_dynamics" not in run["manifest"] and run["manifest"]["input_warnings"] == []
    requests = [event for event in run["events"] if event.event_type == "model_request"]
    assert requests and requests[0].data.get("purpose") == "plan_day"
    assert all(event.data.get("purpose") == "plan_day" or event.wakeup_id for event in requests)
    for window in ("11:45–12:45", "18:00–18:30", "18:15–18:45", "19:00–20:00", "23:30–00:30"):
        assert window in run["plan"]
    first = run["models"][0].requests[0]
    assert {"start_main_activity", "start_side_activity"} <= {tool["function"]["name"] for tool in first["tools"]}

    checkpoint = next(event.data["checkpoint_id"] for event in run["events"]
                      if event.event_type == "checkpoint_created")
    restored = await resume_world(ResumeRequest(run["root"], run["result"].run_dir, checkpoint,
                                                tmp_path / "persona-child"))
    assert restored.current_time == loaded.config.stop_time


@pytest.mark.asyncio
async def test_the_persona_layer_name_is_the_persona_table_name_on_new_and_resumed_runs(tmp_path, native_runtime):
    """@brief 名字这一处：persona.toml 写首尾带空格的名字，经 run_world 新建、resume_world 从检查点恢复，两条运行第一个
    生活决策请求的人设层 identity.name 都恰为人设表里的原字符串，不去空白、不改写。"""
    from worldmock.runtime.lifecycle.runner import ResumeRequest, resume_world

    run = await _created_run(tmp_path, native_runtime, "named-parent", name=" 林舟 ")
    assert run["persona_layer"]["identity"]["name"] == " 林舟 "
    checkpoint = next(event.data["checkpoint_id"] for event in run["events"]
                      if event.event_type == "checkpoint_created")
    await resume_world(ResumeRequest(run["root"], run["result"].run_dir, checkpoint, tmp_path / "named-child"))
    assert len(run["models"]) == 2
    assert _sent_persona_layer(run["models"][1].requests[0])["identity"]["name"] == " 林舟 "


def test_memory_view_identity_is_the_card_text_rendered_from_the_persona_table(tmp_path):
    """@brief 卡片文本这一处：由 persona.toml 建出的冻结输入里的卡片文本经步尾保存写进临时工作区，MEMORY.md 的「## 身份」
    段逐行以「> 」引用的就是由 persona.toml 构造的卡片渲染出的文本，时刻写到分钟。"""
    from datetime import datetime, timezone
    from worldmock.agents.life_agent import person_inputs
    from worldmock.agents.memory.life_memory import MemoryStep, save_step
    from worldmock.agents.memory.life_memory_store import WorldMockMemoryStore
    from worldmock.configuration.persona.persona_card import persona_card
    from worldmock.configuration.persona.persona_text import render_card

    declared = _declared_inputs(tmp_path, **DECLARED)
    declared_persona = declared.persona_by_id[1]
    frozen = person_inputs(declared_persona)
    store = WorldMockMemoryStore(tmp_path / "memory", 1, ())
    moment = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
    save_step(store, MemoryStep(frozen.persona_card.strip(), (), "observation-identity", (), moment))
    card = render_card(persona_card(declared_persona))
    assert frozen.persona_card == card
    view = store.memory_md_path.read_text(encoding="utf-8")
    identity = view.split("## 身份\n", 1)[1].split("\n\n## 已核验经历", 1)[0]
    assert identity == "\n".join("> " + line for line in card.splitlines())
    for phrase in ("约6点三刻到7点一刻起床、8点6分到8点24分出门", "午餐11点三刻到12点三刻、晚餐19点到20点",
                   "就寝23点半到0点半，睡眠中点约4点6分，需睡7.6小时；下班18点到18点半；到家18点一刻到18点三刻",
                   "压力时去江边散步", "本周在忙新版上线收尾"):
        assert phrase in card and phrase in identity


def test_midnight_plan_input_reads_the_persona_table(tmp_path, engine_factory):
    """@brief 零点计划这一处：真实引擎装配的计划输入里，人物段的背景、本周事务、近期关注、习惯、常用媒介与时段是
    persona.toml 的原值，分钟与人设层相同；没有写的下班、到家、健康习惯与社交风格不出现。"""
    from worldmock.simulation_engine.scheduling.plans.day_plan_inputs import plan_inputs

    story = "林舟住在公司附近，喜欢去江边散步。"
    engine = engine_factory(environment_root=_declared_environment(tmp_path, **DECLARED, background_story=story,
                                                                   health_habits="晚饭后不喝咖啡"))
    planned = plan_inputs(engine.context, engine.observations, engine.midnight_rhythm_pending, 1).payload["人物"]
    expected_habits = [
        "下班到家：公园慢跑半小时（19:00–20:00）",
        "睡前：读几页小说（22:30–23:00）",
    ]
    assert planned == {
        "名字": "林舟",
        "背景": story,
        "本周事务": "新版上线收尾",
        "近期关注": "父母的体检结果",
        "日常习惯": expected_habits,
        "常用媒介": ["长视频", "短视频"],
        "健康习惯": "晚饭后不喝咖啡",
        "午饭时段": "11:45–12:45",
        "下班时段": "18:00–18:30",
        "到家时段": "18:15–18:45",
        "晚饭时段": "19:00–20:00",
        "就寝时段": "23:30–00:30",
    }
    plain = engine_factory()
    fixture = plan_inputs(plain.context, plain.observations, plain.midnight_rhythm_pending, 1).payload["人物"]
    assert set(fixture) == {
        "名字", "背景", "本周事务", "近期关注", "日常习惯", "常用媒介", "午饭时段", "晚饭时段", "就寝时段",
    }
    assert (fixture["午饭时段"], fixture["晚饭时段"], fixture["就寝时段"]) == (
        "12:00–13:00", "18:30–19:30", "23:00–00:00")


def test_body_reads_meal_windows_sleep_rhythm_and_social_growth_from_the_persona_table(tmp_path, engine_factory):
    """@brief 身体这一处：真实引擎的饭点窗口、困意用的睡眠中点、欠觉用的睡眠需要和社交需要增长率都是 persona.toml
    的原值；饭点加成恰在写的午饭、晚饭时段里出现，清醒一小时社交需要长的就是写的那个量。"""
    from worldmock.simulation_engine.body.body import felt, last_flows, settle_shared_body
    from worldmock.simulation_engine.body.body_config import assemble_body_config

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


def test_evaluation_reads_the_work_windows_from_the_persona_table(tmp_path):
    """@brief 评估这一处：下班、到家窗口是 persona.toml 的原值（到家 18:15–18:45），18:50 到家记晚 5 分钟、18:05 到家
    记早 10 分钟；没有写这两个时段的夹具人物偏离为空。写成大于 24 的时段按钟面读，与人设层显示的时刻相同：
    下班 [25.0, 25.5]、到家 [25.75, 26.25] 的人物凌晨 01:10 离开、01:50 到家都准时，前一晚 23:50 离开记早 70 分钟。"""
    from tests.integration.evaluation.test_workload_metrics import CODE, ZONE, _Events, _at
    from tools.analysis.behavior.metrics import behavior_metrics_report
    from tools.analysis.behavior.workday import workday_inputs

    def deviation(workday, clock: str):
        events = _Events()
        events.body(1, _at(0, "07:00"), _at(0, "22:00"))
        events.trip(1, _at(0, "08:20"), _at(0, "08:50"), ("home", "office"))
        events.trip(1, _at(0, "18:00"), _at(0, clock), ("office", "home"))
        reports = behavior_metrics_report(events.rows, timezone=ZONE, workday=workday)[CODE]["reports"]
        return reports["routine_deviation"]["agents"]["1"]["days"][0]["arrive_home_vs_window_minutes"]

    workday = workday_inputs(_declared_inputs(tmp_path, **DECLARED))
    assert workday.agents[1].leave_work_window == (18.0, 18.5)
    assert workday.agents[1].arrive_home_window == (18.25, 18.75)
    assert [deviation(workday, clock) for clock in ("18:50", "18:05", "18:30")] == [5.0, -10.0, 0.0]
    fixture = workday_inputs(inputs())
    assert (fixture.agents[1].leave_work_window, fixture.agents[1].arrive_home_window) == (None, None)
    assert deviation(fixture, "18:50") is None

    def night(left: tuple[int, str], arrived: tuple[int, str]):
        events = _Events()
        events.body(1, _at(0, "07:00"), _at(1, "06:00"))
        events.trip(1, _at(0, "16:20"), _at(0, "16:50"), ("home", "office"))
        events.trip(1, _at(*left), _at(*arrived), ("office", "home"))
        reports = behavior_metrics_report(events.rows, timezone=ZONE, workday=late)[CODE]["reports"]
        days = reports["routine_deviation"]["agents"]["1"]["days"]
        return [(row["left_workplace_at"], row["leave_vs_window_minutes"], row["arrive_home_vs_window_minutes"])
                for row in days]

    root = _declared_environment(tmp_path / "night", leave_work_window=(25.0, 25.5),
                                 arrive_home_window=(25.75, 26.25))
    late = workday_inputs(_loaded(root))
    layer = _persona_rhythm(_loaded(root))
    assert (layer["leave_work"], layer["arrive_home"]) == ("1点到1点半", "1点三刻到2点一刻")
    assert night((1, "01:10"), (1, "01:50")) == [(None, None, None), ("2026-01-06T01:10:00+08:00", 0.0, 0.0)]
    assert night((0, "23:50"), (1, "00:20")) == [("2026-01-05T23:50:00+08:00", -70.0, None), (None, None, -85.0)]


def _persona_rhythm(loaded) -> dict:
    """由加载好的环境经真实工作区输入构造的人设层作息。"""
    from worldmock.agents.prompt.life_persona import persona_layer

    profile = creation_inputs(loaded)[0][0]["profile"]
    return persona_layer(profile["persona_card_struct"], loaded.persona_by_id[1].name)["rhythm"]


@pytest.mark.asyncio
async def test_a_table_whose_card_text_exceeds_the_budget_is_refused_before_a_run_is_created(tmp_path):
    """@brief 600 汉字预算在加载人设表时检查，不截断：口味里写成长句的人设表被完整环境加载、纯校验和新建运行以同一条
    PERSONA_INVALID 拒绝，原因写出实际的汉字数；新建运行在创建运行目录之前就停下。"""
    from tests.frozen_inputs import fixture_metadata
    from worldmock.foundation.errors import EnvironmentInputError
    from worldmock.runtime.lifecycle.runner import RunRequest, run_world
    from worldmock.configuration.inputs.validation import validate_environment

    long_tastes = {"content_genres": ["纪" * 300, "录" * 300], "food_preferences": ["川菜"], "media": ["长视频"],
                   "repeat_fatigue": "none", "familiar_attachment": "none"}
    root = _declared_environment(tmp_path, tastes=long_tastes)
    reason = "persona card render exceeds budget: 772 hanzi > 600 (input-side problem, not truncated)"
    with pytest.raises(EnvironmentInputError) as caught:
        _loaded(root)
    assert (caught.value.path, caught.value.code, caught.value.reason) == (
        "personas/persona_1.toml", "PERSONA_INVALID", reason)
    assert validate_environment(root, metadata_loader=fixture_metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": reason}]}
    with pytest.raises(EnvironmentInputError) as refused:
        await run_world(RunRequest(root, tmp_path / "over-budget", "over-budget", "over-budget"))
    assert (refused.value.code, refused.value.reason) == ("PERSONA_INVALID", reason)
    assert not (tmp_path / "over-budget").exists()


@pytest.mark.parametrize("declared,layer,plan", [
    ({"bedtime_window": (5.0, 7.0)}, {"bedtime": "5点到7点"}, {"就寝时段": "05:00–07:00"}),
    ({"dinner_window": (19.0, 20.0), "bedtime_window": (19.5, 20.5)},
     {"dinner": "19点到20点", "bedtime": "19点半到20点半"}, {"晚饭时段": "19:00–20:00", "就寝时段": "19:30–20:30"}),
    ({"dinner_window": (19.0, 20.0), "bedtime_window": (17.0, 18.0)},
     {"dinner": "19点到20点", "bedtime": "17点到18点"}, {"晚饭时段": "19:00–20:00", "就寝时段": "17:00–18:00"}),
    ({"leave_work_window": (25.0, 25.5), "arrive_home_window": (25.75, 26.1)},
     {"leave_work": "1点到1点半", "arrive_home": "1点三刻到2点6分"}, {"下班时段": "01:00–01:30", "到家时段": "01:45–02:06"}),
    ({"lunch_window": (12.0, 13.5), "dinner_window": (13.0, 14.0)},
     {"lunch": "12点到13点半", "dinner": "13点到14点"}, {"午饭时段": "12:00–13:30", "晚饭时段": "13:00–14:00"}),
    ({"lunch_window": (6.0, 20.5), "wake_window": (10.0, 10.5)},
     {"lunch": "6点到20点半", "wake": "10点到10点半", "leave_home": "8点到8点半"}, {"午饭时段": "06:00–20:30"}),
])
def test_formerly_rejected_windows_reach_the_persona_layer_and_the_plan_as_written(
        tmp_path, engine_factory, declared, layer, plan):
    """@brief 修订前被成对关系、上界或跨度拒绝的时段，现在通过加载并照写的样子到达人物：人设层和卡片文本按钟面写到分钟
    （大于 24 的小时数对一天取模），零点计划写同一分钟，卡片里存的仍是原值；引擎不替作者挪动或纠正任何时段。"""
    from worldmock.agents.prompt.life_persona import persona_layer
    from worldmock.simulation_engine.scheduling.plans.day_plan_inputs import plan_inputs

    root = _declared_environment(tmp_path, **declared)
    loaded = _loaded(root)
    profile = creation_inputs(loaded)[0][0]["profile"]
    rhythm = persona_layer(profile["persona_card_struct"], loaded.persona_by_id[1].name)["rhythm"]
    assert {name: rhythm[name] for name in layer} == layer
    assert all(text in profile["persona_card"] for text in layer.values())
    anchors = profile["persona_card_struct"]["time_anchors"]
    for name, (start, end) in declared.items():
        assert anchors[name.removesuffix("_window")] == {"start_hour": start, "end_hour": end}
    engine = engine_factory(environment_root=root)
    planned = plan_inputs(engine.context, engine.observations, engine.midnight_rhythm_pending, 1).payload["人物"]
    assert {name: planned[name] for name in plan} == plan
