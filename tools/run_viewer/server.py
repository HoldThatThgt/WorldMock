"""@brief 基于 ThreadingHTTPServer 的本地只读运行查看器 HTTP 服务与静态资源分发。"""

from __future__ import annotations

import json
import logging
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from tools.run_viewer import indexer, queries_domain, queries_timeline, wakeup_inspector, wording_adapter, workspace
from tools.run_viewer.models import (
    CacheLayout,
    QueryScope,
    ViewerBadRequestError,
    ViewerError,
    ViewerForbiddenError,
    ViewerNotFoundError,
    ViewerSourceError,
)
from tools.run_viewer.wording_adapter import ViewerCatalog

#: 静态资源扩展名到 Content-Type 映射表。
_STATIC_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
#: 请求体允许的最大字节数（1 MiB）。
_MAX_POST_BYTES = 1024 * 1024


#: 允许切换数据源的本机回环客户端地址集合。
_LOOPBACK_CLIENT_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
#: 客户端主动取消或断开连接产生的常见套接字异常集合。
_CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)


@dataclass
class ViewerState:
    """@brief 本地查看器服务实例共享的只读状态上下文。"""

    layout: CacheLayout | None     # 目录外缓存布局与源身份（未打开目录时为 None）
    catalog: ViewerCatalog | None  # 容错冻结显示目录映射（未打开目录时为 None）
    cache_dir: str | None          # 用户指定的目录外缓存根目录
    sync_lock: threading.Lock      # 增量索引同步与源切换互斥锁
    static_dir: Path               # 静态前端资源根目录


class _ViewerHTTPServer(ThreadingHTTPServer):
    """@brief 支持后台守护线程与端口快速复用的本地多线程 HTTP 服务。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler],
                 viewer_state: ViewerState) -> None:
        """@brief 初始化 HTTP 服务并绑定查看器共享状态。"""
        self.viewer_state = viewer_state
        super().__init__(server_address, handler_cls)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """@brief 拦截客户端主动断开连接异常并记录单行英文错误日志，避免标准错误堆栈洪泛。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, _CLIENT_DISCONNECT_ERRORS):
            logging.error("Client %s disconnected abruptly: %s", client_address, exc)
            return
        super().handle_error(request, client_address)


def _error_status_and_code(error: ViewerError) -> tuple[int, str]:
    """@brief 将 ViewerError 家族映射为标准 HTTP 状态码与英文错误码。"""
    if isinstance(error, ViewerBadRequestError):
        return 400, "BAD_REQUEST"
    if isinstance(error, ViewerForbiddenError):
        return 403, "FORBIDDEN"
    if isinstance(error, ViewerNotFoundError):
        return 404, "NOT_FOUND"
    if isinstance(error, ViewerSourceError):
        return 500, "SOURCE_ERROR"
    return 500, "SOURCE_ERROR"


def _parse_optional_int(query: dict[str, list[str]], key: str) -> int | None:
    """@brief 解析可选整数查询参数，格式非法时记录英文日志并抛出 400 错误。"""
    vals = query.get(key)
    if not vals or vals[0] == "":
        return None
    try:
        return int(vals[0])
    except ValueError as error:
        logging.error("Invalid integer query parameter %s=%r: %s", key, vals[0], error)
        raise ViewerBadRequestError(f"Parameter '{key}' must be an integer") from error


def _parse_required_int(query: dict[str, list[str]], key: str) -> int:
    """@brief 解析必填整数查询参数，缺失或格式非法时记录英文日志并抛出 400 错误。"""
    value = _parse_optional_int(query, key)
    if value is None:
        logging.error("Missing required integer query parameter: %s", key)
        raise ViewerBadRequestError(f"Missing required parameter '{key}'")
    return value


def _parse_width_px(query: dict[str, list[str]]) -> int:
    """@brief 解析画布 CSS 像素宽度参数并约束在 [200, 4096] 区间内。"""
    raw = _parse_optional_int(query, "width_px")
    if raw is None:
        return 1200
    if raw <= 0:
        logging.error("Invalid width_px parameter: %d", raw)
        raise ViewerBadRequestError("Parameter 'width_px' must be positive")
    return max(200, min(4096, raw))


def _parse_scope(query: dict[str, list[str]], require_window: bool = False) -> QueryScope:
    """@brief 从 URL 查询字典提取共享视口范围与人物过滤上下文。"""
    if require_window:
        start: int | None = _parse_required_int(query, "start")
        end: int | None = _parse_required_int(query, "end")
    else:
        start = _parse_optional_int(query, "start")
        end = _parse_optional_int(query, "end")
    agent_id = _parse_optional_int(query, "agent_id")
    width_px = _parse_width_px(query)
    return QueryScope(start=start, end=end, agent_id=agent_id, width_px=width_px)


def _resolve_static_file(static_dir: Path, rel_path: str) -> Path:
    """@brief 校验静态资源相对路径不越界并返回可读文件路径。"""
    decoded = unquote(rel_path)
    if not decoded or "\x00" in decoded or decoded.startswith("/") or "\\" in decoded or Path(decoded).is_absolute():
        logging.error("Forbidden static asset path requested: %r", rel_path)
        raise ViewerForbiddenError("Static path traversal is forbidden")
    if ".." in Path(decoded).parts:
        logging.error("Forbidden parent segment in static path: %r", rel_path)
        raise ViewerForbiddenError("Static path traversal is forbidden")
    static_root = static_dir.resolve()
    target = (static_root / decoded).resolve()
    if not target.is_relative_to(static_root) or target == static_root:
        logging.error("Resolved static path escapes root: %s", target)
        raise ViewerForbiddenError("Static path traversal is forbidden")
    if not target.is_file():
        logging.error("Static asset not found: %s", target)
        raise ViewerNotFoundError(f"Static asset not found: {decoded}")
    return target


def _require_loaded(state: ViewerState) -> tuple[CacheLayout, ViewerCatalog]:
    """@brief 校验查看器已加载有效运行或导出目录，否则记录英文日志并抛出 400 异常。"""
    with state.sync_lock:
        layout = state.layout
        catalog = state.catalog
    if layout is None or catalog is None:
        logging.error("Requested data endpoint while no run or export directory is loaded")
        raise ViewerBadRequestError("No run or export directory is currently loaded")
    return layout, catalog


def _require_loopback_client(client_host: str) -> None:
    """@brief 校验请求方是否为本机回环地址，防止跨机触发本地目录切换。"""
    if client_host not in _LOOPBACK_CLIENT_HOSTS:
        logging.error("Forbidden non-loopback open-source request from %s", client_host)
        raise ViewerForbiddenError("Source switching is restricted to loopback clients")


def _handle_meta(state: ViewerState, query: dict[str, list[str]]) -> dict[str, Any]:
    """@brief 返回已加载源元信息（可选增量同步）或未加载态的近期运行列表。"""
    sync = query.get("sync") == ["1"]
    with state.sync_lock:
        if state.layout is None or state.catalog is None:
            return {
                "loaded": False,
                "run_id": None,
                "source_kind": None,
                "recent_runs": workspace.discover_recent_sources(),
            }
        return {**queries_domain.query_meta(state.layout, state.catalog, sync=sync), "loaded": True}


def _handle_sources(state: ViewerState) -> dict[str, Any]:
    """@brief 返回当前源加载状态、当前目录路径与近期可打开运行清单。"""
    with state.sync_lock:
        layout = state.layout
    return {
        "loaded": layout is not None,
        "current_path": str(layout.identity.root) if layout is not None else None,
        "recent_runs": workspace.discover_recent_sources(),
    }


def _dispatch_get_api(state: ViewerState, path: str, query: dict[str, list[str]]) -> dict[str, Any]:
    """@brief 分发所有只读 GET /api/* 路由请求。"""
    if path == "/api/meta":
        return _handle_meta(state, query)
    if path == "/api/sources":
        return _handle_sources(state)
    layout, _ = _require_loaded(state)
    if path == "/api/overview":
        return queries_domain.query_overview(layout, _parse_scope(query))
    if path == "/api/timeline":
        include_minimap = query.get("include_minimap") == ["1"]
        return queries_timeline.query_timeline(layout, _parse_scope(query, True), include_minimap)
    if path == "/api/series":
        return queries_timeline.query_series(layout, _parse_scope(query, True))
    if path == "/api/activity-stream":
        stream_filters = {
            "slot": query.get("slot", [""])[0],
            "q": query.get("q", [""])[0],
            "include_rejected": query.get("include_rejected", ["1"])[0] != "0",
            "cursor": _parse_optional_int(query, "cursor") or 0,
            "limit": _parse_optional_int(query, "limit") or 200,
        }
        return queries_timeline.query_activity_stream(layout, _parse_scope(query), stream_filters)
    if path == "/api/wakeups":
        cursor = _parse_optional_int(query, "cursor") or 0
        limit = _parse_optional_int(query, "limit") or 100
        only_anom = query.get("only_anomalies") == ["1"]
        return wakeup_inspector.query_wakeups(layout, _parse_scope(query), only_anom, cursor, limit)
    return _dispatch_get_api_detail(state, path, query)


def _dispatch_get_api_detail(state: ViewerState, path: str, query: dict[str, list[str]]) -> dict[str, Any]:
    """@brief 分发唤醒穿透、记忆、消费与事件明细等 GET /api/* 路由。"""
    layout, catalog = _require_loaded(state)
    if path.startswith("/api/wakeup/"):
        wid = unquote(path[len("/api/wakeup/"):]).strip()
        if not wid:
            logging.error("Empty wakeup_id in request path: %s", path)
            raise ViewerBadRequestError("Missing wakeup_id in path")
        return wakeup_inspector.inspect_wakeup(layout, catalog, wid, query.get("include_full") == ["1"])
    if path == "/api/memories":
        return queries_domain.query_memories(layout, _parse_scope(query))
    if path == "/api/commerce":
        cursor = _parse_optional_int(query, "cursor") or 0
        limit = _parse_optional_int(query, "limit") or 100
        return queries_domain.query_commerce(layout, _parse_scope(query), cursor, limit)
    if path == "/api/events":
        filters = {
            "types": query.get("types", [""])[0],
            "q": query.get("q", [""])[0],
            "cursor": _parse_optional_int(query, "cursor") or 0,
            "limit": _parse_optional_int(query, "limit") or 100,
        }
        return queries_domain.query_events(layout, _parse_scope(query), filters)
    if path.startswith("/api/event/"):
        raw_seq = unquote(path[len("/api/event/"):]).strip()
        if not raw_seq or not raw_seq.isascii() or not raw_seq.isdigit() or int(raw_seq) <= 0:
            logging.error("Invalid event_seq in path: %r", raw_seq)
            raise ViewerBadRequestError("Event sequence must be a positive integer")
        return queries_domain.query_event_detail(layout, int(raw_seq))
    logging.error("Unknown GET endpoint requested: %s", path)
    raise ViewerNotFoundError(f"Unknown endpoint: {path}")


class _ViewerRequestHandler(BaseHTTPRequestHandler):
    """@brief 处理查看器静态页面与只读 JSON API 请求。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        """@brief 将标准 HTTP 访问日志路由到 logging.debug，保持标准输出洁净。"""
        logging.debug("HTTP %s: " + format, self.address_string(), *args)

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        """@brief 发送带缓存禁用头的原始 HTTP 响应字节，客户端取消连接时静默关闭。"""
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except _CLIENT_DISCONNECT_ERRORS as error:
            self.close_connection = True
            logging.error("Client disconnected before HTTP response completed: %s", error)

    def _send_json(self, status: int, payload: Any) -> None:
        """@brief 序列化并发送 UTF-8 JSON 响应。"""
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", raw)

    def _send_static(self, target: Path) -> None:
        """@brief 按文件扩展名发送本地静态资源内容。"""
        mime = _STATIC_MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send_bytes(200, mime, target.read_bytes())

    def _read_json_body(self) -> dict[str, Any]:
        """@brief 读取并校验 POST 请求体的 JSON 对象。"""
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or not raw_len.isascii() or not raw_len.isdigit():
            logging.error("Missing or invalid Content-Length header: %r", raw_len)
            raise ViewerBadRequestError("Missing or invalid Content-Length header")
        length = int(raw_len)
        if length > _MAX_POST_BYTES:
            logging.error("Request body exceeds maximum size: %d", length)
            raise ViewerBadRequestError("Request body is too large")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            logging.error("Invalid JSON request body: %s", error)
            raise ViewerBadRequestError("Request body must be valid UTF-8 JSON") from error
        if not isinstance(body, dict):
            logging.error("JSON request body is not an object")
            raise ViewerBadRequestError("JSON request body must be an object")
        return body

    def do_GET(self) -> None:
        """@brief 响应静态页面、资源及全部只读查询 GET 接口。"""
        state: ViewerState = self.server.viewer_state  # type: ignore[attr-defined]
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if path == "/":
                self._send_static(_resolve_static_file(state.static_dir, "index.html"))
                return
            if path.startswith("/static/"):
                self._send_static(_resolve_static_file(state.static_dir, path[len("/static/"):]))
                return
            if path.startswith("/api/"):
                self._send_json(200, _dispatch_get_api(state, path, query))
                return
            logging.error("Unknown path requested: %s", path)
            raise ViewerNotFoundError(f"Unknown endpoint: {path}")
        except ViewerError as error:
            status, code = _error_status_and_code(error)
            logging.error("Viewer GET %s error (%s): %s", path, code, error)
            self._send_json(status, {"error": str(error), "code": code})
        except Exception as error:
            logging.exception("Unexpected error handling GET %s", path)
            self._send_json(500, {"error": str(error), "code": "SOURCE_ERROR"})

    def _dispatch_post(self, state: ViewerState, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """@brief 分发只读 SQL 审计与本机目录热切换 POST 请求。"""
        if path == "/api/sql":
            layout, _ = _require_loaded(state)
            sql_text = body.get("sql")
            target = body.get("target", "index")
            return queries_domain.execute_readonly_sql(layout, sql_text, target=target)  # type: ignore[arg-type]
        if path == "/api/open-source":
            _require_loopback_client(self.client_address[0])
            raw_path = body.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                logging.error("Missing or invalid path field in /api/open-source payload")
                raise ViewerBadRequestError("Field 'path' must be a non-empty string")
            return workspace.activate_source(state, raw_path)
        logging.error("Unknown POST endpoint requested: %s", path)
        raise ViewerNotFoundError(f"Unknown endpoint: {path}")

    def do_POST(self) -> None:
        """@brief 响应只读 SQL 审计及回环目录热切换 POST 接口。"""
        state: ViewerState = self.server.viewer_state  # type: ignore[attr-defined]
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
            result = self._dispatch_post(state, path, body)
            self._send_json(200, result)
        except ViewerError as error:
            status, code = _error_status_and_code(error)
            logging.error("Viewer POST %s error (%s): %s", path, code, error)
            self._send_json(status, {"error": str(error), "code": code})
        except Exception as error:
            logging.exception("Unexpected error handling POST %s", path)
            self._send_json(500, {"error": str(error), "code": "SOURCE_ERROR"})


def create_server(
    layout: CacheLayout | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    cache_dir: str | None = None,
) -> ThreadingHTTPServer:
    """@brief 构造并初始化本地只读查看器 ThreadingHTTPServer 实例，支持空源欢迎态启动。"""
    catalog: ViewerCatalog | None = None
    if layout is not None:
        catalog = wording_adapter.load_viewer_catalog(layout.identity)
        indexer.ensure_synced(layout, catalog)
    static_dir = Path(__file__).resolve().parent / "static"
    state = ViewerState(
        layout=layout,
        catalog=catalog,
        cache_dir=cache_dir,
        sync_lock=threading.Lock(),
        static_dir=static_dir,
    )
    server: _ViewerHTTPServer | None = None
    try:
        server = _ViewerHTTPServer((host, port), _ViewerRequestHandler, state)
        return server
    except Exception as error:
        logging.error("Failed to create viewer HTTP server on %s:%s: %s", host, port, error)
        if server is not None:
            server.server_close()
        raise
