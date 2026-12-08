"""@brief python -m tools.run_viewer 命令行入口、桌面窗口外壳与本地回环服务生命周期管理。"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from tools.run_viewer import desktop, server as server_mod, workspace
from tools.run_viewer.models import CacheLayout, ViewerError

#: 允许静默绑定的本机回环主机名集合。
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
#: 保持既有模块导入契约的目录外缓存解析函数别名。
resolve_cache_dir = workspace.resolve_cache_dir


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """@brief 解析运行查看器命令行参数，支持空启动迎新页、桌面窗口与浏览器模式。"""
    parser = argparse.ArgumentParser(
        prog="python -m tools.run_viewer",
        description="Read-only local viewer for WorldMock run and export directories.",
    )
    parser.add_argument(
        "target_dir",
        nargs="?",
        default=None,
        help="Optional path to a WorldMock run directory or export directory.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host address to bind (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=0, help="Port to bind (default: 0 for OS-assigned).")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--browser", action="store_true", help="Open in external web browser instead of desktop.")
    mode_group.add_argument("--no-browser", action="store_true", help="Serve headless HTTP without opening any window.")
    parser.add_argument("--cache-dir", default=None, help="Out-of-tree SQLite cache directory.")
    return parser.parse_args(list(argv) if argv is not None else None)


def _configure_logging() -> None:
    """@brief 配置日志处理器；在 pythonw.exe 无控制台环境下安全回退至空处理器。"""
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return
    if sys.stderr is not None:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    else:
        root_logger.addHandler(logging.NullHandler())


def _install_signal_handlers(http_server: server_mod.ThreadingHTTPServer) -> None:
    """@brief 注册 SIGTERM 优雅停机信号处理器，避免服务阻塞关闭。"""

    def _shutdown_handler(signum: int, _frame: object) -> None:
        """@brief 收到终止信号后在后台线程异步触发 HTTP 服务退出。"""
        logging.info("Received signal %d; shutting down viewer server.", signum)
        threading.Thread(target=http_server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _shutdown_handler)
    except (ValueError, OSError) as error:
        logging.error("Failed to register SIGTERM handler: %s", error)


def _prepare_startup(args: argparse.Namespace) -> tuple[CacheLayout | None, Path]:
    """@brief 解析目录外缓存路径并在指定初始目录时构建数据源句柄。"""
    if args.host not in _LOOPBACK_HOSTS:
        logging.warning("Binding viewer server to non-loopback host: %s", args.host)
    if args.target_dir is None:
        return None, resolve_cache_dir(None, args.cache_dir)
    layout = workspace.prepare_layout(args.target_dir, args.cache_dir)
    return layout, layout.cache_path


def _emit_ready_line(url: str, cache_label: Path) -> None:
    """@brief 有标准输出控制台时打印单行就绪地址，供自动化检测与终端复制。"""
    if sys.stdout is not None:
        print(f"WorldMock run viewer listening on {url} (cache: {cache_label})", flush=True)


def _serve_desktop(http_server: server_mod.ThreadingHTTPServer, url: str) -> None:
    """@brief 在后台线程运行回环 HTTP 服务并于前台运行 pywebview 桌面窗口。"""
    state: server_mod.ViewerState = http_server.viewer_state  # type: ignore[attr-defined]
    server_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    server_thread.start()
    try:
        desktop.run_desktop_window(url, state)
    finally:
        try:
            http_server.shutdown()
        except Exception as error:
            logging.error("Failed to stop background HTTP server cleanly: %s", error)
        server_thread.join(timeout=5)


def _serve_headless_or_browser(http_server: server_mod.ThreadingHTTPServer, url: str, open_browser: bool) -> None:
    """@brief 按需拉起系统外部浏览器并阻塞运行至收到中断信号。"""
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception as error:
            logging.error("Failed to open browser for %s: %s", url, error)
    _install_signal_handlers(http_server)
    try:
        http_server.serve_forever()
    except KeyboardInterrupt:
        logging.error("Keyboard interrupt received; stopping viewer server.")


def main(argv: Sequence[str] | None = None) -> int:
    """@brief 启动本地只读运行查看器并在退出时释放全部句柄。"""
    _configure_logging()
    args = parse_args(argv)
    try:
        layout, cache_label = _prepare_startup(args)
        http_server = server_mod.create_server(layout, host=args.host, port=args.port, cache_dir=args.cache_dir)
    except (ViewerError, OSError) as error:
        logging.error("Failed to start run viewer: %s", error)
        return 1
    except Exception:
        logging.exception("Unexpected error starting run viewer")
        return 1
    host, port = http_server.server_address[:2]
    url = f"http://{host}:{port}/"
    _emit_ready_line(url, cache_label)
    try:
        if args.no_browser or args.browser:
            _serve_headless_or_browser(http_server, url, args.browser)
        else:
            _serve_desktop(http_server, url)
    finally:
        http_server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
