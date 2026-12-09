"""@brief 运行查看器工作空间管理：目录外缓存解析、输入路径归一、近期运行发现与数据源热切换。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tools.run_viewer import indexer, queries_domain, sources, wording_adapter
from tools.run_viewer.models import CacheLayout, ViewerBadRequestError, ViewerError

if TYPE_CHECKING:
    from tools.run_viewer.server import ViewerState


def default_repo_root() -> Path:
    """@brief 返回包含 pyproject.toml 的仓库根目录，否则回退为当前工作目录。"""
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root if (repo_root / "pyproject.toml").is_file() else Path.cwd()


def resolve_cache_dir(target_dir: Path | None = None, cache_dir: str | None = None) -> Path:
    """@brief 解析并校验目录外观察索引缓存根目录，严禁位于目标目录内部或与之重合。"""
    raw_cache = Path(cache_dir) if cache_dir is not None else default_repo_root() / ".work" / "viewer-cache"
    resolved_cache = raw_cache.resolve()
    if target_dir is not None:
        resolved_target = Path(target_dir).resolve()
        if resolved_cache == resolved_target or resolved_cache.is_relative_to(resolved_target):
            logging.error(
                "Cache directory %s must not be inside or equal to target directory %s",
                resolved_cache,
                resolved_target,
            )
            raise ViewerBadRequestError("Cache directory must not be inside or equal to target directory")
    resolved_cache.mkdir(parents=True, exist_ok=True)
    return resolved_cache


def normalize_target_dir(raw_path: str | Path) -> Path:
    """@brief 校验并归一输入路径；文件上溯父目录，打包目录优先进入 export 或 run 子目录。"""
    raw_text = str(raw_path).strip() if raw_path is not None else ""
    if not raw_text:
        logging.error("Target path must not be empty")
        raise ViewerBadRequestError("Target directory path must not be empty")
    candidate = Path(raw_text).expanduser().resolve()
    if candidate.is_file():
        candidate = candidate.parent
    if not candidate.is_dir():
        logging.error("Target path is not an existing directory: %s", candidate)
        raise ViewerBadRequestError(f"Target directory does not exist: {candidate}")
    if not (candidate / "manifest.json").is_file():
        for sub_name in ("export", "run"):
            child = candidate / sub_name
            if (child / "manifest.json").is_file():
                return child.resolve()
    return candidate


def prepare_layout(target_path: str | Path, cache_dir: str | None = None) -> CacheLayout:
    """@brief 识别目标运行或导出目录并绑定目录外缓存句柄。"""
    target_dir = normalize_target_dir(target_path)
    cache_root = resolve_cache_dir(target_dir, cache_dir)
    identity = sources.detect_source(target_dir)
    cache_path = indexer.build_cache_path(identity, cache_root)
    return CacheLayout(cache_path=cache_path, identity=identity)


def _candidate_runs_roots() -> list[Path]:
    """@brief 收集仓库与当前工作目录下可能存放运行输出的 .work/runs 根目录。"""
    roots: list[Path] = []
    seen: set[Path] = set()
    for base in (default_repo_root(), Path.cwd()):
        runs_root = (base / ".work" / "runs").resolve()
        if runs_root not in seen and runs_root.is_dir():
            seen.add(runs_root)
            roots.append(runs_root)
    return roots


def _summarize_source_dir(child: Path) -> dict[str, Any] | None:
    """@brief 读取单个候选运行或导出目录的摘要卡片数据，不合法时返回空。"""
    try:
        identity = sources.detect_source(child)
    except (ViewerError, OSError) as error:
        logging.error("Skipping unreadable candidate run directory %s: %s", child, error)
        return None
    return {
        "path": str(identity.root),
        "name": identity.root.name,
        "run_id": identity.run_id,
        "source_kind": identity.source_kind,
        "timezone": identity.timezone,
        "agent_ids": list(identity.agent_ids),
        "window": {"start": identity.window_start, "end": identity.window_end},
    }


def discover_recent_sources(limit: int = 20) -> list[dict[str, Any]]:
    """@brief 按清单更新时间倒序发现近期可打开的本地运行目录。"""
    candidates: list[tuple[int, Path]] = []
    seen_dirs: set[Path] = set()
    for runs_root in _candidate_runs_roots():
        for child in runs_root.iterdir():
            manifest = child / "manifest.json"
            resolved = child.resolve()
            if not child.is_dir() or resolved in seen_dirs or not manifest.is_file():
                continue
            seen_dirs.add(resolved)
            try:
                mtime = manifest.stat().st_mtime_ns
            except OSError as error:
                logging.error("Failed to stat manifest in %s: %s", child, error)
                continue
            candidates.append((mtime, resolved))
    candidates.sort(key=lambda item: item[0], reverse=True)
    items: list[dict[str, Any]] = []
    for _, child in candidates[: max(1, limit)]:
        entry = _summarize_source_dir(child)
        if entry is not None:
            items.append(entry)
    return items


def activate_source(state: ViewerState, target_path: str | Path) -> dict[str, Any]:
    """@brief 校验并同步新数据源后原子切换共享服务状态；失败时保留原有数据源不变。"""
    target_dir = normalize_target_dir(target_path)
    with state.sync_lock:
        if state.layout is not None and state.catalog is not None and state.layout.identity.root == target_dir:
            return {**queries_domain.query_meta(state.layout, state.catalog, sync=False), "loaded": True}
    layout = prepare_layout(target_dir, state.cache_dir)
    catalog = wording_adapter.load_viewer_catalog(layout.identity)
    with state.sync_lock:
        indexer.ensure_synced(layout, catalog)
        state.layout = layout
        state.catalog = catalog
        return {**queries_domain.query_meta(layout, catalog, sync=False), "loaded": True}
