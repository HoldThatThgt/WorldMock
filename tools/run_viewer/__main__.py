"""@brief python -m tools.run_viewer 命令行入口与本地回环服务生命周期管理。"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from tools.run_viewer import indexer, server as server_mod, sources
from tools.run_viewer.models import CacheLayout, ViewerBadRequestError, ViewerError

#: 允许静默绑定的本机回环主机名集合。
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """@brief 解析运行查看器命令行参数。"""
    parser = argparse.ArgumentParser(
        prog="python -m tools.run_viewer",
        description="Read-only local viewer for WorldMock run and export directories.",
    )
    parser.add_argument("target_dir", help="Path to a WorldMock run directory or export directory.")
    parser.add_argument("--host", default="127.0.0.1", help="Host address to bind (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=0, help="Port to bind (default: 0 for OS-assigned).")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a web browser automatically.")
    parser.add_argument("--cache-dir", default=None, help="Out-of-tree SQLite cache directory.")
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_cache_dir(target_dir: Path, cache_dir: str | None = None) -> Path:
    """@brief 解析并校验目录外观察索引缓存根目录，严禁位于目标目录内部或与之重合。"""
    resolved_target = Path(target_dir).resolve()
    if cache_dir is not None:
        raw_cache = Path(cache_dir)
    else:
        repo_root = Path(__file__).resolve().parents[2]
        base = repo_root if (repo_root / "pyproject.toml").is_file() else Path.cwd()
        raw_cache = base / ".work" / "viewer-cache"
    resolved_cache = raw_cache.resolve()
    if resolved_cache == resolved_target or resolved_cache.is_relative_to(resolved_target):
        logging.error(
            "Cache directory %s must not be inside or equal to target directory %s",
            resolved_cache,
            resolved_target,
        )
        raise ViewerBadRequestError("Cache directory must not be inside or equal to target directory")
    resolved_cache.mkdir(parents=True, exist_ok=True)
    return resolved_cache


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


def _serve_until_stopped(
    http_server: server_mod.ThreadingHTTPServer,
    layout: CacheLayout,
    no_browser: bool,
) -> None:
    """@brief 输出单行就绪信息、按需打开浏览器并阻塞至收到中断信号。"""
    host, port = http_server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"WorldMock run viewer listening on {url} (cache: {layout.cache_path})", flush=True)
    if not no_browser:
        try:
            webbrowser.open(url)
        except Exception as error:
            logging.error("Failed to open browser for %s: %s", url, error)
    _install_signal_handlers(http_server)
    try:
        http_server.serve_forever()
    except KeyboardInterrupt:
        logging.error("Keyboard interrupt received; stopping viewer server.")


def _prepare_layout(args: argparse.Namespace) -> CacheLayout:
    """@brief 校验目标目录、解析目录外缓存路径并检测只读数据源身份。"""
    target_dir = Path(args.target_dir).resolve()
    if not target_dir.is_dir():
        logging.error("Target path is not an existing directory: %s", target_dir)
        raise ViewerBadRequestError(f"Target directory does not exist: {target_dir}")
    if args.host not in _LOOPBACK_HOSTS:
        logging.warning("Binding viewer server to non-loopback host: %s", args.host)
    cache_root = resolve_cache_dir(target_dir, args.cache_dir)
    identity = sources.detect_source(target_dir)
    cache_path = indexer.build_cache_path(identity, cache_root)
    return CacheLayout(cache_path=cache_path, identity=identity)


def main(argv: Sequence[str] | None = None) -> int:
    """@brief 启动本地只读运行查看器 HTTP 服务并在退出时释放全部句柄。"""
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args(argv)
    try:
        layout = _prepare_layout(args)
        http_server = server_mod.create_server(layout, host=args.host, port=args.port)
    except (ViewerError, OSError) as error:
        logging.error("Failed to start run viewer: %s", error)
        return 1
    except Exception:
        logging.exception("Unexpected error starting run viewer")
        return 1
    try:
        _serve_until_stopped(http_server, layout, args.no_browser)
    finally:
        http_server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
