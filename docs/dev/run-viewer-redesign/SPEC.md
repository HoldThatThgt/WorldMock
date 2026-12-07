# 运行查看器（`python -m tools.run_viewer`）整体重设计 · 开发规格

- 状态：已冻结；本规格是提案的实现说明，按本规格实现；基线提交 `3087ad82`
- 提案：[运行查看器（python -m tools.run_viewer）整体重设计方案](PROPOSAL.md)
- 相关模块设计：[总体架构](../../design/01-architecture.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[运行装配与决策循环](../../design/10-runtime.md)、[运行与操作手册](../../manual/runtime.md)

本规格定义面向长程大场景与多人物并发模拟的本地只读运行查看器 `python -m tools.run_viewer` 的全部模块划分、存储模型、只读接口契约、前端交互组件、引导与文档变更、遗留清理清单、测试矩阵及并行实施轨道。全部后端实现内聚于 `tools/run_viewer/`，静态前端内聚于 `tools/run_viewer/static/`，对 `src/worldmock/**`、`pyproject.toml`、`uv.lock`、`requirements/**`、`scripts/compare_runs.py` 与 `tests/unit/engineering/test_compare_runs.py` 保持零修改。

```mermaid
flowchart LR
    Target["目标目录（运行目录或导出目录，严格只读）"] --> Adapter["sources.py：数据源适配器与字节/分件水合"]
    Adapter --> Indexer["indexer.py：目录外增量 SQLite 观察索引（.work/viewer-cache）"]
    Indexer --> Queries["queries_timeline / wakeup_inspector / queries_domain"]
    Wording["wording_adapter.py + display_wording.py"] --> Indexer
    Wording --> Queries
    Cont["continuous_use.py：连续使用聚合"] --> Indexer
    Queries --> Server["server.py：127.0.0.1 ThreadingHTTPServer + 静态前端"]
    Server --> Browser["static/*.js：共享 TimeViewport 与右侧唤醒检查抽屉"]
```

## 包结构与单向依赖边界

### 文件清单与绝对禁止触碰范围

| 序号 | 分类 | 路径 | 职责或边界说明 |
| --- | --- | --- | --- |
| 1 | 新增后端入口与模型 | `tools/run_viewer/__init__.py`、`__main__.py`、`models.py` | 包标记、CLI 解析与启动本地回环服务、数据类与只读异常定义 |
| 2 | 新增写法与连续使用 | `tools/run_viewer/wording_adapter.py`、`continuous_use.py` | 复用 `display_wording.py` 的容错名称映射与统一显示写法、连续使用区间聚合 |
| 3 | 新增只读源与索引器 | `tools/run_viewer/sources.py`、`indexer.py` | `运行目录` / `导出目录`只读读取、指纹校验、目录外增量观察索引建库 |
| 4 | 新增分域查询与穿透 | `tools/run_viewer/queries_timeline.py`、`wakeup_inspector.py`、`queries_domain.py` | 多尺度时间轴与 Min-Max 包络查询、唤醒因果水合与七层解析、总览/记忆/商业/事件/只读 SQL（对应提案 `queries.py` 的按域模块化拆分） |
| 5 | 新增服务端 | `tools/run_viewer/server.py` | `ThreadingHTTPServer` 路由分发、同源安全、静态资源与 JSON 响应 |
| 6 | 新增前端静态资源 | `tools/run_viewer/static/index.html`、`styles.css`、`api.js`、`viewport.js`、`tracks.js`、`drawer.js`、`views.js`、`app.js` | 零构建原生 ES Module 与 Canvas 2D 共享时间视口工作台（无 `.hint` 说明横幅） |
| 7 | 更新引导与工作流 | `scripts/bootstrap_environment.py`、`.github/workflows/tests.yml`、`.github/workflows/rebuildable-environment.yml` | 清理 `node:sqlite` 探针与 Linux `libatomic1` 安装步，改为普通 Node.js 运行时可用性探测 |
| 8 | 更新文档 | `README.md`、`docs/manual/runtime.md`、`docs/design/01-architecture.md`、`docs/design/05-recording-engine.md`、`docs/design/10-runtime.md` | 切换查看器入口与架构描述至 `python -m tools.run_viewer`，清理旧纯前端与 `sql.js` 描述 |
| 9 | 删除遗留查看器 | `tools/run-viewer.html`、`tools/run-viewer-*.js`、`tools/run-viewer-*.css`、`tests/system/viewer/*.cjs`、`tests/system/viewer/test_run_viewer.py` | 彻底删除旧版网页、JS 显示写法镜像、旧样式表、`.cjs` 测试夹具及旧 pytest 封装（由 `test_viewer_frontend_esm.py` 取代），不留兼容分支 |
| 10 | 新增与更新测试 | `tests/unit/viewer/*`、`tests/system/viewer/*`、`tests/unit/engineering/test_bootstrap.py`、`test_environment_profiles.py`、`test_framework_removal.py` | 覆盖后端单测、真实系统/并发/零写入/尺度压测、`node --test` ES Module 测试与代码风格门禁 |
| 11 | 严禁修改范围 | `src/worldmock/**`、`pyproject.toml`、`uv.lock`、`requirements/**`、`scripts/compare_runs.py`、`tests/unit/engineering/test_compare_runs.py`、`tests/fixtures/viewer-context.json`、`tests/fixtures/display-wording-cases.json` | 零字节改动，保持 `runtime_code_sha256()` 与完整日基线绝对不变 |

### 依赖边界与代码风格硬约束

- **标准库零新增依赖**：`tools/run_viewer/*.py` 仅使用 Python 标准库（`argparse`、`dataclasses`、`datetime`、`hashlib`、`http.server`、`json`、`logging`、`pathlib`、`re`、`sqlite3`、`threading`、`time`、`typing`、`urllib.parse`、`webbrowser`、`zoneinfo`）与 `worldmock` 只读公开接口。
- **单向依赖方向**：`tools/run_viewer/` 仅允许单向导入以下引擎模块，严禁反向被 `src/worldmock/` 导入：
  - `worldmock.runtime.monitoring.status`：`HEARTBEAT_INTERVAL_SECONDS`、`HEARTBEAT_STALE_INTERVALS`、`event_type_counts`、`read_status`
  - `worldmock.recording_engine.storage.store`：`EVENT_PAGE_SIZE`
  - `worldmock.recording_engine.storage.observation_parts`：`rehydrate_observation`
  - `worldmock.recording_engine.projections.presentation.display_wording`：`ContentName`、`DisplayNames`、`TITLE_LIST_LIMIT`、`activity_phrase`、`delivery_delay_phrase`、`display_name`、`goods_items`、`phone_phrase`、`title_list`、`event_content_id`
  - `worldmock.recording_engine.validation.frozen_environment`：`FIXED_ENVIRONMENT_ASSETS`
  - `worldmock.state.observation.labels`：`ACTIVITY_KIND_LABELS`、`PROMPT_SUMMARY_LIMIT`、`prompt_summary`
  - `worldmock.exchange_engine.definitions.constants`：`WALKING_TRAVEL_METHOD_ID`、`WALKING_TRAVEL_METHOD_NAME`
  - `worldmock.exchange_engine.definitions.body_constants`：`BODY_CONSTANTS`
  - `worldmock.exchange_engine.conditions.activity_rules`：`ACTIVITY_ACTIONS`
  - `worldmock.recording_engine.events.models`：`Event`
  - `worldmock.agents.prompt.tool_groups`：`expand_tool_layer`
- **风格门禁一致性**：`tools/run_viewer/**/*.py` 逐条满足仓库工程风格约束（单行宽度至多 `120` 字符、单文件至多 `2000` 行、每个函数或方法含装饰器至多 `50` 行、入参至多 `5` 个且不计 `self`/`cls`、每个函数与方法含带中文的 Doxygen docstring `"""@brief ..."""`、异常分支写入英文 `logging.error(...)`）。同时保持 `test_framework_removal.py` 的 `_PRODUCTION_ROOTS = ["src/worldmock", "tools/analysis"]` 不变，并禁止在 `tools/`、`scripts/`、`tests/` 中出现任何被禁止的框架名称或退役进程环境变量名。

---

## 命令行入口、模块接口与数据模型契约

### 命令行入口（`tools/run_viewer/__main__.py`）

```sh
python -m tools.run_viewer <目录> [--host 127.0.0.1] [--port 0] [--no-browser] [--cache-dir <路径>]
```

- **位置参数 `target_dir`**：目标`运行目录`或`导出目录`路径（启动时解析为规范绝对路径，校验存在且为合法目录）。
- **`--host`**：默认 `127.0.0.1`；若用户显式传入非回环地址，记录英文告警日志仍按参数绑定。
- **`--port`**：默认 `0`（由操作系统分配空闲端口）。
- **`--no-browser`**：布尔开关，缺省为 `False`；未指定时在服务就绪后调用 `webbrowser.open(url)` 打开默认浏览器。
- **`--cache-dir`**：可选路径，缺省为仓库根（`Path(__file__).resolve().parents[2]`）或当前工作目录下的 `.work/viewer-cache`；缓存根目录严禁位于 `target_dir` 内部或等于 `target_dir`（若违规，启动阶段即记录英文 `logging.error` 并以非零退出码终止）。
- **就绪输出**：服务监听成功后向标准输出打印单行就绪信息 `WorldMock run viewer listening on http://<host>:<port>/ (cache: <cache_path>)` 并阻塞至收到 `SIGINT`/`SIGTERM`。
- **入口函数签名**：
  - `parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace`
  - `resolve_cache_dir(target_dir: Path, cache_dir: str | None = None) -> Path`
  - `main(argv: Sequence[str] | None = None) -> int`

### 核心数据模型与常量（`tools/run_viewer/models.py`）

为严格满足每函数至多 `5` 个入参约束，跨模块传递采用不可变数据类打包上下文，全部数据结构在源码中以中文注释说明每个成员语义：

```python
@dataclass(frozen=True)
class SourceIdentity:
    """@brief 已识别数据源的身份、路径与时间窗口元数据。"""
    source_kind: str                      # "run" 或 "export"
    root: Path                            # 目标运行目录或导出目录绝对路径
    run_id: str                           # 当前运行身份
    source_group_id: str                  # 来源分组身份
    timezone: str                         # 运行清单 window.timezone
    window_start: int                     # 运行窗口起始 UTC 秒
    window_end: int                       # 运行窗口结束 UTC 秒
    agent_ids: tuple[int, ...]            # 参与人物编号升序元组
    run_manifest: dict[str, Any]          # 权威运行清单（manifest.json 或 frozen_run_manifest）
    export_manifest: dict[str, Any] | None  # 导出清单（运行目录为 None）

@dataclass(frozen=True)
class CacheLayout:
    """@brief 目录外观察索引与同步状态句柄。"""
    cache_path: Path                      # .work/viewer-cache/<run_id>-<source_kind>-<path_sha256_12>.sqlite
    identity: SourceIdentity              # 关联数据源身份

@dataclass(frozen=True)
class QueryScope:
    """@brief 主舞台各视角共享的视口时间与人物过滤条件。"""
    start: int | None                     # 可视窗口起点（UTC 秒），None 表示不限
    end: int | None                       # 可视窗口终点（UTC 秒），None 表示不限
    agent_id: int | None                  # 指定人物编号，None 表示全部人物
    width_px: int = 1200                  # 画布 CSS 像素宽度（用于 LOD 与 Min-Max 像素桶计算）

@dataclass(frozen=True)
class RawEventRecord:
    """@brief 增量读取的一条已解析事件及其可选字节切片定位。"""
    event: dict[str, Any]                 # 完整或脱去大表引用的事件字典
    byte_offset: int | None               # events.jsonl 行首字节偏移（运行目录为 None）
    byte_length: int | None               # events.jsonl 行字节长度不含换行（运行目录为 None）
```

- **固定颜色与标签常量**：
  - `AGENT_PALETTE: tuple[str, ...]`：`("#58a6ff", "#3fb950", "#d29922", "#f85149", "#d2a8ff", "#39c5cf", "#ff7b72", "#a5d6ff")`（按 `agent_id` 顺序取模分配，完全解除旧版只能区分两人的限制）。
  - `CALL_CLASSES: tuple[str, ...]`：与 `quality.py` 一致（`fresh_decision_turn`、`turn_with_history`、`truncation_retry`、`search_session`、`assistant_session`、`consolidation`、`reflection`、`plan_day`、`memory_digest`）。
  - `ViewerError` 异常家族：`ViewerBadRequestError`（HTTP `400`、`BAD_REQUEST`）、`ViewerForbiddenError`（HTTP `403`、`FORBIDDEN`）、`ViewerNotFoundError`（HTTP `404`、`NOT_FOUND`）、`ViewerSourceError`（HTTP `500`、`SOURCE_ERROR`）。

### 后端各模块公开签名契约

| 序号 | 模块 | 公开类与函数签名（全部 `<= 5` 入参） |
| --- | --- | --- |
| 1 | `wording_adapter.py` | `ViewerCatalog` dataclass（`names: DisplayNames`, `locations_by_id: dict[str, dict]`, `missing_assets: tuple[str, ...]`, `reported_keys: set[str]`）；`load_viewer_catalog(identity: SourceIdentity) -> ViewerCatalog`；`render_activity_phrase(catalog: ViewerCatalog, snapshot: dict, content_ids: Sequence[str \| None], orders: Mapping[str, Mapping]) -> str`；`render_phone_phrase(catalog: ViewerCatalog, data: Mapping[str, Any]) -> str`；`render_location_name(catalog: ViewerCatalog, location_id: str \| None) -> str`；`render_goods_name(catalog: ViewerCatalog, goods_id: str \| None) -> str`；`render_app_name(catalog: ViewerCatalog, app_id: str \| None) -> str` |
| 2 | `continuous_use.py` | `ExecutionSegment`、`ContinuousUseGroup`、`ContinuousUseIndex` dataclasses；`compute_continuous_uses(activities: Sequence[dict], segments_by_aid: Mapping[str, list[dict]], tz: ZoneInfo) -> ContinuousUseIndex`；`format_continuous_mark(index: ContinuousUseIndex, activity_id: str, tz: ZoneInfo) -> str`；`format_continuation_note(index: ContinuousUseIndex, accept_seq: int, tz: ZoneInfo) -> str` |
| 3 | `sources.py` | `detect_source(target_dir: Path) -> SourceIdentity`；`probe_source_head(identity: SourceIdentity, check_seq: int \| None = None) -> dict[str, Any]`（返回 `first_event_id`、`latest_seq`、`check_event_id`）；`iter_source_events(identity: SourceIdentity, after_seq: int, byte_cursor: int = 0) -> tuple[list[RawEventRecord], int]`（每次至多 `EVENT_PAGE_SIZE=256` 条）；`read_raw_event(identity: SourceIdentity, event_seq: int, byte_offset: int \| None = None, byte_length: int \| None = None) -> dict[str, Any]`；`read_agent_names(identity: SourceIdentity) -> dict[int, str]`；`read_liveness_status(identity: SourceIdentity) -> dict[str, Any] \| None`；`read_agent_memory_md(identity: SourceIdentity, agent_id: int) -> str \| None` |
| 4 | `indexer.py` | `build_cache_path(identity: SourceIdentity, cache_dir: Path) -> Path`；`open_cache_ro(cache_path: Path) -> sqlite3.Connection`；`ensure_synced(layout: CacheLayout, catalog: ViewerCatalog) -> dict[str, Any]`（返回同步水位与元信息）；`classify_model_call(req_event: dict, prev_feedback_code: str \| None) -> str` |
| 5 | `queries_timeline.py` | `query_timeline(layout: CacheLayout, scope: QueryScope, include_minimap: bool = False) -> dict[str, Any]`；`query_series(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]`；`downsample_minmax(points: Sequence[dict], start: int, end: int, width_px: int) -> tuple[str, list[dict]]` |
| 6 | `wakeup_inspector.py` | `query_wakeups(layout: CacheLayout, scope: QueryScope, only_anomalies: bool = False, cursor: int = 0, limit: int = 100) -> dict[str, Any]`；`inspect_wakeup(layout: CacheLayout, catalog: ViewerCatalog, wakeup_id: str, include_full: bool = False) -> dict[str, Any]`；`parse_request_layers(req_event: dict) -> dict[str, Any]`；`compare_request_blocks(current: list[dict], previous: list[dict]) -> list[dict]`；`extract_reasoning_text(msg_or_resp: dict) -> str \| None` |
| 7 | `queries_domain.py` | `query_meta(layout: CacheLayout, catalog: ViewerCatalog, sync: bool = True) -> dict[str, Any]`；`query_overview(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]`；`query_memories(layout: CacheLayout, scope: QueryScope) -> dict[str, Any]`；`query_commerce(layout: CacheLayout, scope: QueryScope, cursor: int = 0, limit: int = 100) -> dict[str, Any]`；`query_events(layout: CacheLayout, scope: QueryScope, filters: dict[str, Any]) -> dict[str, Any]`；`query_event_detail(layout: CacheLayout, event_seq: int) -> dict[str, Any]`；`execute_readonly_sql(layout: CacheLayout, sql_text: str, target: str = "index") -> dict[str, Any]` |
| 8 | `server.py` | `ViewerState` dataclass（`layout: CacheLayout`, `catalog: ViewerCatalog`, `sync_lock: threading.Lock`, `static_dir: Path`）；`create_server(layout: CacheLayout, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer` |

---

## 只读数据源与目录外增量观察索引

### 缓存路径与失效指纹规则

- **默认缓存文件名**：`<cache_dir>/<run_id>-<source_kind>-<path_sha256_12>.sqlite`，其中 `path_sha256_12 = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:12]`（细化自提案默认命名，追加 12 位路径摘要以防同名 `run_id` 在不同目录下冲突）。
- **严格零写入保证**：对目标`运行目录`或`导出目录`打开的 SQLite 连接一律使用 `file:<encoded_path>?mode=ro` URI 并立即执行 `PRAGMA query_only=ON;`；读取 JSONL / 清单 / `MEMORY.md` / `assets/<sha256>` 仅使用只读二进制或 UTF-8 句柄，绝不向目标目录创建任何文件、锁文件、WAL 或 `-shm` 副产物。
- **原子前缀指纹核对（`indexer.py`）**：每次打开与每次 `GET /api/meta?sync=1` 执行同步前，读取源头探针结果 `(first_event_id, check_event_id, latest_seq)`：
  - 若缓存库不存在、`meta_state` 缺失、或缓存记录的 `(run_id, source_kind, first_event_id, indexed_through_seq, indexed_event_id)` 与数据源同位不符（如覆盖重跑、分支回退或空库截断），立即关闭并删除旧缓存文件（以及同前缀 `-wal` / `-shm` 临时文件），从 `event_seq = 1` 重建干净缓存库。
  - 若缓存有效且 `latest_seq > indexed_through_seq`，仅增量拉取 `(indexed_through_seq, latest_seq]` 区间事件，单页事务提交后立即推进 `meta_state.indexed_through_seq` 与 `indexed_event_id`。

```mermaid
sequenceDiagram
    participant Api as "server.py /api/meta"
    participant Indexer as "indexer.py"
    participant Cache as "目录外缓存 SQLite"
    participant Src as "sources.py（运行库或导出文件）"

    Api->>Indexer: "ensure_synced(layout, catalog)"
    Indexer->>Src: "probe_source_head(identity, cached_seq)"
    Indexer->>Cache: "读取 meta_state 指纹"
    alt "缓存缺失或五元组指纹不匹配"
        Indexer->>Cache: "删除旧缓存并建新架构，置水位为 0"
    end
    loop "cursor < latest_seq，每批最多 EVENT_PAGE_SIZE = 256 条"
        Indexer->>Src: "iter_source_events（读完页后立即 close 源只读连接）"
        Src-->>Indexer: "返回 RawEventRecord 列表"
        Indexer->>Indexer: "更新活动、连续使用、余额累加与派生表"
        Indexer->>Cache: "单事务写入批增量并更新 meta_state 水位"
    end
    Indexer-->>Api: "返回最新同步状态与水位"
```

### 运行目录与导出目录适配器（`tools/run_viewer/sources.py`）

- **`detect_source(target_dir: Path) -> SourceIdentity`**：
  - 优先识别`导出目录`：存在 `manifest.json` 且顶层包含 `frozen_run_manifest`（dict）及 `artifacts.events.path`。提取 `run_id`、`source_group_id`、`window`（ISO 字符串转整秒 UTC epoch、`timezone`）、`frozen_run_manifest.agent_ids`（升序去重）。
  - 其次识别`运行目录`：存在 `manifest.json`（含 `agent_ids`、`window.start`、`window.end`、`window.timezone`）与 `footprints.sqlite`。
  - 若两者皆不满足或缺失关键字段，记录英文 `logging.error` 并抛出 `ViewerSourceError`。
- **分页事件迭代与只读锁安全（`iter_source_events`）**：
  - **运行目录模式**：每次打开 `footprints.sqlite?mode=ro` 后执行 `PRAGMA query_only=ON;`，仅查询 `SELECT event_seq, event_id, body FROM events WHERE event_seq > ? ORDER BY event_seq ASC LIMIT 256`，在 `finally` 中立即关闭连接；`observation` 在索引建库阶段仅提取事件正文内已有标量字段（`balance_fen`、`location_id`、`body.values.*`、`active_activities`），绝不在索引扫描期间展开七张`观察分件`重表。
  - **导出目录模式**：使用只读二进制句柄从 `byte_cursor` 起按换行读取 `events.jsonl`（遇到文件末尾未换行半行时停止，避免半行 JSON 解析失败），每次产出最多 `EVENT_PAGE_SIZE = 256` 条并记录精确 `(byte_offset, byte_length)` 与下一个 `byte_cursor`（在 `meta_state` 中持久化 `source_byte_cursor` 实现 O(1) 续扫）。
- **按需单事件正文水合（`read_raw_event`）**：
  - **运行目录**：打开只读连接 `footprints.sqlite?mode=ro`（`PRAGMA query_only=ON;`），按主键读 `events.body`，若 `event_type == "observation"` 且需完整还原则调用 `rehydrate_observation(event_dict["data"], conn)`，最后在 `finally` 关闭连接。
  - **导出目录**：直接对 `events.jsonl` `seek(byte_offset)` 并 `read(byte_length)`，解析单行 JSON 返回（不扫描其它行，毫秒级响应）。

### 容错显示写法适配与连续使用（`wording_adapter.py` & `continuous_use.py`）

- **`tools/run_viewer/wording_adapter.py`**：
  - 严禁修改 `src/worldmock/recording_engine/projections/presentation/display_wording.py` 与 `frozen_environment.py`。
  - 实现 `_FaultTolerantMapping(Mapping[str, Any])`：冻结目录完整时与 `MappingProxyType` 表现一致；实现 `__contains__` 对查找键返回 `True`，使 `display_wording.display_name()` 始终进入 `__getitem__` 而不先抛出 `IntegrityError`。当对象身份 `key` 不存在时，对同一 `(kind, key)` 在当前 `ViewerCatalog` 实例只记录一次英文日志 `logging.error("Missing recorded object name: %s %s", kind, key)`，并返回 `"名称缺失（<key>）"`（`kind == "content"` 时返回 `ContentName(title=text, unit=text, series=False)`）。
  - 实现 `load_viewer_catalog(identity: SourceIdentity) -> ViewerCatalog`：按 `run_manifest["environment_assets"]` 中的键 `catalog/app-catalog.jsonl`、`catalog/content-catalog.jsonl`、`catalog/merchant-catalog.jsonl`、`catalog/location.jsonl`（四份必需）及可选 `catalog/travel-method.jsonl` 定位对应 `assets/<sha256>` 磁盘文件；仅要求文件存在、字节数等于 `size_bytes`、且每非空行解析为 JSON dict（忽略多余字段）；遇到缺失、长度不一致或非法 JSON 行时写入对应英文日志（`Frozen catalog file is missing: %s` / `Frozen catalog file size disagrees with the run manifest: %s` / `Frozen catalog file is unreadable: %s`），记入 `missing_assets` 并容错构建空映射。读取 `catalog/location.jsonl` 原始行（仅含 `name` 与可选 `branch_label`、无 `display_name` 字段）时按 `Location.display_name` 规则计算地点显示名：`branch_label` 为 `None` 或缺省时取 `name`，否则取 `f"{name}（{branch_label}）"`。
  - 实现 `render_activity_phrase` 与 `render_phone_phrase`：调用唯一 Python 实现 `display_wording.activity_phrase` 与 `display_wording.phone_phrase`；针对 `purchase` 中 `orders` 缺失的 `order_id`，先写一次英文 `logging.error("Purchase activity has no recorded order: %s", order_id)` 并补充占位渠道订单 `{"order_id": order_id, "goods_id": order_id, "app_id": None}` 交由 `_FaultTolerantMapping` 输出 `名称缺失（<order_id>）`；针对 `assistant` 缺失或空白 `prompt` 时同样保留 `app_id` 经 `display_name` 解析并补 `名称缺失（prompt）`；同时捕获不支持的 `activity.kind`（返回 `"—"`）或未知 `app_foreground.step`（退回原始 `step` 拼为 `f"app 前台 · {app} · {step}"`）及未知手机事件 `kind`（返回 `"—"`），确保活动、手机事件、标题截断与商品合并 **100% 经由 Python `display_wording.py` 生成**且查看器渲染不崩溃。
- **`tools/run_viewer/continuous_use.py`**：
  - 严格按 `docs/design/05-recording-engine.md`「运行查看器里的连续使用」算法在服务端计算与增量重算：仅限 `kind == "interact"` 且 `app_id is not None` 的活动；先归并每项活动正秒进度事件为执行段，再按 `(agent_id, app_id)` 分组并按 `(start_ts, end_ts, first_progress_seq)` 排序，当且仅当 `next.start_ts == prev.end_ts`（整数秒精确相等，无容差，重叠不连）接成连续使用链；活动跨零点不断，不同人物独立计算。

### 目录外观察索引 SQLite DDL（`tools/run_viewer/indexer.py`）

缓存库建库开启 `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;`（仅作用于 `.work/viewer-cache/` 文件）。`meta_state` 额外持久化 `source_byte_cursor`（导出模式续扫位置）及 `balance_accumulators_json`（按 `account` 记录已提交增量余额累加值，确保增量同步时每笔 `balance_after_fen` 连续准确）：

```sql
CREATE TABLE meta_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    run_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    first_event_id TEXT NOT NULL,
    indexed_through_seq INTEGER NOT NULL,
    indexed_event_id TEXT NOT NULL,
    source_byte_cursor INTEGER NOT NULL DEFAULT 0,
    balance_accumulators_json TEXT NOT NULL DEFAULT '{}',
    timezone TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    agent_ids_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE event_index (
    event_seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    occurred_at INTEGER NOT NULL,
    agent_id INTEGER,
    event_type TEXT NOT NULL,
    wakeup_id TEXT,
    activity_id TEXT,
    action_id TEXT,
    summary_text TEXT NOT NULL,
    error_flag TEXT,
    byte_offset INTEGER,
    byte_length INTEGER
);
CREATE INDEX idx_event_time ON event_index(occurred_at, event_seq);
CREATE INDEX idx_event_agent_time ON event_index(agent_id, occurred_at, event_seq);
CREATE INDEX idx_event_type_time ON event_index(event_type, occurred_at, event_seq);
CREATE INDEX idx_event_wakeup ON event_index(wakeup_id, event_seq);
CREATE INDEX idx_event_activity ON event_index(activity_id, event_seq);

CREATE TABLE activities (
    activity_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    slot TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    planned_duration_seconds INTEGER,
    status TEXT NOT NULL,
    app_id TEXT,
    location_id TEXT,
    destination_id TEXT,
    travel_method_id TEXT,
    query_text TEXT,
    prompt_text TEXT,
    order_ids_json TEXT NOT NULL DEFAULT '[]',
    accept_seq INTEGER,
    continuous_group_id TEXT,
    display_label TEXT NOT NULL
);
CREATE INDEX idx_act_agent_time ON activities(agent_id, started_at, ended_at);

CREATE TABLE activity_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id TEXT NOT NULL,
    agent_id INTEGER NOT NULL,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER NOT NULL,
    progress_seq INTEGER NOT NULL,
    content_id TEXT,
    completion_food_json TEXT
);
CREATE INDEX idx_seg_agent_time ON activity_segments(agent_id, start_ts, end_ts);
CREATE INDEX idx_seg_act ON activity_segments(activity_id, start_ts);

CREATE TABLE location_stays (
    session_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    city_id TEXT,
    location_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    entry_kind TEXT NOT NULL,
    entered_at INTEGER NOT NULL,
    left_at INTEGER
);
CREATE INDEX idx_stay_agent_time ON location_stays(agent_id, entered_at);

CREATE TABLE wakeup_sessions (
    wakeup_id TEXT PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    start_seq INTEGER NOT NULL,
    end_seq INTEGER NOT NULL,
    wake_reasons_json TEXT NOT NULL,
    location_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,
    rejected_count INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    has_compaction INTEGER NOT NULL DEFAULT 0,
    sub_session_kind TEXT
);
CREATE INDEX idx_wakeup_agent_time ON wakeup_sessions(agent_id, occurred_at);
CREATE INDEX idx_wakeup_time ON wakeup_sessions(occurred_at);

CREATE TABLE model_calls (
    req_seq INTEGER PRIMARY KEY,
    resp_seq INTEGER,
    req_event_id TEXT NOT NULL,
    wakeup_id TEXT,
    activity_id TEXT,
    agent_id INTEGER,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    call_class TEXT NOT NULL,
    purpose TEXT,
    model TEXT,
    prompt_tokens INTEGER,
    cached_tokens INTEGER,
    uncached_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    reasoning_tokens INTEGER,
    is_error INTEGER NOT NULL DEFAULT 0,
    has_reasoning INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_mc_time_agent ON model_calls(occurred_at, agent_id);
CREATE INDEX idx_mc_wakeup ON model_calls(wakeup_id, req_seq);
CREATE INDEX idx_mc_class ON model_calls(call_class, local_date);

CREATE TABLE body_points (
    seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    energy_kcal REAL,
    sleep_deficit_hours REAL,
    relaxation_need REAL,
    social_need REAL,
    balance_fen INTEGER
);
CREATE INDEX idx_body_agent_time ON body_points(agent_id, occurred_at);

CREATE TABLE ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_seq INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    account TEXT NOT NULL,
    agent_id INTEGER,
    delta_fen INTEGER NOT NULL,
    balance_after_fen INTEGER NOT NULL,
    kind TEXT NOT NULL,
    detail_text TEXT NOT NULL
);
CREATE INDEX idx_ledger_time ON ledger_entries(occurred_at, id);
CREATE INDEX idx_ledger_account ON ledger_entries(account, event_seq);

CREATE TABLE diet_palate_events (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    source_kind TEXT NOT NULL,
    goods_or_content_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    store_id TEXT,
    store_name TEXT,
    quality TEXT,
    palate_verdict TEXT,
    applied_delta REAL,
    weather_delay_seconds INTEGER,
    late_by_seconds INTEGER
);
CREATE INDEX idx_diet_agent_time ON diet_palate_events(agent_id, occurred_at);

CREATE TABLE memory_digests (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    tier TEXT NOT NULL,
    period TEXT NOT NULL,
    digests_json TEXT NOT NULL,
    fallback_json TEXT NOT NULL
);
CREATE INDEX idx_digest_agent ON memory_digests(agent_id, tier, period);

CREATE TABLE city_weather (
    city_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    condition TEXT NOT NULL,
    speed_factor REAL NOT NULL,
    PRIMARY KEY (city_id, local_date)
);

CREATE TABLE day_plans (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at INTEGER NOT NULL,
    plan_date TEXT NOT NULL,
    goals_json TEXT NOT NULL,
    source_event_ids_json TEXT NOT NULL,
    is_revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_plan_agent ON day_plans(agent_id, plan_date, event_seq);

CREATE TABLE errand_lifecycle (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_seq INTEGER NOT NULL,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    errand_id TEXT NOT NULL,
    name TEXT NOT NULL,
    product_id TEXT,
    kind TEXT NOT NULL,
    status_text TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
CREATE INDEX idx_errand_agent ON errand_lifecycle(agent_id, errand_id, event_seq);

CREATE TABLE memory_episodes (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    wakeup_id TEXT,
    operation TEXT NOT NULL,
    episodes_json TEXT NOT NULL,
    verified_event_ids_json TEXT NOT NULL
);
CREATE INDEX idx_ep_agent_time ON memory_episodes(agent_id, occurred_at);

CREATE TABLE orders_index (
    order_id TEXT PRIMARY KEY,
    agent_id INTEGER,
    goods_id TEXT NOT NULL,
    app_id TEXT,
    payment_app_id TEXT,
    store_id TEXT,
    fulfillment TEXT,
    total_price_fen INTEGER,
    delivery_fee_fen INTEGER,
    created_at INTEGER,
    arrived_at INTEGER,
    received_at INTEGER,
    weather_delay_seconds INTEGER,
    late_by_seconds INTEGER,
    quality TEXT,
    source_event_seq INTEGER NOT NULL
);
CREATE INDEX idx_orders_agent_time ON orders_index(agent_id, created_at);

CREATE TABLE action_rejections (
    event_seq INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL,
    occurred_at INTEGER NOT NULL,
    wakeup_id TEXT,
    action_id TEXT,
    error_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    fix TEXT,
    next_step TEXT
);
CREATE INDEX idx_rej_code ON action_rejections(error_code, occurred_at);
CREATE INDEX idx_rej_agent_time ON action_rejections(agent_id, occurred_at);
```

---

## 本地只读 HTTP 接口契约

所有路由均由 `tools/run_viewer/server.py` 挂载在回环地址 `http://<host>:<port>`，响应头固定带 `Content-Type: application/json; charset=utf-8`（静态资源依据扩展名返回 `text/html; charset=utf-8`、`text/css; charset=utf-8` 或 `application/javascript; charset=utf-8`，并对 `/static/<path>` 严格执行 `resolve()` 路径边界校验防止目录穿越）与 `Cache-Control: no-store`。任何查询语句在只读连接执行完毕后必须在 `finally` 释放连接。异常统一返回 JSON `{"error": "<英文原因>", "code": "BAD_REQUEST | FORBIDDEN | NOT_FOUND | SOURCE_ERROR"}`。

### 全局元信息与实时同步：`GET /api/meta`

- **查询参数**：可选 `sync=1`（传 `1` 时先触发一次增量指纹核对与新事件同步；省略或 `0` 时若尚未建库则建库，已建库直接读取现有水位）。
- **返回载荷**：
  ```json
  {
    "run_id": "string",
    "source_kind": "run | export",
    "source_path": "display-name",
    "timezone": "Asia/Shanghai",
    "window": { "start": 1767571200, "end": 1770163200 },
    "data_range": { "first_at": 1767571200, "last_at": 1767657600 },
    "indexed_through_seq": 1420,
    "total_events": 1420,
    "experiment_completed": true,
    "agents": [{ "agent_id": 1, "name": "林晚", "color": "#58a6ff" }],
    "lineage": [
      {
        "run_id": "parent-run-id",
        "checkpoint_id": "cp-...",
        "end_reason": "no terminal event",
        "discarded_events": 3,
        "branched_at": "2026-10-19T12:00:00+00:00"
      }
    ],
    "liveness": {
      "liveness": "running | waiting_for_model | stale | stopped | null",
      "runtime": { "status": "running", "phase": "deciding", "error_type": null, "error_message": null },
      "heartbeat": { "age_seconds": 12.4 },
      "waiting_for_model_since": null
    },
    "catalog": { "missing_assets": [], "ready": true },
    "input_warnings": { "status": "ok | empty | null | missing", "items": [] },
    "event_type_counts": { "decision_started": 120, "observation": 120 }
  }
  ```

### 宏观诊断总览：`GET /api/overview`

- **查询参数**：`start`（可选 UTC 秒）、`end`（可选 UTC 秒）、`agent_id`（可选整数）。
- **返回载荷**：
  - `summary`：`event_count`、`wakeup_count`、`compaction_count`、`action_requested`、`action_accepted`、`action_rejected`、`accept_rate`、`total_spent_fen`、`current_balances`（`[{agent_id, name, balance_fen}]`）。
  - `daily_model_usage`：`[{local_date, by_class: {fresh_decision_turn: {...}, ...}, prompt_tokens, cached_tokens, uncached_tokens, completion_tokens, cache_hit_ratio, compaction_count, truncation_retry_count}]`（`by_class` 按 `CALL_CLASSES` 九类统计请求数、响应数、输入/缓存命中/未命中/输出令牌，出现未识别类时附 `unrecognized`）。
  - `rejection_leaderboard`：`[{error_code, count, latest_seq, latest_wakeup_id, sample_reason, agent_ids}]`（按 `count` 降序）。
  - `activity_breakdown`：`[{kind, label, count, total_seconds}]`。

### 多尺度演化时间轴：`GET /api/timeline`

- **查询参数**：`start`（必填整数 UTC 秒）、`end`（必填整数 UTC 秒，必须 `end > start`）、`agent_id`（可选整数）、`width_px`（可选整数，默认 `1200`，范围 `[200, 4096]`）、`include_minimap`（可选 `1`/`0`，首次或水位前进时传 `1`）。
- **LOD 模式判定**：定义当前窗口跨越天数 `span_days = (end - start) / 86400.0`：
  - 当 `span_days > 7.0` 时，进入 **`macro`（宏观密度）模式**：`main`/`side` 活动轨按像素时间桶聚合为各活动类型时长占比堆叠条，唤醒轨聚合为像素桶异常钉（标注 `rejected_count`、`retry_count`、`compaction_count`、`first_anomaly_wakeup_id`）；`location_stays` 合并同城连续短停留。
  - 当 `0.25 < span_days <= 7.0`（超过 6 小时至 7 天，含 1 天「日」预设）时，进入 **`meso`（中观详情）模式**：返回真实活动区间条块（标注 `continuous_group_id`、`continuous_mark` 与 `display_label`）、完整 `location_stays`、城市天气、全部 `wakeup` 节点。
  - 当 `span_days <= 0.25`（`<= 6` 小时，即 `<= 21600` 秒）时，进入 **`micro`（微观秒级）模式**：除 `meso` 全部图元外，返回 `activity_segments` 逐段边界与内容完成标记、以及 `app_foreground` / 手机通知事件标记（`phone_events`）。
- **返回载荷**：
  ```json
  {
    "lod": "macro | meso | micro",
    "start": 1767571200,
    "end": 1767657600,
    "minimap": {
      "buckets": [{ "t0": 1767571200, "t1": 1767657600, "tokens": 42000, "anomalies": 2, "failed": 0 }]
    },
    "tracks": [
      {
        "agent_id": 1,
        "name": "林晚",
        "color": "#58a6ff",
        "stays": [{ "session_id": "...", "city_id": "...", "location_id": "...", "display_name": "...", "entry_kind": "run_start | arrival | travel_ended_early", "entered_at": 0, "left_at": 0, "weather": { "condition": "sunny", "speed_factor": 1.0 } }],
        "activities_main": [{ "activity_id": "...", "kind": "sleep", "started_at": 0, "ended_at": 0, "status": "completed", "label": "睡觉", "continuous_group_id": null, "continuous_mark": "—", "segments": [{ "start_ts": 0, "end_ts": 0, "progress_seq": 0, "content_id": null, "content_title": null, "completion_food": null }] }],
        "activities_side": [{ "activity_id": "...", "kind": "interact", "started_at": 0, "ended_at": 0, "status": "completed", "label": "使用哔哩哔哩《...》", "continuous_group_id": "cu-1", "continuous_mark": "...", "segments": [{ "start_ts": 0, "end_ts": 0, "progress_seq": 0, "content_id": "...", "content_title": "...", "completion_food": null }] }],
        "phone_events": [{ "event_seq": 0, "occurred_at": 0, "kind": "app_foreground | order_notification | payment_notification", "app_id": "...", "step": "navigation | ordering | payment | null", "title": "...", "label": "app 前台 · ..." }],
        "macro_buckets": [{ "t0": 0, "t1": 0, "main_by_kind": {}, "side_by_kind": {} }],
        "wakeups": [{ "wakeup_id": "...", "occurred_at": 0, "kind": "normal|rejected|retry|compacted|sub_session", "rejected_count": 0, "retry_count": 0, "has_compaction": false, "sub_session_kind": null }]
      }
    ]
  }
  ```
  注：`segments` 与 `phone_events` 仅在 `micro` 模式下填充非空数组，`meso`/`macro` 下为空数组 `[]`。

### 身体、胃口与余额曲线：`GET /api/series`

- **查询参数**：`start`（必填整数）、`end`（必填整数）、`agent_id`（可选整数）、`width_px`（可选整数，默认 `1200`）。
- **Min-Max 像素桶降采样规则**：若窗口内某人物的采样点数 `N <= width_px * 2`，直接返回原始有序点 `{t, ...}`（`mode: "raw"`）；若 `N > width_px * 2`，将 `[start, end]` 均分为 `B = max(60, width_px // 2)` 个时间桶，按 `energy_kcal`（及余额曲线各维）在每个非空桶内保留极值点按时间先后排序输出（同一时刻取单个点），确保**饥饿低谷（`< 800 kcal` / `< 400 kcal`）、余额骤降或睡眠债峰值绝不被均值平滑抹掉**（`mode: "minmax"`）。
- **返回载荷**：
  - `thresholds`：`{"maximum_energy_kcal": 2400, "hunger_threshold_kcal": 800, "emergency_threshold_kcal": 400}`（直接引用 `BODY_CONSTANTS`）。
  - `agents`：`[{agent_id, name, color, mode, points: [{t, energy_kcal, sleep_deficit_hours, relaxation_need, social_need, balance_fen}], palate_markers: [{seq, t, source_kind, name, store_name, quality, palate_verdict, applied_delta}]}]`。

### 唤醒目录与单次唤醒现场穿透：`GET /api/wakeups` 与 `GET /api/wakeup/{wakeup_id}`

- **`GET /api/wakeups`**：
  - 查询参数：`start`、`end`、`agent_id`、`only_anomalies`（`1` 时仅保留 `rejected_count > 0 OR retry_count > 0 OR has_compaction = 1`）、`cursor`（默认 `0`）、`limit`（默认 `100`，最大 `500`）。
  - 返回：`{items: [{wakeup_id, agent_id, local_date, occurred_at, wake_reasons, turn_count, rejected_count, retry_count, has_compaction, sub_session_kind}], next_cursor, total}`。
- **`GET /api/wakeup/{wakeup_id}`**（核心因果穿透接口）：
  - 查询参数：可选 `include_full=1`（默认 `0`）。
  - 按需水合执行流程：定位该 `wakeup_id` 涉及的 `decision_started`、`observation`、`day_session_compacted`、`model_request`、`model_response`、`action_requested`、`action_accepted`、`action_rejected`、`action_result`、以及归属子会话的 `activity_id` 下全部 `search_session`/`assistant_session` 事件；通过 `sources.read_raw_event` 仅水合这些事件的完整原文（绝不扫描其它唤醒），仅当 `include_full=1` 时额外取出同一人物前一 `action` 阶段 `model_request` 以生成前后块级对照。其中 `wakeup.reminded_errands` 从本次唤醒 `model_request` 的 `进度层`（`errand_reminder` 项）或 `errand_lifecycle`（匹配同一人物与因果/时刻的 `errand_reminded` 记录）提取，因为引擎发射的 `errand_reminded` 事件 `wakeup_id=None` 且落盘 `observation` 已剥离 `progress_layer`，不能仅靠 `observation` 或按 `wakeup_id` 过滤事件取得。
  - **双向 `reasoning_content` 提取规则（`wakeup_inspector.py`）**：
    - 从 `model_response` 提取：`choices[0].message.reasoning_content` 与 `choices[0].message.provider_specific_fields.reasoning_content`（优先非空正文，两处均检查）。
    - 从同日多轮 `model_request` 历史提取：提取紧邻前驱或本轮请求 `messages` 中对应 `role == "assistant"` 消息上的 `reasoning_content` 字段，确保不遗漏任何思考轨迹。
  - **返回载荷**：
    ```json
    {
      "wakeup": { "wakeup_id": "...", "agent_id": 1, "agent_name": "林晚", "local_date": "2026-10-19", "occurred_at": 0, "wake_reasons": [], "reminded_errands": [], "prev_wakeup_id": "...", "next_wakeup_id": "...", "prev_anomaly_wakeup_id": "...", "next_anomaly_wakeup_id": "..." },
      "situation": {
        "location_name": "...", "session_kind": "stay", "weather": "晴",
        "balance_fen": 12500, "body_levels": {}, "body_values": {},
        "gate": { "main_slot_busy": false, "side_slot_busy": false, "sleeping": false, "in_transit": false, "pending_conclusions": [] },
        "active_activities": [], "paused_activities": [], "errands": [], "orders": [], "day_plan": null
      },
      "compaction": { "compacted": false, "compacted_through_seq": null, "before_tokens": null, "after_tokens": null, "folded_groups": null, "kept_tail_groups": null, "fold_summary": null },
      "incoming_boundary": [{ "tool_call_id": "...", "boundary": {}, "changes": {}, "result": {} }],
      "turns": [
        {
          "turn_index": 1, "req_seq": 102, "resp_seq": 103, "call_class": "turn_with_history",
          "model": "...", "usage": {}, "reasoning_content": "...", "assistant_content": "...",
          "tool_calls": [{ "id": "...", "name": "...", "arguments": {}, "tool_response": {}, "action_outcome": { "status": "rejected | accepted | in_progress | completed | cancelled | failed", "error_code": "...", "reason": "...", "fix": "...", "self_note": "..." } }],
          "sub_sessions": [
            {
              "kind": "search_session | assistant_session", "activity_id": "...", "app_name": "...",
              "query_or_prompt": "...", "thread_turn": 1, "new_chat": true,
              "turns": [{ "turn_index": 1, "req_seq": 104, "resp_seq": 105, "reasoning_content": "...", "tool_calls": [] }],
              "fact_guard_result": { "summary_or_reply": "...", "goods_rows": [], "place_rows": [], "state": "finished|unfinished" }
            }
          ]
        }
      ],
      "full_audit": null
    }
    ```
  - 当 `include_full=1` 时，`full_audit` 返回 `[{turn_index, req_seq, stage, stage_label, message_chars, tool_chars, warnings, blocks, drill_items, diff, raw_request, raw_response}]`，其中：
    - `blocks` 按无损顶层数组切片给出 `系统层`、`人设层`、`记忆层`、`待办层`、`工具层`、`环境层`、`进度层`、`tools` 与追加 `messages`，字符数按 Unicode 码点计数；注意 `model_request.data.request.messages[1].content`（及 `role: "tool"` 差量 `changes["工具层"]`）中的 `工具层` 采用 `compact_tool_layer` 生成的紧凑 `groups` 形态而非直接列出 `targets`；
    - `drill_items` 对 `工具层`（含 `工具层门禁 · gate` 与逐目标操作可用性；若存在 `groups` 而无 `targets`，必须先调用 `worldmock.agents.prompt.tool_groups.expand_tool_layer` 展开为 `targets` 再生成逐目标条目）与 `进度层` 生成结构化条目；
    - `diff` 与同人物同阶段前一次请求逐块比较（`unchanged` / `changed` / `added` / `removed` 及字符增减）；
    - `raw_request` / `raw_response` 为完整归档 JSON。

### 记忆、消费与事件流接口：`GET /api/memories`、`GET /api/commerce`、`GET /api/events`、`GET /api/event/{seq}`

- **`GET /api/memories`**（参数：`start`、`end`、`agent_id`）：
  - 返回 `digests`（按 `tier` 分 `year` / `month` / `day` 三组，含 `period`、`digests` 三类 `{text, source_event_ids, cited_event_ids}` 与 `fallback` 列表）、`day_plans`、`errands`、`episodes`（`memory_updated` 列表）与 `memory_md`（各人物工作区 `MEMORY.md` 原文）。
- **`GET /api/commerce`**（参数：`start`、`end`、`agent_id`、`cursor`、`limit` 默认 `100`）：
  - 返回分页 `ledger`（含准确 `balance_after_fen`、`delta_fen`、`account`、`kind`、`detail_text`、`event_seq`、`occurred_at`）、`orders`（订单履约、渠道、金额、到达与延误秒数、门店品质）与 `diet_palate`（`goods_received` 与 `completion_effects.food` 胃口结论、品质与放松变动时序）。
- **`GET /api/events`**（参数：`start`、`end`、`agent_id`、`types` 逗号分隔、`q` 关键词或 `#seq` 精确跳查、`cursor`、`limit` 默认 `100`）：
  - 返回 `{items: [{event_seq, occurred_at, agent_id, agent_name, event_type, wakeup_id, activity_id, summary_text, error_flag}], total, next_cursor}`（不返回大正文）。
- **`GET /api/event/{seq}`**：
  - 按需水合单条事件完整 JSON（运行库解码 `观察分件` / 导出库按 `byte_offset` 与 `byte_length` 切片读取），返回 `{event: <完整 Event dict>, wakeup_id, activity_id}`。

### 只读 SQL 审计台：`POST /api/sql`

- **请求体**：`{"sql": "<SQL 查询文本>", "target": "index" | "run"}`（`target` 缺省为 `"index"`）。
- **双重防写守卫**：
  - **目标访问控制**：若当前打开的是`导出目录`且 `target == "run"`，立即拒绝并返回 HTTP `403`（`Run database SQL target is unavailable for export directories`）。
  - **语句文本守卫**：去除首尾空白与末尾分号后，仅允许单条语句（拒绝中间出现分号的多语句拼接），且忽略前导 SQL 注释后必须以 `SELECT`、`WITH` 或 `EXPLAIN`（大小写不敏感）开头；其余（含 `INSERT`、`UPDATE`、`DELETE`、`PRAGMA`、`ATTACH`、`CREATE`、`DROP`、`ALTER`、`VACUUM`）直接返回 HTTP `403`。
  - **SQLite 引擎级白名单与超时保护**：连接必须使用 `?mode=ro` 打开并立即执行 `PRAGMA query_only=ON;`；随后注册 `conn.set_authorizer(sql_readonly_authorizer)`，仅放行 `sqlite3.SQLITE_SELECT`、`sqlite3.SQLITE_READ`、`sqlite3.SQLITE_FUNCTION` 与 `sqlite3.SQLITE_RECURSIVE`，对一切写操作、`ATTACH`/`DETACH`、`PRAGMA` 与事务语句返回 `sqlite3.SQLITE_DENY`；同时注册 `conn.set_progress_handler(..., 10_000)` 以执行 `5.0` 秒硬超时中断。
  - **返回行数上限**：最多获取 `200` 行（按 `fetchmany(201)` 检测是否超出，超出则截断为 `200` 行并置 `"truncated": true`）。
- **返回载荷**：`{"columns": [...], "rows": [[...]], "row_count": 20, "truncated": false, "elapsed_ms": 2.4, "target": "index"}`。

---

## 前端共享视口工作台与抽屉设计

前端采用纯静态原生 ES Module + Canvas 2D，位于 `tools/run_viewer/static/`，零构建工具、零外部 CDN 请求、零 `.hint` 冗余说明横幅：

```mermaid
flowchart TB
    Topbar["顶栏：运行身份与谱系弹框 · 活性徽章与实时同步开关 · 共享窗口（全程/月/周/日/6小时/1小时 + 日期与步进） · 人物多选 · #seq/wakeup/关键词直达"]
    Topbar --> Main["左侧主舞台（监听共享 TimeViewport 变化并按需请求 API）"]
    Topbar --> Drawer["右侧常驻可调宽/可收起检查抽屉（drawer.js）"]
    Main --> MainTabs

    subgraph MainTabs["三个主舞台切换标签"]
        Tab1["演化时间轴工作台（viewport.js + tracks.js）：全局 Minimap Brush + 四子轨按人物可折叠分轨"]
        Tab2["记忆、足迹与长程诊断（views.js）：年/月/日回顾与今日计划/事务对照 + 全量流水与胃口账本 + 成本与拒绝排行榜"]
        Tab3["事件流与只读 SQL 审计（views.js）：服务端分页事件表 + index/run 双目标受控只读 SQL 控制台"]
    end

    Tab1 -->|"点击活动、唤醒标记、异常钉或曲线点"| Drawer
    Tab2 -->|"点击 source_event_ids / cited_event_ids / 拒绝榜单 / 流水行"| Drawer
    Tab3 -->|"点击任意事件或 SQL 结果行"| Drawer
```

### 前端模块职责与 ES Module 导出契约（`tools/run_viewer/static/`）

| 序号 | 文件 | 导出符号与交互职责 |
| --- | --- | --- |
| 1 | `index.html` | 三段式工作台骨架（顶栏、主舞台三视图容器、可拖拽分界条、右侧检查抽屉），通过 `<script type="module" src="/static/app.js">` 加载，无 `.hint` 横幅 |
| 2 | `styles.css` | 暗色高对比工程主题样式变量、多人物固定色带、主副槽位轨布局、唤醒异常状态标识与抽屉排版 |
| 3 | `api.js` | 导出 `fetchMeta`、`fetchOverview`、`fetchTimeline`、`fetchSeries`、`fetchWakeups`、`fetchWakeupDetail`、`fetchMemories`、`fetchCommerce`、`fetchEvents`、`fetchEventDetail`、`postSql`，内置 `AbortController` 请求去抖与统一英文错误解析 |
| 4 | `viewport.js` | 零 DOM 依赖纯 ES Module，导出 `TimeViewport` 类与 `PRESET_SPANS`、`pickLodMode(viewStart, viewEnd)`（`span_days <= 0.25` 即 `<= 21600` 秒为 `micro`，`0.25 < span_days <= 7.0` 为 `meso` 含「日」预设，`span_days > 7.0` 为 `macro`）、`computeTimeTicks(viewStart, viewEnd, timezone)`；实现像素-时间戳双向映射（`timeToX` / `xToTime`）、光标中心滚轮缩放（`zoomAt(anchorPx, factor)`）、拖拽平移（`panByPx(deltaPx)`）、键盘导航缩放/平移计算、双击时间段/活动聚焦放大至微观尺度（`focusRange(startTs, endTs)`）、边界夹紧与预设切换（`全程`/`月`/`周`/`日`/`6小时`/`1小时`），直接供 `node --test` 导入 |
| 5 | `tracks.js` | 导出 `TimelineCanvasRenderer` 与纯粹坐标/命中辅助函数 `hitTestTrack(layoutItems, x, y)`、`summarizeTrackLayout(timelineData, seriesData, viewport, collapsedAgents)`；绘制全局 Minimap 刷选带、按人物可折叠的四子轨（`地点停留`+天气与跨城连线、`主槽位`/`副槽位`双行轨与 `连续使用` 悬浮/选中同组高亮、`唤醒`与异常符号轨、`energy_kcal` 饥饿警戒背景带 + 四维身体 + 余额联动曲线与 `胃口结论` 标记点）及 LOD 密度条；实现`悬停分录`提示读取（鼠标悬停活动、唤醒、地点停留或曲线点时按统一显示写法即时展示详情）与双击时间段/活动条聚焦进入 `micro` 模式 |
| 6 | `drawer.js` | 导出 `InspectorDrawer` 与纯辅助函数 `buildDrawerTabs(wakeupPayload)`、`formatGatePills(gate)`；渲染上/下唤醒与仅异常唤醒步进、当刻客观处境卡与 `工具层.gate` 五项门禁灯、默认日会话增量推理流（boundary `role: "tool"` changes + 双路径 `reasoning_content` + `action_rejected`/`self_note` 高亮 + 原地内嵌 `搜索子会话` / `个人助手子会话` `Fact Guard` 卡片）、一键切换 `include_full=1` 七层切片/`工具层`下钻/`前后输入对照`/原始 JSON 审计，以及单事件原文视图 |
| 7 | `views.js` | 导出 `DiagnosticsView` 与 `EventsSqlView`：承载「记忆、足迹与长程诊断」标签页（`年/月/日回顾` 三级联查 + `今日计划` + `个人事务` + `MEMORY.md`；全量分页消费流水含准确变动后余额与天气延误及胃口台账；按日堆叠模型令牌成本与缓存命中率、Compaction 次数与 `action_rejected` 错因榜）与「事件流与只读 SQL 审计」标签页（服务端分页虚拟事件表与受控只读 SQL 控制台） |
| 8 | `app.js` | 顶栏控件绑定、分支谱系弹框、键盘快捷键导航（左右平移、`+`/`-` 缩放与窗口聚焦）、双击时间段/活动聚焦放大至微观视图、实时同步定时器（仅在运行活性为 `running` 或 `waiting_for_model` 且开关打开时每 `2500 ms` 串行拉取 `GET /api/meta?sync=1`，检测到 `indexed_through_seq` 推进即刷新当前视口）、全局 `#seq` / `wakeup_id` 跳转与三面板协同联动，并导出可控初始化与同步控制器函数供 `node --test` 导入测试 |

### 实时盯盘增量同步行为

- 打开`运行目录`且 `liveness` 为 `running` 或 `waiting_for_model` 时，顶栏「实时同步」开关默认处于激活状态，每 `2500 ms` 请求一次 `GET /api/meta?sync=1`（使用前端串行守卫，前一次请求未完成绝不并发重入）。
- 若响应中的 `indexed_through_seq` 较当前前端水位增加，自动刷新当前激活主舞台视口；若用户当前停留在实时右边缘且未主动锁定历史区间，自动平滑延展视口上限以展示最新事件。
- 打开`导出目录`或已终结（`stopped`）的`运行目录`时，「实时同步」开关默认关闭（仍可手动点击刷新），避免无意义的定时轮询。

---

## 环境引导、工作流、设计文档与测试同步规范

### 引导探针与工程工作流（Track D）

- **`scripts/bootstrap_environment.py`**：
  - 删除 `_NODE_SQLITE_PROBE` 与 `node_sqlite_available`。
  - 保留 `MISSING_NODE = "Node.js is unavailable for the dev environment profile"`（同步适配文案）。
  - `_node_status() -> tuple[str | None, bool]`：更新 docstring（移除 SQLite 叙述），查找 `node` 可执行文件（缺失时记录 `logging.error("Node.js is unavailable")`），执行 `node --version` 获取版本号，再执行 `node -e "process.exit(0)"` 验证普通 Node.js 运行时可正常启动退出（不再加载 `node:sqlite`）；发生 `OSError`/`CalledProcessError`/`TimeoutExpired` 时记录 `logging.error("Node.js runtime check failed: %s", error)`，返回非零码时记录 `logging.error("Node.js runtime probe failed: %s", result.stderr.strip())`。
  - `component_status(root)` 更新 docstring（改为核对当前运行环境所需组件的可用性及缺失集合，移除查看器 SQLite 叙述），返回 `{"node_version": node_version, "node_available": node_available, "missing_components": missing}`；`write_receipt` 输出字段由 `node_sqlite_available` 改为 `node_available`。
- **`.github/workflows/tests.yml` 与 `.github/workflows/rebuildable-environment.yml`**：
  - 保留 `actions/setup-node`（`node-version: '24'`）用于运行 `@pytest.mark.requires_node` 前端 ES Module 单测。
  - 删除两个工作流中已无必要为 `node:sqlite` 安装的 `sudo apt-get update` 与 `sudo apt-get install --yes --no-install-recommends libatomic1` 步骤。
- **同步工程单测（`tests/unit/engineering/`）**：
  - `test_bootstrap.py`：移除针对 `node:sqlite` 的 `@pytest.mark.parametrize("failure", ["module_missing", "query_wrong"])`，将 `test_node_printable_version_cannot_pass_without_working_sqlite` 重构为 `test_node_printable_version_cannot_pass_when_runtime_probe_fails`（验证 `node --version` 成功但 `node -e "process.exit(0)"` 注入非零退出故障时 `node_available is False`、`"Node"` 进入 `missing_components`、`"Node.js runtime probe failed"` 进入 `caplog.text`、`release` 拒绝、`dev` 收据 `passed is False` 且 `receipt["node_available"] is False`）；`test_component_probe_keeps_production_font_import_outside_parent_process` 断言 `isinstance(status["node_available"], bool)`。
  - `test_environment_profiles.py`：将模拟收据与断言中的 `node_sqlite_available` 更新为 `node_available`。
  - `test_framework_removal.py`：`test_workflows_install_no_chart_fonts` 更新为断言两个工作流均不含 `"fonts-noto-cjk"` 且不再安装 `"libatomic1"`（更新 docstring 说明查看器已迁至本地 Python 标准库 SQLite 服务，无需 Node 原生 SQLite 依赖库）。

### 设计文档与用户手册更新要点（Track D）

- **`docs/design/05-recording-engine.md`**：
  - 更新 `## 权威事实与投影` 导图与说明：查看器通过 `python -m tools.run_viewer <目录>` 直连`运行目录`或`导出目录`，无需预先导出，对源目录零写入。
  - 更新 `## 显示写法与检查工具`：移除 `tools/run-viewer-wording.js` 镜像描述，说明查看器经 `tools/run_viewer/wording_adapter.py` 直接调用唯一 Python 实现 `display_wording.py` 并对缺失素材与未登记对象做 `名称缺失（<身份>）` 与单键英文错误日志容错；同时将查看器容错表格中的 `console.error(...)` 更新为 Python 侧 `logging.error(...)`、将「同一次拖入」的 `assets/<sha256>` 描述改为直接读取传入运行目录或导出目录的 `assets/<sha256>`，并将「活动表和活动日历」/「活动日历」等旧界面名称同步更新为新时间轴分轨与检查抽屉术语。
  - 重写 `### 运行查看器`（含 `#### 按天查看活动`）：详述目录外缓存（`.work/viewer-cache/`）、前缀指纹校验、并发 `EVENT_PAGE_SIZE = 256` 只读拉取、`观察分件`与 JSONL 字节偏移按需水合、多人物四子轨共享 `TimeViewport` 与 LOD/Min-Max 包络降采样、右侧唤醒增量穿透抽屉与只读 SQL 双目标安全守卫；删除全部 `sql.js`、浏览器 2 GB 上限与 File System Access 拖放描述。针对 `### 运行查看器里的连续使用`，完整保留核心分组规则（`interact` 且 `app_id` 非空、正秒进度段、`next.start_ts == prev.end_ts` 整数秒精确相接、跨零点不断、不回写库/导出）与文案格式契约，同时把旧 `活动日历`/`活动表` 界面位置及「加载时对全库算一次」更新为新时间轴副槽位条块悬浮/选中、抽屉详情与服务端 `continuous_use.py` 计算及增量重算说明。
- **`docs/design/01-architecture.md`**：更新 `## 工程验证` 中对 `tests/fixtures/viewer-context.json` 与 `tools/run_viewer/` 只读边界的说明。
- **`docs/design/10-runtime.md`**：在运行监控相关段落补充说明 `python -m tools.run_viewer <运行目录>` 与 `worldmock status` 共同复用 `status.py` 只读监控能力与 `EVENT_PAGE_SIZE = 256` 锁安全窗口读取。
- **`docs/manual/runtime.md` 与 `README.md`**：将运行查看器使用说明改为 `python -m tools.run_viewer <运行目录或导出目录>`（说明支持边跑边看、实时同步、共享多尺度时间轴、右侧唤醒抽屉与只读 SQL 审计）；`README.md` 将「具有 SQLite 能力的 Node」更新为「Node.js 运行时」，`docs/manual/runtime.md` 将「查看器需要的 Node.js SQLite 能力」更新为「Node.js 运行时」。所有修改完成后必须通过 `python scripts/documentation_gate.py` 与 `python scripts/build_design_doc.py`。

---

## 遗留文件清理与验收测试矩阵

### 彻底删除清单（无兼容层、无保留开关）

- 删除遗留页面、脚本与样式：`tools/run-viewer.html`、`tools/run-viewer-activities.css`、`tools/run-viewer-activities.js`、`tools/run-viewer-assistant.js`、`tools/run-viewer-context-view.js`、`tools/run-viewer-context.css`、`tools/run-viewer-context.js`、`tools/run-viewer-index.js`、`tools/run-viewer-wording.js`。
- 删除遗留 Node `.cjs` 测试与旧 pytest 封装：`tests/system/viewer/run_viewer_harness.cjs`、`run_viewer.test.cjs`、`run_viewer_activities.test.cjs`、`run_viewer_context.test.cjs`、`run_viewer_files.test.cjs`、`run_viewer_identity.test.cjs`、`run_viewer_wording.test.cjs` 与 `tests/system/viewer/test_run_viewer.py`（由 `tests/system/viewer/test_viewer_frontend_esm.py` 取代）。

### 新测试套件设计与验收门禁

| 序号 | 测试文件 | 所属层级 | 验证范围与关键断言 |
| --- | --- | --- | --- |
| 1 | `tests/unit/viewer/test_viewer_code_style.py` | 单元测试 | 对 `tools/run_viewer/**/*.py` 执行与 `test_style_gate.py` 同口径并强化装饰器与错误日志检查的 AST 门禁：行宽 `<= 120`、文件 `<= 2000` 行、每个函数或方法从首条装饰器行（`decorator_list[0].lineno` 若有，否则 `node.lineno`）至 `end_lineno` `<= 50` 行、入参 `<= 5`（不计 `self`/`cls`）、中文 Doxygen docstring，并检查 `except` 异常分支调用英文 `logging.error(...)`（直接重抛已记录异常的 `ViewerError` 除外）；同时验证全部旧 `tools/run-viewer*`、`tests/system/viewer/*.cjs` 与 `tests/system/viewer/test_run_viewer.py` 已彻底删除且 `runtime_code_sha256()` 相对 `src/worldmock` 未发生改变 |
| 2 | `tests/unit/viewer/test_wording_and_continuous_use.py` | 单元测试 | 逐条消费真实夹具 `tests/fixtures/display-wording-cases.json`（`activities`、`phone`、`missing`、`events`），验证 `wording_adapter.py` 与 `display_wording.py` 一字不差、缺名只记一次英文日志并输出 `名称缺失（<身份>）`；补充验证 `load_viewer_catalog` 对缺失、`size_bytes` 不一致及非法 JSON 目录文件的容错处理（`missing_assets` 与三条 `Frozen catalog file ...` 英文错误日志）、JSONL 多余字段容忍、缺订单占位（`Purchase activity has no recorded order` + `名称缺失（<order_id>）`）、空白/缺失个人助手 `prompt` 兜底（`名称缺失（prompt）`）及未知 `activity.kind` / `app_foreground.step` 查看器降级；测试 `continuous_use.py` 整数秒精确拼接、跨日不断、重叠不连、传递合并与 `连续使用` 标号 |
| 3 | `tests/unit/viewer/test_wakeup_and_context_audit.py` | 单元测试 | 逐条消费真实录制夹具 `tests/fixtures/viewer-context.json`（含单轮、同日多轮 `role: "tool"` 差量、沙盒拒绝），结合构造的 `day_session_compacted`、`search_session`、`assistant_session`、`工具层` `groups` 压缩输入与双路径 `reasoning_content`（响应 `message` 直接字段、`provider_specific_fields` 与多轮请求历史），验证无损七层切片、`expand_tool_layer` 展开与 `工具层.gate`、下钻、`diff`、双向思考提取、`reminded_errands` 提取与子会话 `Fact Guard` 内嵌 |
| 4 | `tests/unit/viewer/test_indexer_and_queries.py` | 单元测试 | 验证目录外缓存指纹校验与覆盖重建、`resolve_cache_dir` 拒绝位于或等于 `target_dir` 的缓存目录、Min-Max 像素桶极值保留（构造数千条点含单点极低 `energy_kcal=350` 与单笔大额扣款，确认 `mode="minmax"` 精确保留极值）、`balance_after_fen` 逐笔累加、`GET /api/timeline` 三档 LOD 阈值（`<= 0.25` 天 `micro`、`0.25 < span_days <= 7.0` `meso`、`> 7.0` `macro`）、`server.py` `/static/<path>` 目录穿越 `403 FORBIDDEN` 拦截与 HTTP `400/404/500`（`BAD_REQUEST`/`NOT_FOUND`/`SOURCE_ERROR`）异常映射、`POST /api/sql` 双重防写守卫（`INSERT`/`UPDATE`/`DELETE`/`ATTACH`/`PRAGMA`/多语句分号/写操作全拒 `403`，导出目录拒绝 `target="run"`，超越 200 行设置 `truncated=true`，超时进度回调打断） |
| 5 | `tests/system/viewer/test_viewer_real_runs.py` | 系统测试 | 使用真实 `dataset-environment` 生成真实`运行目录`（含 `观察分件`）与通过完整 `validate_export` 的`导出目录`，通过真实子进程启动 `python -m tools.run_viewer` CLI（验证 `--no-browser`、`--host` 非回环告警、`--cache-dir` 越界非零退出码及 `WorldMock run viewer listening on http://...` 就绪标准输出行）：验证全套 API 端点响应契约、比对打开查看器前后源目录全部文件的 `(relative_path, size, mtime_ns, sha256)` 与再次执行 `validate_export` 证明**绝对零写入**、在模拟写线程并发向 `FootprintStore` 提交事件时持续执行 `GET /api/meta?sync=1` 与视口查询验证**零锁冲突且序列严格一致**、并在 30 天多人物合成压力运行（数万事件）下验证多尺度 LOD 切换与冷/温打开响应 |
| 6 | `tests/system/viewer/test_viewer_frontend_esm.py` | 系统测试（`@pytest.mark.requires_node`） | 调用真实 `node --test tests/system/viewer/viewer_frontend.test.mjs`，通过标准 ES Module `import` 加载并测试全部前端模块：`viewport.js`（光标居中缩放、拖拽边界夹紧、跨夏令时日刻度生成、像素时间双向投影、`<= 0.25` 天 `micro` 与 `0.25 < span_days <= 7.0` `meso` 阈值、快捷键与双击聚焦计算）、`tracks.js`（`hitTestTrack`、`summarizeTrackLayout`）、`drawer.js`（`buildDrawerTabs`、`formatGatePills`）、`api.js`（mock `fetch` 下 `AbortController` 去抖与英文错误解析）、`views.js`（mock DOM 下 `DiagnosticsView`、`EventsSqlView` 渲染与唤醒穿透联动）与 `app.js`（mock `fetch`/定时器/DOM 下 `2500 ms` 串行实时同步守卫、活性开关、右边缘自动延展、`#seq`/`wakeup_id` 跳转与谱系弹框），并对 `index.html` 执行静态检查（无 `.hint` 横幅、无外部 CDN URL） |

---

## 并行实施五轨道与接口冻结

五条轨道文件集合完全互不相交，可并行推进，共同以本规格中的 SQLite 表结构、`models.py` 数据类及 HTTP JSON 契约为唯一汇合点：

```mermaid
flowchart LR
    Spec["已冻结 SPEC.md 与 JSON 契约"] --> TA["Track A：后端模型、适配器、写法与增量索引器"]
    Spec --> TB["Track B：后端查询、唤醒穿透与 HTTP 服务"]
    Spec --> TC["Track C：原生 ES Module + Canvas 2D 前端工作台"]
    Spec --> TD["Track D：环境引导清理、工作流与文档同步"]
    TA --> TE["Track E：旧查看器清理、全层测试与工程门禁"]
    TB --> TE
    TC --> TE
    TD --> TE
```

| 序号 | 轨道 | 独占文件范围 | 交付与合入要求 |
| --- | --- | --- | --- |
| 1 | **Track A** | `tools/run_viewer/__init__.py`、`models.py`、`wording_adapter.py`、`continuous_use.py`、`sources.py`、`indexer.py` | 实现只读适配、目录外缓存路径与指纹重建、`EVENT_PAGE_SIZE=256` 增量索引及全部 17 张索引表写入，通过单函数 `<=50` 行/`<=5` 入参自查 |
| 2 | **Track B** | `tools/run_viewer/queries_timeline.py`、`wakeup_inspector.py`、`queries_domain.py`、`server.py`、`__main__.py` | 依赖 Track A 公开契约实现全部 HTTP API 路由（含 LOD、Min-Max 包络、唤醒水合与七层审计、`POST /api/sql` 双重守卫）与 CLI 服务 |
| 3 | **Track C** | `tools/run_viewer/static/index.html`、`styles.css`、`api.js`、`viewport.js`、`tracks.js`、`drawer.js`、`views.js`、`app.js` | 严格消费「本地只读 HTTP 接口契约」完成三段式工作台、四子轨 `TimeViewport` 渲染与右侧抽屉；零构建、零 CDN、零 `.hint` 横幅；纯计算模块暴露 ES export 供 Node 单测 |
| 4 | **Track D** | `scripts/bootstrap_environment.py`、`.github/workflows/tests.yml`、`.github/workflows/rebuildable-environment.yml`、`README.md`、`docs/manual/runtime.md`、`docs/design/01-architecture.md`、`docs/design/05-recording-engine.md`、`docs/design/10-runtime.md` | 完成 `node:sqlite` 探针与 `libatomic1` 清理并更新全部文档与链接，通过 `documentation_gate.py` 与 `build_design_doc.py` |
| 5 | **Track E** | 删除全部旧 `tools/run-viewer*`、`tests/system/viewer/*.cjs` 与 `tests/system/viewer/test_run_viewer.py`；更新 `test_bootstrap.py`、`test_environment_profiles.py`、`test_framework_removal.py`；新增 `tests/unit/viewer/*` 与 `tests/system/viewer/*` | 验证旧文件全清、`src/worldmock` 与 `runtime_code_sha256` 零改动、零写入、并发盯盘、多周尺度与全量 `python -m pytest tests` 通过 |

---

## 无人值守时采用的决定

| 序号 | 决策主题 | 最终裁决与实现约束 |
| --- | --- | --- |
| 1 | **目录外缓存默认路径与失效指纹** | 默认存放在仓库根或当前工作目录下的 `.work/viewer-cache/<run_id>-<source_kind>-<path_sha256_12>.sqlite`（可通过 `--cache-dir` 覆盖）；每次打开与 `sync=1` 均校验 `(run_id, source_kind, first_event_id, indexed_through_seq, indexed_event_id)`，不匹配立即丢弃重建，绝不向目标运行目录或导出目录写入任何字节。 |
| 2 | **bootstrap_environment.py 的 node:sqlite 探针处理** | 清理只为旧 `sql.js` 替身存在的 `_NODE_SQLITE_PROBE` 与 `node_sqlite_available` 字段，改为探测普通 Node.js 运行时可用性（`node_version` 与 `node_available`，执行 `node -e "process.exit(0)"`），同步更新 `tests/unit/engineering/test_bootstrap.py`、`test_environment_profiles.py`、`test_framework_removal.py`、`README.md`、`docs/manual/runtime.md` 及 `.github/workflows/*.yml` 中 `libatomic1` 安装步；保留 `@pytest.mark.requires_node` 用 `node --test` 真实加载并测试 `tools/run_viewer/static/*.js` 前端 ES Module 行为。 |
| 3 | **复用 display_wording.py 同时保持查看器缺名容错** | 不修改 `src/worldmock/recording_engine/projections/presentation/display_wording.py`；在 `tools/run_viewer/wording_adapter.py` 构造容错 `Mapping` 包装 `DisplayNames`（冻结目录完整时走严格解析，单个素材缺失、损坏或对象身份未登记时返回「名称缺失（<身份>）」并对同一键只记一次英文 `logging.error`，未登记订单补占位渠道），使活动、手机事件、标题截断与商品合并 100% 经由 Python `display_wording.py` 唯一函数生成。 |
| 4 | **只读 SQL 控制台（POST /api/sql）双重防写守卫** | 同时施加语句前缀检查（仅单条 `SELECT / WITH / EXPLAIN`）与 SQLite 引擎级 URI `?mode=ro` + `PRAGMA query_only=ON` + `connection.set_authorizer(...)` 白名单（拒绝一切写表、ATTACH、写型 PRAGMA）+ `set_progress_handler` 查询超时保护 + 最多返回 `200` 行（标记 `truncated`）；导出目录仅开放 `index` 目标，运行目录同时开放 `index` 与只读 `run`（`footprints.sqlite`）目标。 |
| 5 | **tools/run_viewer 代码风格门禁落地位置** | 保持 `_PRODUCTION_ROOTS = ["src/worldmock", "tools/analysis"]` 不变以遵循 `test_framework_removal.py` 契约，在 `tests/unit/viewer/test_viewer_code_style.py` 对 `tools/run_viewer/**/*.py` 强制执行 AST 门禁（行宽 `<= 120`、文件 `<= 2000` 行、函数含装饰器 `<= 50` 行、入参 `<= 5`、中文 Doxygen 注释、`except` 分支调用英文 `logging.error`），并断言 `runtime_code_sha256()` 与旧文件（含 `test_run_viewer.py`）删除完整性。 |
| 6 | **实时盯盘增量同步方式** | 顶栏提供「实时同步」开关（打开活性为 `running` 或 `waiting_for_model` 的运行目录时默认可开启），前端定时请求 `GET /api/meta?sync=1`；当 `indexed_through_seq` 推进时按当前激活视图自动刷新视口数据，不保持长连接读事务，确保零 SQLite 锁占用。 |
