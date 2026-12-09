"""@brief 基于 pywebview 的本地桌面窗口外壳，提供系统选目录框与原生拖拽真实路径桥接。"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import webview
from webview.dom import DOMEventHandler, _dnd_state

from tools.run_viewer import workspace
from tools.run_viewer.models import ViewerError

if TYPE_CHECKING:
    from tools.run_viewer.server import ViewerState


def format_window_title(state: ViewerState) -> str:
    """@brief 按当前已加载运行身份生成桌面窗口标题。"""
    with state.sync_lock:
        layout = state.layout
    if layout is None:
        return "WorldMock 运行查看器"
    return f"WorldMock 运行查看器 — {layout.identity.run_id}"


class DesktopBridge:
    """@brief 暴露给前端 JS 调用的桌面文件框、路径打开与拖拽路径消费桥接器。"""

    def __init__(self, state: ViewerState) -> None:
        """@brief 绑定查看器共享状态并等待窗口挂载。"""
        self._state = state
        self._window: Any = None

    def attach_window(self, window: Any) -> None:
        """@brief 绑定当前激活的 pywebview 窗口句柄。"""
        self._window = window

    def is_desktop(self) -> bool:
        """@brief 标识当前前端运行在本地桌面外壳内部。"""
        return True

    def _sync_window_title(self) -> None:
        """@brief 打开新数据源后同步刷新桌面窗口标题。"""
        if self._window is None:
            return
        try:
            self._window.set_title(format_window_title(self._state))
        except Exception as error:
            logging.error("Failed to update desktop window title: %s", error)

    def open_path(self, raw_path: str) -> dict[str, Any]:
        """@brief 验证并切换查看器数据源，返回前端可直接应用的载荷或结构化错误。"""
        try:
            meta = workspace.activate_source(self._state, raw_path)
            self._sync_window_title()
            return {"ok": True, "cancelled": False, "meta": meta}
        except ViewerError as error:
            logging.error("Desktop open_path rejected %r: %s", raw_path, error)
            return {"ok": False, "cancelled": False, "error": str(error), "code": error.code}
        except Exception as error:
            logging.exception("Unexpected error opening path %r from desktop bridge", raw_path)
            return {"ok": False, "cancelled": False, "error": str(error), "code": "SOURCE_ERROR"}

    def pick_folder_path(self) -> dict[str, Any]:
        """@brief 弹出操作系统原生选目录对话框并立即返回选定路径，供前端先渲染加载提示再同步索引。"""
        if self._window is None:
            logging.error("Desktop pick_folder_path invoked before window attachment")
            return {"ok": False, "cancelled": False, "error": "Desktop window is not ready", "code": "SOURCE_ERROR"}
        try:
            selected = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        except Exception as error:
            logging.exception("Failed to open native folder dialog")
            return {"ok": False, "cancelled": False, "error": str(error), "code": "SOURCE_ERROR"}
        if not selected:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "cancelled": False, "path": selected[0]}

    def pick_folder(self) -> dict[str, Any]:
        """@brief 弹出操作系统原生选目录对话框并在选中后热切换数据源。"""
        picked = self.pick_folder_path()
        if not picked.get("ok"):
            return picked
        return self.open_path(str(picked["path"]))

    def consume_dropped_probe(self) -> dict[str, Any]:
        """@brief 消费前端对拖入文件夹内探测文件回传的真实磁盘路径并打开其所属目录。"""
        paths = _dnd_state.get("paths")
        if not paths:
            return {"ok": False, "empty": True}
        _, full_path = paths[-1]
        paths.clear()
        return self.open_path(full_path)


def _noop_drag(_event: dict[str, Any]) -> None:
    """@brief 允许窗口接收外部文件与文件夹拖放悬停。"""


def _extract_dropped_path(event: dict[str, Any]) -> str | None:
    """@brief 从 pywebview 注入的 DOM drop 事件提取首个真实磁盘路径。"""
    files = (event.get("dataTransfer") or {}).get("files") or []
    for item in files:
        if isinstance(item, dict):
            full_path = item.get("pywebviewFullPath")
            if isinstance(full_path, str) and full_path.strip():
                return full_path
    return None


def _bind_dom_drop(window: Any, bridge: DesktopBridge) -> None:
    """@brief 为已加载页面绑定 DOM 拖放处理器并回传切换结果给前端。"""

    def _on_drop(event: dict[str, Any]) -> None:
        """@brief 处理拖放路径注入，成功时推送新源元信息到页面脚本。"""
        full_path = _extract_dropped_path(event)
        if not full_path:
            return
        result = bridge.open_path(full_path)
        payload = json.dumps(result, ensure_ascii=False)
        try:
            window.evaluate_js(f"window.__worldmockOnDesktopDrop && window.__worldmockOnDesktopDrop({payload});")
        except Exception as error:
            logging.error("Failed to notify frontend after desktop drop: %s", error)

    doc_events = window.dom.document.events
    doc_events.dragenter += DOMEventHandler(_noop_drag, prevent_default=True, stop_propagation=False)
    doc_events.dragover += DOMEventHandler(_noop_drag, prevent_default=True, stop_propagation=False, debounce=200)
    doc_events.drop += DOMEventHandler(_on_drop, prevent_default=True, stop_propagation=False)


def run_desktop_window(url: str, state: ViewerState) -> None:
    """@brief 创建并阻塞运行承载本地查看器界面的 pywebview 原生桌面窗口。"""
    bridge = DesktopBridge(state)
    window = webview.create_window(
        format_window_title(state),
        url,
        js_api=bridge,
        width=1440,
        height=900,
        min_size=(960, 620),
        background_color="#0d1117",
    )
    bridge.attach_window(window)
    window.events.loaded += lambda: _bind_dom_drop(window, bridge)
    webview.start()
