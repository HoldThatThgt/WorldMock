"""@brief 多尺度演化时间轴、像素桶降采样与身体/余额曲线查询。"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.exchange_engine.definitions.body_constants import BODY_CONSTANTS
from tools.run_viewer import continuous_use, indexer, sources, wording_adapter
from tools.run_viewer.models import (
    AGENT_PALETTE,
    CacheLayout,
    QueryScope,
    ViewerBadRequestError,
)
from tools.run_viewer.wording_adapter import ViewerCatalog

#: 降采样极值保留的数值维度字段列表。
_CURVE_FIELDS = (
    "energy_kcal",
    "balance_fen",
    "sleep_deficit_hours",
    "relaxation_need",
    "social_need",
)
#: 手机环境事件种类集合。
_PHONE_KINDS = frozenset({"app_foreground", "order_notification", "payment_notification"})
#: 宏观模式下短停留合并阈值（秒）。
_MACRO_SHORT_STAY_SECONDS = 7200


def _validate_window(scope: QueryScope) -> tuple[int, int]:
    """@brief 校验查询视口起止时间戳，非法时记录英文日志并抛出异常。"""
    if scope.start is None or scope.end is None or scope.end <= scope.start:
        logging.error("Invalid query window: start=%r end=%r", scope.start, scope.end)
        raise ViewerBadRequestError("Query requires integer start and end with end > start")
    return int(scope.start), int(scope.end)


def _pick_lod(start: int, end: int) -> str:
    """@brief 根据视口跨越天数判定微观、中观或宏观 LOD 模式。"""
    span_days = (end - start) / 86400.0
    if span_days > 7.0:
        return "macro"
    if span_days > 0.25:
        return "meso"
    return "micro"


def _agent_palette_map(identity_agents: tuple[int, ...]) -> dict[int, str]:
    """@brief 按人物编号升序映射固定调色板颜色。"""
    ordered = sorted(identity_agents)
    return {aid: AGENT_PALETTE[idx % len(AGENT_PALETTE)] for idx, aid in enumerate(ordered)}


def _target_agents(layout: CacheLayout, scope: QueryScope) -> list[int]:
    """@brief 解析本次查询涉及的人物编号列表。"""
    all_ids = sorted(layout.identity.agent_ids)
    if scope.agent_id is None:
        return all_ids
    return [scope.agent_id] if scope.agent_id in all_ids else []


def _bucket_extremes(bucket: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 提取单个时间桶内各数值维度的极值点并按时间去重排序。"""
    chosen: dict[int, dict[str, Any]] = {}
    for field in _CURVE_FIELDS:
        valid = [pt for pt in bucket if pt.get(field) is not None]
        if not valid:
            continue
        min_pt = min(valid, key=lambda item: (float(item[field]), item["t"]))
        max_pt = max(valid, key=lambda item: (float(item[field]), -item["t"]))
        chosen[min_pt["t"]] = dict(min_pt)
        chosen[max_pt["t"]] = dict(max_pt)
    if not chosen and bucket:
        chosen[bucket[0]["t"]] = dict(bucket[0])
    return [chosen[t] for t in sorted(chosen)]


def downsample_minmax(
    points: Sequence[dict[str, Any]],
    start: int,
    end: int,
    width_px: int,
) -> tuple[str, list[dict[str, Any]]]:
    """@brief 按画布像素宽度执行 Min-Max 极值降采样，保留饥饿低谷与余额骤降极值。"""
    if end <= start or width_px <= 0:
        logging.error("Invalid downsample_minmax bounds: start=%s end=%s width_px=%s", start, end, width_px)
        raise ViewerBadRequestError("downsample_minmax requires end > start and width_px > 0")
    ordered = sorted((dict(p) for p in points if start <= int(p["t"]) <= end), key=lambda item: item["t"])
    if len(ordered) <= width_px * 2:
        return "raw", ordered
    bucket_count = max(60, width_px // 2)
    span = end - start
    buckets: list[list[dict[str, Any]]] = [[] for _ in range(bucket_count)]
    for pt in ordered:
        idx = min(bucket_count - 1, max(0, ((int(pt["t"]) - start) * bucket_count) // span))
        buckets[idx].append(pt)
    sampled: list[dict[str, Any]] = []
    for bucket in buckets:
        if bucket:
            sampled.extend(_bucket_extremes(bucket))
    return "minmax", sampled


def _build_minimap(conn: sqlite3.Connection, layout: CacheLayout) -> dict[str, Any]:
    """@brief 构建跨全程运行时间的全局缩略导航带桶列表。"""
    row = conn.execute("SELECT MIN(occurred_at), MAX(occurred_at) FROM event_index").fetchone()
    first_at = row[0] if row and row[0] is not None else layout.identity.window_start
    last_at = row[1] if row and row[1] is not None else layout.identity.window_end
    if last_at <= first_at:
        last_at = first_at + 1
    span = last_at - first_at
    step = 86400 if span <= 120 * 86400 else max(86400, math.ceil(span / 120))
    if span < 86400:
        step = max(3600, math.ceil(span / 24))
    bucket_count = max(1, math.ceil(span / step))
    buckets = [
        {"t0": first_at + i * step, "t1": min(last_at, first_at + (i + 1) * step),
         "tokens": 0, "anomalies": 0, "failed": 0}
        for i in range(bucket_count)
    ]
    _fill_minimap_counts(conn, buckets, first_at, step)
    return {"buckets": buckets}


def _fill_minimap_counts(
    conn: sqlite3.Connection,
    buckets: list[dict[str, Any]],
    first_at: int,
    step: int,
) -> None:
    """@brief 向缩略导航带各桶填充模型令牌、异常与运行失败计数。"""
    limit_idx = len(buckets) - 1
    for t_val, tok in conn.execute(
        "SELECT occurred_at, COALESCE(total_tokens, COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)) "
        "FROM model_calls"
    ):
        idx = min(limit_idx, max(0, (t_val - first_at) // step))
        buckets[idx]["tokens"] += int(tok or 0)
    for t_val, rej, ret, comp in conn.execute(
        "SELECT occurred_at, rejected_count, retry_count, has_compaction FROM wakeup_sessions "
        "WHERE rejected_count > 0 OR retry_count > 0 OR has_compaction = 1"
    ):
        idx = min(limit_idx, max(0, (t_val - first_at) // step))
        buckets[idx]["anomalies"] += int(rej or 0) + int(ret or 0) + int(comp or 0)
    for (t_val,) in conn.execute("SELECT occurred_at FROM event_index WHERE event_type = 'run_failed'"):
        idx = min(limit_idx, max(0, (t_val - first_at) // step))
        buckets[idx]["failed"] += 1


def _weather_lookup(conn: sqlite3.Connection) -> dict[tuple[str, str], dict[str, Any]]:
    """@brief 预加载城市每日天气映射表。"""
    rows = conn.execute("SELECT city_id, local_date, condition, speed_factor FROM city_weather").fetchall()
    return {(r[0], r[1]): {"condition": r[2], "speed_factor": r[3]} for r in rows}


def _query_stays(
    conn: sqlite3.Connection,
    agent_id: int,
    window: tuple[int, int],
    weather_ctx: tuple[dict[tuple[str, str], dict[str, Any]], ZoneInfo],
) -> list[dict[str, Any]]:
    """@brief 查询视口内地点停留记录并附带当日城市天气。"""
    start, end = window
    weather_map, tz = weather_ctx
    rows = conn.execute(
        "SELECT session_id, city_id, location_id, display_name, entry_kind, entered_at, left_at "
        "FROM location_stays WHERE agent_id = ? AND entered_at <= ? AND (left_at IS NULL OR left_at >= ?) "
        "ORDER BY entered_at ASC, session_id ASC",
        (agent_id, end, start),
    ).fetchall()
    stays = []
    for sid, cid, lid, name, kind, entered_at, left_at in rows:
        local_day = datetime.fromtimestamp(entered_at, tz).strftime("%Y-%m-%d")
        weather = weather_map.get((cid, local_day)) if cid is not None else None
        stays.append({
            "session_id": sid, "city_id": cid, "location_id": lid, "display_name": name,
            "entry_kind": kind, "entered_at": entered_at, "left_at": left_at, "weather": weather,
        })
    return stays


def _merge_macro_stays(stays: list[dict[str, Any]], window_end: int) -> list[dict[str, Any]]:
    """@brief 宏观模式下合并同城连续短停留段以保持视觉可读性。"""
    if not stays:
        return []
    merged: list[dict[str, Any]] = [dict(stays[0])]
    for stay in stays[1:]:
        prev = merged[-1]
        prev_end = prev["left_at"] if prev["left_at"] is not None else window_end
        cur_end = stay["left_at"] if stay["left_at"] is not None else window_end
        same_city = prev["city_id"] is not None and prev["city_id"] == stay["city_id"]
        both_short = (prev_end - prev["entered_at"]) < _MACRO_SHORT_STAY_SECONDS and (
            cur_end - stay["entered_at"]
        ) < _MACRO_SHORT_STAY_SECONDS
        if same_city and both_short:
            prev["left_at"] = stay["left_at"]
        else:
            merged.append(dict(stay))
    return merged


def _build_macro_buckets(
    conn: sqlite3.Connection,
    agent_id: int,
    start: int,
    end: int,
    width_px: int,
) -> list[dict[str, Any]]:
    """@brief 宏观模式下按像素桶统计主副槽位各活动种类时长分布。"""
    bucket_count = min(180, max(24, width_px // 12))
    span = end - start
    buckets = [
        {"t0": start + (i * span) // bucket_count, "t1": start + ((i + 1) * span) // bucket_count,
         "main_by_kind": {}, "side_by_kind": {}}
        for i in range(bucket_count)
    ]
    buckets[-1]["t1"] = end
    rows = conn.execute(
        "SELECT slot, kind, started_at, ended_at FROM activities "
        "WHERE agent_id = ? AND started_at <= ? AND ended_at >= ?",
        (agent_id, end, start),
    ).fetchall()
    for slot, kind, act_s, act_e in rows:
        target_key = "main_by_kind" if slot == "main" else "side_by_kind"
        for b in buckets:
            overlap = min(act_e, b["t1"]) - max(act_s, b["t0"])
            if overlap > 0:
                b[target_key][kind] = b[target_key].get(kind, 0) + overlap
    return buckets


def _build_macro_wakeups(
    conn: sqlite3.Connection,
    agent_id: int,
    start: int,
    end: int,
    width_px: int,
) -> list[dict[str, Any]]:
    """@brief 宏观模式下按像素桶聚合唤醒与异常热力钉。"""
    bucket_count = min(180, max(24, width_px // 12))
    span = end - start
    buckets: dict[int, dict[str, Any]] = {}
    rows = conn.execute(
        "SELECT wakeup_id, occurred_at, rejected_count, retry_count, has_compaction "
        "FROM wakeup_sessions WHERE agent_id = ? AND occurred_at BETWEEN ? AND ? "
        "ORDER BY occurred_at ASC, start_seq ASC",
        (agent_id, start, end),
    ).fetchall()
    for wid, ts, rej, ret, comp in rows:
        idx = min(bucket_count - 1, max(0, ((ts - start) * bucket_count) // span))
        if idx not in buckets:
            t0 = start + (idx * span) // bucket_count
            t1 = end if idx == bucket_count - 1 else start + ((idx + 1) * span) // bucket_count
            buckets[idx] = {
                "wakeup_id": wid, "first_anomaly_wakeup_id": None, "occurred_at": (t0 + t1) // 2,
                "t0": t0, "t1": t1, "kind": "normal", "rejected_count": 0, "retry_count": 0,
                "compaction_count": 0, "has_compaction": False, "sub_session_kind": None, "count": 0,
            }
        entry = buckets[idx]
        entry["count"] += 1
        entry["rejected_count"] += int(rej or 0)
        entry["retry_count"] += int(ret or 0)
        entry["compaction_count"] += int(comp or 0)
        if comp:
            entry["has_compaction"] = True
        if (rej or ret or comp) and entry["first_anomaly_wakeup_id"] is None:
            entry["first_anomaly_wakeup_id"] = wid
            entry["wakeup_id"] = wid
            entry["kind"] = "compacted" if comp else ("rejected" if rej else "retry")
    return [buckets[k] for k in sorted(buckets)]


def _compute_agent_cu_index(
    conn: sqlite3.Connection,
    agent_id: int,
    tz: ZoneInfo,
) -> continuous_use.ContinuousUseIndex | None:
    """@brief 为指定人物计算连续使用索引以生成规范标号文案。"""
    act_rows = conn.execute(
        "SELECT activity_id, agent_id, kind, app_id, started_at, ended_at, accept_seq, display_label "
        "FROM activities WHERE agent_id = ? AND kind = 'interact' AND app_id IS NOT NULL "
        "ORDER BY started_at ASC, activity_id ASC",
        (agent_id,),
    ).fetchall()
    if not act_rows:
        return None
    activities = [
        {"activity_id": r[0], "agent_id": r[1], "kind": r[2], "app_id": r[3],
         "started_at": r[4], "ended_at": r[5], "accept_seq": r[6], "display_label": r[7]}
        for r in act_rows
    ]
    seg_rows = conn.execute(
        "SELECT activity_id, agent_id, start_ts, end_ts, progress_seq, content_id "
        "FROM activity_segments WHERE agent_id = ? ORDER BY start_ts ASC, progress_seq ASC",
        (agent_id,),
    ).fetchall()
    segments_by_aid: dict[str, list[dict[str, Any]]] = {}
    for aid, ag_id, s_ts, e_ts, p_seq, cid in seg_rows:
        segments_by_aid.setdefault(aid, []).append({
            "activity_id": aid, "agent_id": ag_id, "start_ts": s_ts,
            "end_ts": e_ts, "progress_seq": p_seq, "content_id": cid,
        })
    return continuous_use.compute_continuous_uses(activities, segments_by_aid, tz)


def _segments_for_window(
    conn: sqlite3.Connection,
    agent_id: int,
    start: int,
    end: int,
    catalog: ViewerCatalog | None,
) -> dict[str, list[dict[str, Any]]]:
    """@brief 微观模式下查询视口内活动执行段并解析内容标题。"""
    rows = conn.execute(
        "SELECT activity_id, start_ts, end_ts, progress_seq, content_id, completion_food_json "
        "FROM activity_segments WHERE agent_id = ? AND start_ts <= ? AND end_ts >= ? "
        "ORDER BY start_ts ASC, progress_seq ASC",
        (agent_id, end, start),
    ).fetchall()
    by_aid: dict[str, list[dict[str, Any]]] = {}
    for aid, s_ts, e_ts, p_seq, cid, food_json in rows:
        title = None
        if cid is not None and catalog is not None:
            title = catalog.names.contents[cid].title
        food = json.loads(food_json) if food_json else None
        by_aid.setdefault(aid, []).append({
            "start_ts": s_ts, "end_ts": e_ts, "progress_seq": p_seq,
            "content_id": cid, "content_title": title, "completion_food": food,
        })
    return by_aid


def _query_micro_phone_events(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    agent_id: int,
    window: tuple[int, int],
    catalog: ViewerCatalog,
) -> list[dict[str, Any]]:
    """@brief 微观模式下按需水合视口内的手机前后台与通知事件。"""
    start, end = window
    rows = conn.execute(
        "SELECT event_seq, occurred_at, byte_offset, byte_length FROM event_index "
        "WHERE agent_id = ? AND event_type = 'environment_event' AND occurred_at BETWEEN ? AND ? "
        "ORDER BY event_seq ASC",
        (agent_id, start, end),
    ).fetchall()
    phone_events: list[dict[str, Any]] = []
    for seq, occurred_at, b_off, b_len in rows:
        raw = sources.read_raw_event(layout.identity, seq, b_off, b_len)
        data = raw.get("data")
        if not isinstance(data, dict) or data.get("kind") not in _PHONE_KINDS:
            continue
        phone_events.append({
            "event_seq": seq,
            "occurred_at": occurred_at,
            "kind": data["kind"],
            "app_id": data.get("app_id"),
            "step": data.get("step"),
            "title": data.get("title"),
            "label": wording_adapter.render_phone_phrase(catalog, data),
        })
    return phone_events


def _query_meso_micro_activities(
    conn: sqlite3.Connection,
    agent_id: int,
    window: tuple[int, int],
    tz: ZoneInfo,
    segments_by_aid: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """@brief 中观与微观模式下查询主副槽位活动条块及连续使用标记。"""
    start, end = window
    rows = conn.execute(
        "SELECT activity_id, kind, slot, started_at, ended_at, status, continuous_group_id, display_label "
        "FROM activities WHERE agent_id = ? AND started_at <= ? AND ended_at >= ? "
        "ORDER BY started_at ASC, activity_id ASC",
        (agent_id, end, start),
    ).fetchall()
    has_cu = any(r[6] is not None for r in rows)
    cu_index = _compute_agent_cu_index(conn, agent_id, tz) if has_cu else None
    main_acts: list[dict[str, Any]] = []
    side_acts: list[dict[str, Any]] = []
    for aid, kind, slot, s_at, e_at, status, cu_gid, label in rows:
        mark = "—"
        if cu_gid is not None and cu_index is not None:
            mark = continuous_use.format_continuous_mark(cu_index, aid, tz)
        item = {
            "activity_id": aid, "kind": kind, "started_at": s_at, "ended_at": e_at,
            "status": status, "label": label, "continuous_group_id": cu_gid,
            "continuous_mark": mark, "segments": segments_by_aid.get(aid, []),
        }
        (main_acts if slot == "main" else side_acts).append(item)
    return main_acts, side_acts


def _query_meso_micro_wakeups(
    conn: sqlite3.Connection,
    agent_id: int,
    start: int,
    end: int,
) -> list[dict[str, Any]]:
    """@brief 中观与微观模式下查询视口内的唤醒及异常标记。"""
    rows = conn.execute(
        "SELECT wakeup_id, occurred_at, rejected_count, retry_count, has_compaction, sub_session_kind "
        "FROM wakeup_sessions WHERE agent_id = ? AND occurred_at BETWEEN ? AND ? "
        "ORDER BY occurred_at ASC, start_seq ASC",
        (agent_id, start, end),
    ).fetchall()
    result = []
    for wid, ts, rej, ret, comp, sub_kind in rows:
        if sub_kind is not None:
            kind = "sub_session"
        elif comp:
            kind = "compacted"
        elif rej > 0:
            kind = "rejected"
        elif ret > 0:
            kind = "retry"
        else:
            kind = "normal"
        result.append({
            "wakeup_id": wid, "occurred_at": ts, "kind": kind,
            "rejected_count": rej, "retry_count": ret,
            "has_compaction": bool(comp), "sub_session_kind": sub_kind,
        })
    return result


def _build_agent_track(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    agent_meta: tuple[int, str, str],
    scope: QueryScope,
    context: tuple[str, dict[tuple[str, str], dict[str, Any]], ZoneInfo, ViewerCatalog | None],
) -> dict[str, Any]:
    """@brief 组装单个人物在当前 LOD 尺度下的四子轨数据。"""
    agent_id, name, color = agent_meta
    lod, weather_map, tz, catalog = context
    start, end = int(scope.start), int(scope.end)
    stays = _query_stays(conn, agent_id, (start, end), (weather_map, tz))
    if lod == "macro":
        return {
            "agent_id": agent_id, "name": name, "color": color,
            "stays": _merge_macro_stays(stays, end), "activities_main": [], "activities_side": [],
            "phone_events": [],
            "macro_buckets": _build_macro_buckets(conn, agent_id, start, end, scope.width_px),
            "wakeups": _build_macro_wakeups(conn, agent_id, start, end, scope.width_px),
        }
    segs_by_aid = _segments_for_window(conn, agent_id, start, end, catalog) if lod == "micro" else {}
    main_acts, side_acts = _query_meso_micro_activities(conn, agent_id, (start, end), tz, segs_by_aid)
    phone_events = (
        _query_micro_phone_events(conn, layout, agent_id, (start, end), catalog)
        if lod == "micro" and catalog is not None else []
    )
    return {
        "agent_id": agent_id, "name": name, "color": color, "stays": stays,
        "activities_main": main_acts, "activities_side": side_acts,
        "phone_events": phone_events, "macro_buckets": [],
        "wakeups": _query_meso_micro_wakeups(conn, agent_id, start, end),
    }


def query_timeline(
    layout: CacheLayout,
    scope: QueryScope,
    include_minimap: bool = False,
) -> dict[str, Any]:
    """@brief 查询多尺度演化时间轴工作台所需的多人物分轨图元与可选缩略带。"""
    start, end = _validate_window(scope)
    lod = _pick_lod(start, end)
    tz = ZoneInfo(layout.identity.timezone)
    palette = _agent_palette_map(layout.identity.agent_ids)
    names = sources.read_agent_names(layout.identity)
    catalog = wording_adapter.load_viewer_catalog(layout.identity) if lod == "micro" else None
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        weather_map = _weather_lookup(conn)
        minimap = _build_minimap(conn, layout) if include_minimap else None
        tracks = [
            _build_agent_track(
                conn, layout, (aid, names.get(aid, f"agent {aid}"), palette[aid]),
                scope, (lod, weather_map, tz, catalog),
            )
            for aid in _target_agents(layout, scope)
        ]
        return {"lod": lod, "start": start, "end": end, "minimap": minimap, "tracks": tracks}
    except Exception as error:
        logging.error("Timeline query failed: %s", error)
        raise
    finally:
        conn.close()


def _query_agent_series(
    conn: sqlite3.Connection,
    agent_meta: tuple[int, str, str],
    start: int,
    end: int,
    width_px: int,
) -> dict[str, Any]:
    """@brief 查询单个人物身体与余额曲线及饮食胃口标记。"""
    agent_id, name, color = agent_meta
    rows = conn.execute(
        "SELECT occurred_at, energy_kcal, sleep_deficit_hours, relaxation_need, social_need, balance_fen "
        "FROM body_points WHERE agent_id = ? AND occurred_at BETWEEN ? AND ? "
        "ORDER BY occurred_at ASC, seq ASC",
        (agent_id, start, end),
    ).fetchall()
    raw_points = [
        {"t": r[0], "energy_kcal": r[1], "sleep_deficit_hours": r[2],
         "relaxation_need": r[3], "social_need": r[4], "balance_fen": r[5]}
        for r in rows
    ]
    mode, points = downsample_minmax(raw_points, start, end, width_px)
    palate_rows = conn.execute(
        "SELECT event_seq, occurred_at, source_kind, display_name, store_name, quality, "
        "palate_verdict, applied_delta FROM diet_palate_events "
        "WHERE agent_id = ? AND occurred_at BETWEEN ? AND ? ORDER BY occurred_at ASC, event_seq ASC",
        (agent_id, start, end),
    ).fetchall()
    markers = [
        {"seq": r[0], "t": r[1], "source_kind": r[2], "name": r[3], "store_name": r[4],
         "quality": r[5], "palate_verdict": r[6], "applied_delta": r[7]}
        for r in palate_rows
    ]
    return {"agent_id": agent_id, "name": name, "color": color,
            "mode": mode, "points": points, "palate_markers": markers}


def query_series(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]:
    """@brief 查询视口内按像素宽度自适应 Min-Max 降采样的身体与余额曲线。"""
    start, end = _validate_window(scope)
    palette = _agent_palette_map(layout.identity.agent_ids)
    names = sources.read_agent_names(layout.identity)
    thresholds = {
        "maximum_energy_kcal": BODY_CONSTANTS.maximum_energy_kcal,
        "hunger_threshold_kcal": BODY_CONSTANTS.hunger_threshold_kcal,
        "emergency_threshold_kcal": BODY_CONSTANTS.emergency_threshold_kcal,
    }
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        agents = [
            _query_agent_series(conn, (aid, names.get(aid, f"agent {aid}"), palette[aid]), start, end, scope.width_px)
            for aid in _target_agents(layout, scope)
        ]
        return {"start": start, "end": end, "thresholds": thresholds, "agents": agents}
    except Exception as error:
        logging.error("Series query failed: %s", error)
        raise
    finally:
        conn.close()
