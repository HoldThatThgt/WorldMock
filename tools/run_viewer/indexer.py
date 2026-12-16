"""@brief 目录外增量 SQLite 观察索引器：指纹校验、分页增量写入与连续使用重算。"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from worldmock.recording_engine.projections.presentation.display_wording import event_content_id
from worldmock.state.observation.labels import ACTIVITY_KIND_LABELS

from tools.run_viewer.continuous_use import (
    ContinuousUseGroup,
    compute_continuous_uses,
    format_continuation_note,
    format_continuous_mark,
)
from tools.run_viewer.models import (
    CacheLayout,
    RawEventRecord,
    SourceIdentity,
    ViewerBadRequestError,
    ViewerError,
    ViewerSourceError,
)
from tools.run_viewer.sources import iter_source_events, probe_source_head
from tools.run_viewer.wording_adapter import (
    ViewerCatalog,
    render_activity_phrase,
    render_app_name,
    render_goods_name,
    render_location_name,
    render_phone_phrase,
)

#: 工具层名称与阶段标签常量，与 quality.py 保持完全一致。
_CACHE_SCHEMA_VERSION = 3
_SYNC_COMMIT_PAGES = 16
_PLAN_DAY_PURPOSE = "plan_day"
_MEMORY_DIGEST_PURPOSE = "memory_digest"
_SEARCH_SESSION_PURPOSE = "search_session"
_ASSISTANT_SESSION_PURPOSE = "assistant_session"
_CONTENT_FILTER_PURPOSE = "content_filter"
_PURPOSE_CLASS: dict[str, str] = {
    _PLAN_DAY_PURPOSE: "plan_day",
    _MEMORY_DIGEST_PURPOSE: "memory_digest",
    _SEARCH_SESSION_PURPOSE: "search_session",
    _ASSISTANT_SESSION_PURPOSE: "assistant_session",
    _CONTENT_FILTER_PURPOSE: "content_filter",
}
_START_MAIN_TOOL = "start_main_activity"
_REFLECTION_TOOL = "submit_reflection"
_SAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ERRAND_STATUS_LABELS: dict[str, str] = {
    "errand_registered": "已登记",
    "errand_updated": "已更新",
    "errand_cancelled": "已取消",
    "errand_progressed": "推进中",
    "errand_completed": "已办成",
    "errand_reminded": "已提醒",
}
_MEMOP_LABELS: dict[str, str] = {
    "append_episodes": "追加记忆片段",
    "refresh_summary": "更新记忆摘要",
}
_CACHE_DDL = """
CREATE TABLE meta_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    schema_version INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    first_event_id TEXT NOT NULL,
    indexed_through_seq INTEGER NOT NULL,
    indexed_event_id TEXT NOT NULL,
    source_byte_cursor INTEGER NOT NULL DEFAULT 0,
    balance_accumulators_json TEXT NOT NULL DEFAULT '{}',
    timezone TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    agent_ids_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE event_index (
    event_seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    occurred_at INTEGER NOT NULL,
    agent_id INTEGER,
    event_type TEXT NOT NULL,
    wakeup_id TEXT,
    activity_id TEXT,
    action_id TEXT,
    summary_text TEXT NOT NULL,
    error_flag TEXT,
    byte_offset INTEGER,
    byte_length INTEGER
);
CREATE INDEX idx_event_time ON event_index(occurred_at, event_seq);
CREATE INDEX idx_event_agent_time ON event_index(agent_id, occurred_at, event_seq);
CREATE INDEX idx_event_type_time ON event_index(event_type, occurred_at, event_seq);
CREATE INDEX idx_event_wakeup ON event_index(wakeup_id, event_seq);
CREATE INDEX idx_event_activity ON event_index(activity_id, event_seq);
CREATE TABLE activities (
    activity_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    slot TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    planned_duration_seconds INTEGER,
    status TEXT NOT NULL,
    app_id TEXT,
    location_id TEXT,
    destination_id TEXT,
    travel_method_id TEXT,
    query_text TEXT,
    prompt_text TEXT,
    order_ids_json TEXT NOT NULL DEFAULT '[]',
    accept_seq INTEGER,
    continuous_group_id TEXT,
    continuous_mark TEXT NOT NULL DEFAULT '—',
    continuous_label TEXT,
    display_label TEXT NOT NULL
);
CREATE INDEX idx_act_agent_time ON activities(agent_id, started_at, ended_at);
CREATE TABLE activity_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id TEXT NOT NULL,
    agent_id INTEGER NOT NULL,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER NOT NULL,
    progress_seq INTEGER NOT NULL,
    content_id TEXT,
    completion_food_json TEXT
);
CREATE INDEX idx_seg_agent_time ON activity_segments(agent_id, start_ts, end_ts);
CREATE INDEX idx_seg_act ON activity_segments(activity_id, start_ts);
CREATE TABLE location_stays (
    session_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    city_id TEXT,
    location_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    entry_kind TEXT NOT NULL,
    entered_at INTEGER NOT NULL,
    left_at INTEGER
);
CREATE INDEX idx_stay_agent_time ON location_stays(agent_id, entered_at);
CREATE TABLE wakeup_sessions (
    wakeup_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    start_seq INTEGER NOT NULL,
    end_seq INTEGER NOT NULL,
    wake_reasons_json TEXT NOT NULL,
    location_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    has_compaction INTEGER NOT NULL DEFAULT 0,
    sub_session_kind TEXT
);
CREATE INDEX idx_wakeup_agent_time ON wakeup_sessions(agent_id, occurred_at);
CREATE INDEX idx_wakeup_time ON wakeup_sessions(occurred_at);
CREATE TABLE model_calls (
    req_seq INTEGER PRIMARY KEY,
    resp_seq INTEGER,
    req_event_id TEXT NOT NULL,
    wakeup_id TEXT,
    activity_id TEXT,
    agent_id INTEGER,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    call_class TEXT NOT NULL,
    purpose TEXT,
    model TEXT,
    prompt_tokens INTEGER,
    cached_tokens INTEGER,
    uncached_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    reasoning_tokens INTEGER,
    is_error INTEGER NOT NULL DEFAULT 0,
    has_reasoning INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_mc_time_agent ON model_calls(occurred_at, agent_id);
CREATE INDEX idx_mc_wakeup ON model_calls(wakeup_id, req_seq);
CREATE INDEX idx_mc_class ON model_calls(call_class, local_date);
CREATE TABLE body_points (
    seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    energy_kcal REAL,
    sleep_deficit_hours REAL,
    relaxation_need REAL,
    social_need REAL,
    balance_fen INTEGER
);
CREATE INDEX idx_body_agent_time ON body_points(agent_id, occurred_at);
CREATE TABLE ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_seq INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    account TEXT NOT NULL,
    agent_id INTEGER,
    delta_fen INTEGER NOT NULL,
    balance_after_fen INTEGER NOT NULL,
    kind TEXT NOT NULL,
    detail_text TEXT NOT NULL
);
CREATE INDEX idx_ledger_time ON ledger_entries(occurred_at, id);
CREATE INDEX idx_ledger_account ON ledger_entries(account, event_seq);
CREATE TABLE diet_palate_events (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    source_kind TEXT NOT NULL,
    goods_or_content_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    store_id TEXT,
    store_name TEXT,
    quality TEXT,
    palate_verdict TEXT,
    applied_delta REAL,
    weather_delay_seconds INTEGER,
    late_by_seconds INTEGER
);
CREATE INDEX idx_diet_agent_time ON diet_palate_events(agent_id, occurred_at);
CREATE TABLE memory_digests (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    tier TEXT NOT NULL,
    period TEXT NOT NULL,
    digests_json TEXT NOT NULL,
    fallback_json TEXT NOT NULL
);
CREATE INDEX idx_digest_agent ON memory_digests(agent_id, tier, period);
CREATE TABLE city_weather (
    city_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    condition TEXT NOT NULL,
    speed_factor REAL NOT NULL,
    PRIMARY KEY (city_id, local_date)
);
CREATE TABLE day_plans (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    plan_date TEXT NOT NULL,
    goals_json TEXT NOT NULL,
    source_event_ids_json TEXT NOT NULL,
    is_revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_plan_agent ON day_plans(agent_id, plan_date, event_seq);
CREATE TABLE errand_lifecycle (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_seq INTEGER NOT NULL,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    errand_id TEXT NOT NULL,
    name TEXT NOT NULL,
    product_id TEXT,
    kind TEXT NOT NULL,
    status_text TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
CREATE INDEX idx_errand_agent ON errand_lifecycle(agent_id, errand_id, event_seq);
CREATE TABLE memory_episodes (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    wakeup_id TEXT,
    operation TEXT NOT NULL,
    episodes_json TEXT NOT NULL,
    verified_event_ids_json TEXT NOT NULL
);
CREATE INDEX idx_ep_agent_time ON memory_episodes(agent_id, occurred_at);
CREATE TABLE orders_index (
    order_id TEXT PRIMARY KEY,
    agent_id INTEGER,
    goods_id TEXT NOT NULL,
    app_id TEXT,
    payment_app_id TEXT,
    store_id TEXT,
    fulfillment TEXT,
    total_price_fen INTEGER,
    delivery_fee_fen INTEGER,
    created_at INTEGER,
    arrived_at INTEGER,
    received_at INTEGER,
    weather_delay_seconds INTEGER,
    late_by_seconds INTEGER,
    quality TEXT,
    source_event_seq INTEGER NOT NULL
);
CREATE INDEX idx_orders_agent_time ON orders_index(agent_id, created_at);
CREATE TABLE action_rejections (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    wakeup_id TEXT,
    action_id TEXT,
    error_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    fix TEXT,
    next_step TEXT
);
CREATE INDEX idx_rej_code ON action_rejections(error_code, occurred_at);
CREATE INDEX idx_rej_agent_time ON action_rejections(agent_id, occurred_at);
"""


@dataclass
class _SyncState:
    """@brief 单次增量同步会话的可变上下文与缓存句柄。"""

    #: 缓存库可写连接。
    conn: sqlite3.Connection
    #: 容错冻结目录名称表。
    catalog: ViewerCatalog
    #: 运行时区对象。
    tz: ZoneInfo
    #: 按账户累积的余额（分）。
    balance_accumulators: dict[str, int]
    #: 订单身份到订单字段字典的本地缓存。
    orders_cache: dict[str, dict[str, Any]]
    #: 本批内 call_id 到 req_seq 的映射。
    req_by_call_id: dict[str, int] = field(default_factory=dict)
    #: 本批内 (agent_id, wakeup_id) 到前次协议纠错码的映射。
    feedback_by_wakeup: dict[tuple[int | None, str], str | None] = field(default_factory=dict)
    #: 本批内发生变动的活动身份集合。
    touched_activities: set[str] = field(default_factory=set)
    #: 本批内是否新增或更新了订单记录。
    orders_updated: bool = False


def _assert_cache_outside_source(cache_path: Path, source_root: Path) -> None:
    """@brief 校验缓存路径绝不位于目标数据源目录内部或与之重合。"""
    resolved_cache = Path(cache_path).resolve()
    resolved_root = Path(source_root).resolve()
    if resolved_cache == resolved_root or resolved_cache.is_relative_to(resolved_root):
        logging.error(
            "Cache path %s must not be inside or equal to source directory %s",
            resolved_cache,
            resolved_root,
        )
        raise ViewerBadRequestError("Cache path must not be inside or equal to source directory")


def build_cache_path(identity: SourceIdentity, cache_dir: Path) -> Path:
    """@brief 按 run_id、数据源类型与规范路径摘要生成目录外 SQLite 缓存文件路径。"""
    _assert_cache_outside_source(cache_dir, identity.root)
    digest = hashlib.sha256(str(identity.root.resolve()).encode("utf-8")).hexdigest()[:12]
    safe_run = _SAFE_RUN_ID_RE.sub("_", identity.run_id).strip("_") or "run"
    return Path(cache_dir).resolve() / f"{safe_run}-{identity.source_kind}-{digest}.sqlite"


def open_cache_ro(cache_path: Path) -> sqlite3.Connection:
    """@brief 以严格 URI 只读与 query_only 模式打开目录外观察索引库。"""
    resolved = Path(cache_path).resolve()
    if not resolved.is_file():
        logging.error("Cache database does not exist: %s", resolved)
        raise ViewerSourceError(f"Cache database does not exist: {resolved}")
    try:
        conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=10.0)
    except sqlite3.Error as error:
        logging.error("Failed to open cache database read-only: %s", error)
        raise ViewerSourceError("Failed to open cache database read-only") from error
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON;")
    except sqlite3.Error as error:
        conn.close()
        logging.error("Failed to enforce query_only on cache database: %s", error)
        raise ViewerSourceError("Failed to enforce query_only on cache database") from error
    return conn


def classify_model_call(req_event: dict, prev_feedback_code: str | None) -> str:
    """@brief 与 quality.py 同口径判定单次模型请求的十类调用分类。"""
    data = req_event.get("data") if isinstance(req_event.get("data"), Mapping) else req_event
    purpose = data.get("purpose")
    request = data.get("request")
    if purpose in _PURPOSE_CLASS:
        return _PURPOSE_CLASS[purpose]
    if purpose is not None or not isinstance(request, Mapping):
        return "unrecognized"
    tools = request.get("tools")
    names = [
        item["function"].get("name")
        for item in tools
        if isinstance(item, Mapping) and isinstance(item.get("function"), Mapping)
    ] if isinstance(tools, list) else []
    if prev_feedback_code == "OUTPUT_TRUNCATED" and _START_MAIN_TOOL in names:
        if request.get("tool_choice") in ("auto", "required"):
            return "truncation_retry"
    if request.get("purpose") is None and request.get("tool_choice") == "auto" and _START_MAIN_TOOL in names:
        messages = request.get("messages")
        roles = [msg.get("role") if isinstance(msg, Mapping) else None for msg in messages] if isinstance(
            messages, list) else []
        if roles == ["system", "user"]:
            return "fresh_decision_turn"
        return "turn_with_history" if len(roles) > 2 else "unrecognized"
    if not names:
        return "consolidation"
    return "reflection" if names == [_REFLECTION_TOOL] else "unrecognized"


def _read_cached_meta(cache_path: Path) -> dict[str, Any] | None:
    """@brief 只读读取既有缓存库的 meta_state 行，缺失或损坏时返回 None。"""
    if not cache_path.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = open_cache_ro(cache_path)
        row = conn.execute(
            "SELECT schema_version, run_id, source_kind, first_event_id, indexed_through_seq, "
            "indexed_event_id, source_byte_cursor, balance_accumulators_json FROM meta_state WHERE singleton = 1"
        ).fetchone()
        if row is None or int(row[0]) != _CACHE_SCHEMA_VERSION:
            return None
        return {
            "run_id": row[1], "source_kind": row[2], "first_event_id": row[3],
            "indexed_through_seq": int(row[4]), "indexed_event_id": row[5],
            "source_byte_cursor": int(row[6]), "balance_accumulators": json.loads(row[7] or "{}"),
        }
    except (ViewerError, sqlite3.Error, json.JSONDecodeError, ValueError) as error:
        logging.error("Cached meta_state is invalid or unreadable: %s", error)
        return None
    finally:
        if conn is not None:
            conn.close()


def _fingerprint_matches(meta: dict[str, Any] | None, identity: SourceIdentity, head: Mapping[str, Any]) -> bool:
    """@brief 核对缓存五元组指纹与数据源探针是否完全一致。"""
    if meta is None:
        return False
    if meta["run_id"] != identity.run_id or meta["source_kind"] != identity.source_kind:
        return False
    cached_seq = meta["indexed_through_seq"]
    if cached_seq > head["latest_seq"]:
        return False
    if cached_seq == 0:
        return meta["first_event_id"] == "" and meta["indexed_event_id"] == ""
    return (
        meta["first_event_id"] == head["first_event_id"]
        and meta["indexed_event_id"] == head["check_event_id"]
    )


def _remove_cache_files(cache_path: Path) -> None:
    """@brief 清理过期或损坏的缓存 SQLite 文件及其 WAL/SHM 伴生文件。"""
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{cache_path}{suffix}")
        if candidate.exists():
            try:
                candidate.unlink()
            except OSError as error:
                logging.error("Failed to delete stale cache file %s: %s", candidate, error)
                raise ViewerSourceError(f"Failed to delete stale cache file: {candidate}") from error


def _init_cache_db(cache_path: Path, source_root: Path | None = None) -> None:
    """@brief 创建全新目录外缓存库并初始化 WAL 模式与全部 17 张观察索引表。"""
    if source_root is not None:
        _assert_cache_outside_source(cache_path, source_root)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _remove_cache_files(cache_path)
    conn = sqlite3.connect(str(cache_path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.executescript(_CACHE_DDL)
        conn.commit()
    except sqlite3.Error as error:
        logging.error("Failed to initialize cache schema: %s", error)
        raise ViewerSourceError("Failed to initialize cache schema") from error
    finally:
        conn.close()


def _write_meta_state(
    conn: sqlite3.Connection, identity: SourceIdentity, cursor_info: tuple[str, int, str, int],
    balances: Mapping[str, int],
) -> None:
    """@brief 在当前事务内原子写入或更新 meta_state 单行水位与余额累加器。"""
    first_event_id, indexed_seq, indexed_event_id, byte_cursor = cursor_info
    conn.execute(
        "INSERT OR REPLACE INTO meta_state VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _CACHE_SCHEMA_VERSION, identity.run_id, identity.source_kind, first_event_id, indexed_seq,
            indexed_event_id, byte_cursor, json.dumps(dict(balances), ensure_ascii=False), identity.timezone,
            identity.window_start, identity.window_end, json.dumps(list(identity.agent_ids)),
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def _load_orders_cache(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """@brief 从既有缓存库加载 orders_index 至内存，供增量同步渲染购买写法。"""
    rows = conn.execute(
        "SELECT order_id, agent_id, goods_id, app_id, payment_app_id, store_id, fulfillment, "
        "total_price_fen, delivery_fee_fen, created_at, arrived_at, received_at, "
        "weather_delay_seconds, late_by_seconds, quality FROM orders_index"
    ).fetchall()
    return {
        row[0]: {
            "order_id": row[0], "agent_id": row[1], "goods_id": row[2], "app_id": row[3],
            "payment_app_id": row[4], "store_id": row[5], "fulfillment": row[6],
            "total_price_fen": row[7], "delivery_fee_fen": row[8], "created_at": row[9],
            "arrived_at": row[10], "received_at": row[11], "weather_delay_seconds": row[12],
            "late_by_seconds": row[13], "quality": row[14],
        }
        for row in rows
    }


def _nonneg_int(value: Any) -> int | None:
    """@brief 若值为非负严格整数则返回，否则返回 None。"""
    return value if type(value) is int and value >= 0 else None


def _extract_reasoning(response: Any) -> int:
    """@brief 检查模型响应两个兼容路径中是否含非空思考正文。"""
    if not isinstance(response, Mapping):
        return 0
    choices = response.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    msg = first.get("message") if isinstance(first, Mapping) else None
    if not isinstance(msg, Mapping):
        return 0
    direct = msg.get("reasoning_content")
    if isinstance(direct, str) and direct.strip():
        return 1
    psf = msg.get("provider_specific_fields")
    nested = psf.get("reasoning_content") if isinstance(psf, Mapping) else None
    return 1 if isinstance(nested, str) and nested.strip() else 0


def _ensure_wakeup_row(state: _SyncState, event: Mapping[str, Any], wakeup_id: str) -> None:
    """@brief 若 wakeup_sessions 尚无该唤醒记录则初始化一行并推进末序号。"""
    agent_id = event.get("agent_id")
    if type(agent_id) is not int:
        return
    occurred_at = int(event["occurred_at"])
    seq = int(event["event_seq"])
    local_date = datetime.fromtimestamp(occurred_at, state.tz).date().isoformat()
    state.conn.execute(
        "INSERT OR IGNORE INTO wakeup_sessions "
        "(wakeup_id, agent_id, local_date, occurred_at, start_seq, end_seq, wake_reasons_json) "
        "VALUES (?, ?, ?, ?, ?, ?, '[]')",
        (wakeup_id, agent_id, local_date, occurred_at, seq, seq),
    )
    state.conn.execute(
        "UPDATE wakeup_sessions SET end_seq = MAX(end_seq, ?) WHERE wakeup_id = ?",
        (seq, wakeup_id),
    )


def _record_ledger_changes(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 将事件信封内的账户变动按账户累加并写入 ledger_entries。"""
    changes = event.get("resource_changes")
    if not isinstance(changes, Mapping) or not changes:
        return
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    kind = str(data.get("kind") or event["event_type"])
    detail = str(data.get("detail") or data.get("message") or kind)
    seq, occurred_at = int(event["event_seq"]), int(event["occurred_at"])
    for resource, amount in sorted(changes.items()):
        if not str(resource).startswith("account:") or type(amount) is not int:
            continue
        account = str(resource).removeprefix("account:")
        new_bal = state.balance_accumulators.get(account, 0) + amount
        state.balance_accumulators[account] = new_bal
        acct_agent: int | None = None
        if account.startswith("agent:") and account[6:].isdigit():
            acct_agent = int(account[6:])
        elif account != "external:scenario" and type(event.get("agent_id")) is int:
            acct_agent = int(event["agent_id"])
        state.conn.execute(
            "INSERT INTO ledger_entries "
            "(event_seq, occurred_at, account, agent_id, delta_fen, balance_after_fen, kind, detail_text) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, occurred_at, account, acct_agent, amount, new_bal, kind, detail),
        )


def _upsert_order(
    state: _SyncState, order: Mapping[str, Any], seq: int, delays: tuple[int | None, int | None] = (None, None),
) -> None:
    """@brief 合并写入 orders_index 与内存订单缓存，保留已有延误与品质字段。"""
    oid = str(order["order_id"])
    existing = state.orders_cache.get(oid, {})
    weather_delay = delays[0] if delays[0] is not None else existing.get("weather_delay_seconds")
    late_by = delays[1] if delays[1] is not None else existing.get("late_by_seconds")
    merged = {
        "order_id": oid,
        "agent_id": order.get("agent_id") if order.get("agent_id") is not None else existing.get("agent_id"),
        "goods_id": str(order.get("goods_id") or existing.get("goods_id") or ""),
        "app_id": order.get("app_id") if "app_id" in order else existing.get("app_id"),
        "payment_app_id": order.get("payment_app_id") if "payment_app_id" in order else existing.get("payment_app_id"),
        "store_id": order.get("store_id") if "store_id" in order else existing.get("store_id"),
        "fulfillment": order.get("fulfillment") or existing.get("fulfillment"),
        "total_price_fen": order.get("total_price_fen", existing.get("total_price_fen")),
        "delivery_fee_fen": order.get("delivery_fee_fen", existing.get("delivery_fee_fen")),
        "created_at": order.get("created_at", existing.get("created_at")),
        "arrived_at": order.get("arrived_at", existing.get("arrived_at")),
        "received_at": order.get("received_at", existing.get("received_at")),
        "weather_delay_seconds": weather_delay,
        "late_by_seconds": late_by,
        "quality": existing.get("quality"),
    }
    state.orders_cache[oid] = merged
    state.orders_updated = True
    state.conn.execute(
        "INSERT OR REPLACE INTO orders_index VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            oid, merged["agent_id"], merged["goods_id"], merged["app_id"], merged["payment_app_id"],
            merged["store_id"], merged["fulfillment"], merged["total_price_fen"], merged["delivery_fee_fen"],
            merged["created_at"], merged["arrived_at"], merged["received_at"],
            merged["weather_delay_seconds"], merged["late_by_seconds"], merged["quality"], seq,
        ),
    )


def _upsert_activity(state: _SyncState, snapshot: Mapping[str, Any], event: Mapping[str, Any], seq: int) -> None:
    """@brief 写入或更新 activities 表行并标记该活动待刷新显示标签。"""
    aid = str(snapshot["activity_id"])
    agent_id = int(snapshot.get("agent_id") or event.get("agent_id") or 0)
    kind = str(snapshot.get("kind") or "")
    act_data = snapshot.get("data") if isinstance(snapshot.get("data"), Mapping) else {}
    app_id = act_data.get("app_id")
    slot = "main" if kind in ("travel", "sleep") or (kind == "interact" and app_id is None) else "side"
    started_at = int(snapshot.get("started_at") or event["occurred_at"])
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    iv_end = data.get("interval_end") if event["event_type"] == "activity_progress" else None
    ended_at = int(snapshot.get("ended_at") or iv_end or started_at)
    accept_seq = seq if event["event_type"] == "action_accepted" else None
    order_ids_json = json.dumps(act_data.get("order_ids") or [], ensure_ascii=False)
    existing = state.conn.execute(
        "SELECT started_at, ended_at, accept_seq FROM activities WHERE activity_id = ?", (aid,)
    ).fetchone()
    if existing is not None:
        started_at = min(int(existing[0]), started_at)
        ended_at = max(int(existing[1]), ended_at)
        if existing[2] is not None:
            accept_seq = int(existing[2])
    label = render_activity_phrase(state.catalog, snapshot, [act_data.get("content_id")], state.orders_cache)
    state.conn.execute(
        "INSERT OR REPLACE INTO activities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            aid, agent_id, kind, slot, started_at, ended_at, snapshot.get("planned_duration_seconds"),
            str(snapshot.get("status") or "active"), app_id, snapshot.get("location_id"),
            snapshot.get("destination_id"), snapshot.get("travel_method_id"),
            act_data.get("query"), act_data.get("prompt"), order_ids_json, accept_seq, None, "—", None, label,
        ),
    )
    state.touched_activities.add(aid)


def _index_activity_snapshots(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 提取 action_accepted 与 activity_progress 中的活动快照及执行段。"""
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    seq = int(event["event_seq"])
    seen: set[str] = set()
    candidates: list[Mapping[str, Any]] = []
    if isinstance(data.get("activity"), Mapping):
        candidates.append(data["activity"])
    nested = data.get("data")
    if isinstance(nested, Mapping) and isinstance(nested.get("activities"), list):
        candidates.extend(item for item in nested["activities"] if isinstance(item, Mapping))
    for snap in candidates:
        aid = str(snap.get("activity_id") or "")
        if aid and aid not in seen:
            seen.add(aid)
            _upsert_activity(state, snap, event, seq)
    if event["event_type"] == "activity_progress":
        _record_progress_segment(state, event, data)
    for order in (data.get("orders") or []) if event["event_type"] == "activity_progress" else []:
        if isinstance(order, Mapping) and order.get("order_id"):
            _upsert_order(state, order, seq)


def _record_progress_segment(state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any]) -> None:
    """@brief 记录正秒 activity_progress 执行段与完成餐食胃口事件。"""
    start_ts, end_ts = data.get("interval_start"), data.get("interval_end")
    snap = data.get("activity") if isinstance(data.get("activity"), Mapping) else {}
    aid = str(event.get("activity_id") or snap.get("activity_id") or "")
    agent_id = int(event.get("agent_id") or snap.get("agent_id") or 0)
    if not aid or type(start_ts) is not int or type(end_ts) is not int or end_ts <= start_ts:
        return
    content_id = event_content_id(data)
    content = data.get("content") if isinstance(data.get("content"), Mapping) else None
    effects = content.get("completion_effects") if content else None
    comp_json: str | None = None
    if isinstance(effects, Mapping) and (effects.get("food") is not None or effects.get("palate") is not None):
        comp_json = json.dumps(
            {"content_id": content_id, "food": effects.get("food"), "palate": effects.get("palate")},
            ensure_ascii=False,
        )
    seq = int(event["event_seq"])
    state.conn.execute(
        "INSERT INTO activity_segments "
        "(activity_id, agent_id, start_ts, end_ts, progress_seq, content_id, completion_food_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (aid, agent_id, start_ts, end_ts, seq, content_id, comp_json),
    )
    if isinstance(effects, Mapping) and effects.get("food") is not None and content_id is not None:
        _record_completion_food_palate(state, event, content_id, effects)


def _palate_delta(palate: Any, fallback_applied: Any) -> float | None:
    """@brief 计算胃口/补能实得变动值，顺口为负、吃腻为正。"""
    if isinstance(palate, Mapping):
        verdict = palate.get("verdict")
        applied = palate.get("applied")
        if isinstance(applied, (int, float)) and not isinstance(applied, bool):
            return -float(applied) if verdict == "familiar" else float(applied)
    if isinstance(fallback_applied, (int, float)) and not isinstance(fallback_applied, bool):
        return float(fallback_applied)
    return None


def _record_completion_food_palate(
    state: _SyncState, event: Mapping[str, Any], content_id: str, effects: Mapping[str, Any],
) -> None:
    """@brief 将地点供餐内容完成的饮食胃口记录写入 diet_palate_events。"""
    palate = effects.get("palate")
    food = effects.get("food")
    verdict = palate.get("verdict") if isinstance(palate, Mapping) else None
    delta = _palate_delta(palate, food.get("applied") if isinstance(food, Mapping) else None)
    title = state.catalog.names.contents[content_id].title
    state.conn.execute(
        "INSERT OR REPLACE INTO diet_palate_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(event["event_seq"]), int(event["agent_id"]), int(event["occurred_at"]),
            "completion_food", content_id, title, None, None, None, verdict, delta, None, None,
        ),
    )


def _index_model_request(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 解析并写入 model_request 记录至 model_calls 并更新唤醒轮次。"""
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    seq = int(event["event_seq"])
    wakeup_id = event.get("wakeup_id") or data.get("wakeup_id")
    agent_id = event.get("agent_id")
    prev_code: str | None = None
    if isinstance(wakeup_id, str) and wakeup_id:
        key = (agent_id, wakeup_id)
        if key in state.feedback_by_wakeup:
            prev_code = state.feedback_by_wakeup[key]
        else:
            row = state.conn.execute(
                "SELECT error_flag FROM event_index WHERE wakeup_id = ? AND event_type = 'model_response' "
                "ORDER BY event_seq DESC LIMIT 1",
                (wakeup_id,),
            ).fetchone()
            prev_code = row[0] if row else None
    call_class = classify_model_call(dict(event), prev_code)
    purpose = data.get("purpose")
    req_obj = data.get("request") if isinstance(data.get("request"), Mapping) else {}
    model = req_obj.get("model") if isinstance(req_obj.get("model"), str) else None
    occurred_at = int(event["occurred_at"])
    local_date = datetime.fromtimestamp(occurred_at, state.tz).date().isoformat()
    activity_id = event.get("activity_id") or data.get("activity_id")
    state.conn.execute(
        "INSERT OR REPLACE INTO model_calls "
        "(req_seq, req_event_id, wakeup_id, activity_id, agent_id, local_date, occurred_at, "
        "call_class, purpose, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (seq, str(event["event_id"]), wakeup_id, activity_id, agent_id, local_date,
         occurred_at, call_class, purpose, model),
    )
    if isinstance(data.get("call_id"), str):
        state.req_by_call_id[data["call_id"]] = seq
    if isinstance(wakeup_id, str) and wakeup_id:
        _update_wakeup_on_request(state, wakeup_id, purpose, call_class)


def _update_wakeup_on_request(
    state: _SyncState, wakeup_id: str, purpose: Any, call_class: str,
) -> None:
    """@brief 根据模型请求更新 wakeup_sessions 的轮次、截断重试与子会话标志。"""
    if purpose is None:
        state.conn.execute(
            "UPDATE wakeup_sessions SET turn_count = turn_count + 1 WHERE wakeup_id = ?", (wakeup_id,)
        )
    elif purpose in (_SEARCH_SESSION_PURPOSE, _ASSISTANT_SESSION_PURPOSE):
        state.conn.execute(
            "UPDATE wakeup_sessions SET sub_session_kind = COALESCE(sub_session_kind, ?) WHERE wakeup_id = ?",
            (purpose, wakeup_id),
        )
    if call_class == "truncation_retry":
        state.conn.execute(
            "UPDATE wakeup_sessions SET retry_count = retry_count + 1 WHERE wakeup_id = ?", (wakeup_id,)
        )


def _find_req_seq(state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any]) -> int | None:
    """@brief 按 call_id 内存表或 caused_by 引用的 req_event_id 定位对应的 model_calls 行。"""
    call_id = data.get("call_id")
    if isinstance(call_id, str) and call_id in state.req_by_call_id:
        return state.req_by_call_id[call_id]
    for cause_id in event.get("caused_by") or ():
        row = state.conn.execute("SELECT req_seq FROM model_calls WHERE req_event_id = ?", (cause_id,)).fetchone()
        if row is not None:
            return int(row[0])
    return None


def _index_model_response(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 回填 model_response 的令牌用量、实际模型、思考标记与错误状态至 model_calls。"""
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    wakeup_id = event.get("wakeup_id") or data.get("wakeup_id")
    feedback = data.get("protocol_feedback") if isinstance(data.get("protocol_feedback"), Mapping) else {}
    fb_code = feedback.get("error_code") if isinstance(feedback.get("error_code"), str) else None
    if isinstance(wakeup_id, str) and wakeup_id:
        state.feedback_by_wakeup[(event.get("agent_id"), wakeup_id)] = fb_code
    req_seq = _find_req_seq(state, event, data)
    if req_seq is None:
        return
    resp = data.get("response") if isinstance(data.get("response"), Mapping) else {}
    usage = resp.get("usage") if isinstance(resp.get("usage"), Mapping) else (
        data.get("usage") if isinstance(data.get("usage"), Mapping) else {}
    )
    prompt_t = _nonneg_int(usage.get("prompt_tokens"))
    cached_t = _nonneg_int(usage.get("prompt_cache_hit_tokens"))
    if cached_t is None and isinstance(usage.get("prompt_tokens_details"), Mapping):
        cached_t = _nonneg_int(usage["prompt_tokens_details"].get("cached_tokens"))
    uncached_t = _nonneg_int(usage.get("prompt_cache_miss_tokens"))
    if uncached_t is None and prompt_t is not None and cached_t is not None and prompt_t >= cached_t:
        uncached_t = prompt_t - cached_t
    comp_t = _nonneg_int(usage.get("completion_tokens"))
    total_t = _nonneg_int(usage.get("total_tokens"))
    reason_t = _nonneg_int(usage.get("completion_tokens_details", {}).get("reasoning_tokens")) if isinstance(
        usage.get("completion_tokens_details"), Mapping) else None
    actual_model = resp.get("model") if isinstance(resp.get("model"), str) else None
    is_err = 1 if (data.get("phase") == "failure" or data.get("error") or fb_code) else 0
    has_reason = _extract_reasoning(resp)
    state.conn.execute(
        "UPDATE model_calls SET resp_seq = ?, model = COALESCE(?, model), prompt_tokens = ?, "
        "cached_tokens = ?, uncached_tokens = ?, completion_tokens = ?, total_tokens = ?, "
        "reasoning_tokens = ?, is_error = ?, has_reasoning = ? WHERE req_seq = ? AND resp_seq IS NULL",
        (int(event["event_seq"]), actual_model, prompt_t, cached_t, uncached_t, comp_t,
         total_t, reason_t, is_err, has_reason, req_seq),
    )


def _index_environment_event(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 分派环境事件写入地点停留、天气、日计划、事务、回顾、收货胃口与压缩标记。"""
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    kind = data.get("kind")
    seq, occurred_at = int(event["event_seq"]), int(event["occurred_at"])
    if kind in ("location_entered", "location_left"):
        _handle_location_stay(state, event, data, kind)
    elif kind == "weather":
        state.conn.execute(
            "INSERT OR REPLACE INTO city_weather VALUES (?, ?, ?, ?)",
            (str(data["city_id"]), str(data["local_date"]), str(data["condition"]), float(data["speed_factor"])),
        )
    elif kind == "day_plan_generated":
        _insert_day_plan(state, event, data.get("day_plan") or {}, data.get("source_event_ids") or [], 0)
    elif kind in _ERRAND_STATUS_LABELS:
        errand = data.get("errand") if isinstance(data.get("errand"), Mapping) else {}
        state.conn.execute(
            "INSERT INTO errand_lifecycle "
            "(event_seq, agent_id, occurred_at, errand_id, name, product_id, kind, status_text, detail_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, int(event["agent_id"]), occurred_at, str(errand.get("errand_id") or ""),
             str(errand.get("name") or ""), errand.get("product_id"), str(kind),
             _ERRAND_STATUS_LABELS[str(kind)], json.dumps(data, ensure_ascii=False)),
        )
    elif kind == "memory_digest_generated":
        state.conn.execute(
            "INSERT OR REPLACE INTO memory_digests VALUES (?, ?, ?, ?, ?, ?, ?)",
            (seq, int(event["agent_id"]), occurred_at, str(data["tier"]), str(data["period"]),
             json.dumps(data.get("digests") or {}, ensure_ascii=False),
             json.dumps(data.get("fallback") or [], ensure_ascii=False)),
        )
    elif kind in ("delivery_arrival", "goods_received"):
        _handle_commerce_env(state, event, data, str(kind))
    elif kind == "day_session_compacted" and isinstance(event.get("wakeup_id"), str):
        state.conn.execute(
            "UPDATE wakeup_sessions SET has_compaction = 1 WHERE wakeup_id = ?", (event["wakeup_id"],)
        )


def _handle_location_stay(
    state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any], kind: str,
) -> None:
    """@brief 处理地点进入与离开事件，维护 location_stays 表。"""
    sid = str(data["session_id"])
    if kind == "location_entered":
        loc_id = str(data["location_id"])
        city_id = state.catalog.locations_by_id.get(loc_id, {}).get("city_id")
        state.conn.execute(
            "INSERT OR REPLACE INTO location_stays VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, int(event["agent_id"]), city_id, loc_id, render_location_name(state.catalog, loc_id),
             str(data["entry_kind"]), int(event["occurred_at"]), None),
        )
    else:
        state.conn.execute(
            "UPDATE location_stays SET left_at = ? WHERE session_id = ?", (int(event["occurred_at"]), sid)
        )


def _insert_day_plan(
    state: _SyncState, event: Mapping[str, Any], day_plan: Mapping[str, Any],
    source_ids: Sequence[str], is_revision: int,
) -> None:
    """@brief 写入零点生成或修订后的日计划记录至 day_plans。"""
    occurred_at = int(event["occurred_at"])
    local_date = datetime.fromtimestamp(occurred_at, state.tz).date().isoformat()
    plan_date = str(day_plan.get("plan_date") or local_date)
    state.conn.execute(
        "INSERT OR REPLACE INTO day_plans VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(event["event_seq"]), int(event["agent_id"]), local_date, occurred_at, plan_date,
            json.dumps(day_plan.get("goals") or [], ensure_ascii=False),
            json.dumps(list(source_ids), ensure_ascii=False), is_revision,
        ),
    )


def _handle_commerce_env(
    state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any], kind: str,
) -> None:
    """@brief 处理配送送达延误与收货品质/胃口事件。"""
    seq = int(event["event_seq"])
    if kind == "delivery_arrival":
        delays = (data.get("weather_delay_seconds"), data.get("late_by_seconds"))
        for order in data.get("orders") or []:
            if isinstance(order, Mapping) and order.get("order_id"):
                _upsert_order(state, order, seq, delays)
        return
    order_id = data.get("order_id")
    quality = data.get("quality")
    store_id = data.get("store_id")
    weather_delay, late_by = None, None
    if isinstance(order_id, str) and order_id in state.orders_cache:
        existing = state.orders_cache[order_id]
        weather_delay = existing.get("weather_delay_seconds")
        late_by = existing.get("late_by_seconds")
        existing["quality"] = quality
        existing["received_at"] = int(event["occurred_at"])
        if store_id is not None:
            existing["store_id"] = store_id
        state.conn.execute(
            "UPDATE orders_index SET quality = ?, received_at = ?, store_id = COALESCE(?, store_id) "
            "WHERE order_id = ?",
            (quality, int(event["occurred_at"]), store_id, order_id),
        )
    goods_id = str(data.get("goods_id") or "")
    palate = data.get("palate")
    verdict = palate.get("verdict") if isinstance(palate, Mapping) else None
    delta = _palate_delta(palate, data.get("applied"))
    state.conn.execute(
        "INSERT OR REPLACE INTO diet_palate_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            seq, int(event["agent_id"]), int(event["occurred_at"]), "goods_received", goods_id,
            render_goods_name(state.catalog, goods_id) if goods_id else "",
            store_id, render_location_name(state.catalog, store_id) if store_id else None,
            quality, verdict, delta, weather_delay, late_by,
        ),
    )


def _summarize_action_or_env(
    state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any],
) -> tuple[str, str | None]:
    """@brief 生成动作、环境与终态事件展示用的中文摘要与错误标志。"""
    etype = str(event["event_type"])
    if etype == "action_requested":
        return f"请求 {data.get('tool_name') or '—'}", None
    if etype == "action_rejected":
        code = str(data.get("error_code") or "REJECTED")
        return f"被拒绝 · {code} · {data.get('reason') or ''}", code
    if etype == "action_accepted":
        snap = data.get("activity") if isinstance(data.get("activity"), Mapping) else None
        phrase = render_activity_phrase(state.catalog, snap, [(snap.get("data") or {}).get("content_id")],
                                        state.orders_cache) if snap else str(data.get("message") or "")
        return f"已受理 · {phrase}", None
    if etype == "activity_progress":
        snap = data.get("activity") if isinstance(data.get("activity"), Mapping) else {}
        phrase = render_activity_phrase(state.catalog, snap, [event_content_id(data)], state.orders_cache)
        return f"活动段 · {phrase} · {snap.get('status') or ''}", None
    if etype == "action_result":
        err = data.get("error_code") or ("FAILED" if data.get("status") in ("rejected", "failed") else None)
        return f"结果 {data.get('status') or ''} · {data.get('message') or ''}".strip(), str(err) if err else None
    if etype == "environment_event":
        ekind = str(data.get("kind") or "")
        if ekind in ("app_foreground", "order_notification", "payment_notification"):
            return f"世界事件 · {render_phone_phrase(state.catalog, data)}", None
        return f"世界事件 · {ekind}", None
    if etype == "memory_updated":
        op = _MEMOP_LABELS.get(str(data.get("operation")), str(data.get("operation") or "—"))
        return f"记忆更新 · {op}", None
    if etype == "run_failed":
        return f"运行失败 · {data.get('error') or ''}", "RUN_FAILED"
    if etype == "run_ended":
        return "运行结束", None
    if etype == "checkpoint_created":
        return "存档", None
    return ACTIVITY_KIND_LABELS.get(etype, etype), None


def _summarize_event(state: _SyncState, event: Mapping[str, Any]) -> tuple[str, str | None]:
    """@brief 生成事件列表展示用的中文摘要与错误标志。"""
    etype = str(event["event_type"])
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    if etype == "decision_started":
        reasons = "、".join(str(r) for r in (data.get("wake_reasons") or ()))
        return f"唤醒开始 · v{data.get('world_state_version', '?')}{(' · ' + reasons) if reasons else ''}", None
    if etype == "observation":
        en = (data.get("body") or {}).get("values", {}).get("energy_kcal")
        bal = data.get("balance_fen")
        base = f"观察 · 余额 ¥{bal / 100:.2f}" if type(bal) is int else "观察"
        return base + (f" · 能量 {round(en)}kcal" if isinstance(en, (int, float)) else ""), None
    if etype == "model_request":
        tag = str(data.get("purpose") or "主决策")
        model = (data.get("request") or {}).get("model") if isinstance(data.get("request"), Mapping) else ""
        return f"模型请求 · {tag} {model or ''}".strip(), None
    if etype == "model_response":
        fb = data.get("protocol_feedback") if isinstance(data.get("protocol_feedback"), Mapping) else {}
        err = fb.get("error_code") or ("MODEL_ERROR" if (data.get("error") or data.get("phase") == "failure") else None)
        return f"模型响应 · {data.get('phase') or 'response'}", str(err) if err else None
    return _summarize_action_or_env(state, event, data)


def _index_action_result(state: _SyncState, event: Mapping[str, Any], data: Mapping[str, Any]) -> None:
    """@brief 提取 action_result 中的订单记录与修订后日计划。"""
    seq = int(event["event_seq"])
    res_data = data.get("data") if isinstance(data.get("data"), Mapping) else {}
    for order in res_data.get("orders") or []:
        if isinstance(order, Mapping) and order.get("order_id"):
            _upsert_order(state, order, seq)
    for item in res_data.get("activity_results") or []:
        for order in (item.get("orders") or []) if isinstance(item, Mapping) else []:
            if isinstance(order, Mapping) and order.get("order_id"):
                _upsert_order(state, order, seq)
    if data.get("status") == "completed" and isinstance(res_data.get("day_plan"), Mapping):
        _insert_day_plan(state, event, res_data["day_plan"], (), 1)


def _process_action_and_memory(state: _SyncState, event: Mapping[str, Any]) -> None:
    """@brief 处理观察、拒绝、动作结果与记忆更新等专用索引表写入。"""
    etype = str(event["event_type"])
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    seq, occurred_at = int(event["event_seq"]), int(event["occurred_at"])
    wakeup_id = event.get("wakeup_id") or data.get("wakeup_id")
    if etype == "decision_started" and isinstance(wakeup_id, str) and wakeup_id:
        _ensure_wakeup_row(state, event, wakeup_id)
        state.conn.execute(
            "UPDATE wakeup_sessions SET wake_reasons_json = ? WHERE wakeup_id = ?",
            (json.dumps(data.get("wake_reasons") or [], ensure_ascii=False), wakeup_id),
        )
    elif etype == "observation":
        vals = (data.get("body") or {}).get("values") if isinstance(data.get("body"), Mapping) else {}
        vals = vals if isinstance(vals, Mapping) else {}
        state.conn.execute(
            "INSERT OR REPLACE INTO body_points VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, int(event["agent_id"]), occurred_at, vals.get("energy_kcal"), vals.get("sleep_deficit_hours"),
             vals.get("relaxation_need"), vals.get("social_need"), data.get("balance_fen")),
        )
        if isinstance(wakeup_id, str) and wakeup_id:
            state.conn.execute(
                "UPDATE wakeup_sessions SET location_id = ? WHERE wakeup_id = ?",
                (data.get("location_id"), wakeup_id),
            )
    elif etype == "action_rejected":
        state.conn.execute(
            "INSERT OR REPLACE INTO action_rejections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seq, int(event["agent_id"]), occurred_at, wakeup_id, event.get("action_id"),
             str(data.get("error_code") or ""), str(data.get("reason") or ""), data.get("fix"), data.get("next_step")),
        )
        if isinstance(wakeup_id, str) and wakeup_id:
            state.conn.execute(
                "UPDATE wakeup_sessions SET rejected_count = rejected_count + 1 WHERE wakeup_id = ?", (wakeup_id,)
            )
    elif etype == "action_result":
        _index_action_result(state, event, data)
    elif etype == "memory_updated":
        state.conn.execute(
            "INSERT OR REPLACE INTO memory_episodes VALUES (?, ?, ?, ?, ?, ?, ?)",
            (seq, int(event["agent_id"]), occurred_at, wakeup_id, str(data.get("operation") or ""),
             json.dumps(data.get("episodes") or [], ensure_ascii=False),
             json.dumps(data.get("verified_event_ids") or [], ensure_ascii=False)),
        )


def _process_event_record(state: _SyncState, record: RawEventRecord) -> None:
    """@brief 将单条原始事件记录写入 event_index 并分派到对应派生表。"""
    event = record.event
    seq = int(event["event_seq"])
    etype = str(event["event_type"])
    data = event.get("data") if isinstance(event.get("data"), Mapping) else {}
    wakeup_id = event.get("wakeup_id") or data.get("wakeup_id")
    if isinstance(wakeup_id, str) and wakeup_id:
        _ensure_wakeup_row(state, event, wakeup_id)
    summary_text, error_flag = _summarize_event(state, event)
    activity_id = event.get("activity_id") or data.get("activity_id")
    if activity_id is None and isinstance(data.get("activity"), Mapping):
        activity_id = data["activity"].get("activity_id")
    state.conn.execute(
        "INSERT OR REPLACE INTO event_index VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (seq, str(event["event_id"]), int(event["occurred_at"]), event.get("agent_id"), etype,
         wakeup_id, activity_id, event.get("action_id"), summary_text, error_flag,
         record.byte_offset, record.byte_length),
    )
    _record_ledger_changes(state, event)
    if etype in ("action_accepted", "activity_progress"):
        _index_activity_snapshots(state, event)
    elif etype == "model_request":
        _index_model_request(state, event)
    elif etype == "model_response":
        _index_model_response(state, event)
    elif etype == "environment_event":
        _index_environment_event(state, event)
    else:
        _process_action_and_memory(state, event)


def _refresh_activity_labels(state: _SyncState) -> None:
    """@brief 为本批受影响活动及订单关联购买活动重算最新完整显示写法。"""
    target_ids = set(state.touched_activities)
    if state.orders_updated:
        purchase_rows = state.conn.execute("SELECT activity_id FROM activities WHERE kind = 'purchase'").fetchall()
        target_ids.update(row[0] for row in purchase_rows)
    for aid in target_ids:
        row = state.conn.execute(
            "SELECT kind, app_id, location_id, destination_id, travel_method_id, "
            "query_text, prompt_text, order_ids_json, accept_seq FROM activities WHERE activity_id = ?",
            (aid,),
        ).fetchone()
        if row is None:
            continue
        snap = {
            "kind": row[0], "location_id": row[2], "destination_id": row[3], "travel_method_id": row[4],
            "data": {"app_id": row[1], "query": row[5], "prompt": row[6],
                     "order_ids": json.loads(row[7] or "[]")},
        }
        seg_rows = state.conn.execute(
            "SELECT content_id FROM activity_segments WHERE activity_id = ? ORDER BY start_ts ASC, progress_seq ASC",
            (aid,),
        ).fetchall()
        content_ids = [r[0] for r in seg_rows] if seg_rows else []
        if not content_ids and row[0] == "interact" and row[1] is None:
            content_ids = [None]
        label = render_activity_phrase(state.catalog, snap, content_ids, state.orders_cache)
        state.conn.execute("UPDATE activities SET display_label = ? WHERE activity_id = ?", (label, aid))
        if row[0] == "purchase" and row[8] is not None:
            state.conn.execute(
                "UPDATE event_index SET summary_text = ? WHERE event_seq = ?", (f"已受理 · {label}", int(row[8]))
            )


def _render_continuous_group_label(state: _SyncState, group: ContinuousUseGroup) -> str:
    """@brief 为两段及以上的连续使用链生成合并后的规范展示名称。"""
    snap = {"kind": "interact", "data": {"app_id": group.app_id}}
    content_ids = [cid for seg in group.segments for cid in seg.content_ids]
    return render_activity_phrase(state.catalog, snap, content_ids, {})


def _refresh_continuous_uses(state: _SyncState) -> None:
    """@brief 基于库内全部 app 使用活动与正秒进度段增量重算连续使用分组并落表标号与合并名称。"""
    act_rows = state.conn.execute(
        "SELECT activity_id, agent_id, kind, app_id, accept_seq FROM activities "
        "WHERE kind = 'interact' AND app_id IS NOT NULL"
    ).fetchall()
    activities = [
        {"activity_id": r[0], "agent_id": r[1], "kind": r[2], "app_id": r[3], "accept_seq": r[4]}
        for r in act_rows
    ]
    seg_rows = state.conn.execute(
        "SELECT activity_id, start_ts, end_ts, progress_seq, content_id FROM activity_segments "
        "ORDER BY start_ts ASC, progress_seq ASC"
    ).fetchall()
    segs_by_aid: dict[str, list[dict[str, Any]]] = {}
    for aid, start_ts, end_ts, progress_seq, content_id in seg_rows:
        segs_by_aid.setdefault(aid, []).append({
            "start_ts": start_ts, "end_ts": end_ts, "progress_seq": progress_seq, "content_id": content_id,
        })
    cu_index = compute_continuous_uses(activities, segs_by_aid, state.tz)
    state.conn.execute(
        "UPDATE activities SET continuous_group_id = NULL, continuous_mark = '—', continuous_label = NULL "
        "WHERE kind = 'interact' AND app_id IS NOT NULL"
    )
    group_labels = {
        grp.group_id: _render_continuous_group_label(state, grp)
        for grp in cu_index.groups
        if len(grp.segments) > 1
    }
    updates: list[tuple[str, str, str, str]] = []
    for aid, entries in cu_index.by_activity.items():
        multi_groups = [grp.group_id for grp, _ in entries if len(grp.segments) > 1]
        if multi_groups:
            gid = multi_groups[0]
            mark = format_continuous_mark(cu_index, aid, state.tz)
            updates.append((gid, mark, group_labels[gid], aid))
    if updates:
        state.conn.executemany(
            "UPDATE activities SET continuous_group_id = ?, continuous_mark = ?, continuous_label = ? "
            "WHERE activity_id = ?",
            updates,
        )
    for accept_seq in cu_index.by_acceptance:
        note = format_continuation_note(cu_index, accept_seq, state.tz)
        row = state.conn.execute("SELECT summary_text FROM event_index WHERE event_seq = ?", (accept_seq,)).fetchone()
        if row is not None and note and note not in row[0]:
            state.conn.execute(
                "UPDATE event_index SET summary_text = ? WHERE event_seq = ?", (f"{row[0]}{note}", accept_seq)
            )


def _sync_batches(
    layout: CacheLayout, state: _SyncState, cursor_info: tuple[str, int, str, int], latest_seq: int,
) -> tuple[str, int, str, int]:
    """@brief 按 EVENT_PAGE_SIZE 分页释放源读锁读取事件，合并缓存事务并末尾统一重算连续使用。"""
    first_id, indexed_seq, indexed_id, byte_cursor = cursor_info
    ingested_any = False
    while indexed_seq < latest_seq:
        page_batch: list[RawEventRecord] = []
        pages = 0
        while indexed_seq < latest_seq and pages < _SYNC_COMMIT_PAGES:
            records, next_cursor = iter_source_events(layout.identity, indexed_seq, byte_cursor)
            if not records:
                break
            page_batch.extend(records)
            if not first_id:
                first_id = str(records[0].event["event_id"])
            indexed_seq = int(records[-1].event["event_seq"])
            indexed_id = str(records[-1].event["event_id"])
            byte_cursor = next_cursor
            pages += 1
        if not page_batch:
            break
        ingested_any = True
        with state.conn:
            for record in page_batch:
                _process_event_record(state, record)
            _write_meta_state(state.conn, layout.identity, (first_id, indexed_seq, indexed_id, byte_cursor),
                              state.balance_accumulators)
    if ingested_any:
        with state.conn:
            _refresh_activity_labels(state)
            _refresh_continuous_uses(state)
            state.touched_activities.clear()
            state.orders_updated = False
            _write_meta_state(state.conn, layout.identity, (first_id, indexed_seq, indexed_id, byte_cursor),
                              state.balance_accumulators)
    return first_id, indexed_seq, indexed_id, byte_cursor


def ensure_synced(layout: CacheLayout, catalog: ViewerCatalog) -> dict[str, Any]:
    """@brief 核对目录外缓存五元组指纹，必要时重建并分页增量同步至最新事件水位。"""
    _assert_cache_outside_source(layout.cache_path, layout.identity.root)
    cached_meta = _read_cached_meta(layout.cache_path)
    check_seq = cached_meta["indexed_through_seq"] if cached_meta else None
    head = probe_source_head(layout.identity, check_seq=check_seq)
    rebuilt = not _fingerprint_matches(cached_meta, layout.identity, head)
    if rebuilt:
        _init_cache_db(layout.cache_path, layout.identity.root)
        first_id, indexed_seq, indexed_id, byte_cursor = "", 0, "", 0
        balances: dict[str, int] = {}
    else:
        assert cached_meta is not None
        first_id = cached_meta["first_event_id"]
        indexed_seq = cached_meta["indexed_through_seq"]
        indexed_id = cached_meta["indexed_event_id"]
        byte_cursor = cached_meta["source_byte_cursor"]
        balances = dict(cached_meta["balance_accumulators"])
    if rebuilt or head["latest_seq"] > indexed_seq:
        conn = sqlite3.connect(str(layout.cache_path), timeout=30.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            state = _SyncState(
                conn=conn, catalog=catalog, tz=ZoneInfo(layout.identity.timezone),
                balance_accumulators=balances, orders_cache=_load_orders_cache(conn),
            )
            if rebuilt and head["latest_seq"] == 0:
                with conn:
                    _write_meta_state(conn, layout.identity, ("", 0, "", 0), balances)
            first_id, indexed_seq, indexed_id, byte_cursor = _sync_batches(
                layout, state, (first_id, indexed_seq, indexed_id, byte_cursor), head["latest_seq"],
            )
        except ViewerError:
            raise
        except Exception as error:
            logging.error("Failed during incremental cache sync: %s", error)
            raise ViewerSourceError("Failed during incremental cache sync") from error
        finally:
            conn.close()
    return {
        "run_id": layout.identity.run_id,
        "source_kind": layout.identity.source_kind,
        "indexed_through_seq": indexed_seq,
        "latest_seq": head["latest_seq"],
        "first_event_id": first_id,
        "indexed_event_id": indexed_id,
        "rebuilt": rebuilt,
    }
