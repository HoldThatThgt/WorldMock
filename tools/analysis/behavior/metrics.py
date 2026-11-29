"""@brief 从冻结足迹事件确定性计算人物行为指标与协议门禁。

输入为足迹事件 dict 列表（Event.model_dump(mode="json") 形态，事件类型为冻结枚举）。
指标按事件顶层 code_sha256 分组输出，供写入 quality.json；全部计算确定性，
同一输入两次计算逐字节相等。协议门禁在证据缺失时按不通过处理（fail-closed）。

当前事件合同已提供共同身体结算的 decision_offered / wake_reasons、主观记忆快照及
实际活动与内容消费的区间。认证输入若缺少这些指标所需证据，报告以未知值和 notes
明示，相关协议门禁按不通过处理；不得把缺证据解释成零次事件。
观察重复门禁按（人物，模拟秒）的续接链计：同一秒内的续接复用链首 user 合法。事件顶层 code_sha256 缺失时
归入 code_sha256_unreported 组并注明，不猜测代码身份。
工作负荷 workload 与作息偏离 routine_deviation 需要事件之外的输入（一个可选的打包对象，见 workload_metrics），
没有它时两项为 null 并写说明；它们只报告，报告结构标识不变（docs/design/07-evaluation.md）。
两项回顾报告 memory_digest_repetition 与 memory_digest_identity_residue 只读事件，只报告，报告结构标识不变。
"""

from __future__ import annotations

from worldmock.state.model.exchange import request_tool_names
from worldmock.foundation.time.intervals import valid_interval, body_settlements
from worldmock.recording_engine.projections.commerce.purchases import project_purchase_facts
from worldmock.recording_engine.projections.presentation.timeline_labels import local_day_bounds, window_days
from worldmock.state.interaction.actions import START_TOOLS
from worldmock.state.model.memory import MEMORY_DIGEST_KEYS, MEMORY_DIGEST_KIND, valid_subjective_snapshot
import math
import statistics
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from worldmock.recording_engine.reports.goal_metrics import day_plan_metrics
from worldmock.resource_engine.catalog.models import Location
from worldmock.recording_engine.projections.activities.app_usage import validate_activity_prefix
from worldmock.foundation.errors import IntegrityError
from tools.analysis.errors import EvaluationError
from tools.analysis.behavior.workday import WorkdayInputs, workday_reports

#: 回顾正文里不该出现的示例身份标记（一套外部提示样例里的示例人物与示例编号），命中即在 memory_digest_identity_residue 报告。
MEMORY_IDENTITY_MARKERS = (
    "marketing analyst", "28-year-old female", "aoi 500038964", "aoi 500021584",
)

#: code_sha256 缺失时的分组键。
UNREPORTED_CODE_KEY = "code_sha256_unreported"

#: 各协议门禁缺失证据时的统一说明前缀。
_NOT_PROVIDED = "未提供"

#: 行动请求才开放的世界请求工具（start_main_activity）；带工具而没有它的请求（就寝反思）不是人物决策请求。
_ACTION_TOOL = START_TOOLS[0]

#: 实际时长不少于这么多秒的睡眠算作就寝，更短的算小睡。
BEDTIME_MIN_SECONDS = 10800
#: 就寝时刻的中位数以这个本地分钟（06:00）为一天的起点。
BEDTIME_DAY_START_MINUTES = 360
#: 一天的分钟数。
_DAY_MINUTES = 1440
#: 有睡眠但没有就寝睡眠时的说明。
_NO_BEDTIME_NOTE = "没有睡满 180 分钟的睡眠，就寝与起床时刻无法计算"


def behavior_metrics_report(
    events: list[dict[str, Any]],
    *,
    timezone: str = "Asia/Shanghai",
    locations: Mapping[str, Location] | None = None,
    workday: WorkdayInputs | None = None,
) -> dict[str, Any]:
    """@brief 计算全部行为指标，按事件携带的 code_sha256 分组返回报告。

    :param events: 冻结足迹事件 dict 列表（可跨多次运行）。
    :param timezone: 模拟时间的本地时区（默认与全部冻结场景一致的 Asia/Shanghai）。
    :param locations: 地点身份到当前目录地点对象的映射；提供才计算早到分钟。
    :param workday: 工作负荷与作息偏离的打包输入（workload_metrics.workday_inputs）；提供才计算这两项。
    :returns: {code_sha256: {schema_version, gates, reports, notes}} 的报告字典。
    """
    try:
        validate_activity_prefix(events)
    except IntegrityError as exc:
        raise EvaluationError("invalid_input", str(exc)) from exc
    groups: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        groups.setdefault(str(event.get("code_sha256") or UNREPORTED_CODE_KEY), []).append(event)
    reports: dict[str, Any] = {}
    goal_reports = day_plan_metrics(events, timezone)
    for code, group_events in sorted(groups.items()):
        reports[code] = _group_report(group_events, timezone, locations, workday)
        reports[code]["reports"].update({key: value for key, value in goal_reports[code].items() if key != "gates"})
        reports[code]["gates"].update(goal_reports[code]["gates"])
        if code == UNREPORTED_CODE_KEY:
            reports[code]["notes"].append("事件未携带 code_sha256，归入未上报组")
    return reports


def _group_report(
    events: list[dict[str, Any]],
    timezone: str,
    locations: Mapping[str, Location] | None,
    workday: WorkdayInputs | None,
) -> dict[str, Any]:
    """@brief 汇总单个代码组内的协议门禁、报告项与口径说明；工作负荷与作息偏离按打包输入算一次，按真实观察事实计算。"""
    notes: list[str] = []
    gates = {
        "observation_repetition": _observation_gate(events, notes),
        "silent_boundary_ratio": _silent_boundary_gate(events, notes),
        "memory_repetition_ratio": _memory_repetition_gate(events, notes),
    }
    token_median = _decision_token_median(events, notes)
    early = _early_minutes(events, timezone, locations, notes)
    workload = workday_reports(events, timezone, workday)
    notes.extend(workload["notes"])
    reports = {
        "decision_prompt_token_median": token_median,
        "cache_hit_summary": _cache_hit_summary(events),
        "day_session_compaction": _compaction_summary(events),
        "wake_reason_distribution": _wake_reason_distribution(events, notes),
        "content_contact_minutes": _content_contact_minutes(events),
        "person_elapsed_minutes": _person_elapsed_minutes(events, notes),
        "early_arrival_minutes": early,
        "sleep_schedule": _sleep_schedule(events, timezone, notes),
        "meal_diversity": _meal_diversity(events),
        "workload": workload["workload"],
        "routine_deviation": workload["routine_deviation"],
        "memory_digest_repetition": digest_repetition(events),
        "memory_digest_identity_residue": digest_identity_residue(events),
    }
    return {"schema_version": "behavior-metrics-4", "gates": gates, "reports": reports, "notes": notes}


def _gate(value: Any, comparison: str, threshold: Any, note: str | None = None) -> dict[str, Any]:
    """@brief 形成带阈值与判定结论的门禁条目；证据缺失时不通过。"""
    entry: dict[str, Any] = {"value": value, "comparison": comparison, "threshold": threshold}
    if value is None:
        entry["pass"] = False
        entry["note"] = note or _NOT_PROVIDED
        return entry
    entry["pass"] = bool({"==": value == threshold, ">=": value >= threshold,
                          "<=": value <= threshold}[comparison])
    if note:
        entry["note"] = note
    return entry


def _decision_model_requests(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 取人物行动唤醒的模型请求事件：排除任一带 purpose 的请求（search_session、assistant_session、工作验收、
    零点计划 plan_day、日月年回顾 memory_digest）；带工具的请求只在工具中有 start_main_activity 时计入，所以只带
    submit_reflection 的就寝反思及其校验重试不计，不带工具的记忆巩固照计（docs/design/07-evaluation.md）。"""
    selected = []
    for event in events:
        data = event.get("data", {})
        if event.get("event_type") != "model_request" or data.get("phase") != "request":
            continue
        names = request_tool_names(data.get("request"))
        if not data.get("purpose") and (not names or _ACTION_TOOL in names):
            selected.append(event)
    return selected


def _content_text(message: Mapping[str, Any]) -> str | None:
    """@brief 提取单条对话消息的文本正文（字符串或内容块列表两种形态）。"""
    content = message.get("content")
    if isinstance(content, str):
        return content or None
    if isinstance(content, list):
        parts = [block.get("text", "") for block in content
                 if isinstance(block, Mapping) and block.get("type") == "text"]
        return "".join(parts) or None
    return None


def _message_text(message: Mapping[str, Any]) -> str | None:
    """@brief 提取单条 user 提示消息的文本（字符串或内容块列表两种形态）。"""
    return _content_text(message) if message.get("role") == "user" else None


def _wakeup_observation_signature(messages: list[Any]) -> tuple[str, Any] | None:
    """@brief 提取日会话唤醒首次入模的观察签名：user 结尾取 user 正文，tool 结尾取末尾连续 tool 差量。"""
    if not messages or not isinstance(messages[-1], Mapping):
        return None
    last_role = messages[-1].get("role")
    if last_role == "user":
        text = _message_text(messages[-1])
        return ("user", text) if text is not None else None
    if last_role != "tool":
        return None
    trailing: list[str] = []
    for message in reversed(messages):
        if not isinstance(message, Mapping) or message.get("role") != "tool":
            break
        trailing.append(_content_text(message) or "")
    trailing.reverse()
    return ("tool", tuple(trailing))


def _observation_gate(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 按（人物，唤醒标识）首条请求检测观察重复，并禁止同一决策请求出现多条 user 消息。"""
    chains: dict[tuple[str, Any], set[tuple[Any, Any]]] = {}
    seen_wakeups: set[tuple[Any, Any]] = set()
    user_messages, multi_user_requests = 0, 0
    for event in _decision_model_requests(events):
        messages = event.get("data", {}).get("request", {}).get("messages", [])
        if not isinstance(messages, list):
            continue
        user_count = sum(1 for msg in messages if isinstance(msg, Mapping) and msg.get("role") == "user")
        user_messages += sum(1 for msg in messages if isinstance(msg, Mapping) and _message_text(msg) is not None)
        if user_count > 1:
            multi_user_requests += 1
        wakeup_key = (event.get("agent_id"), event.get("wakeup_id"))
        if wakeup_key in seen_wakeups:
            continue
        seen_wakeups.add(wakeup_key)
        signature = _wakeup_observation_signature(messages)
        if signature is not None:
            chains.setdefault(signature, set()).add(wakeup_key)
    if multi_user_requests:
        notes.append(f"{multi_user_requests} 条决策 model_request 包含多条 user 消息")
        entry = _gate(max(len(keys) for keys in chains.values()) if chains else None,
                      "==", 1, note="决策请求存在多条 user 消息")
        entry["pass"] = False
        entry["multi_user_request_count"] = multi_user_requests
        entry["duplicated_observation_count"] = sum(1 for keys in chains.values() if len(keys) > 1)
        entry["user_message_count"] = user_messages
        return entry
    if not chains:
        notes.append("决策 model_request 无 user 消息，观察重复率无法计算")
        return _gate(None, "==", 1)
    counts = [len(keys) for keys in chains.values()]
    entry = _gate(max(counts), "==", 1)
    entry["duplicated_observation_count"] = sum(1 for count in counts if count > 1)
    entry["user_message_count"] = user_messages
    return entry


def _activity_progress_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 取携带活动快照与结算区间的 activity_progress 事件。"""
    return [event for event in events if event.get("event_type") == "activity_progress"]





def _snapshot(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """@brief 取事件 data 内的活动权威快照；缺失按空快照处理。"""
    activity = event.get("data", {}).get("activity")
    return activity if isinstance(activity, Mapping) else {}


def _silent_boundary_gate(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 计算清醒活动结算边界中未提供决策（decision_offered=false）的占比。"""
    sleep_ids = {event.get("activity_id") for event in _activity_progress_events(events)
                 if _snapshot(event).get("kind") == "sleep"}
    waking = [event for event in body_settlements(events)
              if not event.get("data", {}).get("activity_ids")
              or any(identity not in sleep_ids for identity in event["data"]["activity_ids"])]
    known = [event for event in waking if "decision_offered" in event.get("data", {})]
    if not known:
        notes.append("body_settlement.data.decision_offered 未提供，静默边界占比无法计算")
        return _gate(None, ">=", 0.5)
    silent = sum(1 for event in known if event["data"]["decision_offered"] is False)
    missing = len(waking) - len(known)
    entry = _gate(silent / len(known), ">=", 0.5)
    entry["silent_boundaries"] = silent
    entry["known_boundaries"] = len(known)
    entry["boundaries_without_field"] = missing
    return entry


def _usage_prompt_tokens(payload: Mapping[str, Any]) -> int | float | None:
    """@brief 从事件 data 或其中 request/response 字典提取 prompt token 数。"""
    for holder in (payload, payload.get("request"), payload.get("response")):
        if not isinstance(holder, Mapping):
            continue
        usage = holder.get("usage")
        if isinstance(usage, Mapping):
            tokens = usage.get("prompt_tokens")
            if isinstance(tokens, (int, float)) and not isinstance(tokens, bool):
                return tokens
    return None


def _decision_token_median(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 按调用配对提取决策 prompt token 并取中位数（报告项，目标 15000 仅作对照）。"""
    paired: dict[str, int | float] = {}
    for event in events:
        data = event.get("data", {})
        if event.get("event_type") == "model_response" and data.get("phase") == "response":
            tokens = _usage_prompt_tokens(data)
            if tokens is not None:
                paired[str(data.get("call_id"))] = tokens
    tokens_list: list[int | float] = []
    for event in _decision_model_requests(events):
        tokens = _usage_prompt_tokens(event.get("data", {})) or paired.get(
            str(event.get("data", {}).get("call_id")))
        if tokens is not None:
            tokens_list.append(tokens)
    if not tokens_list:
        notes.append("model_request 无可用 prompt token，决策 token 中位数无法计算")
        return {"value": None, "target_reference": 15000, "sample_size": 0}
    return {"value": statistics.median(sorted(tokens_list)), "target_reference": 15000,
            "sample_size": len(tokens_list)}


def _is_nonneg_int(value: Any) -> bool:
    """@brief 排除 bool 后判断非负整数。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _cache_hit_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 汇总已落盘模型响应的缓存命中令牌、未命中令牌与整体命中率；全部缺失时返回 None。"""
    total_prompt, total_cached, total_uncached, matched = 0, 0, 0, 0
    for event in events:
        data = event.get("data")
        if event.get("event_type") != "model_response" or not isinstance(data, Mapping):
            continue
        response = data.get("response")
        usage = response.get("usage") if isinstance(response, Mapping) else None
        if not isinstance(usage, Mapping):
            continue
        prompt = usage.get("prompt_tokens")
        hit = usage.get("prompt_cache_hit_tokens")
        if not _is_nonneg_int(hit):
            details = usage.get("prompt_tokens_details")
            hit = details.get("cached_tokens") if isinstance(details, Mapping) else None
        if not _is_nonneg_int(prompt) or not _is_nonneg_int(hit):
            continue
        miss = usage.get("prompt_cache_miss_tokens")
        if not _is_nonneg_int(miss):
            miss = prompt - hit if prompt >= hit else None
        matched += 1
        total_prompt += prompt
        total_cached += hit
        if miss is not None:
            total_uncached += miss
    if not matched:
        return {"responses_with_cache_usage": 0, "input_tokens": None, "cached_input_tokens": None,
                "uncached_input_tokens": None, "cache_hit_ratio": None}
    ratio = round(total_cached / total_prompt, 6) if total_prompt > 0 else None
    return {"responses_with_cache_usage": matched, "input_tokens": total_prompt, "cached_input_tokens": total_cached,
            "uncached_input_tokens": total_uncached, "cache_hit_ratio": ratio}


def _compaction_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 统计事件流中日内上下文压缩事件（day_session_compacted）的次数与折叠组/令牌摘要。"""
    rows = [event["data"] for event in events if event.get("event_type") == "environment_event"
            and isinstance(event.get("data"), Mapping) and event["data"].get("kind") == "day_session_compacted"]
    if not rows:
        return {"compaction_count": 0, "total_folded_groups": 0,
                "total_before_tokens": None, "total_after_tokens": None}
    before = [row["before_tokens"] for row in rows if _is_nonneg_int(row.get("before_tokens"))]
    after = [row["after_tokens"] for row in rows if _is_nonneg_int(row.get("after_tokens"))]
    folded = sum(row["folded_groups"] for row in rows if _is_nonneg_int(row.get("folded_groups")))
    return {"compaction_count": len(rows), "total_folded_groups": folded,
            "total_before_tokens": sum(before) if before else None,
            "total_after_tokens": sum(after) if after else None}








#: 只做结束、暂停或修订的控制轮：单列计数，不计入自主或被动。




def _wake_reason_distribution(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 统计唤醒原因计数（报告项），分两份：边界取共同身体结算，决策轮取 decision_started。

    同刻轮次不写共同身体结算，其原因只在 decision_started.data.wake_reasons 中计数。
    """
    boundaries = body_settlements(events)
    counts, with_reasons = _reason_counts(boundaries)
    started = [event for event in events if event.get("event_type") == "decision_started"]
    started_counts, started_with_reasons = _reason_counts(started)
    if with_reasons == 0:
        notes.append("body_settlement.data.wake_reasons 未提供，唤醒原因分布为空")
    return {"counts": dict(sorted(counts.items())), "events_with_wake_reasons": with_reasons,
            "body_settlement_events": len(boundaries),
            "decision_started_counts": dict(sorted(started_counts.items())),
            "decision_started_events_with_wake_reasons": started_with_reasons}


def _reason_counts(events: list[dict[str, Any]]) -> tuple[Counter[str], int]:
    """@brief 汇总事件 data.wake_reasons 的成员计数，并数出以列表携带该字段的事件数。"""
    counts: Counter[str] = Counter()
    with_reasons = 0
    for event in events:
        reasons = event.get("data", {}).get("wake_reasons")
        if isinstance(reasons, list):
            with_reasons += 1
            counts.update(str(reason) for reason in reasons)
    return counts, with_reasons


def _interval_minutes(event: Mapping[str, Any]) -> float:
    """@brief 取单个结算区间的分钟数（interval_end - interval_start）。"""
    data = event.get("data", {})
    start, end = data.get("interval_start"), data.get("interval_end")
    if valid_interval(start, end):
        return (end - start) / 60.0
    return 0.0


def _early_minutes(
    events: list[dict[str, Any]], timezone: str,
    locations: Mapping[str, Location] | None, notes: list[str],
) -> dict[str, Any]:
    """@brief 统计真实到达早于开门的分钟，不累计等待。"""
    arrivals: dict[str, list[tuple[str, float]]] = {}
    for event in _activity_progress_events(events):
        kind = _snapshot(event).get("kind")
        agent = str(event.get("agent_id"))
        detail = _snapshot(event).get("data")
        arrived = isinstance(detail, dict) and isinstance(detail.get("arrival"), dict)
        if kind == "travel" and arrived and locations:
            destination = str(_snapshot(event).get("destination_id"))
            if destination in locations:
                arrivals.setdefault(destination, []).append((agent, _interval_end(event)))
    early: dict[str, Any] = {"value": None}
    if locations is not None:
        early = _early_arrival_summary(arrivals, locations, timezone)
    else:
        notes.append("locations 未提供，早到分钟无法计算")
    return early


def _content_contact_minutes(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 只计真实前进的媒体位置，不把等待算内容接触。"""
    per_agent: dict[str, float] = {}
    for event in _activity_progress_events(events):
        content = event.get("data", {}).get("content")
        if not isinstance(content, dict):
            continue
        before, after = content.get("position_before_seconds"), content.get("position_after_seconds")
        if isinstance(before, (int, float)) and isinstance(after, (int, float)) and after > before:
            agent = str(event.get("agent_id"))
            per_agent[agent] = per_agent.get(agent, 0.0) + _interval_minutes(event)
    return {"per_agent_minutes": dict(sorted(per_agent.items())),
            "total_minutes": round(sum(per_agent.values()), 6)}


def _person_elapsed_minutes(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 共同结算按人物取区间并集，保留活动家族的独立时间口径。"""
    by_agent: dict[str, list[tuple[float, float]]] = {}
    missing = 0
    for event in body_settlements(events):
        start, end = event.get("data", {}).get("interval_start"), event.get("data", {}).get("interval_end")
        if not valid_interval(start, end):
            missing += 1
            continue
        by_agent.setdefault(str(event.get("agent_id")), []).append((start, end))
    per_agent = {agent: round(_interval_union_seconds(intervals) / 60.0, 6)
                 for agent, intervals in sorted(by_agent.items())}
    if missing:
        notes.append(f"{missing} 条共同身体结算缺少有效区间，人物经过时长不完整")
    return {"per_agent_minutes": per_agent if missing == 0 else None,
            "known_per_agent_minutes": per_agent, "missing_interval_events": missing}


def _interval_union_seconds(intervals: list[tuple[float, float]]) -> float:
    """@brief 合并相交或接续的真实时间区间。"""
    total, previous_end = 0.0, 0.0
    for start, end in sorted(intervals):
        total += max(0.0, end - max(start, previous_end))
        previous_end = max(previous_end, end)
    return total


def _interval_end(event: Mapping[str, Any]) -> int | float:
    """@brief 已结束活动读取终局时刻，仍在进行的活动读取真实结算区间终点。"""
    snapshot_data = _snapshot(event)
    ended = snapshot_data.get("ended_at")
    if type(ended) is int:
        return ended
    end = event.get("data", {}).get("interval_end")
    if type(end) is not int:
        raise EvaluationError("invalid_input", "Activity progress requires an integer interval_end")
    return end


def _early_arrival_summary(
    arrivals: Mapping[str, list[tuple[str, float]]], locations: Mapping[str, Location],
    timezone: str,
) -> dict[str, Any]:
    """@brief 按本地日期的实际营业安排与例外计算早到分钟。"""
    zone = ZoneInfo(timezone)
    per_location: dict[str, float] = {}
    per_agent: dict[str, float] = {}
    for destination, samples in sorted(arrivals.items()):
        for agent, arrival in samples:
            local = datetime.fromtimestamp(arrival, zone)
            intervals = locations[destination].opening_intervals(local.date())
            opening = intervals[0][0] if intervals else None
            early = 0.0 if opening is None else max(0.0,
                (local.replace(hour=int(opening[:2]), minute=int(opening[3:]), second=0, microsecond=0)
                 - local).total_seconds() / 60.0)
            per_location[destination] = per_location.get(destination, 0.0) + early
            per_agent[agent] = per_agent.get(agent, 0.0) + early
    return {"value": round(sum(per_location.values()), 6),
            "per_location_minutes": {key: round(value, 6) for key, value in sorted(per_location.items())},
            "per_agent_minutes": {key: round(value, 6) for key, value in sorted(per_agent.items())}}


def _sleep_schedule(events: list[dict[str, Any]], timezone: str, notes: list[str]) -> dict[str, Any]:
    """@brief 由 sleep 活动区间报告每段睡眠及其分类：就寝睡眠进 summary，小睡进 naps，未结束的两边都不计。"""
    zone = ZoneInfo(timezone)
    sessions: dict[str, dict[str, Any]] = {}
    for event in _activity_progress_events(events):
        snapshot_data = _snapshot(event)
        if snapshot_data.get("kind") != "sleep":
            continue
        activity_id = str(event.get("activity_id"))
        record = sessions.setdefault(activity_id, {"agent_id": str(event.get("agent_id")),
                                                   "start": snapshot_data.get("started_at"),
                                                   "end": _interval_end(event), "completed": False})
        record["end"] = max(record["end"], _interval_end(event))
        record["completed"] = record["completed"] or snapshot_data.get("status") == "completed"
    valid = sorted((record for record in sessions.values()
                    if valid_interval(record["start"], record["end"])),
                   key=lambda item: (item["start"], item["agent_id"]))
    if not valid:
        notes.append("无有效 sleep 活动区间，就寝与起床时刻无法计算")
        return {"sessions": [], "summary": None, "naps": _nap_summary([])}
    for record in valid:
        record["category"] = _sleep_category(record)
    bedtimes = [record for record in valid if record["category"] == "bedtime"]
    if not bedtimes:
        notes.append(_NO_BEDTIME_NOTE)
    return {"sessions": _sleep_sessions(valid, zone), "summary": _sleep_summary(bedtimes, zone) if bedtimes else None,
            "naps": _nap_summary([record for record in valid if record["category"] == "nap"])}


def _sleep_category(record: Mapping[str, Any]) -> str:
    """@brief 一段睡眠的分类：没有任何进度快照是 completed 的为 unfinished；其余按实际时长（多睡的那段算在内）
    分成就寝 bedtime 与小睡 nap。"""
    if not record["completed"]:
        return "unfinished"
    return "bedtime" if record["end"] - record["start"] >= BEDTIME_MIN_SECONDS else "nap"


def _sleep_sessions(valid: list[dict[str, Any]], zone: ZoneInfo) -> list[dict[str, Any]]:
    """@brief 将每个 sleep 区间投影为本地就寝/起床时刻、时长与分类。"""
    sessions = []
    for record in valid:
        start_local = datetime.fromtimestamp(record["start"], zone)
        end_local = datetime.fromtimestamp(record["end"], zone)
        sessions.append({
            "agent_id": record["agent_id"],
            "bed_time": start_local.strftime("%H:%M"),
            "rise_time": end_local.strftime("%H:%M"),
            "duration_hours": round((record["end"] - record["start"]) / 3600.0, 4),
            "started_at": record["start"], "ended_at": record["end"], "category": record["category"],
        })
    return sessions


def _sleep_summary(bedtimes: list[dict[str, Any]], zone: ZoneInfo) -> dict[str, Any]:
    """@brief 汇总就寝睡眠：就寝时刻的中位数以 06:00 为一天的起点（平移后取中位数再平移回去），
    起床时刻的中位数直接取自零点的分钟，另给平均时长与段数。"""
    def minutes_of_day(epoch: int | float) -> int:
        """@brief 将真实时刻转换为本地日内分钟。"""
        local = datetime.fromtimestamp(epoch, zone)
        return local.hour * 60 + local.minute

    bed = _bedtime_median([minutes_of_day(item["start"]) for item in bedtimes])
    rise = statistics.median(sorted(minutes_of_day(item["end"]) for item in bedtimes))
    duration = statistics.mean((item["end"] - item["start"]) / 3600.0 for item in bedtimes)
    return {"median_bed_minutes_of_day": bed, "median_rise_minutes_of_day": rise,
            "mean_duration_hours": round(duration, 4), "session_count": len(bedtimes)}


def _bedtime_median(minutes: list[int]) -> float:
    """@brief 就寝时刻（自本地零点起的分钟）的中位数，以 06:00 为一天的起点：平移、取中位数、再平移回去。

    零点两侧的就寝因此不再被算成中午；已知后果是就寝落在 06:00 两侧时算出偏离很远的时刻。
    """
    shifted = statistics.median(sorted((value - BEDTIME_DAY_START_MINUTES) % _DAY_MINUTES for value in minutes))
    return (shifted + BEDTIME_DAY_START_MINUTES) % _DAY_MINUTES


def _nap_summary(naps: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 小睡的次数与平均时长；一次都没有时平均时长为空。"""
    if not naps:
        return {"count": 0, "mean_duration_hours": None}
    duration = statistics.mean((item["end"] - item["start"]) / 3600.0 for item in naps)
    return {"count": len(naps), "mean_duration_hours": round(duration, 4)}


def _meal_sessions(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 每张本人食品收货订单是一次真实收货，不推导用餐区间。"""
    return [{"occurred_at": row["received_at"], "products": [row["goods_id"]], "order_id": row["order_id"]}
            for row in project_purchase_facts(events) if row["fact_kind"] == "receipt"
            and row["category"] in {"meal", "snack"}]


def _meal_diversity(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 只以本人食品收货的商品标识计算 Simpson 集中度与 24 小时重复率。"""
    consumed = _meal_sessions(events)
    product_counts: Counter[str] = Counter()
    for event in consumed:
        product_counts.update(event["products"])
    total_units = sum(product_counts.values())
    if not product_counts or not total_units:
        return {"simpson_concentration": None, "repetition_24h_rate": None,
                "receipt_count": len(consumed), "distinct_products": len(product_counts)}
    simpson = sum((count / total_units) ** 2 for count in product_counts.values())
    return {"simpson_concentration": round(simpson, 6),
            "repetition_24h_rate": _repetition_24h(consumed),
            "receipt_count": len(consumed), "distinct_products": len(product_counts),
            "product_counts": dict(sorted(product_counts.items()))}


def _repetition_24h(consumed: list[dict[str, Any]]) -> float | None:
    """@brief 计算与前 24 小时内已食商品重复的进食动作占比。"""
    ordered = sorted(consumed, key=lambda event: (event.get("occurred_at", 0),
                                                  event.get("event_seq", 0),
                                                  str(event.get("event_id"))))
    history: list[tuple[int, set[str]]] = []
    repeated = 0
    for event in ordered:
        products = set(event["products"])
        occurred_at = event.get("occurred_at", 0)
        if any(products & seen and 0 < occurred_at - at <= 86400 for at, seen in history):
            repeated += 1
        history.append((occurred_at, products))
    return repeated / len(ordered)


















def _bigrams(text: str) -> frozenset[str]:
    """@brief 取文本的字符 bigram 集合（中文记忆文本的确定性切分）。"""
    return frozenset(text[index:index + 2] for index in range(len(text) - 1))


def _episode_pairs(events: list[dict[str, Any]]) -> tuple[int, int, int, int]:
    """@brief 仅从规范主观快照统计同类型 bigram Jaccard；畸形快照记缺证。"""
    by_type: dict[str, list[str]] = {}
    texts_found = 0
    malformed = 0
    for event in events:
        if event.get("event_type") != "memory_updated":
            continue
        data = event.get("data", {})
        episodes = data.get("episodes")
        if not isinstance(episodes, list):
            malformed += 1
            continue
        for episode in episodes:
            if not valid_subjective_snapshot(episode):
                malformed += 1
                continue
            texts_found += 1
            by_type.setdefault(episode["type"], []).append(episode["text"])
    qualifying = 0
    total = 0
    for texts in by_type.values():
        for index, left in enumerate(texts):
            for right in texts[index + 1:]:
                total += 1
                qualifying += _bigram_jaccard(left, right) >= 0.6
    return qualifying, total, texts_found, malformed


def _bigram_jaccard(left: str, right: str) -> float:
    """@brief 计算两段文本字符 bigram 集合的 Jaccard 相似度。"""
    left_set, right_set = _bigrams(left), _bigrams(right)
    union = left_set | right_set
    if not union:
        return 1.0 if left == right else 0.0
    return len(left_set & right_set) / len(union)


def digest_repetition(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 回顾正文的相邻日重复率：同一人物、同一类别键相邻两个日历日都有非空日回顾时成一对，字符 bigram Jaccard
    ≥ 0.6 的为相似；只报告，不进门禁。

    :param events: 冻结足迹事件 dict 列表，只读其中的 memory_digest_generated 环境事件。
    :returns: {pairs, similar_pairs, ratio}；没有对时 ratio 为 null。
    """
    texts: dict[tuple[Any, str], dict[date, str]] = {}
    for event, data in _digest_events(events):
        if data.get("tier") != "day":
            continue
        for key, text in _digest_texts(data):
            texts.setdefault((event.get("agent_id"), key), {})[date.fromisoformat(data["period"])] = text
    pairs = similar = 0
    for days in texts.values():
        for day, text in days.items():
            following = days.get(day + timedelta(days=1))
            if following is not None:
                pairs += 1
                similar += _bigram_jaccard(text, following) >= 0.6
    return {"pairs": pairs, "similar_pairs": similar, "ratio": round(similar / pairs, 6) if pairs else None}


def digest_identity_residue(events: list[dict[str, Any]]) -> dict[str, Any]:
    """@brief 各级回顾每类正文小写后命中的示例身份标记（MEMORY_IDENTITY_MARKERS）；只报告，不进门禁。

    :param events: 冻结足迹事件 dict 列表，只读其中的 memory_digest_generated 环境事件。
    :returns: {hits, matches}：hits 是命中的「类·期」数，matches 每项带人物、级别、期次、类别键与按字典序的标记。
    """
    matches = []
    for event, data in _digest_events(events):
        for key, text in _digest_texts(data):
            markers = sorted(marker for marker in MEMORY_IDENTITY_MARKERS if marker in text.lower())
            if markers:
                matches.append({"agent_id": event.get("agent_id"), "tier": data.get("tier"),
                                "period": data.get("period"), "category": key, "markers": markers})
    return {"hits": len(matches), "matches": matches}


def _digest_events(events: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """@brief 按事件次序取回顾登记事件及其正文（environment_event 且 data.kind 为 memory_digest_generated）。"""
    return [(event, event["data"]) for event in events if event.get("event_type") == "environment_event"
            and isinstance(event.get("data"), Mapping) and event["data"].get("kind") == MEMORY_DIGEST_KIND]


def _digest_texts(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """@brief 一条回顾事件里有正文的类别，按 food、work、life 的次序给出（类别键，正文）。"""
    digests = data.get("digests") if isinstance(data.get("digests"), Mapping) else {}
    return [(key, digests[key]["text"]) for key in MEMORY_DIGEST_KEYS
            if isinstance(digests.get(key), Mapping) and isinstance(digests[key].get("text"), str)]


def _memory_repetition_gate(events: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """@brief 计算同类型记忆两两 bigram Jaccard ≥ 0.6 的比例；门禁 ≤ 0.2。"""
    qualifying, total, texts_found, malformed = _episode_pairs(events)
    if malformed:
        notes.append(f"{malformed} 条主观记忆快照缺失或畸形，重复率无法计算")
        return _gate(None, "<=", 0.2)
    if texts_found == 0:
        notes.append("memory_updated 未提供 episodes 文本，记忆重复率无法计算")
        return _gate(None, "<=", 0.2)
    if total == 0:
        return _gate(0.0, "<=", 0.2, note="同类型记忆均不足两条，无重复对可比较")
    return _gate(round(qualifying / total, 6), "<=", 0.2,
                 note=f"{qualifying}/{total} 对同类型记忆 Jaccard ≥ 0.6")
