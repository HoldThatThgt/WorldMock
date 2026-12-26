"""@brief 目录外增量索引、指纹重建、Min-Max 保真、三档 LOD、HTTP 安全边界与只读 SQL 守卫测试。"""

from __future__ import annotations

import hashlib
import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tools.run_viewer.__main__ import main as cli_main
from tools.run_viewer.__main__ import resolve_cache_dir
from tools.run_viewer.indexer import _CACHE_SCHEMA_VERSION, _init_cache_db, build_cache_path, ensure_synced
from tools.run_viewer.models import CacheLayout, QueryScope, ViewerBadRequestError, ViewerError, ViewerForbiddenError
from tools.run_viewer.queries_domain import execute_readonly_sql, query_commerce, query_events
from tools.run_viewer.queries_timeline import downsample_minmax, query_activity_stream, query_series, query_timeline
from tools.run_viewer.server import create_server
from tools.run_viewer.sources import detect_source
from tools.run_viewer.wording_adapter import load_viewer_catalog
from worldmock.exchange_engine.definitions.body_constants import BODY_CONSTANTS

ROOT = Path(__file__).resolve().parents[3]
WORDING_CASES = json.loads((ROOT / "tests" / "fixtures" / "display-wording-cases.json").read_text(encoding="utf-8"))


def _freeze_minimal_catalog(root: Path) -> dict[str, dict]:
    """@brief 写入最小冻结目录素材供索引与查询测试使用。"""
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        "apps": "catalog/app-catalog.jsonl",
        "contents": "catalog/content-catalog.jsonl",
        "goods": "catalog/merchant-catalog.jsonl",
        "locations": "catalog/location.jsonl",
        "travel_methods": "catalog/travel-method.jsonl",
    }
    assets: dict[str, dict] = {}
    for section, key in mapping.items():
        raw = ("\n".join(json.dumps(r, ensure_ascii=False) for r in WORDING_CASES["catalog"][section]) + "\n").encode(
            "utf-8"
        )
        sha = hashlib.sha256(raw).hexdigest()
        (assets_dir / sha).write_bytes(raw)
        assets[key] = {"sha256": sha, "size_bytes": len(raw), "media_type": "text/plain"}
    return assets


def _make_event(seq: int, ts: int, event_type: str, data: dict, **extra) -> dict:
    """@brief 构造规范事件行。"""
    base = {
        "event_seq": seq,
        "event_id": f"evt-{seq}-{ts}",
        "run_id": extra.pop("run_id", "idx-run"),
        "occurred_at": ts,
        "recorded_at": "2026-01-05T00:00:00+00:00",
        "agent_id": extra.pop("agent_id", 1),
        "wakeup_id": extra.pop("wakeup_id", None),
        "action_id": extra.pop("action_id", None),
        "activity_id": extra.pop("activity_id", None),
        "event_type": event_type,
        "visibility": "agent",
        "source_kind": "environment",
        "state_version_before": seq - 1,
        "state_version_after": seq,
        "resource_changes": extra.pop("resource_changes", {}),
        "caused_by": [],
        "data": data,
    }
    base.update(extra)
    return base


def _write_export(root: Path, events: list[dict], run_id: str = "idx-run", days: int = 30) -> Path:
    """@brief 在 root 下写出导出目录。"""
    root.mkdir(parents=True, exist_ok=True)
    assets = _freeze_minimal_catalog(root)
    t0 = 1767571200
    window = {
        "start": "2026-01-05T00:00:00+08:00",
        "end": "2026-02-04T00:00:00+08:00" if days >= 30 else "2026-01-06T00:00:00+08:00",
        "timezone": "Asia/Shanghai",
    }
    (root / "events.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
        encoding="utf-8",
    )
    run_manifest = {
        "schema_version": 11,
        "run_id": run_id,
        "source_group_id": f"grp-{run_id}",
        "agent_ids": [1],
        "window": window,
        "environment_assets": assets,
        "lineage": [],
    }
    export_manifest = {
        "schema_version": 14,
        "run_id": run_id,
        "source_group_id": f"grp-{run_id}",
        "window": window,
        "frozen_run_manifest": run_manifest,
        "artifacts": {"events": {"path": "events.jsonl", "rows": len(events), "sha256": "0" * 64}},
        "lineage": [],
    }
    (root / "manifest.json").write_text(json.dumps(export_manifest, ensure_ascii=False), encoding="utf-8")
    return root


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict, dict]:
    """@brief 发送 HTTP 请求并返回 (状态码, 响应头小写键, JSON 载荷)。"""
    raw = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if raw is not None else {}
    req = urllib.request.Request(url, data=raw, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, json.loads(err.read().decode("utf-8"))


def test_resolve_cache_dir_and_path_isolation(tmp_path, caplog):
    """@brief resolve_cache_dir 拒绝与 target_dir 相同或位于其内部的缓存路径，同名 run_id 不同路径生成独立缓存文件。"""
    target = tmp_path / "run_a"
    target.mkdir()
    with pytest.raises(ViewerError):
        resolve_cache_dir(target, str(target))
    with pytest.raises(ViewerError):
        resolve_cache_dir(target, str(target / "nested_cache"))

    with caplog.at_level(logging.ERROR):
        code = cli_main([str(target), "--no-browser", "--cache-dir", str(target / "inside")])
    assert code != 0
    assert caplog.records

    outside = resolve_cache_dir(target, str(tmp_path / "viewer_cache"))
    assert outside == (tmp_path / "viewer_cache").resolve()

    exp_a = _write_export(tmp_path / "dir_a", [_make_event(1, 1767571200, "run_ended", {})], run_id="same-id")
    exp_b = _write_export(tmp_path / "dir_b", [_make_event(1, 1767571200, "run_ended", {})], run_id="same-id")
    id_a = detect_source(exp_a)
    with pytest.raises(ViewerBadRequestError):
        build_cache_path(id_a, exp_a / "bad_cache")
    with pytest.raises(ViewerBadRequestError):
        _init_cache_db(exp_a / "bad.sqlite", exp_a)
    with pytest.raises(ViewerBadRequestError):
        ensure_synced(CacheLayout(cache_path=exp_a / "bad.sqlite", identity=id_a), load_viewer_catalog(id_a))

    cache_a = build_cache_path(id_a, outside)
    cache_b = build_cache_path(detect_source(exp_b), outside)
    assert cache_a != cache_b
    assert cache_a.name.startswith("same-id-export-") and cache_a.suffix == ".sqlite"


def test_incremental_sync_balance_accumulation_and_fingerprint_rebuild(tmp_path):
    """@brief 验证前缀指纹覆盖重建、增量同步与 balance_after_fen 逐笔连续累加。"""
    t0 = 1767571200
    events = [
        _make_event(1, t0, "environment_event", {"kind": "initial_funding"},
                    resource_changes={"account:agent:1": 10000}),
        _make_event(2, t0 + 60, "environment_event", {"kind": "purchase_payment"},
                    resource_changes={"account:agent:1": -2500}),
    ]
    export_dir = _write_export(tmp_path / "export", events)
    cache_dir = tmp_path / "cache"
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, cache_dir), identity=identity)

    status1 = ensure_synced(layout, catalog)
    assert status1["indexed_through_seq"] == 2

    # 增量追加第 3 条资金事件，验证跨同步批次余额连续累加。
    events.append(
        _make_event(3, t0 + 120, "environment_event", {"kind": "purchase_payment"},
                    resource_changes={"account:agent:1": -1200})
    )
    _write_export(export_dir, events)
    layout = CacheLayout(cache_path=layout.cache_path, identity=detect_source(export_dir))
    status2 = ensure_synced(layout, catalog)
    assert status2["indexed_through_seq"] == 3

    commerce = query_commerce(layout, QueryScope(start=None, end=None, agent_id=1))
    balances = [row["balance_after_fen"] for row in sorted(commerce["ledger"], key=lambda r: r["event_seq"])]
    assert balances == [10000, 7500, 6300]

    # 覆盖重跑（更换 first_event_id）必须自动丢弃旧缓存并从头重建。
    rebuilt_events = [
        _make_event(1, t0, "environment_event", {"kind": "initial_funding"},
                    event_id="brand-new-first-id", resource_changes={"account:agent:1": 5000}),
    ]
    _write_export(export_dir, rebuilt_events)
    layout_rebuilt = CacheLayout(cache_path=layout.cache_path, identity=detect_source(export_dir))
    status3 = ensure_synced(layout_rebuilt, catalog)
    assert status3["indexed_through_seq"] == 1
    commerce_rebuilt = query_commerce(layout_rebuilt, QueryScope(start=None, end=None, agent_id=1))
    assert [row["balance_after_fen"] for row in commerce_rebuilt["ledger"]] == [5000]


def test_minmax_downsampling_preserves_extreme_dips_and_body_thresholds(tmp_path):
    """@brief 长跨度下 Min-Max 降采样严格保留单点极低 energy_kcal=350 与大额余额骤降。"""
    t0 = 1767571200
    points = []
    for i in range(4000):
        energy = 350.0 if i == 1777 else 2000.0
        bal = 100 if i == 2333 else 50000
        points.append({
            "t": t0 + i * 600,
            "energy_kcal": energy,
            "sleep_deficit_hours": 0.5,
            "relaxation_need": 0.2,
            "social_need": 0.1,
            "balance_fen": bal,
        })
    mode_raw, raw_pts = downsample_minmax(points[:100], t0, t0 + 100 * 600, width_px=200)
    assert mode_raw == "raw" and len(raw_pts) == 100

    mode_mm, mm_pts = downsample_minmax(points, t0, t0 + 4000 * 600, width_px=400)
    assert mode_mm == "minmax"
    assert len(mm_pts) < len(points)
    assert min(p["energy_kcal"] for p in mm_pts) == 350.0
    assert min(p["balance_fen"] for p in mm_pts) == 100

    # 同步检查 query_series 通过索引库输出同样保留极值与 BODY_CONSTANTS 阈值。
    events = [
        _make_event(
            idx + 1,
            t0 + idx * 600,
            "observation",
            {
                "agent_id": 1,
                "location_id": "home",
                "balance_fen": 50 if idx == 1111 else 40000,
                "body": {
                    "levels": {"appetite": "不饿"},
                    "values": {
                        "energy_kcal": 350.0 if idx == 999 else 2100.0,
                        "sleep_deficit_hours": 1.0,
                        "relaxation_need": 0.2,
                        "social_need": 0.2,
                    },
                },
                "active_activities": [],
            },
        )
        for idx in range(1800)
    ]
    export_dir = _write_export(tmp_path / "series_exp", events)
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    series = query_series(layout, QueryScope(start=t0, end=t0 + 1800 * 600, agent_id=1, width_px=300))
    assert series["thresholds"]["maximum_energy_kcal"] == BODY_CONSTANTS.maximum_energy_kcal
    assert series["thresholds"]["hunger_threshold_kcal"] == BODY_CONSTANTS.hunger_threshold_kcal
    assert series["thresholds"]["emergency_threshold_kcal"] == BODY_CONSTANTS.emergency_threshold_kcal
    agent_series = series["agents"][0]
    assert agent_series["mode"] == "minmax"
    assert min(p["energy_kcal"] for p in agent_series["points"]) == 350.0
    assert min(p["balance_fen"] for p in agent_series["points"]) == 50


def test_timeline_three_lod_thresholds_and_http_error_guards(tmp_path):
    """@brief 验证三档 LOD 边界、静态路径穿越 403、HTTP 错误码映射与 POST /api/sql 双重防写守卫。"""
    t0 = 1767571200
    snap = {"activity_id": "act-1", "agent_id": 1, "kind": "interact", "location_id": "home",
            "status": "active", "data": {"action": "interact", "app_id": "bilibili", "content_id": "c-article"}}
    events = [
        _make_event(1, t0, "environment_event",
                    {"kind": "location_entered", "session_id": "s-1", "location_id": "home", "entry_kind": "run_start"}),
        _make_event(2, t0 + 10, "action_accepted", {"status": "in_progress", "activity": snap}, activity_id="act-1"),
        _make_event(3, t0 + 610, "activity_progress",
                    {"interval_start": t0 + 10, "interval_end": t0 + 610,
                     "activity": {**snap, "status": "completed"},
                     "content": {"content_id": "c-article", "app_id": "bilibili"}},
                    activity_id="act-1"),
        _make_event(4, t0 + 620, "environment_event",
                    {"kind": "app_foreground", "app_id": "amap", "step": "navigation",
                     "interval_start": t0 + 615, "interval_end": t0 + 620}),
        _make_event(5, t0 + 630, "decision_started", {"wakeup_id": "w-1", "wake_reasons": ["session_open"]},
                    wakeup_id="w-1"),
    ]
    # 制造超过 200 条事件以验证 SQL 200 行截断。
    for seq in range(6, 260):
        events.append(_make_event(seq, t0 + 630 + seq, "decision_started",
                                  {"wakeup_id": f"w-{seq}", "wake_reasons": ["planned_end"]}, wakeup_id=f"w-{seq}"))

    export_dir = _write_export(tmp_path / "srv_exp", events)
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    # 三档 LOD 阈值直测
    micro = query_timeline(layout, QueryScope(start=t0, end=t0 + 21600, agent_id=1))
    assert micro["lod"] == "micro"
    assert micro["tracks"][0]["activities_side"][0]["segments"]
    assert micro["tracks"][0]["phone_events"]

    meso_low = query_timeline(layout, QueryScope(start=t0, end=t0 + 21601, agent_id=1))
    meso_high = query_timeline(layout, QueryScope(start=t0, end=t0 + 7 * 86400, agent_id=1))
    assert meso_low["lod"] == "meso" and meso_high["lod"] == "meso"
    assert meso_low["tracks"][0]["activities_side"][0]["segments"] == []
    assert meso_low["tracks"][0]["phone_events"] == []

    macro = query_timeline(layout, QueryScope(start=t0, end=t0 + 7 * 86400 + 1, agent_id=1))
    assert macro["lod"] == "macro"
    assert macro["tracks"][0]["macro_buckets"]

    # HTTP 服务与双重防写守卫测试
    server = create_server(layout, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, hdrs, err = _http_json(f"{base}/static/../models.py")
        assert st == 403 and err["code"] == "FORBIDDEN"
        assert hdrs.get("cache-control") == "no-store"

        st, _, err = _http_json(f"{base}/static/%2e%2e/models.py")
        assert st == 403 and err["code"] == "FORBIDDEN"

        st, _, err = _http_json(f"{base}/static/app.js%00.png")
        assert st == 403 and err["code"] == "FORBIDDEN"

        st, _, err = _http_json(f"{base}/api/event/%C2%B2")
        assert st == 400 and err["code"] == "BAD_REQUEST"

        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(
                b"POST /api/sql HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: \xb2\r\nConnection: close\r\n\r\n"
            )
            chunks = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
            raw_resp = b"".join(chunks).decode("utf-8", errors="replace")
        assert "400" in raw_resp.splitlines()[0] and "BAD_REQUEST" in raw_resp

        ev_match = query_events(layout, QueryScope(start=None, end=None, agent_id=None), {"q": "evt-1-1767571200"})
        assert ev_match["total"] == 1 and ev_match["items"][0]["event_seq"] == 1

        st, _, ok_semi_lit = _http_json(
            f"{base}/api/sql", method="POST",
            body={"sql": "SELECT ';' AS s, CAST('hi' AS BLOB) AS b, X'deadbeef' AS raw_b -- a;b", "target": "index"},
        )
        assert st == 200 and ok_semi_lit["rows"] == [[";", "hi", "0xdeadbeef"]]

        st, _, err = _http_json(f"{base}/api/timeline?start={t0 + 100}&end={t0}")
        assert st == 400 and err["code"] == "BAD_REQUEST"

        st, _, err = _http_json(f"{base}/api/wakeup/nonexistent-wid")
        assert st == 404 and err["code"] == "NOT_FOUND"

        st, _, err = _http_json(f"{base}/api/event/999999")
        assert st == 404 and err["code"] == "NOT_FOUND"

        # POST /api/sql 只读白名单、多语句拦截、导出目录拒绝 run 目标、200 行截断
        st, _, ok_sql = _http_json(
            f"{base}/api/sql", method="POST",
            body={"sql": "-- leading comment\nSELECT event_seq FROM event_index ORDER BY event_seq ASC",
                  "target": "index"},
        )
        assert st == 200
        assert ok_sql["row_count"] == 200 and len(ok_sql["rows"]) == 200 and ok_sql["truncated"] is True

        st, _, ok_cte = _http_json(
            f"{base}/api/sql", method="POST",
            body={"sql": "/* comment */ WITH x AS (SELECT 1 AS v) SELECT v FROM x", "target": "index"},
        )
        assert st == 200 and ok_cte["truncated"] is False and ok_cte["rows"] == [[1]]

        st, _, err_run = _http_json(f"{base}/api/sql", method="POST",
                                    body={"sql": "SELECT 1", "target": "run"})
        assert st == 403 and err_run["code"] == "FORBIDDEN"

        for bad_sql in (
            "INSERT INTO event_index VALUES (999, 'x', 0, 1, 'e', NULL, NULL, NULL, 's', NULL, NULL, NULL)",
            "UPDATE event_index SET summary_text = 'x'",
            "DELETE FROM event_index",
            "ATTACH DATABASE ':memory:' AS extra",
            "PRAGMA table_info(event_index)",
            "CREATE TABLE t(a INT)",
            "DROP TABLE event_index",
            "ALTER TABLE event_index ADD COLUMN z TEXT",
            "VACUUM",
            "SELECT 1; DROP TABLE event_index",
        ):
            st, _, bad_resp = _http_json(f"{base}/api/sql", method="POST", body={"sql": bad_sql, "target": "index"})
            assert st == 403 and bad_resp["code"] == "FORBIDDEN", bad_sql

        # 验证源码被破坏时映射为 500 SOURCE_ERROR
        (export_dir / "events.jsonl").unlink()
        st, _, src_err = _http_json(f"{base}/api/event/1")
        assert st == 500 and src_err["code"] == "SOURCE_ERROR"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_sql_timeout_interrupts_heavy_recursive_query(tmp_path):
    """@brief SQLite 进度回调硬超时保护打断无限递归查询，不挂死。"""
    export_dir = _write_export(tmp_path / "timeout_exp", [_make_event(1, 1767571200, "run_ended", {})])
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    started = time.monotonic()
    with pytest.raises(ViewerError):
        execute_readonly_sql(
            layout,
            "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT count(*) FROM r",
            target="index",
        )
    elapsed = time.monotonic() - started
    assert elapsed < 15.0

    # 确认异常拒绝类型合法
    with pytest.raises(ViewerForbiddenError):
        execute_readonly_sql(layout, "DELETE FROM event_index", target="index")


def test_weather_labels_precomputed_continuous_use_and_schema_version_rebuild(tmp_path):
    """@brief 验证天气规范中文标签、落表预计算连续使用合并文案以及旧结构缓存自动重建。"""
    import sqlite3

    t0 = 1767571200
    snap_a = {
        "activity_id": "act-cu-1",
        "agent_id": 1,
        "kind": "interact",
        "location_id": "home",
        "status": "active",
        "data": {"action": "interact", "app_id": "bilibili", "content_id": "c-article"},
    }
    snap_b = {
        "activity_id": "act-cu-2",
        "agent_id": 1,
        "kind": "interact",
        "location_id": "home",
        "status": "active",
        "data": {"action": "interact", "app_id": "bilibili", "content_id": "c-drama-1"},
    }
    events = [
        _make_event(1, t0, "environment_event", {
            "kind": "weather", "city_id": "test-city", "local_date": "2026-01-05",
            "condition": "light_rain", "speed_factor": 0.85, "min_temp_c": 2, "max_temp_c": 8,
            "scheduled_id": "weather-test-city-2026-01-05",
        }),
        _make_event(2, t0, "environment_event", {
            "kind": "location_entered", "session_id": "stay-1", "location_id": "home", "entry_kind": "run_start",
        }),
        _make_event(3, t0 + 10, "action_accepted", {"status": "in_progress", "activity": snap_a},
                    activity_id="act-cu-1"),
        _make_event(4, t0 + 610, "activity_progress", {
            "interval_start": t0 + 10, "interval_end": t0 + 610,
            "activity": {**snap_a, "status": "completed"},
            "content": {"content_id": "c-article", "app_id": "bilibili"},
        }, activity_id="act-cu-1"),
        _make_event(5, t0 + 610, "action_accepted", {"status": "in_progress", "activity": snap_b},
                    activity_id="act-cu-2"),
        _make_event(6, t0 + 1210, "activity_progress", {
            "interval_start": t0 + 610, "interval_end": t0 + 1210,
            "activity": {**snap_b, "status": "completed"},
            "content": {"content_id": "c-drama-1", "app_id": "bilibili"},
        }, activity_id="act-cu-2"),
    ]
    export_dir = _write_export(tmp_path / "cu_weather_exp", events)
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    tl = query_timeline(layout, QueryScope(start=t0, end=t0 + 86400, agent_id=1, width_px=1200))
    stay = tl["tracks"][0]["stays"][0]
    assert stay["weather"]["condition"] == "light_rain"
    assert stay["weather"]["label"] == "小雨"

    side = tl["tracks"][0]["activities_side"]
    assert len(side) == 2
    assert side[0]["continuous_group_id"] is not None
    assert side[0]["continuous_group_id"] == side[1]["continuous_group_id"]
    assert "第 1 段，共 2 段" in side[0]["continuous_mark"]
    assert side[0]["continuous_label"] == "使用哔哩哔哩《测试文章》《测试剧集第一集》"

    # 模拟旧 schema_version 缓存，ensure_synced 必须自动删除重建。
    assert _CACHE_SCHEMA_VERSION == 3
    conn = sqlite3.connect(str(layout.cache_path))
    try:
        conn.execute("UPDATE meta_state SET schema_version = 1 WHERE singleton = 1")
        conn.commit()
    finally:
        conn.close()
    rebuilt = ensure_synced(layout, catalog)
    assert rebuilt["rebuilt"] is True and rebuilt["indexed_through_seq"] == 6


def test_activity_stream_api_and_wakeup_severity_priority(tmp_path):
    """@brief 验证活动流水表接口、拒绝优先于压缩的唤醒分级及活动直链 wakeup_id。"""
    t0 = 1767571200
    sleep_snap = {
        "activity_id": "act-sleep", "agent_id": 1, "kind": "sleep", "location_id": "home",
        "status": "active", "data": {"action": "sleep"},
    }
    buy_snap = {
        "activity_id": "act-buy", "agent_id": 1, "kind": "purchase", "location_id": "home",
        "status": "active", "data": {"action": "purchase", "app_id": "meituan", "order_ids": ["ord-1"]},
    }
    events = [
        _make_event(1, t0, "environment_event",
                    {"kind": "location_entered", "session_id": "s-1", "location_id": "home", "entry_kind": "run_start"}),
        _make_event(2, t0 + 10, "decision_started",
                    {"wakeup_id": "wk-sleep", "wake_reasons": ["session_open"]}, wakeup_id="wk-sleep"),
        _make_event(3, t0 + 20, "action_accepted",
                    {"status": "in_progress", "activity": sleep_snap}, wakeup_id="wk-sleep", activity_id="act-sleep"),
        _make_event(4, t0 + 3620, "activity_progress",
                    {"interval_start": t0 + 20, "interval_end": t0 + 3620,
                     "activity": {**sleep_snap, "status": "completed", "started_at": t0 + 20, "ended_at": t0 + 3620}},
                    activity_id="act-sleep"),
        _make_event(5, t0 + 3700, "decision_started",
                    {"wakeup_id": "wk-mixed", "wake_reasons": ["planned_end"]}, wakeup_id="wk-mixed"),
        _make_event(6, t0 + 3705, "compaction_applied",
                    {"compacted_through_seq": 4, "before_tokens": 9000, "after_tokens": 3000}, wakeup_id="wk-mixed"),
        _make_event(7, t0 + 3710, "action_rejected",
                    {"error_code": "ACTION_REQUEST_INVALID", "reason": "商品已售罄", "fix": "换一家店"},
                    wakeup_id="wk-mixed"),
        _make_event(8, t0 + 3720, "environment_event",
                    {"kind": "delivery_arrival",
                     "orders": [{"order_id": "ord-1", "agent_id": 1, "goods_id": "beef-noodles",
                                 "app_id": "meituan", "fulfillment": "delivery", "total_price_fen": 2800}]},
                    wakeup_id="wk-mixed"),
        _make_event(9, t0 + 3725, "action_accepted",
                    {"status": "in_progress", "activity": buy_snap}, wakeup_id="wk-mixed", activity_id="act-buy"),
        _make_event(10, t0 + 4325, "activity_progress",
                    {"interval_start": t0 + 3725, "interval_end": t0 + 4325,
                     "activity": {**buy_snap, "status": "completed", "started_at": t0 + 3725, "ended_at": t0 + 4325}},
                    activity_id="act-buy"),
    ]
    export_dir = _write_export(tmp_path / "stream_exp", events)
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    # 同一唤醒同时含 compaction 与 action_rejected 时，meso 与 macro 均须优先显示 rejected。
    meso = query_timeline(layout, QueryScope(start=t0, end=t0 + 86400, agent_id=1, width_px=1200))
    track = meso["tracks"][0]
    wk_mixed = next(w for w in track["wakeups"] if w["wakeup_id"] == "wk-mixed")
    assert wk_mixed["kind"] == "rejected"
    assert track["activities_main"][0]["wakeup_id"] == "wk-sleep"
    assert track["activities_main"][0]["accept_seq"] == 3

    macro = query_timeline(layout, QueryScope(start=t0, end=t0 + 10 * 86400, agent_id=1, width_px=1200))
    assert any(w["kind"] == "rejected" for w in macro["tracks"][0]["wakeups"])

    # 直接查询与 HTTP 端点验证活动流水表排序、花销、筛选与分页。
    direct = query_activity_stream(layout, QueryScope(start=t0, end=t0 + 86400, agent_id=1), {})
    assert direct["total"] == 3
    assert [r["row_kind"] for r in direct["items"]] == ["activity", "rejection", "activity"]
    assert direct["items"][0]["wakeup_id"] == "wk-sleep"
    assert direct["items"][0]["duration_seconds"] == 3600
    assert direct["items"][1]["error_code"] == "ACTION_REQUEST_INVALID"
    assert direct["items"][1]["fix"] == "换一家店"
    assert direct["items"][2]["spent_fen"] == 2800

    server = create_server(layout, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, _, all_rows = _http_json(f"{base}/api/activity-stream?start={t0}&end={t0 + 86400}&agent_id=1&limit=2&cursor=0")
        assert st == 200 and all_rows["total"] == 3 and len(all_rows["items"]) == 2 and all_rows["next_cursor"] == 2

        st, _, main_only = _http_json(f"{base}/api/activity-stream?start={t0}&end={t0 + 86400}&slot=main")
        assert st == 200 and main_only["total"] == 1 and main_only["items"][0]["activity_id"] == "act-sleep"

        st, _, no_rej = _http_json(f"{base}/api/activity-stream?start={t0}&end={t0 + 86400}&include_rejected=0")
        assert st == 200 and no_rej["total"] == 2 and all(r["row_kind"] == "activity" for r in no_rej["items"])

        st, _, kw_hit = _http_json(f"{base}/api/activity-stream?start={t0}&end={t0 + 86400}&q=%E5%94%AE%E7%BD%84")
        assert st == 200 and kw_hit["total"] == 1 and kw_hit["items"][0]["row_kind"] == "rejection"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
