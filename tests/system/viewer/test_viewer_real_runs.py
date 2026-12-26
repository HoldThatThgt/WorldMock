"""@brief 真实运行目录、已认证导出目录、CLI 子进程、绝对零写入、并发盯盘与 30 天多人物尺度测试。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path

from tests.footprints.recording import export_completed, recorded_engine, short_window
from tests.life.conftest import advance_next, purchase, use_app
from tests.life.environment_runtime import act, conclude_app_use, finish_activity, run_to_end
from tools.run_viewer.indexer import build_cache_path, ensure_synced
from tools.run_viewer.models import CacheLayout, QueryScope
from tools.run_viewer.queries_domain import query_meta
from tools.run_viewer.queries_timeline import query_series, query_timeline
from tools.run_viewer.server import create_server
from tools.run_viewer.sources import detect_source
from tools.run_viewer.wakeup_inspector import inspect_wakeup
from tools.run_viewer.wording_adapter import load_viewer_catalog
from worldmock.recording_engine.validation.validation import validate_export

ROOT = Path(__file__).resolve().parents[3]
WORDING_CASES = json.loads((ROOT / "tests" / "fixtures" / "display-wording-cases.json").read_text(encoding="utf-8"))
_READY_RE = re.compile(r"^WorldMock run viewer listening on (http://[^\s]+/) \(cache: .+\)$")


def _snapshot_tree(directory: Path) -> dict[str, tuple[int, int, str]]:
    """@brief 记录目录下全部文件的相对路径、字节数、修改纳秒与 SHA-256。"""
    snap: dict[str, tuple[int, int, str]] = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(directory).as_posix()
        stat = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        snap[rel] = (stat.st_size, stat.st_mtime_ns, digest)
    return snap


def _viewer_env() -> dict[str, str]:
    """@brief 构造能解析当前工作树 src 与 tools 的子进程环境。"""
    env = dict(os.environ)
    entries = [str(ROOT), str(ROOT / "src")]
    if env.get("PYTHONPATH"):
        entries.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(entries)
    return env


def _start_viewer_cli(target_dir: Path, cache_dir: Path, extra_args: list[str] | None = None):
    """@brief 启动真实 python -m tools.run_viewer 子进程并等待就绪 URL。"""
    cmd = [
        sys.executable,
        "-m",
        "tools.run_viewer",
        str(target_dir),
        "--no-browser",
        "--cache-dir",
        str(cache_dir),
        *(extra_args or []),
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=_viewer_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + 20.0
    url = None
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        match = _READY_RE.match(line.strip())
        if match:
            url = match.group(1).rstrip("/")
            break
    if url is None:
        stderr = proc.stderr.read() if proc.stderr else ""
        proc.terminate()
        proc.wait(timeout=5)
        raise AssertionError(f"Viewer CLI did not emit ready line. stderr={stderr}")
    return proc, url


def _stop_proc(proc: subprocess.Popen[str]) -> tuple[str, str]:
    """@brief 优雅终止子进程并读取剩余输出。"""
    proc.terminate()
    try:
        out, err = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired as error:
        logging.error("Viewer CLI did not exit cleanly after SIGTERM: %s", error)
        proc.kill()
        out, err = proc.communicate(timeout=5)
    return out, err


def _http_get_text(url: str) -> tuple[int, str]:
    """@brief 请求文本资源。"""
    with urllib.request.urlopen(url, timeout=15) as resp:
        return resp.status, resp.read().decode("utf-8")


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    """@brief 请求 JSON 接口并返回状态码与字典。"""
    raw = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if raw is not None else {}
    req = urllib.request.Request(url, data=raw, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _assert_run_api_surface(base: str, expected_seq: int) -> None:
    """@brief 验证运行目录开启后的静态页面与全套只读 API 契约。"""
    st_html, html = _http_get_text(f"{base}/")
    assert st_html == 200 and 'type="module"' in html and ".hint" not in html
    st_js, _ = _http_get_text(f"{base}/static/app.js")
    assert st_js == 200
    st, meta = _http_json(f"{base}/api/meta?sync=1")
    assert st == 200 and meta["source_kind"] == "run" and meta["indexed_through_seq"] == expected_seq
    assert meta["catalog"]["ready"] is True and meta["agents"]
    w_start, w_end = meta["window"]["start"], meta["window"]["end"]
    st, overview = _http_json(f"{base}/api/overview?start={w_start}&end={w_end}")
    assert st == 200 and overview["summary"]["event_count"] == expected_seq
    st, tl = _http_json(f"{base}/api/timeline?start={w_start}&end={w_end}&include_minimap=1")
    assert st == 200 and tl["lod"] in {"micro", "meso", "macro"} and tl["tracks"]
    st, series = _http_json(f"{base}/api/series?start={w_start}&end={w_end}")
    assert st == 200 and "thresholds" in series and series["agents"]
    st, wakeups = _http_json(f"{base}/api/wakeups?start={w_start}&end={w_end}")
    assert st == 200 and wakeups["items"]
    wid = wakeups["items"][0]["wakeup_id"]
    st, w_detail = _http_json(f"{base}/api/wakeup/{wid}?include_full=1")
    assert st == 200 and w_detail["wakeup"]["wakeup_id"] == wid
    st, memories = _http_json(f"{base}/api/memories?start={w_start}&end={w_end}")
    assert st == 200 and "digests" in memories
    st, commerce = _http_json(f"{base}/api/commerce?start={w_start}&end={w_end}")
    assert st == 200 and commerce["ledger"] and commerce["orders"]
    st, events_page = _http_json(f"{base}/api/events?start={w_start}&end={w_end}&types=observation")
    assert st == 200 and events_page["items"]
    st, obs_detail = _http_json(f"{base}/api/event/{events_page['items'][0]['event_seq']}")
    assert st == 200 and isinstance(obs_detail["event"]["data"]["activity_bindings"], list)
    st, sql_idx = _http_json(f"{base}/api/sql", method="POST",
                             body={"sql": "SELECT count(*) FROM event_index", "target": "index"})
    assert st == 200 and sql_idx["rows"][0][0] == expected_seq
    st, sql_run = _http_json(f"{base}/api/sql", method="POST",
                             body={"sql": "SELECT count(*) FROM events", "target": "run"})
    assert st == 200 and sql_run["rows"][0][0] == expected_seq


def test_real_run_and_certified_export_cli_zero_write_and_full_api(engine_factory, tmp_path):
    """@brief 真实运行目录与已认证导出经 CLI 启动、全接口验证及目录绝对零写入比对。"""
    engine, _ = recorded_engine(engine_factory)
    run_dir = engine.context.store.run_dir
    export_dir = tmp_path / "certified_export"
    export_completed(engine, export_dir)
    expected_seq = engine.context.store.last_event_seq
    engine.close()

    run_before = _snapshot_tree(run_dir)
    export_before = _snapshot_tree(export_dir)
    cache_dir = tmp_path / "outside_cache"

    proc, base = _start_viewer_cli(run_dir, cache_dir)
    try:
        _assert_run_api_surface(base, expected_seq)
    finally:
        _stop_proc(proc)

    proc_exp, base_exp = _start_viewer_cli(export_dir, cache_dir)
    try:
        st, exp_meta = _http_json(f"{base_exp}/api/meta")
        assert st == 200 and exp_meta["source_kind"] == "export"
        assert exp_meta["indexed_through_seq"] == expected_seq
        st, sql_exp_run = _http_json(f"{base_exp}/api/sql", method="POST",
                                     body={"sql": "SELECT 1", "target": "run"})
        assert st == 403 and sql_exp_run["code"] == "FORBIDDEN"
    finally:
        _stop_proc(proc_exp)

    assert _snapshot_tree(run_dir) == run_before
    assert _snapshot_tree(export_dir) == export_before
    validate_export(export_dir)


def test_cli_cache_dir_rejection_and_non_loopback_host_warning(engine_factory, tmp_path):
    """@brief 越界缓存目录返回非零退出码，显式非回环 --host 打印英文告警并正常服务。"""
    engine = engine_factory(mutate=short_window)
    run_dir = engine.context.store.run_dir
    engine.close()

    bad = subprocess.run(
        [sys.executable, "-m", "tools.run_viewer", str(run_dir), "--no-browser", "--cache-dir", str(run_dir / "c")],
        cwd=ROOT,
        env=_viewer_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert bad.returncode != 0

    proc, _ = _start_viewer_cli(run_dir, tmp_path / "cache", extra_args=["--host", "0.0.0.0"])
    _, err = _stop_proc(proc)
    assert "0.0.0.0" in err or "loopback" in err.lower()


def _live_window(persona, config):
    """@brief 三小时运行窗口，便于并发盯盘测试完成多次活动周期。"""
    persona["initial_state"]["location"] = "四季便利"
    config["stop_time"] = config["start_time"] + timedelta(hours=3)


def _poll_loop(port: int, stop_poll: threading.Event, poll_errors: list[str]) -> None:
    """@brief 在主线程写库期间持续执行增量同步与只读查询。"""
    base = f"http://127.0.0.1:{port}"
    while not stop_poll.is_set():
        try:
            st, meta = _http_json(f"{base}/api/meta?sync=1")
            if st != 200:
                poll_errors.append(f"/api/meta status {st}: {meta}")
            st_ev, _ = _http_json(f"{base}/api/events?limit=20")
            if st_ev != 200:
                poll_errors.append(f"/api/events status {st_ev}")
        except Exception as exc:
            logging.error("Live poller failed: %s", exc)
            poll_errors.append(str(exc))
        time.sleep(0.02)


def test_concurrent_live_monitoring_zero_lock_conflicts(engine_factory, tmp_path):
    """@brief 运行宿主持续写入 FootprintStore 时并发请求 /api/meta?sync=1 与视口查询无锁冲突。"""
    engine = engine_factory(mutate=_live_window)
    run_dir = engine.context.store.run_dir
    _, init_res = act(engine, "init-buy", purchase("纸巾"))
    if init_res.status == "in_progress":
        finish_activity(engine, init_res, "init-buy")
    identity = detect_source(run_dir)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "live_cache"), identity=identity)
    ensure_synced(layout, load_viewer_catalog(identity))

    server = create_server(layout, host="127.0.0.1", port=0)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    stop_poll = threading.Event()
    poll_errors: list[str] = []
    poll_thread = threading.Thread(target=_poll_loop, args=(port, stop_poll, poll_errors), daemon=True)
    poll_thread.start()
    try:
        for idx in range(3):
            while not engine.scheduling_state().ready_agent_ids:
                advance_next(engine)
            _, res = act(engine, f"live-{idx}", use_app("哔哩哔哩"))
            if res.status == "in_progress":
                conclude_app_use(engine, res.activity_id, f"live-done-{idx}")
        run_to_end(engine)
        stop_poll.set()
        poll_thread.join(timeout=5)
        assert poll_errors == []

        st, final_meta = _http_json(f"http://127.0.0.1:{port}/api/meta?sync=1")
        assert st == 200
        assert final_meta["indexed_through_seq"] == engine.context.store.last_event_seq
    finally:
        stop_poll.set()
        poll_thread.join(timeout=5)
        server.shutdown()
        server.server_close()
        srv_thread.join(timeout=5)
        engine.close()


def _write_stress_export(export_dir: Path, t0: int) -> int:
    """@brief 构造 30 天多人物合成压力导出目录并返回总事件条数。"""
    export_dir.mkdir(parents=True)
    assets_dir = export_dir / "assets"
    assets_dir.mkdir()
    assets: dict[str, dict] = {}
    for sec, key in (
        ("apps", "catalog/app-catalog.jsonl"),
        ("contents", "catalog/content-catalog.jsonl"),
        ("goods", "catalog/merchant-catalog.jsonl"),
        ("locations", "catalog/location.jsonl"),
        ("travel_methods", "catalog/travel-method.jsonl"),
    ):
        lines = [json.dumps(r, ensure_ascii=False) for r in WORDING_CASES["catalog"][sec]]
        raw = ("\n".join(lines) + "\n").encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        (assets_dir / sha).write_bytes(raw)
        assets[key] = {"sha256": sha, "size_bytes": len(raw), "media_type": "text/plain"}

    seq = 0
    with (export_dir / "events.jsonl").open("w", encoding="utf-8") as fh:
        for day in range(30):
            for step in range(240):
                ts = t0 + day * 86400 + step * 360
                for agent_id in (1, 2, 3):
                    seq += 1
                    wid = f"w-{agent_id}-{day}-{step}"
                    energy = 360.0 if (agent_id == 1 and day == 14 and step == 100) else 1900.0
                    data = (
                        {"wakeup_id": wid, "wake_reasons": ["session_open"]}
                        if step % 12 == 0
                        else {
                            "agent_id": agent_id, "location_id": "home", "balance_fen": 50000 - day * 100,
                            "body": {"levels": {"appetite": "很饿" if energy < 800 else "不饿"},
                                     "values": {"energy_kcal": energy, "sleep_deficit_hours": 0.5,
                                                "relaxation_need": 0.2, "social_need": 0.2}},
                            "active_activities": [],
                        }
                    )
                    row = {
                        "event_seq": seq, "event_id": f"se-{seq}", "run_id": "stress-30d",
                        "occurred_at": ts, "recorded_at": "2026-01-05T00:00:00+00:00",
                        "agent_id": agent_id, "wakeup_id": wid if step % 12 == 0 else None,
                        "action_id": None, "activity_id": None,
                        "event_type": "decision_started" if step % 12 == 0 else "observation",
                        "visibility": "agent", "source_kind": "environment",
                        "state_version_before": seq - 1, "state_version_after": seq,
                        "resource_changes": {}, "caused_by": [], "data": data,
                    }
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    window = {"start": "2026-01-05T00:00:00+08:00", "end": "2026-02-04T00:00:00+08:00", "timezone": "Asia/Shanghai"}
    run_manifest = {
        "schema_version": 11, "run_id": "stress-30d", "source_group_id": "stress-30d",
        "agent_ids": [1, 2, 3], "window": window, "environment_assets": assets, "lineage": [],
    }
    export_manifest = {
        "schema_version": 14, "run_id": "stress-30d", "source_group_id": "stress-30d", "window": window,
        "frozen_run_manifest": run_manifest,
        "artifacts": {"events": {"path": "events.jsonl", "rows": seq, "sha256": "0" * 64}}, "lineage": [],
    }
    (export_dir / "manifest.json").write_text(json.dumps(export_manifest, ensure_ascii=False), encoding="utf-8")
    return seq


def test_thirty_day_multi_agent_scale_stress(tmp_path):
    """@brief 30 天多人物合成压力运行（数万事件）验证冷/温同步响应、三档 LOD、Min-Max 极值与单唤醒秒开。"""
    t0 = 1767571200
    export_dir = tmp_path / "stress_30d"
    seq = _write_stress_export(export_dir, t0)

    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "stress_cache"), identity=identity)

    t_cold = time.monotonic()
    synced = ensure_synced(layout, catalog)
    assert synced["indexed_through_seq"] == seq and time.monotonic() - t_cold < 30.0

    t_warm = time.monotonic()
    warm_meta = query_meta(layout, catalog, sync=True)
    assert time.monotonic() - t_warm < 2.0 and len(warm_meta["agents"]) == 3

    macro = query_timeline(layout, QueryScope(start=t0, end=t0 + 30 * 86400, agent_id=None, width_px=1200))
    assert macro["lod"] == "macro" and len(macro["tracks"]) == 3
    assert query_timeline(layout, QueryScope(start=t0, end=t0 + 86400, agent_id=1, width_px=1200))["lod"] == "meso"
    assert query_timeline(layout, QueryScope(start=t0, end=t0 + 3600, agent_id=1, width_px=1200))["lod"] == "micro"

    series = query_series(layout, QueryScope(start=t0, end=t0 + 30 * 86400, agent_id=1, width_px=600))
    assert series["agents"][0]["mode"] == "minmax"
    assert min(p["energy_kcal"] for p in series["agents"][0]["points"]) == 360.0

    t_wake = time.monotonic()
    w_mid = inspect_wakeup(layout, catalog, "w-1-14-96", include_full=False)
    assert time.monotonic() - t_wake < 2.0 and w_mid["wakeup"]["wakeup_id"] == "w-1-14-96"


def test_empty_cli_startup_and_hot_source_switch_zero_write(engine_factory, tmp_path):
    """@brief 不带目录启动无头服务后热切换真实运行与导出目录，全程对两份源目录零写入。"""
    engine, _ = recorded_engine(engine_factory)
    run_dir = engine.context.store.run_dir
    export_dir = tmp_path / "certified_export"
    export_completed(engine, export_dir)
    expected_seq = engine.context.store.last_event_seq
    engine.close()

    run_before = _snapshot_tree(run_dir)
    export_before = _snapshot_tree(export_dir)
    cache_dir = tmp_path / "outside_switch_cache"

    cmd = [sys.executable, "-m", "tools.run_viewer", "--no-browser", "--cache-dir", str(cache_dir)]
    proc = subprocess.Popen(
        cmd, cwd=ROOT, env=_viewer_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"
    )
    assert proc.stdout is not None
    deadline = time.monotonic() + 20.0
    base = None
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        match = _READY_RE.match(line.strip())
        if match:
            base = match.group(1).rstrip("/")
            break
    assert base is not None, "Empty viewer CLI did not emit ready line"
    try:
        st, empty_meta = _http_json(f"{base}/api/meta")
        assert st == 200 and empty_meta["loaded"] is False and empty_meta["run_id"] is None

        st, sw_run = _http_json(f"{base}/api/open-source", method="POST", body={"path": str(run_dir)})
        assert st == 200 and sw_run["loaded"] is True and sw_run["source_kind"] == "run"
        _assert_run_api_surface(base, expected_seq)

        st, sw_exp = _http_json(f"{base}/api/open-source", method="POST", body={"path": str(export_dir)})
        assert st == 200 and sw_exp["loaded"] is True and sw_exp["source_kind"] == "export"
        assert sw_exp["indexed_through_seq"] == expected_seq
    finally:
        _stop_proc(proc)

    assert _snapshot_tree(run_dir) == run_before
    assert _snapshot_tree(export_dir) == export_before
