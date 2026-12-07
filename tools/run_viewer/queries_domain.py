"""@brief 总览、记忆、消费、事件流与只读 SQL 控制台分域查询实现。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from typing import Any

from worldmock.state.observation.labels import ACTIVITY_KIND_LABELS
from tools.run_viewer import indexer, sources
from tools.run_viewer.models import (
    AGENT_PALETTE,
    CALL_CLASSES,
    CacheLayout,
    QueryScope,
    ViewerBadRequestError,
    ViewerForbiddenError,
    ViewerNotFoundError,
    ViewerSourceError,
)
from tools.run_viewer.wording_adapter import ViewerCatalog

#: 允许的只读 SQL 前导关键词集合。
_ALLOWED_SQL_KEYWORDS = frozenset({"SELECT", "WITH", "EXPLAIN"})
#: SQLite 引擎级白名单授权动作集合。
_ALLOWED_SQLITE_OPS = frozenset({
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
})
#: 只读 SQL 单次查询最大返回行数与超时秒数。
_SQL_MAX_ROWS = 200
_SQL_TIMEOUT_SECONDS = 5.0


def _scope_where(
    scope: QueryScope,
    time_col: str = "occurred_at",
    agent_col: str = "agent_id",
) -> tuple[str, list[Any]]:
    """@brief 按视口时间范围与人物过滤条件构造 SQL WHERE 子句。"""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.start is not None:
        clauses.append(f"{time_col} >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append(f"{time_col} <= ?")
        params.append(int(scope.end))
    if scope.agent_id is not None:
        clauses.append(f"{agent_col} = ?")
        params.append(int(scope.agent_id))
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def _input_warnings_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    """@brief 格式化运行清单冻结的输入警告摘要。"""
    if "input_warnings" not in manifest:
        return {"status": "missing", "items": []}
    warnings = manifest["input_warnings"]
    if warnings is None:
        return {"status": "null", "items": []}
    if not isinstance(warnings, list) or not warnings:
        return {"status": "empty", "items": []}
    return {"status": "ok", "items": warnings}


def _lineage_payload(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """@brief 提取运行清单父分支谱系条目列表。"""
    raw = manifest.get("lineage")
    if not isinstance(raw, list):
        return []
    return [
        {
            "run_id": entry.get("run_id"),
            "checkpoint_id": entry.get("checkpoint_id"),
            "end_reason": entry.get("end_reason"),
            "discarded_events": entry.get("discarded_events"),
            "branched_at": entry.get("branched_at"),
        }
        for entry in raw
        if isinstance(entry, dict)
    ]


def query_meta(layout: CacheLayout, catalog: ViewerCatalog, sync: bool = True) -> dict[str, Any]:
    """@brief 查询全局运行元信息、活性、谱系与最新观察索引水位。"""
    if sync or not layout.cache_path.is_file():
        indexer.ensure_synced(layout, catalog)
    names = sources.read_agent_names(layout.identity)
    liveness = sources.read_liveness_status(layout.identity)
    agents = [
        {"agent_id": aid, "name": names.get(aid, f"agent {aid}"),
         "color": AGENT_PALETTE[idx % len(AGENT_PALETTE)]}
        for idx, aid in enumerate(sorted(layout.identity.agent_ids))
    ]
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        meta_row = conn.execute(
            "SELECT indexed_through_seq, timezone, window_start, window_end FROM meta_state WHERE singleton = 1"
        ).fetchone()
        range_row = conn.execute("SELECT MIN(occurred_at), MAX(occurred_at), COUNT(*) FROM event_index").fetchone()
        completed = bool(conn.execute("SELECT 1 FROM event_index WHERE event_type = 'run_ended' LIMIT 1").fetchone())
        type_rows = conn.execute(
            "SELECT event_type, COUNT(*) FROM event_index GROUP BY event_type ORDER BY event_type ASC"
        ).fetchall()
    except Exception as error:
        logging.error("Failed to query metadata from cache: %s", error)
        raise
    finally:
        conn.close()
    first_at, last_at, total_ev = range_row if range_row else (None, None, 0)
    return {
        "run_id": layout.identity.run_id, "source_kind": layout.identity.source_kind,
        "source_path": layout.identity.root.name,
        "timezone": meta_row[1] if meta_row else layout.identity.timezone,
        "window": {"start": meta_row[2] if meta_row else layout.identity.window_start,
                   "end": meta_row[3] if meta_row else layout.identity.window_end},
        "data_range": {"first_at": first_at, "last_at": last_at},
        "indexed_through_seq": int(meta_row[0]) if meta_row else 0,
        "total_events": int(total_ev or 0), "experiment_completed": completed, "agents": agents,
        "lineage": _lineage_payload(layout.identity.run_manifest), "liveness": liveness,
        "catalog": {"missing_assets": list(catalog.missing_assets), "ready": not catalog.missing_assets},
        "input_warnings": _input_warnings_payload(layout.identity.run_manifest),
        "event_type_counts": {etype: cnt for etype, cnt in type_rows},
    }


def _current_balances(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    scope: QueryScope,
    names: dict[int, str],
) -> list[dict[str, Any]]:
    """@brief 查询人物在视口结束时刻的最新账户余额。"""
    ids = [scope.agent_id] if scope.agent_id is not None else sorted(layout.identity.agent_ids)
    balances: list[dict[str, Any]] = []
    for aid in ids:
        if scope.end is not None:
            row = conn.execute(
                "SELECT balance_fen FROM body_points WHERE agent_id = ? AND occurred_at <= ? "
                "ORDER BY seq DESC LIMIT 1",
                (aid, int(scope.end)),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT balance_fen FROM body_points WHERE agent_id = ? ORDER BY seq DESC LIMIT 1",
                (aid,),
            ).fetchone()
        bal = row[0] if row else None
        if bal is None:
            sql_l = "SELECT balance_after_fen FROM ledger_entries WHERE agent_id = ?"
            args: list[Any] = [aid]
            if scope.end is not None:
                sql_l += " AND occurred_at <= ?"
                args.append(int(scope.end))
            l_row = conn.execute(f"{sql_l} ORDER BY id DESC LIMIT 1", args).fetchone()
            bal = l_row[0] if l_row else None
        balances.append({"agent_id": aid, "name": names.get(aid, f"agent {aid}"), "balance_fen": bal})
    return balances


def _overview_summary(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    scope: QueryScope,
) -> dict[str, Any]:
    """@brief 汇总宏观诊断核心计数、行动接受率、总支出与期末余额。"""
    ev_where, ev_params = _scope_where(scope)
    wk_where, wk_params = _scope_where(scope)
    ld_where, ld_params = _scope_where(scope)
    event_count = int(conn.execute(f"SELECT COUNT(*) FROM event_index {ev_where}", ev_params).fetchone()[0])
    counts_by_type = dict(conn.execute(
        f"SELECT event_type, COUNT(*) FROM event_index {ev_where} GROUP BY event_type",
        ev_params,
    ).fetchall())
    wk_row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(has_compaction), 0) FROM wakeup_sessions {wk_where}",
        wk_params,
    ).fetchone()
    spent_sql = f"SELECT COALESCE(SUM(-delta_fen), 0) FROM ledger_entries {ld_where}"
    spent_sql += " AND delta_fen < 0" if ld_where else " WHERE delta_fen < 0"
    total_spent = int(conn.execute(spent_sql, ld_params).fetchone()[0])
    requested = int(counts_by_type.get("action_requested", 0))
    accepted = int(counts_by_type.get("action_accepted", 0))
    rejected = int(counts_by_type.get("action_rejected", 0))
    names = sources.read_agent_names(layout.identity)
    return {
        "event_count": event_count,
        "wakeup_count": int(wk_row[0]) if wk_row else 0,
        "compaction_count": int(wk_row[1]) if wk_row else 0,
        "action_requested": requested,
        "action_accepted": accepted,
        "action_rejected": rejected,
        "accept_rate": round(accepted / requested, 6) if requested > 0 else None,
        "total_spent_fen": total_spent,
        "current_balances": _current_balances(conn, layout, scope, names),
    }


def _empty_class_bucket() -> dict[str, int]:
    """@brief 初始化单日单个模型调用类别的零值统计桶。"""
    return {
        "requests": 0, "responses": 0, "prompt_tokens": 0,
        "cached_tokens": 0, "uncached_tokens": 0, "completion_tokens": 0,
    }


def _daily_model_usage(conn: sqlite3.Connection, scope: QueryScope) -> list[dict[str, Any]]:
    """@brief 按场景本地日与九类调用分类统计令牌用量、缓存命中率与压测次数。"""
    where_sql, params = _scope_where(scope)
    rows = conn.execute(
        f"SELECT local_date, call_class, COUNT(*), "
        f"SUM(CASE WHEN resp_seq IS NOT NULL AND is_error = 0 THEN 1 ELSE 0 END), "
        f"COALESCE(SUM(prompt_tokens), 0), COALESCE(SUM(cached_tokens), 0), "
        f"COALESCE(SUM(uncached_tokens), 0), COALESCE(SUM(completion_tokens), 0) "
        f"FROM model_calls {where_sql} GROUP BY local_date, call_class ORDER BY local_date ASC",
        params,
    ).fetchall()
    comp_rows = dict(conn.execute(
        f"SELECT local_date, COALESCE(SUM(has_compaction), 0) FROM wakeup_sessions {where_sql} GROUP BY local_date",
        params,
    ).fetchall())
    days: dict[str, dict[str, Any]] = {}
    for l_date, c_cls, reqs, resps, p_tok, c_tok, u_tok, out_tok in rows:
        day = days.setdefault(l_date, {
            "local_date": l_date,
            "by_class": {name: _empty_class_bucket() for name in CALL_CLASSES},
            "prompt_tokens": 0, "cached_tokens": 0, "uncached_tokens": 0, "completion_tokens": 0,
            "cache_hit_ratio": None, "compaction_count": int(comp_rows.get(l_date, 0)),
            "truncation_retry_count": 0,
        })
        bucket_key = c_cls if c_cls in CALL_CLASSES else "unrecognized"
        bucket = day["by_class"].setdefault(bucket_key, _empty_class_bucket())
        bucket["requests"] += int(reqs)
        bucket["responses"] += int(resps)
        bucket["prompt_tokens"] += int(p_tok)
        bucket["cached_tokens"] += int(c_tok)
        bucket["uncached_tokens"] += int(u_tok)
        bucket["completion_tokens"] += int(out_tok)
        day["prompt_tokens"] += int(p_tok)
        day["cached_tokens"] += int(c_tok)
        day["uncached_tokens"] += int(u_tok)
        day["completion_tokens"] += int(out_tok)
        if c_cls == "truncation_retry":
            day["truncation_retry_count"] += int(reqs)
    for day in days.values():
        if day["prompt_tokens"] > 0:
            day["cache_hit_ratio"] = round(day["cached_tokens"] / day["prompt_tokens"], 6)
    return [days[k] for k in sorted(days)]


def _rejection_leaderboard(conn: sqlite3.Connection, scope: QueryScope) -> list[dict[str, Any]]:
    """@brief 按错误码聚合动作拒绝次数、最新现场唤醒及示例原因。"""
    where_sql, params = _scope_where(scope)
    rows = conn.execute(
        f"SELECT error_code, agent_id, event_seq, wakeup_id, reason FROM action_rejections {where_sql} "
        f"ORDER BY event_seq ASC",
        params,
    ).fetchall()
    grouped: dict[str, dict[str, Any]] = {}
    for code, aid, seq, wid, reason in rows:
        entry = grouped.setdefault(code, {
            "error_code": code, "count": 0, "latest_seq": seq,
            "latest_wakeup_id": wid, "sample_reason": reason, "agent_ids": set(),
        })
        entry["count"] += 1
        entry["latest_seq"] = seq
        entry["latest_wakeup_id"] = wid
        entry["sample_reason"] = reason
        entry["agent_ids"].add(aid)
    result = [
        {**v, "agent_ids": sorted(v["agent_ids"])}
        for v in grouped.values()
    ]
    result.sort(key=lambda item: (-item["count"], item["error_code"]))
    return result


def _activity_breakdown(conn: sqlite3.Connection, scope: QueryScope) -> list[dict[str, Any]]:
    """@brief 汇总视口内各活动类型的频次与重叠时长。"""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.start is not None:
        clauses.append("ended_at >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append("started_at <= ?")
        params.append(int(scope.end))
    if scope.agent_id is not None:
        clauses.append("agent_id = ?")
        params.append(int(scope.agent_id))
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(f"SELECT kind, started_at, ended_at FROM activities {where_sql}", params).fetchall()
    totals: dict[str, dict[str, Any]] = {}
    for kind, s_at, e_at in rows:
        eff_s = max(s_at, int(scope.start)) if scope.start is not None else s_at
        eff_e = min(e_at, int(scope.end)) if scope.end is not None else e_at
        dur = max(0, eff_e - eff_s)
        entry = totals.setdefault(kind, {
            "kind": kind, "label": ACTIVITY_KIND_LABELS.get(kind, kind), "count": 0, "total_seconds": 0,
        })
        entry["count"] += 1
        entry["total_seconds"] += dur
    return sorted(totals.values(), key=lambda item: (-item["total_seconds"], -item["count"], item["kind"]))


def query_overview(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]:
    """@brief 查询选定视口与人物的宏观诊断总览、日度模型用量与拒绝排行榜。"""
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        return {
            "summary": _overview_summary(conn, layout, scope),
            "daily_model_usage": _daily_model_usage(conn, scope),
            "rejection_leaderboard": _rejection_leaderboard(conn, scope),
            "activity_breakdown": _activity_breakdown(conn, scope),
        }
    except Exception as error:
        logging.error("Overview query failed: %s", error)
        raise
    finally:
        conn.close()


def _query_digests_and_plans(
    conn: sqlite3.Connection,
    where_sql: str,
    params: list[Any],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """@brief 查询年/月/日回顾与今日计划记录。"""
    digests: dict[str, list[dict[str, Any]]] = {"year": [], "month": [], "day": []}
    for seq, aid, ts, tier, period, d_json, f_json in conn.execute(
        f"SELECT event_seq, agent_id, occurred_at, tier, period, digests_json, fallback_json "
        f"FROM memory_digests {where_sql} ORDER BY occurred_at ASC, event_seq ASC", params
    ):
        digests.setdefault(tier, []).append({
            "event_seq": seq, "agent_id": aid, "occurred_at": ts, "tier": tier, "period": period,
            "digests": json.loads(d_json), "fallback": json.loads(f_json),
        })
    day_plans = [
        {"event_seq": r[0], "agent_id": r[1], "local_date": r[2], "occurred_at": r[3],
         "plan_date": r[4], "goals": json.loads(r[5]), "source_event_ids": json.loads(r[6]),
         "is_revision": bool(r[7])}
        for r in conn.execute(
            f"SELECT event_seq, agent_id, local_date, occurred_at, plan_date, goals_json, "
            f"source_event_ids_json, is_revision FROM day_plans {where_sql} ORDER BY event_seq ASC", params
        )
    ]
    return digests, day_plans


def _query_errands_and_episodes(
    conn: sqlite3.Connection,
    where_sql: str,
    params: list[Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """@brief 查询个人事务生命周期与记忆自述事件列表。"""
    errands = [
        {"id": r[0], "event_seq": r[1], "agent_id": r[2], "occurred_at": r[3], "errand_id": r[4],
         "name": r[5], "product_id": r[6], "kind": r[7], "status_text": r[8], "detail": json.loads(r[9])}
        for r in conn.execute(
            f"SELECT id, event_seq, agent_id, occurred_at, errand_id, name, product_id, kind, "
            f"status_text, detail_json FROM errand_lifecycle {where_sql} ORDER BY event_seq ASC, id ASC", params
        )
    ]
    episodes = [
        {"event_seq": r[0], "agent_id": r[1], "occurred_at": r[2], "wakeup_id": r[3],
         "operation": r[4], "episodes": json.loads(r[5]), "verified_event_ids": json.loads(r[6])}
        for r in conn.execute(
            f"SELECT event_seq, agent_id, occurred_at, wakeup_id, operation, episodes_json, "
            f"verified_event_ids_json FROM memory_episodes {where_sql} ORDER BY event_seq ASC", params
        )
    ]
    return errands, episodes


def query_memories(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]:
    """@brief 查询视口内年/月/日回顾、今日计划、个人事务、记忆自述与工作区 MEMORY.md。"""
    where_sql, params = _scope_where(scope)
    names = sources.read_agent_names(layout.identity)
    target_ids = [scope.agent_id] if scope.agent_id is not None else sorted(layout.identity.agent_ids)
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        digests, day_plans = _query_digests_and_plans(conn, where_sql, params)
        errands, episodes = _query_errands_and_episodes(conn, where_sql, params)
    except Exception as error:
        logging.error("Memories query failed: %s", error)
        raise
    finally:
        conn.close()
    memory_md = [
        {"agent_id": aid, "name": names.get(aid, f"agent {aid}"),
         "content": sources.read_agent_memory_md(layout.identity, aid)}
        for aid in target_ids
    ]
    return {"digests": digests, "day_plans": day_plans, "errands": errands,
            "episodes": episodes, "memory_md": memory_md}


def _query_ledger_and_orders(
    conn: sqlite3.Connection,
    scope: QueryScope,
    eff_cursor: int,
    eff_limit: int,
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]], int]:
    """@brief 查询分页账户流水与订单履约索引。"""
    l_where, l_params = _scope_where(scope, "occurred_at", "agent_id")
    o_where, o_params = _scope_where(scope, "created_at", "agent_id")
    ledger_total = int(conn.execute(f"SELECT COUNT(*) FROM ledger_entries {l_where}", l_params).fetchone()[0])
    ledger = [
        {"id": r[0], "event_seq": r[1], "occurred_at": r[2], "account": r[3], "agent_id": r[4],
         "delta_fen": r[5], "balance_after_fen": r[6], "kind": r[7], "detail_text": r[8]}
        for r in conn.execute(
            f"SELECT id, event_seq, occurred_at, account, agent_id, delta_fen, balance_after_fen, "
            f"kind, detail_text FROM ledger_entries {l_where} ORDER BY occurred_at ASC, id ASC LIMIT ? OFFSET ?",
            [*l_params, eff_limit, eff_cursor],
        )
    ]
    orders_total = int(conn.execute(f"SELECT COUNT(*) FROM orders_index {o_where}", o_params).fetchone()[0])
    orders = [
        {"order_id": r[0], "agent_id": r[1], "goods_id": r[2], "app_id": r[3], "payment_app_id": r[4],
         "store_id": r[5], "fulfillment": r[6], "total_price_fen": r[7], "delivery_fee_fen": r[8],
         "created_at": r[9], "arrived_at": r[10], "received_at": r[11], "weather_delay_seconds": r[12],
         "late_by_seconds": r[13], "quality": r[14], "source_event_seq": r[15]}
        for r in conn.execute(
            f"SELECT order_id, agent_id, goods_id, app_id, payment_app_id, store_id, fulfillment, "
            f"total_price_fen, delivery_fee_fen, created_at, arrived_at, received_at, "
            f"weather_delay_seconds, late_by_seconds, quality, source_event_seq FROM orders_index {o_where} "
            f"ORDER BY created_at ASC, source_event_seq ASC LIMIT ? OFFSET ?",
            [*o_params, eff_limit, eff_cursor],
        )
    ]
    return ledger, ledger_total, orders, orders_total


def query_commerce(
    layout: CacheLayout,
    scope: QueryScope,
    cursor: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """@brief 分页查询视口内全量账户流水、订单履约与饮食胃口时序。"""
    eff_cursor = max(0, int(cursor))
    eff_limit = max(1, min(500, int(limit)))
    d_where, d_params = _scope_where(scope, "occurred_at", "agent_id")
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        ledger, ledger_total, orders, orders_total = _query_ledger_and_orders(conn, scope, eff_cursor, eff_limit)
        diet_total = int(conn.execute(f"SELECT COUNT(*) FROM diet_palate_events {d_where}", d_params).fetchone()[0])
        diet = [
            {"event_seq": r[0], "agent_id": r[1], "occurred_at": r[2], "source_kind": r[3],
             "goods_or_content_id": r[4], "display_name": r[5], "store_id": r[6], "store_name": r[7],
             "quality": r[8], "palate_verdict": r[9], "applied_delta": r[10],
             "weather_delay_seconds": r[11], "late_by_seconds": r[12]}
            for r in conn.execute(
                f"SELECT event_seq, agent_id, occurred_at, source_kind, goods_or_content_id, display_name, "
                f"store_id, store_name, quality, palate_verdict, applied_delta, weather_delay_seconds, "
                f"late_by_seconds FROM diet_palate_events {d_where} ORDER BY occurred_at ASC, event_seq ASC "
                f"LIMIT ? OFFSET ?",
                [*d_params, eff_limit, eff_cursor],
            )
        ]
        next_c = eff_cursor + len(ledger) if eff_cursor + len(ledger) < ledger_total else None
        return {
            "ledger": ledger, "ledger_total": ledger_total, "next_cursor": next_c,
            "orders": orders, "orders_total": orders_total,
            "diet_palate": diet, "diet_palate_total": diet_total,
        }
    except Exception as error:
        logging.error("Commerce query failed: %s", error)
        raise
    finally:
        conn.close()


def _events_filter_sql(scope: QueryScope, filters: dict[str, Any]) -> tuple[str, list[Any]]:
    """@brief 构造事件流服务端分页过滤条件，支持 #序号 精确跳转与关键词检索。"""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.start is not None:
        clauses.append("occurred_at >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append("occurred_at <= ?")
        params.append(int(scope.end))
    if scope.agent_id is not None:
        clauses.append("agent_id = ?")
        params.append(int(scope.agent_id))
    raw_types = filters.get("types")
    type_list = (
        [t.strip() for t in raw_types.split(",") if t.strip()]
        if isinstance(raw_types, str) else list(raw_types or [])
    )
    if type_list:
        ph = ",".join("?" for _ in type_list)
        clauses.append(f"event_type IN ({ph})")
        params.extend(type_list)
    q = str(filters.get("q") or "").strip()
    if q:
        if q.startswith("#") and q[1:].isascii() and q[1:].isdigit():
            clauses.append("event_seq = ?")
            params.append(int(q[1:]))
        else:
            clauses.append("(event_id LIKE ? OR summary_text LIKE ? OR wakeup_id LIKE ? OR activity_id LIKE ?)")
            like_q = f"%{q}%"
            params.extend([like_q, like_q, like_q, like_q])
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def query_events(
    layout: CacheLayout,
    scope: QueryScope,
    filters: dict[str, Any],
) -> dict[str, Any]:
    """@brief 分页检索轻量事件骨架流。"""
    eff_cursor = max(0, int(filters.get("cursor", 0) or 0))
    eff_limit = max(1, min(500, int(filters.get("limit", 100) or 100)))
    where_sql, params = _events_filter_sql(scope, filters)
    names = sources.read_agent_names(layout.identity)
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        total = int(conn.execute(f"SELECT COUNT(*) FROM event_index {where_sql}", params).fetchone()[0])
        rows = conn.execute(
            f"SELECT event_seq, occurred_at, agent_id, event_type, wakeup_id, activity_id, "
            f"summary_text, error_flag FROM event_index {where_sql} "
            f"ORDER BY event_seq ASC LIMIT ? OFFSET ?",
            [*params, eff_limit, eff_cursor],
        ).fetchall()
        items = [
            {
                "event_seq": r[0], "occurred_at": r[1], "agent_id": r[2],
                "agent_name": names.get(r[2], f"agent {r[2]}") if r[2] is not None else None,
                "event_type": r[3], "wakeup_id": r[4], "activity_id": r[5],
                "summary_text": r[6], "error_flag": r[7],
            }
            for r in rows
        ]
        next_cursor = eff_cursor + len(items) if eff_cursor + len(items) < total else None
        return {"items": items, "total": total, "next_cursor": next_cursor}
    except Exception as error:
        logging.error("Events query failed: %s", error)
        raise
    finally:
        conn.close()


def query_event_detail(layout: CacheLayout, event_seq: int) -> dict[str, Any]:
    """@brief 按事件序号从源库解码观察分件或按字节偏移水合单条完整事件 JSON。"""
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        row = conn.execute(
            "SELECT wakeup_id, activity_id, byte_offset, byte_length FROM event_index WHERE event_seq = ?",
            (int(event_seq),),
        ).fetchone()
    except Exception as error:
        logging.error("Event index lookup failed for seq %s: %s", event_seq, error)
        raise
    finally:
        conn.close()
    if row is None:
        logging.error("Event seq %s not found in index", event_seq)
        raise ViewerNotFoundError(f"Event {event_seq} not found")
    raw_event = sources.read_raw_event(layout.identity, int(event_seq), row[2], row[3])
    return {"event": raw_event, "wakeup_id": row[0], "activity_id": row[1]}


def _strip_sql_comments(sql: str) -> str:
    """@brief 剥离前导行注释与块注释以识别实际语句首词。"""
    s = sql.lstrip()
    while s:
        if s.startswith("--"):
            nl = s.find("\n")
            s = "" if nl == -1 else s[nl + 1:].lstrip()
        elif s.startswith("/*"):
            end = s.find("*/")
            if end == -1:
                return ""
            s = s[end + 2:].lstrip()
        else:
            break
    return s


def _skip_sql_token(sql: str, idx: int) -> int:
    """@brief 跳过 SQL 引号字面量或注释段，返回段末之后索引。"""
    ch = sql[idx]
    if sql.startswith("--", idx):
        nl = sql.find("\n", idx + 2)
        return len(sql) if nl == -1 else nl + 1
    if sql.startswith("/*", idx):
        end = sql.find("*/", idx + 2)
        return len(sql) if end == -1 else end + 2
    if ch in ("'", '"', "`"):
        pos = idx + 1
        while pos < len(sql):
            if sql[pos] == ch:
                if pos + 1 < len(sql) and sql[pos + 1] == ch:
                    pos += 2
                    continue
                return pos + 1
            pos += 1
        return len(sql)
    if ch == "[":
        end = sql.find("]", idx + 1)
        return len(sql) if end == -1 else end + 1
    return idx + 1


def _has_interior_semicolon(sql: str) -> bool:
    """@brief 检测 SQL 引号字面量与注释之外是否存在分隔多条语句的分号。"""
    idx = 0
    length = len(sql)
    while idx < length:
        ch = sql[idx]
        if ch in ("'", '"', "`", "[") or sql.startswith("--", idx) or sql.startswith("/*", idx):
            idx = _skip_sql_token(sql, idx)
            continue
        if ch == ";":
            return bool(_strip_sql_comments(sql[idx + 1:]))
        idx += 1
    return False


def _validate_sql_text(sql_text: str) -> str:
    """@brief 执行 SQL 文本守卫：仅允许单条 SELECT / WITH / EXPLAIN 查询。"""
    if not isinstance(sql_text, str):
        logging.error("SQL query text must be a string")
        raise ViewerBadRequestError("SQL query must be a string")
    cleaned = sql_text.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    if not cleaned:
        logging.error("Empty SQL query rejected")
        raise ViewerBadRequestError("SQL query must not be empty")
    if _has_interior_semicolon(cleaned):
        logging.error("Multi-statement SQL rejected")
        raise ViewerForbiddenError("Multiple SQL statements are forbidden")
    head = _strip_sql_comments(cleaned)
    match = re.match(r"^([A-Za-z_]+)", head)
    if match is None or match.group(1).upper() not in _ALLOWED_SQL_KEYWORDS:
        kw = match.group(1) if match else "<empty>"
        logging.error("Non-readonly SQL statement rejected: %s", kw)
        raise ViewerForbiddenError("Only SELECT, WITH, or EXPLAIN read-only queries are allowed")
    return cleaned


def _sql_readonly_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    dbname: str | None,
    source: str | None,
) -> int:
    """@brief SQLite 引擎级白名单授权回调，拒绝一切写入、附加库与 PRAGMA 操作。"""
    del arg1, arg2, dbname, source
    return sqlite3.SQLITE_OK if action in _ALLOWED_SQLITE_OPS else sqlite3.SQLITE_DENY


def _normalize_sql_cell(value: Any) -> Any:
    """@brief 将 SQLite 单元格中的二进制字节转换为可 JSON 序列化的文本表示。"""
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError as error:
            logging.error("Failed to decode SQLite BLOB cell as UTF-8: %s", error)
            return f"0x{value.hex()}"
    return value


def _open_sql_readonly(db_path: Path) -> sqlite3.Connection:
    """@brief 以严格只读 URI、query_only 与白名单授权器打开 SQL 目标数据库。"""
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=_SQL_TIMEOUT_SECONDS)
    except sqlite3.Error as error:
        logging.error("Failed to open SQLite database for SQL console: %s", error)
        raise ViewerSourceError("Failed to open SQLite database read-only") from error
    try:
        conn.execute("PRAGMA query_only=ON;")
        conn.set_authorizer(_sql_readonly_authorizer)
        return conn
    except sqlite3.Error as error:
        conn.close()
        logging.error("Failed to configure read-only SQLite connection: %s", error)
        raise ViewerSourceError("Failed to configure read-only SQLite connection") from error


def execute_readonly_sql(
    layout: CacheLayout,
    sql_text: str,
    target: str = "index",
) -> dict[str, Any]:
    """@brief 在双重防写守卫、引擎授权白名单及超时中断保护下执行只读 SQL 审计。"""
    if target not in ("index", "run"):
        logging.error("Invalid SQL target: %r", target)
        raise ViewerBadRequestError("SQL target must be 'index' or 'run'")
    if target == "run" and layout.identity.source_kind != "run":
        logging.error("Run database SQL target is unavailable for export directories")
        raise ViewerForbiddenError("Run database SQL target is unavailable for export directories")
    cleaned = _validate_sql_text(sql_text)
    db_path = layout.cache_path if target == "index" else (layout.identity.root / "footprints.sqlite")
    if not db_path.is_file():
        logging.error("Target SQLite database does not exist: %s", db_path)
        raise ViewerSourceError("Target SQLite database does not exist")
    started = time.monotonic()
    conn = _open_sql_readonly(db_path)
    try:
        conn.set_progress_handler(
            lambda: 1 if (time.monotonic() - started) > _SQL_TIMEOUT_SECONDS else 0,
            10_000,
        )
        cursor = conn.execute(cleaned)
        fetched = cursor.fetchmany(_SQL_MAX_ROWS + 1)
        columns = [desc[0] for desc in (cursor.description or ())]
    except sqlite3.Error as error:
        msg = str(error)
        logging.error("Read-only SQL execution failed (%s): %s", target, msg)
        if "not authorized" in msg.lower():
            raise ViewerForbiddenError(f"SQL operation denied by read-only authorizer: {msg}") from error
        if "interrupted" in msg.lower():
            raise ViewerBadRequestError(f"SQL query timed out after {_SQL_TIMEOUT_SECONDS}s: {msg}") from error
        raise ViewerBadRequestError(f"SQL query failed: {msg}") from error
    finally:
        conn.close()
    truncated = len(fetched) > _SQL_MAX_ROWS
    rows = [[_normalize_sql_cell(cell) for cell in row] for row in fetched[:_SQL_MAX_ROWS]]
    elapsed_ms = round((time.monotonic() - started) * 1000.0, 3)
    return {
        "columns": columns, "rows": rows, "row_count": len(rows),
        "truncated": truncated, "elapsed_ms": elapsed_ms, "target": target,
    }
