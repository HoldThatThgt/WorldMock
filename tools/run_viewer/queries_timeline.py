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
from worldmock.exchange_engine.definitions.constants import WEATHER_LABELS
from tools.run_viewer import indexer, sources, wording_adapter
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
#: 唤醒状态严重度排序，确保拒绝与重试不被常规压缩遮挡。
_WAKEUP_SEVERITY = {"normal": 0, "compacted": 1, "sub_session": 2, "retry": 3, "rejected": 4}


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
    """@brief 预加载城市每日天气映射表并附加规范中文天气标签。"""
    rows = conn.execute("SELECT city_id, local_date, condition, speed_factor FROM city_weather").fetchall()
    return {
        (r[0], r[1]): {"condition": r[2], "label": WEATHER_LABELS.get(r[2], r[2]), "speed_factor": r[3]}
        for r in rows
    }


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
        b0 = max(0, ((max(act_s, start) - start) * bucket_count) // span)
        b1 = min(bucket_count - 1, ((min(act_e, end) - start) * bucket_count) // span)
        for idx in range(b0, b1 + 1):
            b = buckets[idx]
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
        if rej or ret or comp:
            cand_kind = "rejected" if rej else ("retry" if ret else "compacted")
            cur_rank = _WAKEUP_SEVERITY[entry["kind"]]
            if entry["first_anomaly_wakeup_id"] is None or _WAKEUP_SEVERITY[cand_kind] > cur_rank:
                entry["first_anomaly_wakeup_id"] = wid
                entry["wakeup_id"] = wid
                entry["kind"] = cand_kind
    return [buckets[k] for k in sorted(buckets)]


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
        "AND (summary_text LIKE '世界事件 · app 前台%' OR summary_text LIKE '世界事件 · 订单通知%' "
        "OR summary_text LIKE '世界事件 · 消费通知%') "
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
    segments_by_aid: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """@brief 中观与微观模式下查询主副槽位活动条块、所属唤醒及预计算连续使用标记。"""
    start, end = window
    rows = conn.execute(
        "SELECT a.activity_id, a.kind, a.slot, a.started_at, a.ended_at, a.status, "
        "a.continuous_group_id, a.continuous_mark, a.continuous_label, a.display_label, "
        "a.accept_seq, ei.wakeup_id "
        "FROM activities a LEFT JOIN event_index ei ON ei.event_seq = a.accept_seq "
        "WHERE a.agent_id = ? AND a.started_at <= ? AND a.ended_at >= ? "
        "ORDER BY a.started_at ASC, a.activity_id ASC",
        (agent_id, end, start),
    ).fetchall()
    main_acts: list[dict[str, Any]] = []
    side_acts: list[dict[str, Any]] = []
    for aid, kind, slot, s_at, e_at, status, cu_gid, cu_mark, cu_label, label, acc_seq, wid in rows:
        item = {
            "activity_id": aid, "kind": kind, "started_at": s_at, "ended_at": e_at,
            "status": status, "label": label, "continuous_group_id": cu_gid,
            "continuous_mark": cu_mark or "—", "continuous_label": cu_label,
            "accept_seq": acc_seq, "wakeup_id": wid,
            "segments": segments_by_aid.get(aid, []),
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
        if rej > 0:
            kind = "rejected"
        elif ret > 0:
            kind = "retry"
        elif sub_kind is not None:
            kind = "sub_session"
        elif comp:
            kind = "compacted"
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
    main_acts, side_acts = _query_meso_micro_activities(conn, agent_id, (start, end), segs_by_aid)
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


def _stream_lookups(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, int]]:
    """@brief 从观察索引预加载地点显示名与订单金额映射供活动流水表组装使用。"""
    loc_rows = conn.execute("SELECT DISTINCT location_id, display_name FROM location_stays").fetchall()
    loc_names = {str(r[0]): str(r[1]) for r in loc_rows if r[0]}
    ord_rows = conn.execute("SELECT order_id, total_price_fen FROM orders_index").fetchall()
    order_totals = {str(r[0]): int(r[1]) for r in ord_rows if r[0] and r[1] is not None}
    return loc_names, order_totals


def _stream_activity_rows(
    conn: sqlite3.Connection,
    scope: QueryScope,
    target_ids: list[int],
    meta_ctx: tuple[dict[int, str], dict[int, str], dict[str, str], dict[str, int]],
) -> list[dict[str, Any]]:
    """@brief 查询视口内全部活动流水条目并附带所属唤醒、地点名与购买花销。"""
    if not target_ids:
        return []
    names, palette, loc_names, order_totals = meta_ctx
    ph = ",".join("?" for _ in target_ids)
    clauses, params = [f"a.agent_id IN ({ph})"], list(target_ids)
    if scope.start is not None:
        clauses.append("a.ended_at >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append("a.started_at <= ?")
        params.append(int(scope.end))
    sql = (
        "SELECT a.activity_id, a.agent_id, a.kind, a.slot, a.started_at, a.ended_at, a.status, "
        "a.location_id, a.order_ids_json, a.accept_seq, a.continuous_group_id, "
        "a.continuous_mark, a.continuous_label, a.display_label "
        f"FROM activities a WHERE {' AND '.join(clauses)} "
        "ORDER BY a.started_at ASC, a.ended_at ASC, a.activity_id ASC"
    )
    items: list[dict[str, Any]] = []
    for row in conn.execute(sql, params).fetchall():
        aid, ag_id, kind, slot, s_at, e_at, status, loc_id = row[:8]
        ord_json, acc_seq, cu_gid, cu_mark, cu_label, label = row[8:]
        order_ids = json.loads(ord_json) if ord_json else []
        spent = sum(order_totals.get(str(oid), 0) for oid in order_ids) if order_ids else 0
        items.append({
            "row_kind": "activity", "id": aid, "activity_id": aid, "agent_id": ag_id,
            "agent_name": names.get(ag_id, f"agent {ag_id}"), "agent_color": palette.get(ag_id, "#58a6ff"),
            "slot": slot, "kind": kind, "started_at": s_at, "ended_at": e_at,
            "duration_seconds": max(0, int(e_at) - int(s_at)),
            "location_name": loc_names.get(str(loc_id), str(loc_id or "")),
            "label": label, "status": status, "continuous_group_id": cu_gid,
            "continuous_mark": cu_mark or "—", "continuous_label": cu_label,
            "spent_fen": spent if spent > 0 else None, "wakeup_id": None, "event_seq": acc_seq,
        })
    return items


def _stream_rejection_rows(
    conn: sqlite3.Connection,
    scope: QueryScope,
    target_ids: list[int],
    meta_ctx: tuple[dict[int, str], dict[int, str]],
) -> list[dict[str, Any]]:
    """@brief 查询视口内被拒绝动作条目并格式化为可穿插展示的流水行。"""
    if not target_ids:
        return []
    names, palette = meta_ctx
    ph = ",".join("?" for _ in target_ids)
    clauses, params = [f"agent_id IN ({ph})"], list(target_ids)
    if scope.start is not None:
        clauses.append("occurred_at >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append("occurred_at <= ?")
        params.append(int(scope.end))
    sql = (
        "SELECT event_seq, agent_id, occurred_at, wakeup_id, error_code, reason, fix "
        f"FROM action_rejections WHERE {' AND '.join(clauses)} ORDER BY occurred_at ASC, event_seq ASC"
    )
    return [
        {
            "row_kind": "rejection", "id": f"rej-{seq}", "activity_id": None, "agent_id": ag_id,
            "agent_name": names.get(ag_id, f"agent {ag_id}"), "agent_color": palette.get(ag_id, "#58a6ff"),
            "slot": "rejected", "kind": "rejected", "started_at": ts, "ended_at": ts,
            "duration_seconds": 0, "location_name": "", "label": f"{code}: {reason}",
            "error_code": code, "reason": reason, "fix": fix, "status": "rejected",
            "continuous_group_id": None, "continuous_mark": "—", "continuous_label": None,
            "spent_fen": None, "wakeup_id": wid, "event_seq": seq,
        }
        for seq, ag_id, ts, wid, code, reason, fix in conn.execute(sql, params).fetchall()
    ]


def _matches_stream_filter(row: dict[str, Any], slot_filter: str, query_lower: str) -> bool:
    """@brief 判断单条流水行是否满足槽位类型与关键词筛选条件。"""
    if slot_filter and row["slot"] != slot_filter:
        return False
    if not query_lower:
        return True
    haystack = " ".join(
        str(row.get(k) or "") for k in ("label", "location_name", "agent_name", "kind", "wakeup_id", "continuous_label")
    ).lower()
    return query_lower in haystack


def _hydrate_stream_wakeups(conn: sqlite3.Connection, page: list[dict[str, Any]]) -> None:
    """@brief 仅针对当前分页返回的活动流水行按 event_seq 批量补全所属 wakeup_id。"""
    seqs = sorted({
        int(row["event_seq"])
        for row in page
        if row["row_kind"] == "activity" and row.get("wakeup_id") is None and row.get("event_seq") is not None
    })
    if not seqs:
        return
    ph = ",".join("?" for _ in seqs)
    rows = conn.execute(f"SELECT event_seq, wakeup_id FROM event_index WHERE event_seq IN ({ph})", seqs).fetchall()
    wid_map = {int(seq): wid for seq, wid in rows if wid}
    for item in page:
        if item["row_kind"] == "activity" and item.get("wakeup_id") is None and item.get("event_seq") is not None:
            item["wakeup_id"] = wid_map.get(int(item["event_seq"]))


def query_activity_stream(
    layout: CacheLayout,
    scope: QueryScope,
    filters: dict[str, Any],
) -> dict[str, Any]:
    """@brief 按时间顺序分页查询视口内的可读活动流水及可选穿插的业务拒绝记录。"""
    slot_filter = str(filters.get("slot") or "").strip().lower()
    query_lower = str(filters.get("q") or "").strip().lower()
    include_rejected = bool(filters.get("include_rejected", True)) or slot_filter == "rejected"
    eff_cursor = max(0, int(filters.get("cursor", 0) or 0))
    eff_limit = max(1, min(500, int(filters.get("limit", 200) or 200)))
    target_ids = _target_agents(layout, scope)
    names = sources.read_agent_names(layout.identity)
    palette = _agent_palette_map(layout.identity.agent_ids)
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        loc_names, order_totals = _stream_lookups(conn)
        rows: list[dict[str, Any]] = []
        if slot_filter != "rejected":
            rows.extend(_stream_activity_rows(conn, scope, target_ids, (names, palette, loc_names, order_totals)))
        if include_rejected:
            rows.extend(_stream_rejection_rows(conn, scope, target_ids, (names, palette)))
        filtered = [r for r in rows if _matches_stream_filter(r, slot_filter, query_lower)]
        filtered.sort(key=lambda r: (r["started_at"], r["ended_at"], r.get("event_seq") or 0, r["id"]))
        total = len(filtered)
        page = filtered[eff_cursor:eff_cursor + eff_limit]
        _hydrate_stream_wakeups(conn, page)
    except Exception as error:
        logging.error("Activity stream query failed: %s", error)
        raise
    finally:
        conn.close()
    next_cursor = eff_cursor + len(page) if eff_cursor + len(page) < total else None
    return {"items": page, "total": total, "next_cursor": next_cursor}
