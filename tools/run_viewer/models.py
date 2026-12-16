"""@brief 运行查看器后端核心数据模型、固定调色板与只读异常定义。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: 多人物分轨共享调色板，按 agent_id 顺序取模分配。
AGENT_PALETTE: tuple[str, ...] = (
    "#58a6ff",
    "#3fb950",
    "#d29922",
    "#f85149",
    "#d2a8ff",
    "#39c5cf",
    "#ff7b72",
    "#a5d6ff",
)

#: 模型调用分类闭集，与质量报告保持一致。
CALL_CLASSES: tuple[str, ...] = (
    "fresh_decision_turn",
    "turn_with_history",
    "truncation_retry",
    "search_session",
    "assistant_session",
    "content_filter",
    "consolidation",
    "reflection",
    "plan_day",
    "memory_digest",
)


@dataclass(frozen=True)
class SourceIdentity:
    """@brief 已识别数据源的身份、路径与时间窗口元数据。"""

    #: 数据源类型："run" 或 "export"。
    source_kind: str
    #: 目标运行目录或导出目录绝对路径。
    root: Path
    #: 当前运行身份。
    run_id: str
    #: 来源分组身份。
    source_group_id: str
    #: 运行清单 window.timezone。
    timezone: str
    #: 运行窗口起始 UTC 秒。
    window_start: int
    #: 运行窗口结束 UTC 秒。
    window_end: int
    #: 参与人物编号升序元组。
    agent_ids: tuple[int, ...]
    #: 权威运行清单（manifest.json 或 frozen_run_manifest）。
    run_manifest: dict[str, Any]
    #: 导出清单（运行目录为 None）。
    export_manifest: dict[str, Any] | None


@dataclass(frozen=True)
class CacheLayout:
    """@brief 目录外观察索引与同步状态句柄。"""

    #: 目录外缓存库路径（<cache_dir>/<run_id>-<source_kind>-<path_sha256_12>.sqlite）。
    cache_path: Path
    #: 关联数据源身份。
    identity: SourceIdentity


@dataclass(frozen=True)
class QueryScope:
    """@brief 主舞台各视角共享的视口时间与人物过滤条件。"""

    #: 可视窗口起点（UTC 秒），None 表示不限。
    start: int | None
    #: 可视窗口终点（UTC 秒），None 表示不限。
    end: int | None
    #: 指定人物编号，None 表示全部人物。
    agent_id: int | None
    #: 画布 CSS 像素宽度（用于 LOD 与 Min-Max 像素桶计算）。
    width_px: int = 1200


@dataclass(frozen=True)
class RawEventRecord:
    """@brief 增量读取的一条已解析事件及其可选字节切片定位。"""

    #: 完整或脱去大表引用的事件字典。
    event: dict[str, Any]
    #: events.jsonl 行首字节偏移（运行目录为 None）。
    byte_offset: int | None
    #: events.jsonl 行字节长度不含换行（运行目录为 None）。
    byte_length: int | None


class ViewerError(Exception):
    """@brief 查看器统一只读异常基类，承载 HTTP 状态码与机器错误码。"""

    status_code: int = 500
    code: str = "SOURCE_ERROR"

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        """@brief 初始化异常消息并可选覆盖 HTTP 状态码与机器错误码。"""
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code


class ViewerBadRequestError(ViewerError):
    """@brief 非法请求参数异常（HTTP 400 / BAD_REQUEST）。"""

    status_code: int = 400
    code: str = "BAD_REQUEST"


class ViewerForbiddenError(ViewerError):
    """@brief 越权访问或写操作拒绝异常（HTTP 403 / FORBIDDEN）。"""

    status_code: int = 403
    code: str = "FORBIDDEN"


class ViewerNotFoundError(ViewerError):
    """@brief 目标资源不存在异常（HTTP 404 / NOT_FOUND）。"""

    status_code: int = 404
    code: str = "NOT_FOUND"


class ViewerSourceError(ViewerError):
    """@brief 数据源或只读索引损坏异常（HTTP 500 / SOURCE_ERROR）。"""

    status_code: int = 500
    code: str = "SOURCE_ERROR"
