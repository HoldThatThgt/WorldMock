"""@brief 连续使用区间聚合与文案格式化（服务端唯一实现）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ExecutionSegment:
    """@brief 单项 app 使用活动内部合并后的正秒执行段。"""

    #: 所属活动身份。
    activity_id: str
    #: 所属人物编号。
    agent_id: int
    #: 所属应用身份。
    app_id: str
    #: 第一条受理事件序号，未知时为 None。
    accept_seq: int | None
    #: 执行段起始 UTC 秒。
    start_ts: int
    #: 执行段结束 UTC 秒。
    end_ts: int
    #: 段内首条进度事件序号。
    first_progress_seq: int
    #: 段内按序号排列的内容身份元组。
    content_ids: tuple[str | None, ...]


@dataclass(frozen=True)
class ContinuousUseGroup:
    """@brief 同一人物同一应用首尾精确相接的执行段连续链。"""

    #: 连续使用组唯一标识（如 cu-1）。
    group_id: str
    #: 所属人物编号。
    agent_id: int
    #: 所属应用身份。
    app_id: str
    #: 整条连续使用起始 UTC 秒。
    start_ts: int
    #: 整条连续使用结束 UTC 秒。
    end_ts: int
    #: 按时间先后排列的执行段元组。
    segments: tuple[ExecutionSegment, ...]


@dataclass(frozen=True)
class ContinuousUseIndex:
    """@brief 连续使用索引：同时支持按活动、按受理序号与按组标识查询。"""

    #: 全部连续使用组（按起止与人物应用稳定排序）。
    groups: tuple[ContinuousUseGroup, ...]
    #: 活动身份 -> [(所属连续使用组, 1-based 段号列表)]。
    by_activity: dict[str, list[tuple[ContinuousUseGroup, list[int]]]]
    #: 受理事件序号 -> 首段接续的连续使用组（仅非首段记录）。
    by_acceptance: dict[int, ContinuousUseGroup]
    #: 连续使用组标识 -> 连续使用组对象。
    group_by_id: dict[str, ContinuousUseGroup]


def _merge_activity_segments(
    activity: Mapping[str, object], raw_segments: Sequence[Mapping[str, object]],
) -> list[ExecutionSegment]:
    """@brief 归并单项活动内的正秒进度段，相邻或重叠段合并，暂停保留空档。"""
    aid = str(activity["activity_id"])
    agent_id = int(activity["agent_id"])  # type: ignore[arg-type]
    app_id = str(activity["app_id"])
    raw_accept = activity.get("accept_seq")
    accept_seq = int(raw_accept) if isinstance(raw_accept, int) else None
    positive = [
        (int(row["start_ts"]), int(row["end_ts"]), int(row["progress_seq"]), row.get("content_id"))  # type: ignore
        for row in raw_segments
        if int(row["end_ts"]) > int(row["start_ts"])  # type: ignore[arg-type]
    ]
    positive.sort(key=lambda item: (item[0], item[2]))
    buckets: list[tuple[int, int, list[tuple[int, str | None]]]] = []
    for start_ts, end_ts, seq, content_id in positive:
        c_id = None if content_id is None else str(content_id)
        if buckets and start_ts <= buckets[-1][1]:
            prev_start, prev_end, recs = buckets[-1]
            recs.append((seq, c_id))
            buckets[-1] = (prev_start, max(prev_end, end_ts), recs)
        else:
            buckets.append((start_ts, end_ts, [(seq, c_id)]))
    result: list[ExecutionSegment] = []
    for start_ts, end_ts, recs in buckets:
        recs.sort(key=lambda item: item[0])
        result.append(ExecutionSegment(
            activity_id=aid, agent_id=agent_id, app_id=app_id, accept_seq=accept_seq,
            start_ts=start_ts, end_ts=end_ts, first_progress_seq=recs[0][0],
            content_ids=tuple(item[1] for item in recs),
        ))
    return result


def _chain_segments(segments_by_key: Mapping[tuple[int, str], list[ExecutionSegment]]) -> list[ContinuousUseGroup]:
    """@brief 按 (agent_id, app_id) 将严格整秒首尾相接的执行段串成连续使用组。"""
    raw_groups: list[tuple[int, str, int, int, list[ExecutionSegment]]] = []
    for (agent_id, app_id), segments in sorted(segments_by_key.items()):
        ordered = sorted(segments, key=lambda seg: (seg.start_ts, seg.end_ts, seg.first_progress_seq))
        current: list[ExecutionSegment] = []
        cur_start, cur_end = 0, -1
        for seg in ordered:
            if not current or seg.start_ts != cur_end:
                if current:
                    raw_groups.append((agent_id, app_id, cur_start, cur_end, current))
                current = [seg]
                cur_start, cur_end = seg.start_ts, seg.end_ts
            else:
                current.append(seg)
                cur_end = seg.end_ts
        if current:
            raw_groups.append((agent_id, app_id, cur_start, cur_end, current))
    raw_groups.sort(key=lambda item: (item[2], item[3], item[0], item[1]))
    return [
        ContinuousUseGroup(
            group_id=f"cu-{idx}", agent_id=agent_id, app_id=app_id,
            start_ts=start_ts, end_ts=end_ts, segments=tuple(segs),
        )
        for idx, (agent_id, app_id, start_ts, end_ts, segs) in enumerate(raw_groups, start=1)
    ]


def _build_indexes(groups: Sequence[ContinuousUseGroup]) -> ContinuousUseIndex:
    """@brief 由连续使用组列表建立按活动与按受理序号的双重查找索引。"""
    by_activity: dict[str, list[tuple[ContinuousUseGroup, list[int]]]] = {}
    earliest: dict[str, tuple[ExecutionSegment, ContinuousUseGroup, int]] = {}
    for group in groups:
        for pos, seg in enumerate(group.segments, start=1):
            places = by_activity.setdefault(seg.activity_id, [])
            if places and places[-1][0] is group:
                places[-1][1].append(pos)
            else:
                places.append((group, [pos]))
            prev = earliest.get(seg.activity_id)
            if prev is None or seg.start_ts < prev[0].start_ts:
                earliest[seg.activity_id] = (seg, group, pos)
    by_acceptance: dict[int, ContinuousUseGroup] = {}
    for seg, group, pos in earliest.values():
        if pos > 1 and seg.accept_seq is not None and seg.accept_seq not in by_acceptance:
            by_acceptance[seg.accept_seq] = group
    return ContinuousUseIndex(
        groups=tuple(groups),
        by_activity=by_activity,
        by_acceptance=by_acceptance,
        group_by_id={group.group_id: group for group in groups},
    )


def compute_continuous_uses(
    activities: Sequence[dict],
    segments_by_aid: Mapping[str, list[dict]],
    tz: ZoneInfo,
) -> ContinuousUseIndex:
    """@brief 按精确整秒首尾相接规则计算全量 app 连续使用链，跨零点不断、不同人物独立。"""
    del tz
    grouped: dict[tuple[int, str], list[ExecutionSegment]] = {}
    for activity in activities:
        if activity.get("kind") != "interact" or activity.get("app_id") is None:
            continue
        aid = str(activity["activity_id"])
        segs = _merge_activity_segments(activity, segments_by_aid.get(aid, ()))
        if not segs:
            continue
        key = (int(activity["agent_id"]), str(activity["app_id"]))
        grouped.setdefault(key, []).extend(segs)
    return _build_indexes(_chain_segments(grouped))


def format_continuous_mark(index: ContinuousUseIndex, activity_id: str, tz: ZoneInfo) -> str:
    """@brief 格式化活动所属两段及以上连续使用标记，无则返回「—」。"""
    marks: list[str] = []
    for group, positions in index.by_activity.get(activity_id, ()):
        if len(group.segments) < 2:
            continue
        start_str = datetime.fromtimestamp(group.start_ts, tz).strftime("%m/%d %H:%M")
        end_str = datetime.fromtimestamp(group.end_ts, tz).strftime("%m/%d %H:%M")
        pos_str = "、".join(str(p) for p in positions)
        marks.append(f"{start_str}–{end_str} · 第 {pos_str} 段，共 {len(group.segments)} 段")
    return "；".join(marks) if marks else "—"


def format_continuation_note(index: ContinuousUseIndex, accept_seq: int, tz: ZoneInfo) -> str:
    """@brief 若受理事件开启的是连续使用非首段，返回「 · 接续 <月/日 时:分> 起的连续使用」。"""
    group = index.by_acceptance.get(accept_seq)
    if group is None:
        return ""
    start_str = datetime.fromtimestamp(group.start_ts, tz).strftime("%m/%d %H:%M")
    return f" · 接续 {start_str} 起的连续使用"
