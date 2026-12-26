"""@brief uid_25（林奕聪）v6 人设与按需内容过滤全链路确定性回归：完整覆盖 PROPOSAL 六类历史故障闭环。"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from tests.frozen_inputs import fixture_metadata
from tests.integration.runtime_fixtures import current_run_identity
from tests.life.conftest import (
    MAIN_TOOL,
    SIDE_TOOL,
    StubContentFilterClient,
    StubMemoryDigestClient,
    StubPlanDayClient,
    do_at,
    drive,
    sleep,
    stage_routing_registry,
    stub_day_session,
    use_app,
)
from worldmock.agents.life_agent import person_inputs
from worldmock.agents.prompt.life_prompt import system_message
from worldmock.agents.prompt.prompt_capacity import CompactionInput, compact_day_session
from worldmock.configuration.inputs.environment import load_environment
from worldmock.configuration.persona.role import compile_persona_role
from worldmock.exchange_engine.definitions.constants import CONTENT_FILTER_BATCH_SIZE, RULES_VERSION
from worldmock.foundation.randomness import random_stream
from worldmock.recording_engine.export.export import export_run
from worldmock.resource_engine.catalog.identity import refresh_manifest_identity
from worldmock.runtime.lifecycle.run_host import RunHost
from worldmock.simulation_engine.activities.content.content_filter_recall import build_recent_memory
from worldmock.state.interaction.actions import ASSISTANT_TOOL
from worldmock.state.model.exchange import CONTENT_FILTER_PURPOSE
from worldmock.state.world.kinds import ActionStatus, ActivityStatus

_UID25_AGENT_ID = 25
_UID25_WORLD_CONTEXT = (
    "当前模拟所处现实背景：2025年3月中旬北京高校正常行课；"
    "中美对等加征84%关税与美股重挫黄金下跌等热榜事件发生在2025年4月上旬。"
)

#: PROPOSAL.md 5.2 节完整 uid_25 v6 persona_25.toml 原文。
_UID25_PERSONA_TOML = """\
schema_version = 7
agent_id = 25
name = "林奕聪"

[physiology]
age = 21
mass_kg = 68.0
chronotype_midsleep = 5.2
sleep_need_hours = 7.0
lunch_window = ["12:00", "13:30"]
dinner_window = ["19:00", "21:00"]
constitution = "春季花粉季易过敏性鼻塞，用药前先查适应症；日常体力活动水平低，体育爱好以观赛为主、极少亲自上场。"

[psychology.drives]
social_need_growth_per_hour = 0.04
repeat_fatigue = "low"
familiar_attachment = "medium"
impulse_sensitivity = "medium"

[psychology.traits]
openness = "高：热衷追踪NLP幻觉检测前沿、时政财经深度分析与摄影定焦器材"
conscientiousness = "中偏弹性：作息偏晚，依赖飞书日历与成串设置一次性闹钟兜底日程"
extraversion = "低：内倾克制，偏爱独处沉浸看赛听歌"
agreeableness = "中高：乐于配合实验室同门转发招募，熟人互动温和"
neuroticism = "低：情绪平稳，遇不确定事项习惯先检索长文或问智能助手求证"

[psychology.adaptations]
values = "日常外卖精算神券膨胀凑满减，千元器材反复比价缓付，但愿为核心热爱（KPL线下门票）果断买单"
coping = "夜间靠循环粤语流行歌与看KPL直播及二路解说抽离减压；压力大时刷知乎热榜读完长回答"

[psychology.preferences]
food = ["潮汕牛肉火锅", "校园周边平价外卖", "连锁快餐"]
content = ["KPL电竞与二路解说", "粤语流行（Dear Jane、张天赋、陈奕迅）", "知乎时政财经", "WTT乒乓球赛事与技术帖", "人像定焦镜头"]
apps = ["哔哩哔哩", "知乎", "QQ音乐", "小红书", "美团", "猫眼"]

[sociology]
occupation = "清华大学本科四年级在读（THUIR实验室NLP科研）"
living_arrangement = "北京高校学生公寓集体宿舍，粤闽潮汕亲缘背景"
home_location = "紫荆公寓宿舍"
mobility = "市内休闲偏自驾并提前查停车与限行，跨省探亲偏铁路12306比价"
social_style = "朋友圈与社区以点赞投币表态、极少评论；定期清消息红点并删过期动态，常借微信音乐状态轻量表达"

[sociology.work_schedule]
workplace = "THUIR实验室"
weekly.mon = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.tue = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.wed = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.thu = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.fri = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
exceptions = { "2025-04-04" = [], "2025-04-14" = [] }

[[sociology.relationships]]
person = "实验室同学"
role = "THUIR实验室同门"
closeness = "strong"
channels = ["微信", "飞书"]

[[sociology.relationships]]
person = "助教"
role = "课程与科研学长"
closeness = "weak"
channels = ["微信"]

[initial_state]
location = "紫荆公寓宿舍"
balance_fen = 880000
energy_kcal = 2200.0
sleep_debt_hours = 1.5
relaxation_need = 0.45
social_need = 0.30
prior_facts = [
  "2025-03-05 曾在微信朋友圈帮THUIR实验室转发大语言模型对话满意度实验招募动态。",
  "猫眼票夹存有2024年KPL总决赛旧票与已购妥的2025-04-13 KPL春季赛北京主场单场票。",
  "开跑前已在淘宝与12306检索比价过铭匠75mm F2镜头、UV镜及粤闽南下探亲兼逛福建土楼路线。",
]
current_goals = "春季学期毕设与实验室科研并行：三月下旬准备毕设汇报与大组会，清明假期择机逛城区公园并决定是否购入镜头，四月十三日赴主场看KPL线下赛。"
"""

_UID25_APPS: tuple[dict[str, Any], ...] = (
    {"actions": ["purchase"], "app_id": "alipay", "name": "支付宝", "role": "function"},
    {"app_id": "amap", "name": "高德地图", "role": "content"},
    {"app_id": "bilibili", "name": "哔哩哔哩", "role": "content"},
    {"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"},
    {"app_id": "feishu", "name": "飞书", "role": "content"},
    {"app_id": "meituan", "name": "美团", "role": "content"},
    {
        "app_id": "nav_map",
        "name": "出行导航",
        "role": "function",
        "travel_method_ids": ["bus", "driving", "taxi", "walking"],
    },
    {"app_id": "wechat", "name": "微信", "role": "content"},
    {"app_id": "xiaohongshu", "name": "小红书", "role": "content"},
    {"app_id": "zhihu", "name": "知乎", "role": "content"},
)

_UID25_LOCATIONS: tuple[dict[str, Any], ...] = (
    {
        "app_ids": [], "city_id": "beijing", "is_home": True, "kind": "home",
        "location_id": "dorm", "name": "紫荆公寓宿舍", "sleepable": True,
    },
    {"app_ids": [], "city_id": "beijing", "kind": "gym", "location_id": "gym", "name": "气膜馆"},
    {
        "app_ids": [], "city_id": "beijing", "kind": "office",
        "location_id": "lab", "name": "THUIR实验室", "sleepable": True,
    },
    {
        "accepts_parcels": True, "app_ids": [], "city_id": "beijing",
        "kind": "parcel_station", "location_id": "parcel-station", "name": "快递驿站",
    },
    {
        "app_ids": ["meituan"], "city_id": "beijing", "kind": "restaurant",
        "location_id": "restaurant", "name": "潮汕牛肉火锅店", "rating": 4.6,
    },
)

_UID25_MERCHANTS: tuple[dict[str, Any], ...] = (
    {
        "category": "meal", "goods_id": "beef-hotpot", "name": "潮汕牛肉火锅",
        "price_fen": 5800, "store_kinds": ["restaurant"],
    },
)

_UID25_TRAVEL: tuple[dict[str, Any], ...] = (
    {
        "exertion": "light", "name": "公共交通", "price_per_km_fen": 0,
        "speed_meters_per_second": 5, "start_price_fen": 200, "travel_method_id": "bus",
    },
    {
        "exertion": "light", "name": "驾车", "price_per_km_fen": 200,
        "speed_meters_per_second": 7, "start_price_fen": 500, "travel_method_id": "driving",
    },
    {
        "exertion": "light", "name": "打车", "price_per_km_fen": 300,
        "speed_meters_per_second": 7, "start_price_fen": 1400, "travel_method_id": "taxi",
    },
)

_BASE_LOCATION_CONTENTS: tuple[dict[str, Any], ...] = (
    {
        "content_id": "loc-dorm-rest", "duration_seconds": 300, "exertion": "light",
        "location_kinds": ["home"], "pushable": False,
        "relaxation_relief": "none", "social_relief": "none",
        "summary": "在紫荆公寓宿舍休息片刻。",
        "summary_source": {"kind": "synthetic", "notice": "回归测试合成摘要", "url": None},
        "title": "宿舍休息",
    },
    {
        "content_id": "loc-gym-pingpong", "duration_seconds": 1800, "exertion": "heavy",
        "location_kinds": ["gym"], "pushable": False,
        "relaxation_relief": "none", "social_relief": "none",
        "summary": "在气膜馆打乒乓球。",
        "summary_source": {"kind": "synthetic", "notice": "回归测试合成摘要", "url": None},
        "title": "气膜馆打乒乓球",
    },
    {
        "content_id": "loc-lab-research", "duration_seconds": 3600, "exertion": "light",
        "location_kinds": ["office"], "pushable": False,
        "relaxation_relief": "none", "social_relief": "none",
        "summary": "在THUIR实验室推进NLP幻觉检测实验与毕设。",
        "summary_source": {"kind": "synthetic", "notice": "回归测试合成摘要", "url": None},
        "title": "实验室科研工作",
    },
    {
        "content_id": "loc-parcel-pickup", "duration_seconds": 180, "exertion": "idle",
        "location_kinds": ["parcel_station"], "pushable": False,
        "relaxation_relief": "none", "social_relief": "none",
        "summary": "在快递驿站核对包裹并完成取件。",
        "summary_source": {"kind": "synthetic", "notice": "回归测试合成摘要", "url": None},
        "title": "驿站取件",
    },
)


def _app_content(
    content_id: str,
    app_id: str,
    title: str,
    summary: str,
    *,
    duration_seconds: int = 120,
    pushable: bool = True,
    repeatable: bool = True,
) -> dict[str, Any]:
    """@brief 构造单条 uid_25 应用内容目录条目。"""
    return {
        "app_ids": [app_id],
        "content_id": content_id,
        "duration_seconds": duration_seconds,
        "exertion": "light",
        "pushable": pushable,
        "relaxation_relief": "medium",
        "repeatable": repeatable,
        "social_relief": "none",
        "summary": summary,
        "summary_source": {"kind": "synthetic", "notice": "回归测试合成摘要", "url": None},
        "title": title,
    }


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    """@brief 以规范 LF 行尾写入排序后的目录 JSONL 文件。"""
    text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def _push_rng(seed: int, scheduled_id: str, app_id: str, content_id: str) -> float:
    """@brief 计算 app_push 粗召回确定性随机分，用于真实构造首批全不合格、次批放行的目录。"""
    random_state = hashlib.sha256(f"random:{seed}".encode()).hexdigest()
    return random_stream(random_state, f"content-filter:{scheduled_id}:{app_id}:{content_id}").random()


def _pick_reroll_partition(
    scheduled_id: str,
    app_id: str,
    pinned_first_batch: Sequence[str],
    extra_prefix: str,
    evergreen_prefix: str,
    evergreen_count: int = 4,
) -> tuple[int, list[str], list[str]]:
    """@brief 确定性选出使首批恰好 12 条均不合格且全部常青条目自然落入次批的种子与标识列表。"""
    chosen_seed = 7
    threshold = 1.0
    for candidate_seed in range(7, 500):
        max_pinned = max(_push_rng(candidate_seed, scheduled_id, app_id, cid) for cid in pinned_first_batch)
        if max_pinned < 0.65:
            chosen_seed = candidate_seed
            threshold = max_pinned
            break
    needed_extra = CONTENT_FILTER_BATCH_SIZE - len(pinned_first_batch)
    extra_ids: list[str] = []
    evergreen_ids: list[str] = []
    idx = 1
    while len(extra_ids) < needed_extra or len(evergreen_ids) < evergreen_count:
        if len(extra_ids) < needed_extra:
            cid = f"{extra_prefix}-{idx:03d}"
            if _push_rng(chosen_seed, scheduled_id, app_id, cid) <= threshold:
                extra_ids.append(cid)
        if len(evergreen_ids) < evergreen_count:
            ev_cid = f"{evergreen_prefix}-{idx:03d}"
            if _push_rng(chosen_seed, scheduled_id, app_id, ev_cid) > threshold:
                evergreen_ids.append(ev_cid)
        idx += 1
    return chosen_seed, extra_ids, evergreen_ids


def _build_uid25_env(
    dest: Path,
    app_contents: list[dict[str, Any]],
    *,
    start_iso: str = "2025-03-18T07:00:00+08:00",
    stop_iso: str = "2025-03-19T08:00:00+08:00",
    world_context: str | None = _UID25_WORLD_CONTEXT,
    seed: int = 7,
) -> Path:
    """@brief 按真实环境结构装配完整 uid_25 v6 环境包并刷新目录清单 SHA-256。"""
    catalog_dir = dest / "catalog"
    personas_dir = dest / "personas"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    personas_dir.mkdir(parents=True, exist_ok=True)

    (personas_dir / "persona_25.toml").write_text(_UID25_PERSONA_TOML, encoding="utf-8", newline="\n")
    wc_line = f'world_context = {json.dumps(world_context, ensure_ascii=False)}\n' if world_context else ""
    config_text = (
        "schema_version = 6\n"
        f"seed = {seed}\n"
        'timezone = "Asia/Shanghai"\n'
        f"start_time = {start_iso}\n"
        f"stop_time = {stop_iso}\n"
        "activity_feedback_seconds = 900\n"
        "reconsideration_interval_seconds = 5400\n"
        "progress_report_interval_seconds = 1800\n"
        f"{wc_line}\n"
        "[calendar]\n"
        'spring_festival_dates = ["2025-01-29"]\n'
        'makeup_work_dates = ["2025-04-27"]\n'
        'overtime_opportunity_dates = ["2025-03-22"]\n'
        'sick_leave_date = "2025-03-25"\n'
        'personal_leave_date = "2025-03-26"\n'
        'social_dinner_date = "2025-03-28"\n\n'
        "[models.reasoner]\n"
        'provider = "openai_compatible"\n'
        'base_url = "https://model.example.invalid/v1"\n'
        'requested_model = "test-model"\n'
        'api_key_env = "WORLDMOCK_TEST_API_KEY"\n'
        'metadata_url = "https://model.example.invalid/v1/models"\n'
        "context_window = 262144\n"
        "thinking = true\n"
        "max_output_tokens = 16000\n"
        "max_react_turns = 16\n\n"
        "[models.fast_search]\n"
        'provider = "openai_compatible"\n'
        'base_url = "https://model.example.invalid/v1"\n'
        'requested_model = "test-search-model"\n'
        'api_key_env = "WORLDMOCK_TEST_API_KEY"\n'
        'metadata_url = "https://model.example.invalid/v1/models"\n'
        "context_window = 262144\n"
        "thinking = false\n"
        "max_output_tokens = 4096\n"
        "max_react_turns = 6\n\n"
        "[models.gpt_assistant]\n"
        'provider = "openai_compatible"\n'
        'base_url = "https://model.example.invalid/v1"\n'
        'requested_model = "test-gpt-assistant"\n'
        'api_key_env = "WORLDMOCK_TEST_API_KEY"\n'
        'metadata_url = "https://model.example.invalid/v1/models"\n'
        "context_window = 262144\n"
        "thinking = true\n"
        "max_output_tokens = 8192\n"
        "max_react_turns = 8\n\n"
        "[model_routing]\n"
        'action = "reasoner"\n'
        'search = "fast_search"\n'
        'assistant = "gpt_assistant"\n'
        'plan_day = "reasoner"\n'
        'digest = "reasoner"\n'
        'content_filter = "fast_search"\n\n'
        "[model_routing.assistant_apps]\n"
        'chatgpt = "gpt_assistant"\n'
    )
    (dest / "config.toml").write_text(config_text, encoding="utf-8", newline="\n")

    bound_content_apps = {app_id for row in app_contents for app_id in row.get("app_ids", ())}
    bound_content_apps.update(app_id for row in _UID25_LOCATIONS for app_id in row.get("app_ids", ()))
    apps = [
        app for app in _UID25_APPS
        if app["role"] != "content" or app["app_id"] in bound_content_apps
    ]
    _write_jsonl(catalog_dir / "app-catalog.jsonl", sorted(apps, key=lambda r: r["app_id"]))
    _write_jsonl(catalog_dir / "location.jsonl", sorted(_UID25_LOCATIONS, key=lambda r: r["location_id"]))
    _write_jsonl(catalog_dir / "merchant-catalog.jsonl", sorted(_UID25_MERCHANTS, key=lambda r: r["goods_id"]))
    _write_jsonl(catalog_dir / "travel-method.jsonl", sorted(_UID25_TRAVEL, key=lambda r: r["travel_method_id"]))
    all_contents = sorted([*_BASE_LOCATION_CONTENTS, *app_contents], key=lambda r: r["content_id"])
    _write_jsonl(catalog_dir / "content-catalog.jsonl", all_contents)

    manifest = {
        "environment_id": "uid25-regression",
        "environment_version": "1",
        "format_version": 10,
        "rules_version": RULES_VERSION,
        "files": [],
        "catalog_content_sha256": "",
    }
    (catalog_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    refresh_manifest_identity(catalog_dir)
    return dest


def _tool_reply(tool_calls: list[tuple[str, str, Any]], *, model: str = "test-model") -> Any:
    """@brief 构造确定性 LiteLLM 样式原生工具调用响应对象。"""
    from types import SimpleNamespace

    calls = [
        SimpleNamespace(
            id=cid,
            type="function",
            function=SimpleNamespace(
                name=name,
                arguments=json.dumps(
                    args.model_dump(mode="json") if hasattr(args, "model_dump") else args,
                    ensure_ascii=False,
                ),
            ),
        )
        for cid, name, args in tool_calls
    ]
    message = SimpleNamespace(
        role="assistant",
        content="",
        reasoning_content="依据人设与处境决策。",
        tool_calls=calls,
    )
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(finish_reason="tool_calls", message=message)],
        usage={
            "prompt_tokens": 120,
            "completion_tokens": 20,
            "total_tokens": 140,
            "prompt_cache_hit_tokens": 60,
            "prompt_cache_miss_tokens": 60,
        },
    )


def _conclude_reply(cid: str, activity_name: str, summary: str, memory_text: str | None = None) -> dict[str, Any]:
    """@brief 构造收尾活动的工具调用响应，可选附带一条主观记忆。"""
    memories = (
        [{"type": "reflection", "text": memory_text, "importance": 0.7, "keywords": ["记录"]}]
        if memory_text
        else []
    )
    return _tool_reply([(
        cid,
        "conclude_activity",
        {
            "items": [{"activity_name": activity_name, "summary": summary, "memories": memories, "views": []}],
            "errands": [],
        },
    )])


class _ScriptedClient:
    """@brief 按脚本序列返回响应，耗尽后默认 continue_activity 并完整记录每次请求载荷。"""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []
        self._cont = 0

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        """@brief 记录请求并返回预设脚本响应。"""
        self.calls.append(copy.deepcopy(request))
        if self._script:
            return self._script.pop(0)
        self._cont += 1
        return _tool_reply([(f"cont-{self._cont}", "continue_activity", {"reason": "继续进行当前活动"})])

    async def close(self) -> None:
        """@brief 空关闭接口。"""


def _launch_uid25_host(
    tmp_path: Path,
    env_root: Path,
    action_client: _ScriptedClient,
    filter_client: StubContentFilterClient,
    *,
    run_name: str,
    plan_client: StubPlanDayClient | None = None,
    digest_client: StubMemoryDigestClient | None = None,
    assistant_client: _ScriptedClient | None = None,
) -> tuple[RunHost, Path, StubPlanDayClient, StubMemoryDigestClient]:
    """@brief 用真实 RunHost 启动 uid_25 运行并返回宿主、目录及后台客户端引用。"""
    loaded = load_environment(env_root, metadata_loader=fixture_metadata)
    run_dir = tmp_path / run_name
    p_cli = plan_client or StubPlanDayClient({"requested_model": "test-model"})
    d_cli = digest_client or StubMemoryDigestClient({"requested_model": "test-model"})
    stage_clients: dict[str, Any] = {
        "plan_day": p_cli,
        "digest": d_cli,
        "content_filter": filter_client,
    }
    if assistant_client is not None:
        stage_clients["assistant"] = assistant_client
    registry = stage_routing_registry(
        loaded.config,
        loaded.model_metadata,
        action_client,
        stage_clients=stage_clients,
    )
    has_assistant = bool(loaded.catalog.assistant_app_ids)
    agents = {_UID25_AGENT_ID: person_inputs(loaded.persona_by_id[_UID25_AGENT_ID], has_assistant=has_assistant)}
    host = RunHost(run_dir, loaded, registry, agents, {_UID25_AGENT_ID: ()})
    identity = current_run_identity(loaded, run_id=f"uid25-{run_name}")
    drive(host.start_new(identity, {}))
    return host, run_dir, p_cli, d_cli


def _canonical_bytes(value: Any) -> bytes:
    """@brief 将对象编码为确定性 UTF-8 紧凑 JSON 字节串。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def test_defect_1_low_exercise_constitution_identical_across_four_stages(tmp_path: Path) -> None:
    """@brief 故障一：低运动画像 constitution 逐字节同步进入四阶段 Role、零钟点锚点且首帧完整可见。"""
    env_root = _build_uid25_env(
        tmp_path / "env-d1",
        [_app_content("bili-kpl-evergreen", "bilibili", "KPL春季赛复盘解说", "常青KPL赛事复盘。", duration_seconds=3900)],
        start_iso="2025-03-18T23:00:00+08:00",
        stop_iso="2025-03-19T08:00:00+08:00",
    )
    loaded = load_environment(env_root, metadata_loader=fixture_metadata)
    persona = loaded.persona_by_id[_UID25_AGENT_ID]
    expected_role = compile_persona_role(persona)
    expected_bytes = _canonical_bytes(expected_role)
    constitution = persona.physiology.constitution
    assert constitution is not None and "体育爱好以观赛为主、极少亲自上场" in constitution

    action_client = _ScriptedClient([
        _tool_reply([(
            "tc-ask", ASSISTANT_TOOL,
            {"app": "ChatGPT", "prompt": "明天去气膜馆还是在宿舍看KPL复盘？", "new_chat": True},
        )]),
        _tool_reply([("tc-bili", SIDE_TOOL, use_app("哔哩哔哩"))]),
    ])
    assistant_client = _ScriptedClient([
        _tool_reply(
            [(
                "tc-reply",
                "submit_assistant_reply",
                {
                    "reply": "结合你平时偏观赛少上场的习惯，建议宿舍看复盘放松即可。",
                    "referenced_goods_ids": [],
                    "referenced_place_ids": [],
                },
            )],
            model="test-gpt-assistant",
        ),
    ])
    filter_client = StubContentFilterClient()
    host, _, plan_client, digest_client = _launch_uid25_host(
        tmp_path,
        env_root,
        action_client,
        filter_client,
        run_name="d1",
        assistant_client=assistant_client,
    )
    try:
        # 步进直至跨过 2025-03-19 00:00 完成日回顾与次日计划。
        while len(digest_client.calls) == 0:
            drive(host.step())

        assert len(plan_client.calls) >= 1
        assert len(action_client.calls) >= 1
        assert len(assistant_client.calls) == 1
        assert len(digest_client.calls) == 1

        plan_role = json.loads(plan_client.calls[0]["messages"][1]["content"])["人设层"]
        action_layers = json.loads(action_client.calls[0]["messages"][1]["content"])
        action_role = next(layer for layer in action_layers if layer.get("layer") == "人设层")
        assistant_role = json.loads(assistant_client.calls[0]["messages"][1]["content"])["persona"]
        digest_role = json.loads(digest_client.calls[0]["messages"][1]["content"])["人设层"]

        for stage_role in (action_role, plan_role, digest_role, assistant_role):
            assert _canonical_bytes(stage_role) == expected_bytes
            assert stage_role["physiology"]["constitution"] == constitution
            role_text = json.dumps(stage_role, ensure_ascii=False)
            assert re.search(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b", role_text) is None
            assert _UID25_WORLD_CONTEXT not in role_text
    finally:
        drive(host.close())


def test_defect_2_delete_recruit_post_prior_fact_and_no_repeat_delete(tmp_path: Path) -> None:
    """@brief 故障二：既往事实首帧可见且 Compaction 保真；推送拦截删动态并真实重抽；主动删一次即停且永不重复删除。"""
    seed, extra_action_ids, evergreen_ids = _pick_reroll_partition(
        "push-25-2025-03-18T08", "wechat", ("wx-moments-delete-recruit",), "wx-user-action", "wx-evergreen",
    )
    app_contents = [
        _app_content(
            "wx-moments-delete-recruit",
            "wechat",
            "删除实验室实验招募朋友圈动态",
            "删除此前在微信朋友圈帮THUIR实验室转发的实验招募动态。",
            pushable=True,
            repeatable=True,
        ),
        *(
            _app_content(
                cid,
                "wechat",
                f"主动清理微信历史记录操作{cid}",
                "用户主动发起的微信隐私与动态清理操作，并非平台推送内容。",
                pushable=True,
                repeatable=True,
            )
            for cid in extra_action_ids
        ),
        *(
            _app_content(
                cid,
                "wechat",
                f"公众号科技长文{cid}",
                f"常青技术与校园资讯阅读推荐{cid}。",
                pushable=True,
                repeatable=True,
            )
            for cid in evergreen_ids
        ),
    ]
    env_root = _build_uid25_env(
        tmp_path / "env-d2",
        app_contents,
        start_iso="2025-03-18T07:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
        seed=seed,
    )

    seen_push_batches: list[list[str]] = []
    seen_interact_rounds: list[int] = []
    seen_interact_memories: list[list[str]] = []
    seen_prior_facts: list[list[str]] = []

    def _semantic_filter(payload: dict[str, Any]) -> tuple[str, list[str], str]:
        candidates = payload["candidates"]
        cids = [item["content_id"] for item in candidates]
        seen_prior_facts.append(list(payload["prior_facts"]))
        if payload["channel"] == "app_push":
            seen_push_batches.append(cids)
            evergreen = [cid for cid in cids if cid.startswith("wx-evergreen-")]
            if not evergreen:
                return "empty", [], "本批全为主动操作类条目，淘汰并触发重抽。"
            return "push", [evergreen[0]], "放行常青公众号推荐。"
        target = next((item for item in candidates if item["content_id"] == "wx-moments-delete-recruit"), None)
        if target is not None:
            seen_interact_rounds.append(target["completed_rounds"])
            seen_interact_memories.append(list(payload["recent_memory"]))
            already_deleted = target["completed_rounds"] >= 1 or any(
                "删除" in line or "删动态" in line for line in payload["recent_memory"]
            )
            if not already_deleted and payload.get("intent") and "删除" in payload["intent"]:
                return "single", ["wx-moments-delete-recruit"], "首次主动执行删过期动态，单条即停。"
        return "empty", [], "已删除过招募动态，严禁重复删除。"

    action_client = _ScriptedClient([
        _tool_reply([("tc-sleep", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(selector=_semantic_filter)
    host, _, _, _ = _launch_uid25_host(tmp_path, env_root, action_client, filter_client, run_name="d2")
    try:
        # 1. 推进完成 07:00 决策并跨越 08:00 app_push 边界。
        push_epoch = int(datetime.fromisoformat("2025-03-18T08:00:00+08:00").timestamp())
        while host.engine.context.state.current_time < push_epoch:
            drive(host.step())
        first_layers = json.loads(action_client.calls[0]["messages"][1]["content"])
        first_memory = next(layer for layer in first_layers if layer.get("layer") == "记忆层")
        assert any("2025-03-05" in fact and "招募动态" in fact for fact in first_memory["既往事实"])

        # 验证 08:00 app_push 首批真实全为主动操作（含 wx-moments-delete-recruit），无 batch_index 硬编码即触发 Reroll。
        assert len(seen_push_batches) == 2
        assert "wx-moments-delete-recruit" in seen_push_batches[0]
        assert not any(cid.startswith("wx-evergreen-") for cid in seen_push_batches[0])
        assert any("2025-03-05" in fact and "招募动态" in fact for fact in seen_prior_facts[0])
        push_evts = [
            ev for ev in host.engine.context.store.iter_events(host.engine.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1
        assert push_evts[0].data["content_id"].startswith("wx-evergreen-")

        # 2. 睡眠自然结束后，收尾并以明确 detail 主动打开微信删除招募动态。
        sleep_id = next(iter(host.engine.context.state.activities))
        while host.engine.context.state.activities[sleep_id].status == ActivityStatus.ACTIVE:
            drive(host.step())
        sleep_name = host.engine.context.state.activities[sleep_id].name

        # 同时验证日内 Compaction 后 记忆层["既往事实"] 依然原样保留。
        wake_now = host.engine.prepare_barrier((_UID25_AGENT_ID,))[0]
        sys_text = system_message()["content"]
        base_layers = [
            compile_persona_role(host.engine.context.persona_by_id[_UID25_AGENT_ID]),
            *(copy.deepcopy(wake_now.observation[key]) for key in (
                "memory_layer", "todo_layer", "tool_layer", "environment_layer", "progress_layer",
            )),
        ]
        comp_msgs: list[dict[str, Any]] = [
            {"role": "system", "content": sys_text},
            {"role": "user", "content": json.dumps(base_layers, ensure_ascii=False, separators=(",", ":"))},
        ]
        for idx in range(7):
            cid = f"cmp-{idx}"
            comp_msgs.append({"role": "assistant", "content": "", "tool_calls": [
                {"id": cid, "type": "function", "function": {"name": "continue_activity", "arguments": "{}"}},
            ]})
            comp_msgs.append({"role": "tool", "tool_call_id": cid, "content": '{"ok":true}'})
        comp_session = stub_day_session(wake_now).model_copy(
            update={"system_prompt": sys_text, "messages": copy.deepcopy(comp_msgs)}, deep=True,
        )
        comp_snap = {
            **{k: copy.deepcopy(wake_now.observation[k]) for k in (
                "tool_layer", "memory_layer", "todo_layer", "environment_layer", "progress_layer",
            )},
            "progress_meta": list(wake_now.observation.get("progress_meta", ())),
        }
        compacted = compact_day_session(CompactionInput(
            model="test-model", tools=[], messages=comp_msgs,
            day_session=comp_session, snapshot=comp_snap,
            settled_day_events=wake_now.settled_day_events,
        ))
        assert compacted is not None
        comp_mem = next(
            layer for layer in json.loads(compacted.messages[1]["content"]) if layer.get("layer") == "记忆层"
        )
        assert comp_mem["既往事实"] == first_memory["既往事实"]

        action_client._script = [
            _conclude_reply("tc-c-slp", sleep_name, "晨间补觉结束。"),
            _tool_reply([("tc-del-1", SIDE_TOOL, use_app("微信", detail="删除实验室招募动态"))]),
        ]
        drive(host.step())
        wx_acts = [
            act for act in host.engine.context.state.activities.values()
            if act.data.get("app_id") == "wechat"
        ]
        assert len(wx_acts) == 1
        del_act = wx_acts[0]
        assert del_act.autoplay_enabled is False
        assert del_act.approved_queue == ()
        assert del_act.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in del_act.data["played"]] == ["wx-moments-delete-recruit"]

        # 3. 先在独立唤醒提交删动态收尾（并短休 300s 退出唤醒）使删除记忆落入 published_today，随后在下一唤醒再次尝试打开微信删除 ->
        # content_filter 同时收到 completed_rounds==1、prior_facts 与已提交删除记忆，干净以 CONTENT_PREREQUISITE_UNMET 拒绝。
        action_client._script = [
            _conclude_reply("tc-c-del", del_act.name, "已完成删动态。", "已删除实验室招募朋友圈动态。"),
            _tool_reply([("tc-rest-d2", MAIN_TOOL, do_at("紫荆公寓宿舍", "宿舍休息"))]),
        ]
        drive(host.step())
        rest_act = next(
            act for act in host.engine.context.state.activities.values()
            if act.data.get("content_id") == "loc-dorm-rest"
        )
        action_client._script = [
            _conclude_reply("tc-c-rest-d2", rest_act.name, "休息片刻结束。"),
            _tool_reply([("tc-del-2", SIDE_TOOL, use_app("微信", detail="删除实验室招募动态"))]),
        ]
        drive(host.step())
        assert seen_interact_rounds == [0, 1]
        assert any("已删除实验室招募朋友圈动态" in line or "已完成删动态" in line for line in seen_interact_memories[1])
        assert any("2025-03-05" in fact and "招募动态" in fact for fact in seen_prior_facts[-1])
        progress = host.engine.context.state.agents[_UID25_AGENT_ID].content_progress["wx-moments-delete-recruit"]
        assert progress.completed_rounds == 1
        wx_acts_after = [
            act for act in host.engine.context.state.activities.values()
            if act.data.get("app_id") == "wechat"
        ]
        assert len(wx_acts_after) == 1
        agent_after = host.engine.context.state.agents[_UID25_AGENT_ID]
        assert "rejection_feedback" in agent_after.pending_wake_reasons
        rejected_results = [
            ev for ev in host.engine.context.store.read_agent_events("action_result", _UID25_AGENT_ID)
            if ev.data.get("status") == ActionStatus.REJECTED.value
        ]
        assert rejected_results
        assert rejected_results[-1].data["error_code"] == "CONTENT_PREREQUISITE_UNMET"
    finally:
        drive(host.close())


def test_defect_3_april_tariff_hotlist_blocked_in_march_allowed_in_april(tmp_path: Path) -> None:
    """@brief 故障三：三月推送与打开均按 local_date+world_context 剔除三条四月关税热榜并放行常青回答，四月按序逐条放行。"""
    tariff_seq = ("zh-tariff-01-gold", "zh-tariff-02-astock", "zh-tariff-03-tariff84")
    seed, extra_apr_ids, evergreen_ids = _pick_reroll_partition(
        "push-25-2025-03-18T08", "zhihu", tariff_seq, "zh-apr-event", "zh-evergreen",
    )
    zhihu_items = [
        _app_content(
            "zh-tariff-01-gold",
            "zhihu",
            "4月美股重挫黄金下跌深度分析",
            "2025年4月上旬对等关税冲击下美股重挫与黄金回调的阶段一连续热榜。",
            pushable=True,
        ),
        _app_content(
            "zh-tariff-02-astock",
            "zhihu",
            "4月A股反弹涨停潮复盘解读",
            "承接4月黄金下跌后A股反弹涨停潮的阶段二连续热榜。",
            pushable=True,
        ),
        _app_content(
            "zh-tariff-03-tariff84",
            "zhihu",
            "4月对等加征关税84%深层影响",
            "承接黄金下跌与A股涨停后对等加征关税84%的阶段三终篇热榜。",
            pushable=True,
        ),
        *(
            _app_content(
                cid,
                "zhihu",
                f"2025年4月关税与市场快讯{cid}",
                "2025年4月上旬突发关税博弈专题解读，三月中旬尚未发生。",
                pushable=True,
            )
            for cid in extra_apr_ids
        ),
        *(
            _app_content(
                cid,
                "zhihu",
                f"常青深度回答：大语言模型幻觉检测综述{cid}",
                "面向NLP科研人员的常青长回答，不依赖特定突发事件日期。",
                pushable=True,
            )
            for cid in evergreen_ids
        ),
    ]

    march_push_batches: list[list[str]] = []
    march_interact_seen: list[tuple[str, list[str]]] = []

    def _date_aware_filter(payload: dict[str, Any]) -> tuple[str, list[str], str]:
        assert payload["world_context"] == _UID25_WORLD_CONTEXT
        local_day = payload["local_date"]
        candidates = payload["candidates"]
        by_id = {item["content_id"]: item for item in candidates}
        is_april = local_day >= "2025-04-01"
        evergreen = [item["content_id"] for item in candidates if item["content_id"].startswith("zh-evergreen-")]
        if not is_april:
            if payload["channel"] == "app_push":
                march_push_batches.append([item["content_id"] for item in candidates])
                return ("push", [evergreen[0]], "三月跳过四月热榜放行常青回答。") if evergreen else (
                    "empty", [], "三月首批全为四月错时热榜，淘汰触发重抽。",
                )
            march_interact_seen.append((local_day, [item["content_id"] for item in candidates]))
            return ("single", [evergreen[0]], "三月主动打开淘汰四月关税热榜改放常青回答。") if evergreen else (
                "empty", [], "三月本批全为四月错时热榜，重抽下一批常青回答。",
            )
        # 四月上旬按历史消费轮数与近期记忆严格顺次放行：黄金下跌 -> A股涨停 -> 加征关税84%。
        recent = payload["recent_memory"]
        gold = by_id.get("zh-tariff-01-gold")
        astock = by_id.get("zh-tariff-02-astock")
        tariff84 = by_id.get("zh-tariff-03-tariff84")
        if gold is not None and gold["completed_rounds"] == 0:
            return "single", ["zh-tariff-01-gold"], "四月上旬首条放行黄金下跌热榜。"
        if (
            astock is not None and astock["completed_rounds"] == 0
            and gold is not None and gold["completed_rounds"] >= 1
            and any("黄金下跌" in line for line in recent)
        ):
            return "single", ["zh-tariff-02-astock"], "已完成黄金下跌热榜，顺次放行A股涨停热榜。"
        if (
            tariff84 is not None and tariff84["completed_rounds"] == 0
            and astock is not None and astock["completed_rounds"] >= 1
            and any("涨停" in line for line in recent)
        ):
            return "single", ["zh-tariff-03-tariff84"], "已完成前两条热榜，顺次放行加征关税84%热榜。"
        return ("single", [evergreen[0]], "四月常青兜底。") if evergreen else ("empty", [], "暂无顺次条目。")

    # 阶段 A：三月中旬（2025-03-18），推送与主动打开均真实重抽淘汰三条四月关税热榜，且数字人完全不可见 world_context。
    march_env = _build_uid25_env(
        tmp_path / "env-d3-mar",
        zhihu_items,
        start_iso="2025-03-18T07:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
        seed=seed,
    )
    mar_action = _ScriptedClient([_tool_reply([("tc-slp", MAIN_TOOL, sleep(65))])])
    mar_filter = StubContentFilterClient(selector=_date_aware_filter)
    mar_host, _, mar_plan, _ = _launch_uid25_host(
        tmp_path, march_env, mar_action, mar_filter, run_name="d3-mar",
    )
    try:
        drive(mar_host.step())
        sleep_id = next(iter(mar_host.engine.context.state.activities))
        while mar_host.engine.context.state.activities[sleep_id].status == ActivityStatus.ACTIVE:
            drive(mar_host.step())
        sleep_name = mar_host.engine.context.state.activities[sleep_id].name

        mar_action._script = [
            _conclude_reply("tc-c-m", sleep_name, "醒来。"),
            _tool_reply([("tc-zh-m", SIDE_TOOL, use_app("知乎", detail="看4月黄金下跌A股涨停加征关税84%热榜"))]),
        ]
        drive(mar_host.step())

        assert len(march_push_batches) == 2
        assert set(tariff_seq) <= set(march_push_batches[0])
        assert not any(cid.startswith("zh-evergreen-") for cid in march_push_batches[0])
        push_evts = [
            ev for ev in mar_host.engine.context.store.iter_events(mar_host.engine.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1 and push_evts[0].data["content_id"].startswith("zh-evergreen-")
        assert march_interact_seen
        assert all(day == "2025-03-18" for day, _ in march_interact_seen)
        recalled_in_mar_interact = {cid for _, batch in march_interact_seen for cid in batch}
        assert set(tariff_seq) <= recalled_in_mar_interact
        mar_zh_acts = [
            act for act in mar_host.engine.context.state.activities.values()
            if act.data.get("app_id") == "zhihu"
        ]
        assert len(mar_zh_acts) == 1
        assert mar_zh_acts[0].status == ActivityStatus.COMPLETED
        assert mar_zh_acts[0].data["played"][0]["content_id"].startswith("zh-evergreen-")
        for cid in tariff_seq:
            assert cid not in mar_host.engine.context.state.agents[_UID25_AGENT_ID].content_progress
        for req in (*mar_action.calls, *mar_plan.calls):
            assert _UID25_WORLD_CONTEXT not in json.dumps(req, ensure_ascii=False)
    finally:
        drive(mar_host.close())

    # 阶段 B：四月上旬（2025-04-09），三次打开知乎并逐次收尾提交记忆 -> 严格按 黄金下跌 -> A股涨停 -> 加征关税84% 顺序放行。
    april_env = _build_uid25_env(
        tmp_path / "env-d3-apr",
        zhihu_items,
        start_iso="2025-04-09T08:00:00+08:00",
        stop_iso="2025-04-09T12:00:00+08:00",
        seed=seed,
    )
    apr_action = _ScriptedClient([
        _tool_reply([("tc-zh-a1", SIDE_TOOL, use_app("知乎", detail="看4月黄金下跌A股涨停加征关税84%连续热榜"))]),
    ])
    apr_filter = StubContentFilterClient(selector=_date_aware_filter)
    apr_host, _, _, _ = _launch_uid25_host(
        tmp_path, april_env, apr_action, apr_filter, run_name="d3-apr",
    )
    try:
        played_order: list[str] = []
        conclude_notes = (
            ("已看黄金下跌热榜。", "读完4月美股重挫黄金下跌深度分析。"),
            ("已看A股涨停热榜。", "读完4月A股反弹涨停潮复盘解读。"),
            ("已看加征关税84%热榜。", "读完4月对等加征关税84%深层影响。"),
        )
        for step_idx, (summary, mem_text) in enumerate(conclude_notes):
            drive(apr_host.step())
            zh_acts = sorted(
                (act for act in apr_host.engine.context.state.activities.values() if act.data.get("app_id") == "zhihu"),
                key=lambda item: item.started_at,
            )
            latest = zh_acts[-1]
            assert latest.status == ActivityStatus.COMPLETED
            played_order.append(latest.data["played"][0]["content_id"])
            # 独立唤醒提交收尾并短休退出，使已提交记忆立即通过 published_today 进入下一轮 content_filter。
            apr_action._script = [
                _conclude_reply(f"tc-c-a{step_idx + 1}", latest.name, summary, mem_text),
                _tool_reply([(f"tc-rest-a{step_idx + 1}", MAIN_TOOL, do_at("紫荆公寓宿舍", "宿舍休息"))]),
            ]
            drive(apr_host.step())
            rest_acts = sorted(
                (
                    act for act in apr_host.engine.context.state.activities.values()
                    if act.data.get("content_id") == "loc-dorm-rest"
                ),
                key=lambda item: item.started_at,
            )
            latest_rest = rest_acts[-1]
            if step_idx + 1 < len(conclude_notes):
                apr_action._script = [
                    _conclude_reply(f"tc-c-rest-a{step_idx + 1}", latest_rest.name, "休息结束。"),
                    _tool_reply([(
                        f"tc-zh-a{step_idx + 2}",
                        SIDE_TOOL,
                        use_app("知乎", detail="看4月黄金下跌A股涨停加征关税84%连续热榜"),
                    )]),
                ]
        assert played_order == list(tariff_seq)
    finally:
        drive(apr_host.close())


def test_defect_4_first_morning_push_taxi_pickup_reroll_and_silent_empty(tmp_path: Path) -> None:
    """@brief 故障四：首晨 08:00 严禁推送主动查询打车点；独立验证真实语义 Reroll 放行常青推荐与全空静默不推+quality v14。"""
    pickup_main = _app_content(
        "amap-southeast",
        "amap",
        "查询清华大学东南门打车上下客点",
        "用户主动打开地图搜索清华大学东南门打车上车点与停车位。",
        pushable=True,
    )
    seed_a, extra_pickup_ids, evergreen_ids = _pick_reroll_partition(
        "push-25-2025-03-18T08", "amap", ("amap-southeast",), "amap-pickup", "amap-evergreen",
    )
    # 分支 A：首批 12 条均为主动打车查询（含 amap-southeast），次批为常青公园推荐；过滤完全按语义判定，不分支 batch_index。
    branch_a_items = [
        pickup_main,
        *(
            _app_content(
                cid, "amap",
                f"主动查询校门打车上车点{cid}", "用户主动检索临时打车上下客点。", pushable=True,
            )
            for cid in extra_pickup_ids
        ),
        *(
            _app_content(
                cid, "amap",
                f"北京春季赏花公园常青推荐{cid}", "平台推荐的春季城区公园周末出行指南。", pushable=True,
            )
            for cid in evergreen_ids
        ),
    ]
    env_a = _build_uid25_env(
        tmp_path / "env-d4-a",
        branch_a_items,
        start_iso="2025-03-18T07:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
        seed=seed_a,
    )
    seen_batches_a: list[list[str]] = []

    def _filter_a(payload: dict[str, Any]) -> tuple[str, list[str], str]:
        cids = [item["content_id"] for item in payload["candidates"]]
        seen_batches_a.append(cids)
        evergreen = [cid for cid in cids if cid.startswith("amap-evergreen-")]
        if not evergreen:
            return "empty", [], "本批全为主动打车点查询，淘汰并触发重抽。"
        return "push", [evergreen[0]], "放行常青出行推荐。"

    host_a, _, _, _ = _launch_uid25_host(
        tmp_path,
        env_a,
        _ScriptedClient([_tool_reply([("tc-s-a", MAIN_TOOL, sleep(70))])]),
        StubContentFilterClient(selector=_filter_a),
        run_name="d4-a",
    )
    try:
        push_epoch = int(datetime.fromisoformat("2025-03-18T08:00:00+08:00").timestamp())
        while host_a.engine.context.state.current_time < push_epoch:
            drive(host_a.step())
        assert len(seen_batches_a) == 2
        assert "amap-southeast" in seen_batches_a[0]
        assert not any(cid.startswith("amap-evergreen-") for cid in seen_batches_a[0])
        push_evts_a = [
            ev for ev in host_a.engine.context.store.iter_events(host_a.engine.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts_a) == 1
        assert push_evts_a[0].data["content_id"] != "amap-southeast"
        assert push_evts_a[0].data["content_id"].startswith("amap-evergreen-")
    finally:
        drive(host_a.close())

    # 分支 B：全目录仅含主动查询条目 amap-southeast，过滤全空 -> 静默不推 + quality.json v14 归入 content_filter。
    env_b = _build_uid25_env(
        tmp_path / "env-d4-b",
        [pickup_main],
        start_iso="2025-03-18T07:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
    )
    host_b, _, _, _ = _launch_uid25_host(
        tmp_path,
        env_b,
        _ScriptedClient([_tool_reply([("tc-s-b", MAIN_TOOL, sleep(70))])]),
        StubContentFilterClient(selector=lambda _p: ("empty", [], "主动查打车点严禁推送。")),
        run_name="d4-b",
    )
    try:
        push_epoch = int(datetime.fromisoformat("2025-03-18T08:00:00+08:00").timestamp())
        while host_b.engine.context.state.current_time < push_epoch:
            drive(host_b.step())
        store_b = host_b.engine.context.store
        all_evts = list(store_b.iter_events(store_b.last_event_seq))
        push_evts_b = [
            ev for ev in all_evts if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts_b) == 1
        assert push_evts_b[0].data["pushed"] is False
        assert "app_push" not in host_b.engine.context.state.agents[_UID25_AGENT_ID].pending_wake_reasons

        cf_reqs = [
            ev for ev in all_evts
            if ev.event_type == "model_request" and ev.data.get("purpose") == CONTENT_FILTER_PURPOSE
        ]
        assert len(cf_reqs) == 1 and cf_reqs[0].wakeup_id is None

        export_dir = tmp_path / "export-d4-b"
        export_run(store_b, store_b.last_event_seq, export_dir)
        quality = json.loads((export_dir / "quality.json").read_text(encoding="utf-8"))
        assert quality["schema_version"] == 14
        by_class = {row["call_class"]: row for row in quality["model_usage"]["by_call_class"]}
        assert by_class["content_filter"]["request_events"] == 1
        assert by_class["content_filter"]["provider_responses"] == 1
    finally:
        drive(host_b.close())


def test_defect_5_feishu_single_intent_no_autoplay_vs_bilibili_browse_queue(tmp_path: Path) -> None:
    """@brief 故障五：飞书携带 detail 词面置顶当周日历并单条即停；休闲刷 B 站走三连顺播队列且中途零过滤调用。"""
    app_contents = [
        _app_content(
            "fs-week-cal",
            "feishu",
            "本周飞书日历：THUIR实验室组会与毕设汇报",
            "查看本周飞书日历排期与组会会议室信息。",
            pushable=True,
        ),
        *(
            _app_content(
                f"fs-future-{idx:02d}",
                "feishu",
                f"四月清明与月末未来日程第{idx:02d}项",
                f"尚未到来的四月日程安排第{idx:02d}条。",
                pushable=True,
            )
            for idx in range(1, 6)
        ),
        *(
            _app_content(
                f"bili-kpl-{idx:02d}",
                "bilibili",
                f"KPL春季赛二路解说精选第{idx:02d}期",
                f"KPL战队团战复盘与粤语解说第{idx:02d}期。",
                pushable=True,
            )
            for idx in range(1, 5)
        ),
    ]
    env_root = _build_uid25_env(
        tmp_path / "env-d5",
        app_contents,
        start_iso="2025-03-18T08:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
    )

    feishu_top_ids: list[str] = []

    def _filter_d5(payload: dict[str, Any]) -> tuple[str, list[str], str]:
        cids = [item["content_id"] for item in payload["candidates"]]
        if payload["app_name"] == "飞书":
            feishu_top_ids.append(cids[0])
            return "single", ["fs-week-cal"], "仅查本周飞书日历，淘汰未来日程，单条即停。"
        if payload["app_name"] == "哔哩哔哩":
            return "browse", ["bili-kpl-01", "bili-kpl-02", "bili-kpl-03"], "休闲刷B站放行三连短队列。"
        return "empty", [], "其他应用暂不放行。"

    action_client = _ScriptedClient([
        _tool_reply([("tc-fs", SIDE_TOOL, use_app("飞书", detail="查看本周飞书日历"))]),
    ])
    filter_client = StubContentFilterClient(selector=_filter_d5)
    host, _, _, _ = _launch_uid25_host(tmp_path, env_root, action_client, filter_client, run_name="d5")
    try:
        # 1. 主动查飞书：词面提升将 fs-week-cal 置顶，单条放完即停，绝不连播未来日程。
        drive(host.step())
        assert feishu_top_ids == ["fs-week-cal"]
        fs_act = next(iter(host.engine.context.state.activities.values()))
        assert fs_act.autoplay_enabled is False
        assert fs_act.approved_queue == ()
        assert fs_act.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in fs_act.data["played"]] == ["fs-week-cal"]
        assert len(filter_client.calls) == 1

        # 2. 收尾飞书后以 detail=None 休闲刷 B 站：返回 3 条队列并零额外过滤调用顺播完成。
        action_client._script = [
            _conclude_reply("tc-c-fs", fs_act.name, "看完本周飞书日历。"),
            _tool_reply([("tc-bili", SIDE_TOOL, use_app("哔哩哔哩", detail=None))]),
        ]
        drive(host.step())
        bili_act = next(
            act for act in host.engine.context.state.activities.values() if act.data.get("app_id") == "bilibili"
        )
        while host.engine.context.state.activities[bili_act.activity_id].status == ActivityStatus.ACTIVE:
            drive(host.step())

        done_bili = host.engine.context.state.activities[bili_act.activity_id]
        assert done_bili.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in done_bili.data["played"]] == [
            "bili-kpl-01", "bili-kpl-02", "bili-kpl-03",
        ]
        # 飞书 1 次 + B站 1 次，三连顺播全程零额外 content_filter 调用。
        assert len(filter_client.calls) == 2
    finally:
        drive(host.close())


def test_defect_6_allergy_loratadine_before_campus_hospital_guide_causal_order(tmp_path: Path) -> None:
    """@brief 故障六：查药前推送与打开均拦截校医院挂号指南并保真前序动作与日会话；查药收尾入库后经 published_today 放行。"""
    app_contents = [
        _app_content(
            "wx-hospital-guide",
            "wechat",
            "清华大学校医院过敏科挂号指南",
            "春季过敏性鼻塞查药后如需进一步就诊的校医院挂号预约流程。",
            pushable=True,
        ),
        _app_content(
            "xhs-loratadine",
            "xiaohongshu",
            "春季花粉过敏氯雷他定用药攻略",
            "介绍春季花粉季过敏性鼻塞服用氯雷他定的适应症与注意事项。",
            pushable=False,
        ),
    ]
    env_root = _build_uid25_env(
        tmp_path / "env-d6",
        app_contents,
        start_iso="2025-03-18T07:00:00+08:00",
        stop_iso="2025-03-18T12:00:00+08:00",
    )

    wechat_push_memories: list[list[str]] = []
    wechat_interact_memories: list[list[str]] = []

    def _causal_filter(payload: dict[str, Any]) -> tuple[str, list[str], str]:
        if payload["app_name"] == "小红书":
            return "single", ["xhs-loratadine"], "放行春季过敏查药攻略。"
        if payload["app_name"] == "微信":
            mem = list(payload["recent_memory"])
            if payload["channel"] == "app_push":
                wechat_push_memories.append(mem)
                if any("氯雷他定" in line for line in mem):
                    return "push", ["wx-hospital-guide"], "已有查药记忆，可推送校医院挂号指南。"
                return "empty", [], "查药前严禁主动推送校医院挂号指南。"
            wechat_interact_memories.append(mem)
            if any("氯雷他定" in line for line in mem):
                return "single", ["wx-hospital-guide"], "已有氯雷他定查药记忆，放行校医院挂号指南。"
            return "empty", [], "尚未产生鼻塞查药前置经历，拦截校医院挂号指南。"
        return "empty", [], "无关应用。"

    revise_args = {
        "goals": [{
            "intent_kind": "休息",
            "goal": "春季花粉季注意查药防护",
            "remind_time": None,
            "around_time": None,
        }],
    }
    action_client = _ScriptedClient([
        _tool_reply([("tc-slp-d6", MAIN_TOOL, sleep(65))]),
    ])
    filter_client = StubContentFilterClient(selector=_causal_filter)
    host, _, _, _ = _launch_uid25_host(tmp_path, env_root, action_client, filter_client, run_name="d6")
    try:
        # 步进 0：跨过 08:00 app_push 边界，验证查药前推送通道同样拦截 wx-hospital-guide（静默不推）。
        push_epoch = int(datetime.fromisoformat("2025-03-18T08:00:00+08:00").timestamp())
        while host.engine.context.state.current_time < push_epoch:
            drive(host.step())
        assert len(wechat_push_memories) == 1
        assert not any("氯雷他定" in line for line in wechat_push_memories[0])
        push_evts = [
            ev for ev in host.engine.context.store.iter_events(host.engine.context.store.last_event_seq)
            if ev.event_type == "environment_event" and ev.data.get("kind") == "app_push"
        ]
        assert len(push_evts) == 1 and push_evts[0].data["pushed"] is False

        # 等睡眠结束于 08:05 醒来。
        sleep_id = next(iter(host.engine.context.state.activities))
        while host.engine.context.state.activities[sleep_id].status == ActivityStatus.ACTIVE:
            drive(host.step())
        sleep_name = host.engine.context.state.activities[sleep_id].name

        # 步进 1：收尾睡眠 + 修订目标 + 打开微信看校医院指南 -> 过滤空结果，保留前序控制动作与 day_session 并同秒重入。
        action_client._script = [
            _conclude_reply("tc-c-slp-d6", sleep_name, "晨间补觉结束。"),
            _tool_reply([("tc-rev", "revise_day_plan", revise_args)]),
            _tool_reply([("tc-wx-early", SIDE_TOOL, use_app("微信", detail="看校医院挂号指南"))]),
        ]
        wake_epoch = host.engine.context.state.current_time
        drive(host.step())
        agent = host.engine.context.state.agents[_UID25_AGENT_ID]
        assert host.engine.context.state.current_time == wake_epoch
        assert agent.day_plan is not None
        assert [g.goal for g in agent.day_plan.goals] == ["春季花粉季注意查药防护"]
        assert agent.day_session is not None
        assert "rejection_feedback" in agent.pending_wake_reasons
        assert len(wechat_interact_memories) == 1
        assert not any("氯雷他定" in line for line in wechat_interact_memories[0])

        # 步进 2：同秒收到 role=tool 的 ok=False 拒绝，转去小红书消费 xhs-loratadine 并推进 120s 完成。
        calls_before_resume = len(action_client.calls)
        action_client._script = [
            _tool_reply([("tc-xhs", SIDE_TOOL, use_app("小红书", detail="查春季过敏氯雷他定适应症"))]),
        ]
        drive(host.step())
        reject_tools = [msg for msg in action_client.calls[calls_before_resume]["messages"] if msg.get("role") == "tool"]
        reject_payload = json.loads(reject_tools[-1]["content"])
        assert reject_payload["ok"] is False
        assert (
            "No content in 微信 currently matches this specific detail; "
            "other content in 微信 remains available."
        ) in reject_payload["result"]["message"]
        assert reject_payload["result"]["details"]["next_step"] == (
            "Browse 微信 with detail=null, try a broader topic, or choose another action."
        )

        xhs_act = next(
            act for act in host.engine.context.state.activities.values() if act.data.get("app_id") == "xiaohongshu"
        )
        assert xhs_act.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in xhs_act.data["played"]] == ["xhs-loratadine"]

        # 验证 build_recent_memory 在 conclude_activity 之前已能实时投影已完成内容进度。
        live_recent = build_recent_memory(host.engine.context, _UID25_AGENT_ID, host.engine.context.state.current_time)
        assert any("[已完成内容] 春季花粉过敏氯雷他定用药攻略" in line for line in live_recent)

        # 步进 3：先在独立唤醒提交 conclude_activity（并短休退出）写入 published_today 已提交记忆。
        action_client._script = [
            _conclude_reply(
                "tc-c-xhs", xhs_act.name,
                "查完了春季花粉过敏氯雷他定适应症。",
                "春季过敏性鼻塞先查氯雷他定用药攻略，必要时去校医院挂号。",
            ),
            _tool_reply([("tc-rest-d6", MAIN_TOOL, do_at("紫荆公寓宿舍", "宿舍休息"))]),
        ]
        drive(host.step())
        rest_d6 = next(
            act for act in host.engine.context.state.activities.values()
            if act.data.get("content_id") == "loc-dorm-rest"
        )

        # 步进 4：随后唤醒收尾短休并再次打开微信 -> 核验 published_today 中的收尾摘要与反思真实进入 wechat_interact_memories[1]。
        action_client._script = [
            _conclude_reply("tc-c-rest-d6", rest_d6.name, "休息片刻结束。"),
            _tool_reply([("tc-wx-after", SIDE_TOOL, use_app("微信", detail="看校医院挂号指南"))]),
        ]
        drive(host.step())
        assert len(wechat_interact_memories) == 2
        assert any(
            "查完了春季花粉过敏氯雷他定适应症" in line
            and "春季过敏性鼻塞先查氯雷他定用药攻略" in line
            for line in wechat_interact_memories[1]
        )
        wx_act = next(
            act for act in host.engine.context.state.activities.values() if act.data.get("app_id") == "wechat"
        )
        assert wx_act.status == ActivityStatus.COMPLETED
        assert [row["content_id"] for row in wx_act.data["played"]] == ["wx-hospital-guide"]
        assert wx_act.started_at >= xhs_act.ended_at
    finally:
        drive(host.close())
