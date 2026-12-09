"""@brief 桌面外壳、空源迎新态、目录归一、回环热切换、拖放探针与 pythonw 无控制台启动测试。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tools.run_viewer import __main__ as cli_main_mod
from tools.run_viewer import desktop, server as server_mod, workspace
from tools.run_viewer.server import create_server

ROOT = Path(__file__).resolve().parents[3]
WORDING_CASES = json.loads((ROOT / "tests" / "fixtures" / "display-wording-cases.json").read_text(encoding="utf-8"))


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    """@brief 发送 HTTP JSON 请求并返回状态码与字典。"""
    raw = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if raw is not None else {}
    req = urllib.request.Request(url, data=raw, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _write_export_dir(root: Path, run_id: str) -> Path:
    """@brief 写出含单条终态事件的最小合法导出目录。"""
    import hashlib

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

    event = {
        "event_seq": 1,
        "event_id": f"evt-{run_id}-1",
        "run_id": run_id,
        "occurred_at": 1767571200,
        "recorded_at": "2026-01-05T00:00:00+00:00",
        "agent_id": 1,
        "wakeup_id": None,
        "action_id": None,
        "activity_id": None,
        "event_type": "run_ended",
        "visibility": "agent",
        "source_kind": "environment",
        "state_version_before": 0,
        "state_version_after": 1,
        "resource_changes": {},
        "caused_by": [],
        "data": {},
    }
    (root / "events.jsonl").write_text(json.dumps(event, ensure_ascii=False) + "\n", encoding="utf-8")
    window = {"start": "2026-01-05T00:00:00+08:00", "end": "2026-01-06T00:00:00+08:00", "timezone": "Asia/Shanghai"}
    run_manifest = {
        "schema_version": 10,
        "run_id": run_id,
        "source_group_id": f"grp-{run_id}",
        "agent_ids": [1],
        "window": window,
        "environment_assets": assets,
        "lineage": [],
    }
    export_manifest = {
        "schema_version": 12,
        "run_id": run_id,
        "source_group_id": f"grp-{run_id}",
        "window": window,
        "frozen_run_manifest": run_manifest,
        "artifacts": {"events": {"path": "events.jsonl", "rows": 1, "sha256": "0" * 64}},
        "lineage": [],
    }
    (root / "manifest.json").write_text(json.dumps(export_manifest, ensure_ascii=False), encoding="utf-8")
    return root


def test_unloaded_server_and_loopback_source_switching(tmp_path):
    """@brief 空源启动返回 loaded=False，支持目录/文件归一热切换、无效目录回滚保留与非回环拒绝。"""
    exp_a = _write_export_dir(tmp_path / "exp_a", "run-alpha")
    exp_b = _write_export_dir(tmp_path / "exp_b", "run-beta")
    bad_dir = tmp_path / "not_a_run"
    bad_dir.mkdir()
    cache_dir = tmp_path / "viewer_cache"

    srv = create_server(None, host="127.0.0.1", port=0, cache_dir=str(cache_dir))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, meta = _http_json(f"{base}/api/meta")
        assert st == 200 and meta["loaded"] is False and meta["run_id"] is None

        st, sources_info = _http_json(f"{base}/api/sources")
        assert st == 200 and sources_info["loaded"] is False and sources_info["current_path"] is None

        st, err = _http_json(f"{base}/api/timeline?start=1767571200&end=1767657600")
        assert st == 400 and err["code"] == "BAD_REQUEST"

        st, switched_a = _http_json(f"{base}/api/open-source", method="POST", body={"path": str(exp_a)})
        assert st == 200 and switched_a["loaded"] is True and switched_a["run_id"] == "run-alpha"

        # 拖入目录内 manifest.json 文件时自动归一至所属目录并成功热切换。
        st, switched_b = _http_json(
            f"{base}/api/open-source", method="POST", body={"path": str(exp_b / "manifest.json")}
        )
        assert st == 200 and switched_b["loaded"] is True and switched_b["run_id"] == "run-beta"

        # 打开非法目录（缺少 manifest.json）或不存在路径失败后，当前已加载的 run-beta 状态必须保持不变。
        st, bad_err = _http_json(f"{base}/api/open-source", method="POST", body={"path": str(bad_dir)})
        assert st == 500 and bad_err["code"] == "SOURCE_ERROR"
        st, missing_err = _http_json(
            f"{base}/api/open-source", method="POST", body={"path": str(tmp_path / "does_not_exist")}
        )
        assert st == 400 and missing_err["code"] == "BAD_REQUEST"
        st, after_bad = _http_json(f"{base}/api/meta")
        assert st == 200 and after_bad["run_id"] == "run-beta"
    finally:
        srv.shutdown()
        srv.server_close()

    with pytest.raises(Exception):
        server_mod._require_loopback_client("10.20.30.40")


def test_desktop_bridge_dialog_drop_and_launcher(tmp_path, monkeypatch):
    """@brief 桌面桥接选目录、拖放全路径回调、探测消费与 pythonw 无标准流启动均可安全执行。"""
    exp_a = _write_export_dir(tmp_path / "exp_desk_a", "desk-alpha")
    exp_b = _write_export_dir(tmp_path / "exp_desk_b", "desk-beta")
    cache_dir = tmp_path / "desk_cache"
    srv = create_server(None, host="127.0.0.1", port=0, cache_dir=str(cache_dir))
    state = srv.viewer_state  # type: ignore[attr-defined]
    eval_calls: list[str] = []

    class _FakeEvents:
        def __init__(self) -> None:
            self.loaded = self

        def __iadd__(self, fn):
            return self

    class _FakeDoc:
        def __init__(self) -> None:
            self.events = _FakeEvents()
            self.dragenter = self
            self.dragover = self
            self.drop = self

        @property
        def document(self):
            return self

    class _FakeWindow:
        def __init__(self) -> None:
            self.titles: list[str] = []
            self.dialog_result: tuple[str, ...] | None = None
            self.dom = _FakeDoc()

        def set_title(self, title: str) -> None:
            self.titles.append(title)

        def create_file_dialog(self, _kind):
            return self.dialog_result

        def evaluate_js(self, script: str) -> None:
            eval_calls.append(script)

    try:
        win = _FakeWindow()
        bridge = desktop.DesktopBridge(state)
        bridge.attach_window(win)
        assert bridge.is_desktop() is True
        assert desktop.format_window_title(state) == "WorldMock 运行查看器"

        assert bridge.pick_folder() == {"ok": False, "cancelled": True}
        win.dialog_result = (str(exp_a),)
        picked = bridge.pick_folder()
        assert picked["ok"] is True and picked["meta"]["run_id"] == "desk-alpha"
        assert win.titles[-1].endswith("desk-alpha")

        # 模拟 WebView2 探针回传目录内 manifest.json 的真实路径。
        desktop._dnd_state["paths"] = [("manifest.json", str(exp_b / "manifest.json"))]
        probed = bridge.consume_dropped_probe()
        assert probed["ok"] is True and probed["meta"]["run_id"] == "desk-beta"
        assert desktop._dnd_state["paths"] == []

        # 模拟直接从 DOMEventHandler 提取 pywebviewFullPath 触发回调。
        handlers: list = []

        class _CaptureList(list):
            def __iadd__(self, fn):
                handlers.append(fn)
                return self

        class _DropDoc:
            def __init__(self) -> None:
                self.dragenter = _CaptureList()
                self.dragover = _CaptureList()
                self.drop = _CaptureList()
                self.events = self

            @property
            def document(self):
                return self

        win.dom = _DropDoc()
        desktop._bind_dom_drop(win, bridge)
        assert len(handlers) == 3
        handlers[2].callback({"dataTransfer": {"files": [{"pywebviewFullPath": str(exp_a)}]}})
        assert any("desk-alpha" in js for js in eval_calls)

        bad_res = bridge.open_path(str(tmp_path / "missing-dir"))
        assert bad_res["ok"] is False and bad_res["code"] == "BAD_REQUEST"
    finally:
        srv.server_close()

    # pythonw.exe 下 stdout/stderr 为 None 时默认入口与桌面回调不抛异常。
    captured: list[str] = []
    monkeypatch.setattr(cli_main_mod.sys, "stdout", None)
    monkeypatch.setattr(cli_main_mod.sys, "stderr", None)
    monkeypatch.setattr(desktop, "run_desktop_window", lambda url, _state: captured.append(url))
    exit_code = cli_main_mod.main(["--cache-dir", str(tmp_path / "pyw_cache")])
    assert exit_code == 0 and len(captured) == 1 and captured[0].startswith("http://127.0.0.1:")

    # 检查双下划线 cmd 快捷入口存在且不触发遗留短横线文件名守卫。
    cmd_path = ROOT / "tools" / "run_viewer.cmd"
    assert cmd_path.is_file()
    cmd_text = cmd_path.read_text(encoding="utf-8")
    assert "tools.run_viewer" in cmd_text and "pythonw.exe" in cmd_text
    assert workspace.normalize_target_dir(exp_a / "manifest.json") == exp_a.resolve()


def test_bundle_dir_resolution_and_pick_folder_path(tmp_path):
    """@brief 验证含 export/run 子目录的实验打包目录自动解析，以及两步式 pick_folder_path 立即返回路径。"""
    bundle_both = tmp_path / "exec-bundle-both"
    _write_export_dir(bundle_both / "export", "bundle-export-id")
    run_sub = bundle_both / "run"
    run_sub.mkdir(parents=True, exist_ok=True)
    (run_sub / "manifest.json").write_text("{}", encoding="utf-8")
    assert workspace.normalize_target_dir(str(bundle_both)) == (bundle_both / "export").resolve()

    bundle_run_only = tmp_path / "exec-bundle-run"
    run_only_sub = bundle_run_only / "run"
    run_only_sub.mkdir(parents=True, exist_ok=True)
    (run_only_sub / "manifest.json").write_text("{}", encoding="utf-8")
    assert workspace.normalize_target_dir(str(bundle_run_only)) == run_only_sub.resolve()

    cache_dir = tmp_path / "bundle_cache"
    srv = create_server(None, host="127.0.0.1", port=0, cache_dir=str(cache_dir))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        st, opened = _http_json(f"{base}/api/open-source", method="POST", body={"path": str(bundle_both)})
        assert st == 200 and opened["loaded"] is True and opened["run_id"] == "bundle-export-id"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)

    # pick_folder_path 只返回选定路径，不阻塞索引也不提前修改 ViewerState。
    srv2 = create_server(None, host="127.0.0.1", port=0, cache_dir=str(cache_dir))
    try:
        class _DialogWin:
            def __init__(self) -> None:
                self.result: tuple[str, ...] | None = None

            def create_file_dialog(self, _kind):
                return self.result

        win = _DialogWin()
        bridge = desktop.DesktopBridge(srv2.viewer_state)  # type: ignore[attr-defined]
        bridge.attach_window(win)
        assert bridge.pick_folder_path() == {"ok": False, "cancelled": True}
        win.result = (str(bundle_both),)
        picked = bridge.pick_folder_path()
        assert picked == {"ok": True, "cancelled": False, "path": str(bundle_both)}
        assert srv2.viewer_state.layout is None  # type: ignore[attr-defined]
    finally:
        srv2.server_close()

