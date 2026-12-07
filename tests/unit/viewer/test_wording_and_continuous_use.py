"""@brief 显示写法适配器与连续使用聚合的契约测试。"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tools.run_viewer.continuous_use import (
    ContinuousUseGroup,
    ContinuousUseIndex,
    ExecutionSegment,
    compute_continuous_uses,
    format_continuation_note,
    format_continuous_mark,
)
from tools.run_viewer.indexer import build_cache_path, ensure_synced, open_cache_ro
from tools.run_viewer.models import CacheLayout, SourceIdentity
from tools.run_viewer.sources import detect_source
from tools.run_viewer.wording_adapter import (
    ViewerCatalog,
    load_viewer_catalog,
    render_activity_phrase,
    render_app_name,
    render_goods_name,
    render_location_name,
    render_phone_phrase,
)
from worldmock.recording_engine.projections.presentation.display_wording import (
    activity_phrase,
    display_names,
    phone_phrase,
)
from worldmock.resource_engine.catalog.models import App, Content, Goods, Location, TravelMethod

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads((ROOT / "tests" / "fixtures" / "display-wording-cases.json").read_text(encoding="utf-8"))
_CATALOG_FILES = {
    "apps": "catalog/app-catalog.jsonl",
    "contents": "catalog/content-catalog.jsonl",
    "goods": "catalog/merchant-catalog.jsonl",
    "locations": "catalog/location.jsonl",
    "travel_methods": "catalog/travel-method.jsonl",
}


def _freeze_catalog_assets(root: Path, catalog: dict) -> dict[str, dict]:
    """@brief 把用例目录按 SHA-256 字节写进 root/assets 并返回 environment_assets 映射。"""
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    assets: dict[str, dict] = {}
    for section, asset_key in _CATALOG_FILES.items():
        if section not in catalog:
            continue
        raw = ("\n".join(json.dumps(row, ensure_ascii=False) for row in catalog[section]) + "\n").encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        (assets_dir / sha).write_bytes(raw)
        assets[asset_key] = {
            "sha256": sha,
            "size_bytes": len(raw),
            "media_type": "text/plain",
            "source": {"kind": "environment_input", "path": asset_key},
        }
    return assets


def _make_identity(root: Path, assets: dict[str, dict]) -> SourceIdentity:
    """@brief 构造最小可用 SourceIdentity 以验证冻结目录加载。"""
    return SourceIdentity(
        source_kind="run",
        root=root,
        run_id="wording-test",
        source_group_id="wording-group",
        timezone="Asia/Shanghai",
        window_start=1767571200,
        window_end=1767657600,
        agent_ids=(1,),
        run_manifest={
            "run_id": "wording-test",
            "agent_ids": [1],
            "window": {
                "start": "2026-01-05T00:00:00+08:00",
                "end": "2026-01-06T00:00:00+08:00",
                "timezone": "Asia/Shanghai",
            },
            "environment_assets": assets,
        },
        export_manifest=None,
    )


def _strict_names(catalog: dict):
    """@brief 通过引擎严格行模型与 display_names 构造权威名称表。"""
    return display_names(
        [App.model_validate(r) for r in catalog["apps"]],
        [Content.model_validate(r) for r in catalog["contents"]],
        [Location.model_validate(r) for r in catalog["locations"]],
        [Goods.model_validate(r) for r in catalog["goods"]],
        [TravelMethod.model_validate(r) for r in catalog["travel_methods"]],
    )


def test_wording_adapter_matches_display_wording_fixtures(tmp_path):
    """@brief 消费 display-wording-cases.json 全量用例，与 display_wording.py 输出一字不差。"""
    assets = _freeze_catalog_assets(tmp_path, CASES["catalog"])
    catalog = load_viewer_catalog(_make_identity(tmp_path, assets))
    strict = _strict_names(CASES["catalog"])

    assert isinstance(catalog, ViewerCatalog)
    assert catalog.missing_assets == ()
    for app_id, expected in CASES["names"]["apps"].items():
        assert render_app_name(catalog, app_id) == expected
    for goods_id, expected in CASES["names"]["goods"].items():
        assert render_goods_name(catalog, goods_id) == expected
    for loc_id, expected in CASES["names"]["locations"].items():
        assert render_location_name(catalog, loc_id) == expected

    for item in CASES["activities"]:
        got = render_activity_phrase(catalog, item["snapshot"], item["content_ids"], item["orders"])
        ref = activity_phrase(strict, item["snapshot"], item["content_ids"], item["orders"])
        assert got == item["text"] == ref, item["name"]

    for item in CASES["phone"]:
        got = render_phone_phrase(catalog, item["data"])
        ref = phone_phrase(strict, item["data"])
        assert got == item["text"] == ref, item["name"]


def test_wording_adapter_missing_names_log_once_and_fallback(tmp_path, caplog):
    """@brief 缺失对象身份输出「名称缺失（<身份>）」，且同一实例对同键仅记录一次英文日志。"""
    assets = _freeze_catalog_assets(tmp_path, CASES["catalog"])
    catalog = load_viewer_catalog(_make_identity(tmp_path, assets))

    with caplog.at_level(logging.ERROR):
        for item in CASES["missing"]:
            caplog.clear()
            got = render_activity_phrase(catalog, item["snapshot"], item["content_ids"], item["orders"])
            assert got == item["viewer_text"], item["name"]
            err_logs = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
            assert len(err_logs) == 1, item["name"]
            assert "Missing recorded object name" in err_logs[0].getMessage()
            expected_id = "null" if item["identity"] is None else str(item["identity"])
            assert expected_id in err_logs[0].getMessage()

            # 同一缺失键再次渲染不得重复记错。
            caplog.clear()
            again = render_activity_phrase(catalog, item["snapshot"], item["content_ids"], item["orders"])
            assert again == item["viewer_text"]
            assert [rec for rec in caplog.records if rec.levelno == logging.ERROR] == []


def test_wording_adapter_events_cases_via_indexer(tmp_path):
    """@brief display-wording-cases.json 的事件序列经索引器写入后活动 display_label 一字不差。"""
    export_dir = tmp_path / "export"
    export_dir.mkdir()
    assets = _freeze_catalog_assets(export_dir, CASES["catalog"])
    run_manifest = {
        "schema_version": 10,
        "run_id": "events-wording",
        "source_group_id": "events-wording",
        "agent_ids": [1],
        "window": {
            "start": "2026-01-05T00:00:00+08:00",
            "end": "2026-01-06T00:00:00+08:00",
            "timezone": "Asia/Shanghai",
        },
        "environment_assets": assets,
        "lineage": [],
    }
    rows = []
    seq = 1
    clock = 1767571200
    for case in CASES["events"]:
        for entry in case["events"]:
            data = entry["data"]
            occurred_at = data.get("interval_end", clock)
            clock = max(clock, occurred_at)
            act_id = data["activity"]["activity_id"]
            rows.append({
                "event_seq": seq,
                "event_id": f"evt-{seq}",
                "run_id": "events-wording",
                "occurred_at": occurred_at,
                "recorded_at": "2026-01-05T00:00:00+00:00",
                "agent_id": 1,
                "wakeup_id": None,
                "action_id": f"actreq-{act_id}",
                "activity_id": act_id,
                "event_type": entry["type"],
                "visibility": "agent",
                "source_kind": "environment",
                "state_version_before": 0,
                "state_version_after": 1,
                "resource_changes": {},
                "caused_by": [],
                "data": data,
            })
            seq += 1
    (export_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    export_manifest = {
        "schema_version": 12,
        "run_id": "events-wording",
        "source_group_id": "events-wording",
        "window": run_manifest["window"],
        "frozen_run_manifest": run_manifest,
        "artifacts": {"events": {"path": "events.jsonl", "rows": len(rows), "sha256": "0" * 64}},
        "lineage": [],
    }
    (export_dir / "manifest.json").write_text(json.dumps(export_manifest, ensure_ascii=False), encoding="utf-8")

    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    cache_path = build_cache_path(identity, tmp_path / "cache")
    ensure_synced(CacheLayout(cache_path=cache_path, identity=identity), catalog)

    conn = open_cache_ro(cache_path)
    try:
        labels = {
            row["activity_id"]: row["display_label"]
            for row in conn.execute("SELECT activity_id, display_label FROM activities").fetchall()
        }
    finally:
        conn.close()
    for case in CASES["events"]:
        act_id = case["events"][0]["data"]["activity"]["activity_id"]
        assert labels[act_id] == case["text"], case["name"]


def test_load_viewer_catalog_fault_tolerance_and_extra_fields(tmp_path, caplog):
    """@brief 验证目录缺失、size_bytes 不符、非法 JSON 与多余字段容错。"""
    # 1. 多余字段容忍
    d_extra = tmp_path / "extra"
    catalog_extra = {**CASES["catalog"], "apps": [{**r, "retired_extra": True} for r in CASES["catalog"]["apps"]]}
    assets_extra = _freeze_catalog_assets(d_extra, catalog_extra)
    loaded_extra = load_viewer_catalog(_make_identity(d_extra, assets_extra))
    assert loaded_extra.missing_assets == ()
    assert render_app_name(loaded_extra, "bilibili") == "哔哩哔哩"

    # 2. 缺失磁盘文件
    d_missing = tmp_path / "missing_file"
    assets_missing = _freeze_catalog_assets(d_missing, CASES["catalog"])
    (d_missing / "assets" / assets_missing["catalog/app-catalog.jsonl"]["sha256"]).unlink()
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        loaded_missing = load_viewer_catalog(_make_identity(d_missing, assets_missing))
    assert "catalog/app-catalog.jsonl" in loaded_missing.missing_assets
    assert "Frozen catalog file is missing" in caplog.text
    assert render_app_name(loaded_missing, "bilibili") == "名称缺失（bilibili）"

    # 3. 长度不一致
    d_size = tmp_path / "bad_size"
    assets_size = _freeze_catalog_assets(d_size, CASES["catalog"])
    app_file = d_size / "assets" / assets_size["catalog/app-catalog.jsonl"]["sha256"]
    app_file.write_bytes(app_file.read_bytes() + b" ")
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        loaded_size = load_viewer_catalog(_make_identity(d_size, assets_size))
    assert "catalog/app-catalog.jsonl" in loaded_size.missing_assets
    assert "Frozen catalog file size disagrees with the run manifest" in caplog.text

    # 4. 非法 JSON 行
    d_json = tmp_path / "bad_json"
    assets_json = _freeze_catalog_assets(d_json, CASES["catalog"])
    bad_bytes = b"{broken json\n"
    sha_bad = assets_json["catalog/merchant-catalog.jsonl"]["sha256"]
    (d_json / "assets" / sha_bad).write_bytes(bad_bytes)
    assets_json["catalog/merchant-catalog.jsonl"]["size_bytes"] = len(bad_bytes)
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        loaded_json = load_viewer_catalog(_make_identity(d_json, assets_json))
    assert "catalog/merchant-catalog.jsonl" in loaded_json.missing_assets
    assert "Frozen catalog file is unreadable" in caplog.text


def test_wording_adapter_edge_degradations(tmp_path, caplog):
    """@brief 验证缺订单占位、空白助手提问兜底与未知活动/手机步骤降级。"""
    assets = _freeze_catalog_assets(tmp_path, CASES["catalog"])
    catalog = load_viewer_catalog(_make_identity(tmp_path, assets))

    with caplog.at_level(logging.ERROR):
        purchase_snap = {
            "activity_id": "p-miss",
            "agent_id": 1,
            "kind": "purchase",
            "location_id": "home",
            "status": "active",
            "data": {"action": "purchase", "order_ids": ["order-404"]},
        }
        assert render_activity_phrase(catalog, purchase_snap, [None], {}) == "购买名称缺失（order-404）（到店）"
        assert "Purchase activity has no recorded order: order-404" in caplog.text

        caplog.clear()
        assist_snap = {
            "activity_id": "a-blank",
            "agent_id": 1,
            "kind": "assistant",
            "location_id": "home",
            "status": "active",
            "data": {"action": "assistant", "app_id": "chatgpt", "prompt": "   "},
        }
        assert render_activity_phrase(catalog, assist_snap, [None], {}) == "咨询ChatGPT：名称缺失（prompt）"
        assert "Missing recorded object name" in caplog.text

    unsupported = {"activity_id": "u-1", "agent_id": 1, "kind": "retired_wait", "data": {}}
    assert render_activity_phrase(catalog, unsupported, [None], {}) == "—"
    assert render_phone_phrase(catalog, {"kind": "app_foreground", "app_id": "amap", "step": "browsing"}) == (
        "app 前台 · 高德地图 · browsing"
    )
    assert render_phone_phrase(catalog, {"kind": "unknown_notice", "app_id": "amap", "title": "x"}) == "—"


def test_continuous_use_exact_second_chaining_and_boundaries():
    """@brief 验证连续使用整数秒精确拼接、跨日不断、间隙/重叠不连、传递合并与标号格式。"""
    tz = ZoneInfo("Asia/Shanghai")
    t0 = 1767628200  # 2026-01-05 23:50:00+08:00
    activities = [
        {"activity_id": "a1", "agent_id": 1, "kind": "interact", "app_id": "bilibili", "accept_seq": 1},
        {"activity_id": "a2", "agent_id": 1, "kind": "interact", "app_id": "bilibili", "accept_seq": 2},
        {"activity_id": "a3", "agent_id": 1, "kind": "interact", "app_id": "bilibili", "accept_seq": 3},
        # 间隔 1 秒不连
        {"activity_id": "a4", "agent_id": 1, "kind": "interact", "app_id": "bilibili", "accept_seq": 4},
        # 重叠不连
        {"activity_id": "a5", "agent_id": 1, "kind": "interact", "app_id": "douyin", "accept_seq": 5},
        {"activity_id": "a6", "agent_id": 1, "kind": "interact", "app_id": "douyin", "accept_seq": 6},
        # 跨人物不连
        {"activity_id": "a7", "agent_id": 2, "kind": "interact", "app_id": "bilibili", "accept_seq": 7},
        # 无 app_id 的地点做事与非 interact 活动不参与
        {"activity_id": "a8", "agent_id": 1, "kind": "interact", "app_id": None, "accept_seq": 8},
        {"activity_id": "a9", "agent_id": 1, "kind": "search", "app_id": "bilibili", "accept_seq": 9},
    ]
    segments_by_aid = {
        "a1": [{"activity_id": "a1", "agent_id": 1, "start_ts": t0, "end_ts": t0 + 600, "progress_seq": 10}],
        "a2": [{"activity_id": "a2", "agent_id": 1, "start_ts": t0 + 600, "end_ts": t0 + 1200, "progress_seq": 20}],
        "a3": [{"activity_id": "a3", "agent_id": 1, "start_ts": t0 + 1200, "end_ts": t0 + 1800, "progress_seq": 30}],
        "a4": [{"activity_id": "a4", "agent_id": 1, "start_ts": t0 + 1801, "end_ts": t0 + 2100, "progress_seq": 40}],
        "a5": [{"activity_id": "a5", "agent_id": 1, "start_ts": t0, "end_ts": t0 + 500, "progress_seq": 50}],
        "a6": [{"activity_id": "a6", "agent_id": 1, "start_ts": t0 + 499, "end_ts": t0 + 900, "progress_seq": 60}],
        "a7": [{"activity_id": "a7", "agent_id": 2, "start_ts": t0 + 600, "end_ts": t0 + 900, "progress_seq": 70}],
        "a8": [{"activity_id": "a8", "agent_id": 1, "start_ts": t0 + 1800, "end_ts": t0 + 2400, "progress_seq": 80}],
        "a9": [{"activity_id": "a9", "agent_id": 1, "start_ts": t0 + 1800, "end_ts": t0 + 2400, "progress_seq": 90}],
    }
    index = compute_continuous_uses(activities, segments_by_aid, tz)
    assert isinstance(index, ContinuousUseIndex)
    assert ExecutionSegment is not None and ContinuousUseGroup is not None

    mark1 = format_continuous_mark(index, "a1", tz)
    mark2 = format_continuous_mark(index, "a2", tz)
    mark3 = format_continuous_mark(index, "a3", tz)
    assert "01/05 23:50–01/06 00:20" in mark1
    assert "第 1 段，共 3 段" in mark1
    assert "第 2 段，共 3 段" in mark2
    assert "第 3 段，共 3 段" in mark3

    assert format_continuation_note(index, 1, tz) == ""
    assert format_continuation_note(index, 2, tz) == " · 接续 01/05 23:50 起的连续使用"
    assert format_continuation_note(index, 3, tz) == " · 接续 01/05 23:50 起的连续使用"

    for standalone_id in ("a4", "a5", "a6", "a7", "a8", "a9"):
        assert format_continuous_mark(index, standalone_id, tz) == "—"
    assert format_continuation_note(index, 4, tz) == ""
