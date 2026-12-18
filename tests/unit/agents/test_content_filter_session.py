"""@brief 按需内容过滤工具 Schema、Recall-K 粗召回切批与词面提升、精简画像/近期记忆及 ContentFilterRunner 单元测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tomllib
from typing import Any

from pydantic import ValidationError
import pytest

from tests.life.conftest import (
    StubContentFilterClient,
    advance_next,
    conclude_request,
    content_filter_response,
    stage_day_plan,
    use_app,
)
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, make_engine
from worldmock.agents.content_filter.filter_prompt import (
    CONTENT_FILTER_SYSTEM_PROMPT,
    CONTENT_FILTER_TOOL_DESCRIPTION,
    content_filter_prompt_sha256,
    content_filter_tool_definition,
    content_filter_tool_schema_sha256,
    filter_user_payload,
)
from worldmock.agents.content_filter.filter_session import ContentFilterRunner
from worldmock.configuration.inputs.models import ModelMetadata, ModelProfileConfig, PersonaConfig
from worldmock.configuration.model.model_registry import ResolvedModelBinding
from worldmock.exchange_engine.definitions.constants import (
    CONTENT_FILTER_BATCH_SIZE,
    CONTENT_FILTER_MAX_REROLLS,
    CONTENT_FILTER_QUEUE_MAX_ITEMS,
)
from worldmock.foundation.errors import ProtocolError
from worldmock.foundation.randomness import random_stream
from worldmock.recording_engine.events.models import EventDraft
from worldmock.simulation_engine.activities.content.content_filter_recall import (
    RecallQuery,
    build_persona_brief,
    build_recent_memory,
    recall_batches,
)
from worldmock.simulation_engine.activities.content.content_select import ContentRequest
from worldmock.state.decisions.content_filter import (
    ContentFilterCandidate,
    ContentFilterOutcome,
    ContentFilterTaskSpec,
)
from worldmock.state.interaction.content_filter_requests import (
    CONTENT_FILTER_MODELS,
    CONTENT_FILTER_TOOL,
    SubmitContentFilterRequest,
)
from worldmock.configuration.model.model_client import REQUEST_KEYS
from worldmock.state.model.exchange import CONTENT_FILTER_PURPOSE
from worldmock.state.world.activity import ActivityState
from worldmock.state.world.kinds import ActivityKind, ActivityStatus

_PERSONA_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/dataset-environment/personas/persona_1.toml"


def _persona() -> PersonaConfig:
    """@brief 读取单人夹具 PersonaConfig v6 模型。"""
    return PersonaConfig.model_validate(tomllib.loads(_PERSONA_FIXTURE.read_text(encoding="utf-8")))


def _binding(
    client: Any,
    *,
    thinking: bool = False,
    max_retries: int = 2,
) -> ResolvedModelBinding:
    """@brief 构造 content_filter 阶段只读模型绑定替身。"""
    profile = ModelProfileConfig(
        provider="openai_compatible",
        base_url="https://api.example.invalid/v1",
        requested_model="test-filter-model",
        api_key_env="WORLDMOCK_TEST_API_KEY",
        metadata_url="https://api.example.invalid/v1/models",
        context_window=262144,
        thinking=thinking,
        max_output_tokens=2048,
        max_react_turns=4,
        content_filter_validation_max_retries=max_retries,
    )
    meta = ModelMetadata(
        requested_model="test-filter-model",
        metadata_url="https://api.example.invalid/v1/models",
        context_window=262144,
        max_output_tokens=4096,
    )
    return ResolvedModelBinding("fast_search", profile, meta, client, 2048)


def _candidate(content_id: str, title: str | None = None, *, rounds: int = 0) -> ContentFilterCandidate:
    """@brief 构造最小合法 ContentFilterCandidate 样本。"""
    return ContentFilterCandidate(
        content_id=content_id,
        title=title or f"标题-{content_id}",
        summary=f"摘要-{content_id}",
        duration_seconds=300,
        completed_rounds=rounds,
        position_seconds=0.0,
        repeatable=True,
    )


def _task(
    batches: tuple[tuple[ContentFilterCandidate, ...], ...],
    *,
    channel: str = "interact",
    intent: str | None = None,
    world_context: str | None = "2025年春季学期，3月中旬校园正常行课。",
) -> ContentFilterTaskSpec:
    """@brief 构造可供 ContentFilterRunner 消费的任务规格对象。"""
    is_interact = channel == "interact"
    return ContentFilterTaskSpec(
        task_key="interact:action-1" if is_interact else "app_push:sched-1",
        channel=channel,  # type: ignore[arg-type]
        agent_id=1,
        app_id="bilibili",
        app_name="哔哩哔哩",
        occurred_at=1767571200,
        local_date="2026-01-05",
        local_clock="08:00",
        location_name="家",
        in_transit=False,
        wakeup_id="wake-1" if is_interact else None,
        action_id="action-1" if is_interact else None,
        scheduled_id=None if is_interact else "sched-1",
        intent=intent,
        self_note="看看内容" if is_interact else None,
        persona_brief=build_persona_brief(_persona()),
        prior_facts=("开跑前刚整理完本周资料。",),
        recent_memory=("07:30 [生活] 吃早饭。",),
        world_context=world_context,
        candidate_batches=batches,
    )


def _content_row(content_id: str, title: str, summary: str, *, pushable: bool = True) -> dict[str, Any]:
    """@brief 构造 bilibili 目录内容 JSONL 行。"""
    return {
        "app_ids": ["bilibili"],
        "content_id": content_id,
        "duration_seconds": 300,
        "exertion": "light",
        "pushable": pushable,
        "relaxation_relief": "medium",
        "social_relief": "none",
        "summary": summary,
        "summary_source": {"kind": "synthetic", "notice": "测试用合成摘要", "url": None},
        "title": title,
    }


def _replace_app_contents(root: Path, app_rows: list[dict[str, Any]]) -> None:
    """@brief 保留夹具目录中地点与其他应用内容条目，仅替换 bilibili 应用内容并刷新清单。"""
    kept_rows = [
        row for row in catalog_rows(root, "content-catalog.jsonl")
        if row.get("location_kinds") or "bilibili" not in row.get("app_ids", ())
    ]
    merged = sorted([*kept_rows, *app_rows], key=lambda item: item["content_id"])
    write_catalog_rows(root, "content-catalog.jsonl", merged)


def test_submit_content_filter_schema_and_validation_branches() -> None:
    """@brief 验证唯一工具 Schema 满足严格约束（无顶层 description、纯中文描述）及全部参数校验分支。"""
    assert CONTENT_FILTER_TOOL == "submit_content_filter"
    assert CONTENT_FILTER_MODELS == {CONTENT_FILTER_TOOL: SubmitContentFilterRequest}

    tool_def = content_filter_tool_definition()
    fn = tool_def["function"]
    params = fn["parameters"]
    assert fn["name"] == CONTENT_FILTER_TOOL
    assert fn["strict"] is True
    assert fn["description"] == CONTENT_FILTER_TOOL_DESCRIPTION
    assert "description" not in params
    assert params["additionalProperties"] is False
    assert set(params["required"]) == {"selected_ids", "mode", "reason"}
    assert "pattern" not in json.dumps(params)
    assert params["properties"]["selected_ids"]["items"] == {"type": "string"}
    assert params["properties"]["reason"]["type"] == "string"
    for field_name in ("selected_ids", "mode", "reason"):
        assert params["properties"][field_name]["description"]

    prompt_hash = content_filter_prompt_sha256()
    schema_hash = content_filter_tool_schema_sha256()
    assert len(prompt_hash) == 64 and prompt_hash == content_filter_prompt_sha256()
    assert len(schema_hash) == 64 and schema_hash == content_filter_tool_schema_sha256()
    assert "submit_content_filter" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "app_push" in CONTENT_FILTER_SYSTEM_PROMPT and "interact" in CONTENT_FILTER_SYSTEM_PROMPT

    assert SubmitContentFilterRequest.model_validate(
        {"selected_ids": [], "mode": "empty", "reason": "本批均不契合。"}
    ).mode == "empty"
    assert SubmitContentFilterRequest.model_validate(
        {"selected_ids": ["maoyan-feed-push-1"], "mode": "push", "reason": "第一行依据\n第二行补充。"}
    ).selected_ids == ["maoyan-feed-push-1"]
    assert SubmitContentFilterRequest.model_validate(
        {"selected_ids": ["c-1"], "mode": "single", "reason": "命中明确意图。"}
    ).mode == "single"
    browse_ids = [f"c-{i}" for i in range(CONTENT_FILTER_QUEUE_MAX_ITEMS)]
    assert SubmitContentFilterRequest.model_validate(
        {"selected_ids": browse_ids, "mode": "browse", "reason": "顺播队列。"}
    ).selected_ids == browse_ids

    with pytest.raises(ValidationError, match="must not contain duplicates"):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": ["c-1", "c-1"], "mode": "browse", "reason": "重复"}
        )
    with pytest.raises(ValidationError, match="must be empty when mode is empty"):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": ["c-1"], "mode": "empty", "reason": "矛盾"}
        )
    with pytest.raises(ValidationError, match="exactly one item when mode is push"):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": ["c-1", "c-2"], "mode": "push", "reason": "多选"}
        )
    with pytest.raises(ValidationError, match="exactly one item when mode is single"):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": [], "mode": "single", "reason": "空选"}
        )
    with pytest.raises(ValidationError, match=f"1 to {CONTENT_FILTER_QUEUE_MAX_ITEMS} items when mode is browse"):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": [f"c-{i}" for i in range(CONTENT_FILTER_QUEUE_MAX_ITEMS + 1)],
             "mode": "browse", "reason": "超长"}
        )
    for bad_payload in (
        {"selected_ids": ["c-1"], "mode": "single", "reason": ""},
        {"selected_ids": ["c-1"], "mode": "single", "reason": "   "},
        {"selected_ids": [""], "mode": "single", "reason": "空标识"},
        {"selected_ids": ["   "], "mode": "single", "reason": "空白标识"},
    ):
        with pytest.raises(ValidationError):
            SubmitContentFilterRequest.model_validate(bad_payload)
    with pytest.raises(ValidationError):
        SubmitContentFilterRequest.model_validate(
            {"selected_ids": ["c-1"], "mode": "single", "reason": "ok", "extra": 1}
        )


def test_filter_user_payload_and_persona_brief_contract() -> None:
    """@brief 验证 filter_user_payload 十五键顺序与 build_persona_brief 七键精简画像（无物理超参）。"""
    persona = _persona()
    brief = build_persona_brief(persona)
    assert list(brief) == [
        "name", "age", "occupation", "constitution", "content_preferences", "apps", "social_style",
    ]
    assert brief["name"] == persona.name
    assert brief["age"] == persona.physiology.age
    for forbidden in ("mass_kg", "chronotype_midsleep", "sleep_need_hours", "social_need_growth_per_hour"):
        assert forbidden not in brief

    task = _task(((_candidate("c-1"),),), channel="interact", intent="看长文")
    payload = filter_user_payload(task, 0)
    assert list(payload) == [
        "channel", "app_name", "local_date", "local_clock", "location_name", "in_transit",
        "intent", "self_note", "persona_brief", "prior_facts", "recent_memory", "world_context",
        "batch_index", "total_batches", "candidates",
    ]
    assert payload["world_context"] == "2025年春季学期，3月中旬校园正常行课。"
    assert payload["batch_index"] == 0 and payload["total_batches"] == 1
    assert payload["candidates"][0]["content_id"] == "c-1"


def test_recall_batches_boosts_matching_intent_and_splits_disjoint_batches(tmp_path: Path) -> None:
    """@brief 验证 Recall-K 词面相关性置顶目标条目，且至多切出 4 批每批 12 条互不相交候选。"""
    root = copy_environment(tmp_path / "recall-boost-env")
    rows = [
        _content_row(f"c-item-{idx:02d}", f"普通日常内容{idx:02d}", f"无关日常摘要{idx:02d}")
        for idx in range(54)
    ]
    rows.append(_content_row("c-target-feishu", "本周飞书日历周会日程", "核对实验室本周飞书日历安排与会议时间"))
    _replace_app_contents(root, rows)

    engine = make_engine(tmp_path / "run", root)
    try:
        state = engine.context.state
        # 选择一个确定性 seed_key，使 c-target-feishu 的随机分不是最小，从而确保仅靠词面提升才能置顶。
        chosen_seed = None
        for probe in range(50):
            seed_key = f"seed-boost-{probe}"
            target_rng = random_stream(state.random_state, f"{seed_key}:c-target-feishu").random()
            min_other = min(
                random_stream(state.random_state, f"{seed_key}:c-item-{idx:02d}").random()
                for idx in range(54)
            )
            if target_rng > min_other:
                chosen_seed = seed_key
                break
        assert chosen_seed is not None

        req = ContentRequest(1, "bilibili", "home", "act-recall")
        batches = recall_batches(
            engine.context.catalog,
            state,
            req,
            RecallQuery("interact", chosen_seed, intent="查看本周飞书日历"),
        )
        assert len(batches) == 1 + CONTENT_FILTER_MAX_REROLLS
        assert all(len(batch) == CONTENT_FILTER_BATCH_SIZE for batch in batches)
        all_ids = [item.content_id for batch in batches for item in batch]
        assert len(all_ids) == len(set(all_ids)) == (1 + CONTENT_FILTER_MAX_REROLLS) * CONTENT_FILTER_BATCH_SIZE
        assert batches[0][0].content_id == "c-target-feishu"
    finally:
        engine.close()


def test_recall_batches_excludes_reserved_for_app_push(tmp_path: Path) -> None:
    """@brief 验证 app_push 通道严格排除已被活动占用的内容与不可推内容。"""
    root = copy_environment(tmp_path / "recall-push-env")
    rows = [
        _content_row("c-keep-1", "可推日常一", "常青内容一", pushable=True),
        _content_row("c-keep-2", "可推日常二", "常青内容二", pushable=True),
        _content_row("c-no-push", "仅主动可看", "不可推送内容", pushable=False),
    ]
    _replace_app_contents(root, rows)

    engine = make_engine(tmp_path / "run", root)
    try:
        state = engine.context.state
        now = state.current_time
        reserved_act = ActivityState(
            activity_id="act-paused",
            agent_id=1,
            location_id="home",
            kind=ActivityKind.INTERACT,
            status=ActivityStatus.PAUSED,
            started_at=now,
            ended_at=None,
            planned_end_at=now + 300,
            last_settled_at=now,
            elapsed_seconds=60,
            planned_duration_seconds=300,
            paused_at=now,
            origin_action_id="a-1",
            origin_wakeup_id="w-1",
            origin_request_event_id="r-1",
            data={"app_id": "bilibili", "content_id": "c-keep-1"},
        )
        state_with_reserved = state.model_copy(
            update={"activities": {**state.activities, reserved_act.activity_id: reserved_act}},
            deep=True,
        )
        req = ContentRequest(1, "bilibili", "home", "push-check")
        push_batches = recall_batches(
            engine.context.catalog,
            state_with_reserved,
            req,
            RecallQuery("app_push", "push-seed-1"),
        )
        push_ids = [item.content_id for batch in push_batches for item in batch]
        assert push_ids == ["c-keep-2"]
        assert "c-keep-1" not in push_ids
        assert "c-no-push" not in push_ids

        # 应用无任何合格代表条目时返回空批次元组。
        empty_req = ContentRequest(1, "amap", "home", "empty-check")
        assert recall_batches(
            engine.context.catalog,
            state_with_reserved,
            empty_req,
            RecallQuery("interact", "empty-seed"),
        ) == ()
    finally:
        engine.close()


def test_build_recent_memory_combines_digests_today_completed_and_trims(tmp_path: Path) -> None:
    """@brief 验证 build_recent_memory 合并当日已发布条目与刚完成内容并按字符上限保留最新段。"""
    root = copy_environment(tmp_path / "recent-mem-env")
    rows = [
        _content_row("c-allergy-note", "春季过敏氯雷他定用药攻略", "说明氯雷他定适应症与用药注意", pushable=True),
    ]
    _replace_app_contents(root, rows)

    engine = make_engine(tmp_path / "run", root)
    try:
        stage_day_plan(engine)
        assert build_recent_memory(engine.context, 1, engine.context.state.current_time, max_chars=0) == ()

        _, opened = act(engine, "open-allergy", use_app("哔哩哔哩", detail="查氯雷他定"))
        assert opened.status == "in_progress"
        # 推进至该 300s 内容完成，此时尚未收尾发布到 published_today，但 activity_progress 已记录 completed=True。
        while engine.context.state.activities[opened.activity_id].status == ActivityStatus.ACTIVE:
            advance_next(engine)
        live_lines = build_recent_memory(engine.context, 1, engine.context.state.current_time)
        assert any("[已完成内容] 春季过敏氯雷他定用药攻略" in line for line in live_lines)

        # 收尾后再查，同时测试严格 max_chars 裁剪只留最新片段且不超过上限。
        act_name = engine.context.state.activities[opened.activity_id].name
        act(engine, "conclude-allergy", conclude_request(act_name))
        trimmed = build_recent_memory(engine.context, 1, engine.context.state.current_time, max_chars=12)
        assert len(trimmed) == 1
        assert len(trimmed[0]) <= 12
    finally:
        engine.close()


def test_runner_retries_out_of_batch_ids_and_fails_closed() -> None:
    """@brief 验证 Fact Guard 拦截越界 content_id 触发纠错重试，成功可恢复、耗尽抛 ProtocolError 且附草稿。"""
    batch = (_candidate("c-valid-1"), _candidate("c-valid-2"))
    task = _task((batch,), channel="interact", intent="看精选")

    # 分支一：首轮编造越界 ID 被拒并纠错，次轮返回本批有效 ID 后成功。
    recover_client = StubContentFilterClient(responses=[
        content_filter_response("single", ["c-hallucinated"], "错误编造"),
        content_filter_response("single", ["c-valid-2"], "本批有效"),
    ])
    outcome = asyncio.run(ContentFilterRunner().run(task, _binding(recover_client, max_retries=2)))
    assert isinstance(outcome, ContentFilterOutcome)
    assert outcome.mode == "single"
    assert outcome.selected_ids == ("c-valid-2",)
    assert outcome.batch_index == 0
    assert len(recover_client.calls) == 2
    assert set(recover_client.calls[0]) == set(REQUEST_KEYS)
    assert "prompt_cache_key" not in recover_client.calls[0]
    assert recover_client.calls[0]["tool_choice"] == "required"
    assert "outside the current batch" in recover_client.calls[1]["messages"][-1]["content"]
    assert len(outcome.evidence_drafts) == 4
    assert all(d.occurred_at == 0 for d in outcome.evidence_drafts)
    assert all(d.data["purpose"] == CONTENT_FILTER_PURPOSE for d in outcome.evidence_drafts)
    assert outcome.evidence_drafts[0].data["call_id"] == "action-1:content-filter:b0:attempt:1"
    assert outcome.evidence_drafts[1].data["error"] is not None
    assert "transport_attempts" not in outcome.evidence_drafts[1].data
    assert outcome.evidence_drafts[2].data["call_id"] == "action-1:content-filter:b0:attempt:2"
    assert outcome.evidence_drafts[3].data["error"] is None
    assert "transport_attempts" not in outcome.evidence_drafts[3].data

    # 分支二：持续返回越界 ID 耗尽全部重试，必须 fail-closed 抛 ProtocolError 并附全部证据草稿。
    bad_client = StubContentFilterClient(responses=[
        content_filter_response("single", ["c-ghost"], "持续越界") for _ in range(3)
    ])
    with pytest.raises(ProtocolError, match="Content filter output validation retries exhausted") as exc_info:
        asyncio.run(ContentFilterRunner().run(task, _binding(bad_client, max_retries=1)))
    drafts: tuple[EventDraft, ...] = getattr(exc_info.value, "evidence_drafts")
    assert len(drafts) == 4
    assert all(d.occurred_at == 0 and d.data["purpose"] == CONTENT_FILTER_PURPOSE for d in drafts)


def test_runner_rerolls_across_batches_enforces_channel_mode_and_records_transport_failure() -> None:
    """@brief 验证 Reroll 跨批重抽、全部空批结束、通道模式失配重试、空候选零调用及传输失败草稿附着。"""
    b0 = (_candidate("c-b0-1"),)
    b1 = (_candidate("c-b1-1"),)
    b2 = (_candidate("c-b2-1"),)

    # 1. app_push 在前两批返回 empty 后自动重抽至第 3 批并命中 push。
    push_task = _task((b0, b1, b2), channel="app_push")
    reroll_client = StubContentFilterClient(responses=[
        content_filter_response("empty", [], "首批均为主动查询"),
        content_filter_response("single", ["c-b1-1"], "误用 single 模式"),
        content_filter_response("empty", [], "二批也不合适"),
        content_filter_response("push", ["c-b2-1"], "三批命中常青推荐"),
    ])
    outcome = asyncio.run(ContentFilterRunner().run(push_task, _binding(reroll_client, thinking=True, max_retries=2)))
    assert outcome.mode == "push"
    assert outcome.selected_ids == ("c-b2-1",)
    assert outcome.batch_index == 2
    assert reroll_client.calls[0]["tool_choice"] == "auto"
    assert outcome.evidence_drafts[0].data["call_id"] == "sched-1:content-filter:b0:attempt:1"
    assert outcome.evidence_drafts[-1].data["call_id"] == "sched-1:content-filter:b2:attempt:1"

    # 2. 全部批次均返回 empty 时输出 mode="empty" 且 batch_index 为末批下标。
    all_empty_client = StubContentFilterClient(responses=[
        content_filter_response("empty", [], "批零空"),
        content_filter_response("empty", [], "批一空"),
    ])
    empty_out = asyncio.run(ContentFilterRunner().run(_task((b0, b1), channel="app_push"), _binding(all_empty_client)))
    assert empty_out.mode == "empty" and empty_out.selected_ids == () and empty_out.batch_index == 1

    # 3. 零候选批次时零模型调用、零草稿。
    zero_client = StubContentFilterClient()
    zero_out = asyncio.run(ContentFilterRunner().run(_task((), channel="interact"), _binding(zero_client)))
    assert zero_out.mode == "empty" and zero_client.calls == [] and zero_out.evidence_drafts == ()

    # 4. interact 带非空 intent 时拒绝 browse 与 push，纠错后放行 single。
    intent_task = _task((b0,), channel="interact", intent="查日历")
    mismatch_client = StubContentFilterClient(responses=[
        content_filter_response("browse", ["c-b0-1"], "误返回 browse"),
        content_filter_response("push", ["c-b0-1"], "误返回 push"),
        content_filter_response("single", ["c-b0-1"], "修正为 single"),
    ])
    intent_out = asyncio.run(ContentFilterRunner().run(intent_task, _binding(mismatch_client, max_retries=3)))
    assert intent_out.mode == "single" and intent_out.selected_ids == ("c-b0-1",)

    # 5. 非法 choices 结构触发重试；底层传输异常附着 phase="failure" 草稿后原样传播。
    broken_client = StubContentFilterClient(raises=ConnectionError("upstream filter timeout"))
    with pytest.raises(ConnectionError, match="upstream filter timeout") as net_exc:
        asyncio.run(ContentFilterRunner().run(push_task, _binding(broken_client)))
    fail_drafts: tuple[EventDraft, ...] = getattr(net_exc.value, "evidence_drafts")
    assert len(fail_drafts) == 2
    assert fail_drafts[0].event_type == "model_request" and fail_drafts[0].occurred_at == 0
    assert fail_drafts[1].event_type == "model_response" and fail_drafts[1].data["phase"] == "failure"
    assert "transport_attempts" not in fail_drafts[1].data

    # 6. 当底层发生传输重试时，响应草稿仅在非空时附带 transport_attempts 列表。
    from worldmock.configuration.model.model_client import _TRANSPORT_ATTEMPTS

    class _RetryingFilterClient:
        async def call(self, request: dict[str, Any]) -> dict[str, Any]:
            del request
            bucket = _TRANSPORT_ATTEMPTS.get()
            assert bucket is not None
            bucket.append({"attempt": 1, "error_type": "TimeoutError", "wait_seconds": 0.5})
            return content_filter_response("single", ["c-b0-1"], "重试后成功")

        async def close(self) -> None:
            pass

    retried = asyncio.run(ContentFilterRunner().run(intent_task, _binding(_RetryingFilterClient())))
    assert len(retried.evidence_drafts[1].data["transport_attempts"]) == 1
    assert retried.evidence_drafts[1].data["transport_attempts"][0]["error_type"] == "TimeoutError"


def test_content_filter_prompt_distinguishes_static_constitution_from_dynamic_memory() -> None:
    """@brief 验证过滤系统提示显式区分静态体质、禁止旧自述否决主动打开并要求非空 intent 方向性主题匹配。"""
    assert "persona_brief" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "constitution" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "recent_memory" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "绝不能替代动态前置事件" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "严禁引用 recent_memory" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "主观自述" in CONTENT_FILTER_SYSTEM_PROMPT
    assert "方向性主题或功能意向" in CONTENT_FILTER_SYSTEM_PROMPT


def test_recall_batches_keeps_own_app_pending_push_on_interact_and_excludes_other_apps_push(tmp_path: Path) -> None:
    """@brief Issue #26：带 detail 打开应用时保留并词面置顶本应用未释放推送，同时排除其他应用未释放推送且 app_push 仍全排除。"""
    from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
    from worldmock.state.world.agent import AppPush

    root = copy_environment(tmp_path / "own-push-recall-env")
    shared_other_push = {
        **_content_row("c-shared-other", "跨应用共享内容", "其他应用当前推送的条目", pushable=True),
        "app_ids": ["bilibili", "douyin"],
    }
    rows = [
        _content_row("c-lens-street", "75mm中长焦校园扫街构图教学", "中长焦扫街与人像构图实用教程", pushable=True),
        _content_row("c-other-1", "日常随手拍一", "无关内容一", pushable=True),
        _content_row("c-other-2", "日常随手拍二", "无关内容二", pushable=True),
        shared_other_push,
    ]
    _replace_app_contents(root, rows)

    engine = make_engine(tmp_path / "run", root)
    try:
        state = engine.context.state
        session = current_session(state, 1)
        assert session is not None
        pushes = {
            "bilibili": AppPush(push_id="p-bili", content_id="c-lens-street", issued_at=state.current_time, status="pending"),
            "douyin": AppPush(push_id="p-dy", content_id="c-shared-other", issued_at=state.current_time, status="pending"),
        }
        pushed_state = state.model_copy(
            update={"sessions": {
                **state.sessions,
                session.session_id: session.model_copy(update={"app_pushes": pushes}, deep=True),
            }},
            deep=True,
        )
        req = ContentRequest(1, "bilibili", "home", "act-open-push")
        interact_batches = recall_batches(
            engine.context.catalog,
            pushed_state,
            req,
            RecallQuery("interact", "seed-own-push", intent="看推送里的75mm中长焦校园扫街构图教学"),
        )
        interact_ids = [item.content_id for batch in interact_batches for item in batch]
        assert interact_ids[0] == "c-lens-street"
        assert "c-shared-other" not in interact_ids

        # app_push 通道仍严格排除所有未释放推送（含本应用与其他应用）。
        push_batches = recall_batches(
            engine.context.catalog,
            pushed_state,
            req,
            RecallQuery("app_push", "seed-push-channel"),
        )
        push_ids = [item.content_id for batch in push_batches for item in batch]
        assert "c-lens-street" not in push_ids and "c-shared-other" not in push_ids
    finally:
        engine.close()
