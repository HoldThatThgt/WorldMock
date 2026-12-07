# 运行查看器（`python -m tools.run_viewer`）整体重设计方案

- 状态：提案，待评审；本文不改变当前运行规则与代码实现
- 基线提交：`3087ad82`（`RULES_VERSION = 8`、`WORLD_SCHEMA_VERSION = 20`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`EXPORT_SCHEMA_VERSION = 12`、`quality.json schema_version = 13`）
- 相关模块设计：[总体架构](../../design/01-architecture.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[运行装配与决策循环](../../design/10-runtime.md)、[运行与操作手册](../../manual/runtime.md)

---

## 1. 心智模型与重设计目标

最初的运行查看器（[run-viewer.html](../../../tools/run-viewer.html)）按「单人短运行、将全部数据塞进网页内存库再平铺成十个孤立页面」的方式写成。随着系统引入**日会话连续上下文**、**日内 Compaction**、**多人物并发时钟屏障**、**多城市地图与跨城出行**、**饮食胃口与完成效果**、**日、月、年回顾**以及**搜索子会话**与**个人助手子会话**，模拟跨度扩展到数周至数月、足迹体积达到数 GB 乃至数十 GB，旧工具在数据承载、长跨度时间导航与排查动线上均已不可持续。

新设计将运行查看器重构为面向长程大场景的本地只读工作台（`python -m tools.run_viewer`），围绕两条核心排查动线组织全部信息：

```mermaid
flowchart LR
    RunDir["运行目录（含运行中模拟）"] --> Server["python -m tools.run_viewer 本地只读服务"]
    ExpDir["导出目录（认证导出或截止导出）"] --> Server
    Server --> ExtCache["目录外增量观察索引与按需水合"]
    ExtCache --> Macro["长跨度演化工作台（多人物分轨 · 多尺度缩放 · 保真曲线）"]
    Macro -->|"点击异常活动、拒绝标记或指标波峰"| Micro["右侧唤醒与日会话检查抽屉（当刻处境 · 差量推理流 · 内嵌子会话）"]
```

- **直连运行目录与导出目录，零侵入盯盘**：用 `python -m tools.run_viewer <目录>` 直接只读打开运行目录（包括正在运行的模拟，无需先执行导出）或导出目录，对目标目录零写入、零锁阻塞。
- **工具与引擎解耦，不触碰运行代码身份**：全部查看器后端与静态前端均内聚在 `tools/run_viewer/`，对 `src/worldmock/` 零改动、不改变 `runtime_code_sha256`；长周期模拟运行途中升级或修改查看器绝不影响 `worldmock resume` 检查点恢复，也无需重冻完整日基线。
- **突破浏览器内存天花板，毫秒级局部视图**：把轻量观察索引建在目录外缓存（`.work/viewer-cache/`），重正文按需从原库解码或按字节偏移读取，彻底消除网页单块 `ArrayBuffer` 的 2 GB 上限与全量载入等待。
- **消除双语言重复写法**：直接复用记录引擎的冻结目录名称解析与统一显示写法（[display_wording.py](../../../src/worldmock/recording_engine/projections/presentation/display_wording.py)），在后续实施时彻底删除前端镜像脚本与旧页面。
- **长跨度缩放与异常决策一键穿透并重**：主舞台在月、周、日、小时之间无级缩放并联动全部人物与曲线，点击任何可疑活动、被拒请求或指标波动即在右侧抽屉原地展开该次 `唤醒` 的完整因果现场。

---

## 2. 现行查看器在大场景与长周期下的失效根因

| 序号 | 维度 | 现行实现机理 | 大场景与长周期下的失效表现 |
| --- | --- | --- | --- |
| 1 | **网页单块内存上限崩盘** | [run-viewer-index.js](../../../tools/run-viewer-index.js) 在引入日会话后将未裁剪的多轮 `model_request` 全量写入网页内 `sql.js` 内存库，随后 `buildIndex` 把全量事件读入前端数组逐条计算摘要 | 数十天或多人物并发运行即触发 `sql.js` 单块 `ArrayBuffer` 接近 2 GB 上限崩溃，打开一次等待几十秒且标签页极易卡死 |
| 2 | **无法边跑边看与重复扫描** | 必须先执行完整 `worldmock export` 写出数 GB `events.jsonl` 后才能拖入页面，且每次打开或刷新都要从头分段扫描整份文本 | 长运行中想随时排查跑偏或拒绝热点时成本极高，中断后也无法直接从运行目录秒开定位 |
| 3 | **跨语言双份维护显示写法** | 前端 [run-viewer-wording.js](../../../tools/run-viewer-wording.js) 手工镜像 Python 侧 `display_wording.py` 的活动、订单、手机事件与连续使用拼接规则 | 每次新增活动类型或调整截断边界都需双端同步改动并维护跨语言测试夹具，背离单一事实来源原则 |
| 4 | **长跨度时间控件与图表失灵** | 时间线采用固定像素宽度的原生双滑块；身体与经济曲线把全程所有采样点与每日竖线硬塞进静态小画布，经济流水硬截断前 800 条且变动后余额恒为空 | 模拟跨度拉长到数月后，滑块拖动一像素跳过数天，画布上曲线与日期文字糊成一片，短时低血糖或余额突降被像素重叠抹平 |
| 5 | **多人物与多城市空间视角缺失** | 人物徽标颜色仅硬编码区分前两位人物；活动日历查看全体人物时把不同人物与主副槽位混排进匿名复用行，且缺乏城市与地点停留轨道 | 多人物在多城市并发活动、跨城出行与同时打开手机副槽位时，无法并排对照各人所处城市、停留轨迹与作息节奏 |
| 6 | **决策穿透断裂与日会话噪音淹没** | 上下文页把数万次 `model_request` 塞进单个原生下拉框；打开日会话请求时整段倾倒当日前序几十轮历史；思考记录页只读旧路径；记忆页缺失回顾与规划闭环 | 排查一次错误行动时要在几个孤立标签页间反复对照序号；每次看模型输入都要在数万字符的前缀中人肉翻找本轮真正收到的差量 |

---

## 3. 总体架构：本地只读服务与目录外增量观察索引

### 3.1 命令入口、包归属与单向依赖边界

参照成熟本地日志查看器（Perfetto `trace_processor --httpd` 与 Inspect AI `inspect view`）的「本地轻量服务 + 视口按需查询」模式，与仓库内现有 `python -m tools.analysis.memory_pilot` 保持一致的包组织方式，在 `tools/run_viewer/` 下提供内聚的查看器工具包：

```sh
python -m tools.run_viewer <目录> [--host 127.0.0.1] [--port 0] [--no-browser] [--cache-dir <路径>]
```

- **零新增第三方依赖**：服务层与索引层完全使用 Python 标准库（`http.server.ThreadingHTTPServer`、`sqlite3`、`json`、`urllib`），前端采用原生浏览器 ES Module 与 Canvas 2D（零构建工具、零外部 CDN 请求），离线与受限环境开箱可用。
- **单向工具包内聚，不污染引擎核心**：`src/worldmock/` 保持纯生产模拟与记录职责，绝不反向导入 `tools.*` 或嵌入静态前端目录；全部查看器代码与资源集中在 `tools/run_viewer/`，单向调用只读监控与记录引擎公共能力。
  - `tools/run_viewer/__main__.py` 与 `server.py`：命令行入口、绑定 `127.0.0.1` 的 `ThreadingHTTPServer` HTTP 服务及 `tools/run_viewer/static/` 静态资源分发。
  - `tools/run_viewer/sources.py` 与 `indexer.py`：`运行目录` / `导出目录` 只读适配器及 `.work/viewer-cache/` 目录外增量 SQLite 观察索引器。
  - `tools/run_viewer/queries.py` 与 `wakeup_inspector.py`：多尺度 LOD / Min-Max 包络查询、`唤醒` / `日会话` / 子会话按需水合，以及记忆与消费查询。
  - `tools/run_viewer/static/`：零构建、零外部 CDN 的原生 ES Module + CSS + Canvas 2D 共享时间视口工作台。

```mermaid
flowchart TB
    CLI["python -m tools.run_viewer"] --> Server["tools/run_viewer/server.py：回环 HTTP 服务与静态前端分发"]
    Server --> Queries["tools/run_viewer/：只读数据源适配、增量观察索引与视图查询"]
    Server --> Status["worldmock.runtime.monitoring.status：运行中模拟活性与心跳状态"]
    Queries --> Storage["worldmock.recording_engine.storage：观察分件解码与分页边界常量"]
    Queries --> Wording["worldmock.recording_engine.projections.presentation.display_wording：唯一显示写法"]
    Queries --> Frozen["worldmock.recording_engine.validation.frozen_environment：冻结环境目录名称表"]
```

### 3.2 目录外增量观察索引与按需正文水合

查看器对用户传入的**运行目录**或**导出目录**坚持严格只读，绝不向被查看目录写入索引文件、WAL 文件或临时文件；全部派生索引统一存放在目录外缓存目录（默认仓库根或当前工作目录下的 `.work/viewer-cache/<run_id>-<source_kind>.sqlite`，支持 `--cache-dir` 指定）。

```mermaid
sequenceDiagram
    participant User as "浏览器工作台"
    participant Http as "tools/run_viewer 本地服务"
    participant Index as "目录外观察索引 (.work/viewer-cache)"
    participant Source as "运行目录 footprints.sqlite / 导出目录"

    User->>Http: "请求 /api/meta（打开或定时同步）"
    Http->>Source: "只读检查 run_id、首条事件、末条 event_seq"
    alt "缓存为空或谱系前缀校验不一致"
        Http->>Index: "重建干净观察索引"
    end
    Http->>Source: "以 EVENT_PAGE_SIZE=256 增量读取 (indexed_seq, latest_seq] 新事件"
    Source-->>Http: "页间立即释放 SQLite 只读锁，不阻塞运行中写事务"
    Http->>Index: "写入轻量索引行并更新同步水位"
    Http-->>User: "返回元信息、运行活性与最新时间范围"

    User->>Http: "缩放时间轴或点击某次唤醒 /api/timeline /api/wakeup/{id}"
    Http->>Index: "毫秒级查询可视窗口切片或唤醒元数据"
    Http->>Source: "仅按需提取该次唤醒或事件原文（解码观察分件或按字节偏移读 JSONL）"
    Http-->>User: "返回轻量图元或完整水合载荷"
```

- **增量一致性校验**：每次增量同步先核对索引记录的 `(run_id, first_event_id, indexed_seq, indexed_event_id)` 是否与数据源同位一致；若目录被覆盖重跑或分支回退，自动丢弃旧缓存重建干净索引，绝不混入脏数据。
- **并发盯盘读锁安全**：打开正在运行中的 `运行目录` 时，只读连接使用 `?mode=ro` 与 `PRAGMA query_only=ON`，严格沿用 `EVENT_PAGE_SIZE = 256` 分页窗口读取，页间不持读锁，避免与运行宿主写事务争抢 `120` 秒锁超时。
- **正文中立与大字段不落冗余**：`observation` 的七张大表（`观察分件`）与完整 `model_request` / `model_response` 正文绝不复制进观察索引；只有在右侧抽屉展开对应 `唤醒` 或事件原文时，才从运行库 `parts` 表现场解码或从 `events.jsonl` 按 `(offset, length)` 单次寻址读取。

### 3.3 观察索引数据模型

```mermaid
erDiagram
    event_index ||--o| wakeup_sessions : "belongs to wakeup_id"
    wakeup_sessions ||--o{ model_calls : "contains turns"
    activities ||--o{ activity_segments : "has execution spans"
    activities ||--o{ model_calls : "owns sub-session calls"
    location_stays ||--o{ activities : "hosts stays"

    event_index {
        int event_seq PK
        text event_id
        int occurred_at
        int agent_id
        text event_type
        text wakeup_id
        text activity_id
        text action_id
        text summary_text
        text error_flag
        int byte_offset
        int byte_length
    }
    activities {
        text activity_id PK
        int agent_id
        text kind
        text slot
        int started_at
        int ended_at
        text status
        text continuous_group_id
        text display_label
    }
    activity_segments {
        int id PK
        text activity_id
        int agent_id
        int start_ts
        int end_ts
        text content_id
        text completion_food_json
    }
    location_stays {
        text session_id PK
        int agent_id
        text city_id
        text location_id
        text display_name
        text entry_kind
        int entered_at
        int left_at
    }
    wakeup_sessions {
        text wakeup_id PK
        int agent_id
        text local_date
        int occurred_at
        text wake_reasons_json
        text location_id
        int turn_count
        int rejected_count
        int has_compaction
        text sub_session_kind
    }
    model_calls {
        int req_seq PK
        int resp_seq
        text wakeup_id
        text activity_id
        int agent_id
        text call_class
        text purpose
        text model
        int prompt_tokens
        int cached_tokens
        int completion_tokens
        int is_error
    }
    body_points {
        int seq PK
        int agent_id
        int occurred_at
        real energy_kcal
        real sleep_deficit_hours
        real relaxation_need
        real social_need
        int balance_fen
    }
    ledger_entries {
        int id PK
        int event_seq
        int occurred_at
        text account
        int delta_fen
        int balance_after_fen
        text kind
        text detail_text
    }
    diet_palate_events {
        int event_seq PK
        int agent_id
        int occurred_at
        text source_kind
        text goods_or_content_id
        text store_id
        text quality
        text palate_verdict
        real applied_delta
    }
    memory_digests {
        int event_seq PK
        int agent_id
        text tier
        text period
        text digests_json
        text fallback_json
    }
```

除上述核心关系表外，观察索引同步维护 `city_weather`（按 `city_id` 与 `local_date` 索引每日天气与速度系数）、`day_plans`（每日零点及修订后的目标与提醒时刻）、`errand_lifecycle`（个人事务登记、更新、进展、提醒与办成完整链条）以及 `memory_episodes`（`memory_updated` 正文与核验依据窗口）。

---

## 4. 界面工作台与交互设计

页面去除所有说明性横幅与重复辅助文案，让同屏空间排版与交互反馈直接传达语义。整个工作台固定为**顶栏全局定位**、**左侧聚焦主舞台**与**右侧联动检查抽屉**三块常驻区域：

```mermaid
flowchart TD
    Top["顶栏全局定位条：运行身份与分支谱系 · 活性状态与实时刷新 · 共享时间窗口控制 · 人物筛选 · 全局检索跳转"]
    Top --> Stage["左侧主舞台（共享顶栏时间窗口与人物筛选）"]
    Top --> Drawer["右侧常驻联动检查抽屉（可调宽与收起）"]

    subgraph Stage["左侧主舞台三大聚焦视角"]
        V1["演化时间轴工作台（默认首屏）：全局异常缩略带 + 多人物共享时间轴分轨"]
        V2["记忆、足迹与长程诊断：分层回顾与计划 · 消费与胃口账本 · 成本与拒绝热点"]
        V3["事件流与只读 SQL 审计台：虚拟滚动事件表 + 受控只读 SQL 控制台"]
    end

    subgraph Drawer["右侧联动检查抽屉（穿透任何异常的落脚点）"]
        D1["唤醒头部导航与异常唤醒跳转（上/下一条唤醒 · 仅看异常唤醒）"]
        D2["当刻客观处境（体感 · 余额 · 顶层门禁 · 待办与在途）"]
        D3["日会话当轮增量流（边界差量 · 思考原文 · 工具与拒绝 · 内嵌子会话）"]
        D4["完整七层与原始 JSON 审计切换"]
    end

    V1 -->|"点击活动条、异常点、唤醒标记或曲线点"| Drawer
    V2 -->|"点击回顾引用、拒绝码或账单记录"| Drawer
    V3 -->|"点击任意事件行"| Drawer
```

### 4.1 长跨度演化时间轴与多尺度细节层次（LOD）

主舞台首屏采用类似 Perfetto 的**共享像素时间轴（`TimeViewport`）Canvas 2D 分轨架构**。全页所有时间轨与曲线共用同一个毫秒/秒级可视区间 `[viewStart, viewEnd]`，支持鼠标滚轮以光标为中心缩放、水平拖拽平移、键盘快捷键导航以及顶栏预设窗口切换（`全程`、`月`、`周`、`日`、`6小时`、`1小时`）。

```mermaid
stateDiagram-v2
    state "宏观视角（数周至数月）：像素桶极值包络 + 日度密度带 + 异常热力钉" as Macro
    state "中观视角（数天至单日）：城市地点停留段 + 主副槽位分轨 + 完整曲线与餐食胃口标记" as Meso
    state "微观视角（6小时至1小时）：精确秒级执行段 + 连续使用合并高亮 + 逐次唤醒脉冲与悬停分录" as Micro

    Macro --> Meso: "拖拽缩略导航带框选或滚轮放大到 7 天以内"
    Meso --> Macro: "顶栏切换周/月/全程或滚轮缩小"
    Meso --> Micro: "双击时间段、选中活动定位或缩放至 6 小时以内"
    Micro --> Meso: "缩小可视尺度返回单日或跨日视角"
```

- **全局缩略导航带（Minimap Brush）**：固定横跨整次运行从起点到当前截止时刻的全程时间范围，在背景中叠加每日令牌开销密度与异常标尺（动作拒绝、输出截断重试、`run_failed`），用户拖选任意时段即可瞬间把主视口聚焦过去。
- **按人物独立折叠分轨，彻底理顺多人物与主副槽位**：每个人物拥有独立且带固定色带的分轨组，完全解除旧版只能区分两人的限制；每个人物分轨组固定包含四类子轨：
  - **城市与地点停留轨**：绘制 `地点停留` 区块（标注城市名、地点显示名及当日城市天气图标）与跨地点/跨城出行连线，跨城迁移一眼可见。
  - **主槽位与副槽位双行活动轨**：严格拆开 `主槽位`（睡眠、出行、在地点做事）与 `副槽位`（购买、内容应用 `连续使用`、`搜索`、`个人助手`），消灭并发时的匿名泳道乱跳。在宏观尺度下按小时/日聚合为活动类型占比密度条，进入中微观尺度自动展开真实秒级执行区间条块，悬浮与选中即按统一显示写法呈现名称并高亮同一 `连续使用` 链条。
  - **唤醒与异常事件轨**：沿时间轴标注每次 `唤醒`，用高对比度符号区分常规决策、包含 `action_rejected` 的唤醒、包含 `truncation_retry` 的唤醒、触发 `日内 Compaction` 的节点以及挂起恢复的 `搜索子会话` / `个人助手子会话`。
  - **身体、胃口与账户联动曲线轨**：同轴同步绘制 `energy_kcal`（底色标出饥饿分级区间）、`sleep_deficit_hours`、`relaxation_need`、`social_need` 与 `balance_fen`。当视口内采样点数超过画布像素宽时，后端按像素桶执行 **Min-Max 包络降采样**，确保短暂饥饿谷底、余额骤降与数值毛刺在数月尺度下绝不被均值平滑抹掉；放大后切换为精确采样点，并在进食/收货位置叠加 `胃口结论`（`吃腻`、`卖它的这家店腻了`、`吃顺口`）标记。

### 4.2 唤醒与日会话异常决策一键穿透排查

面对长日会话动辄数十轮历史消息造成的上下文噪音，右侧常驻抽屉默认采用**「以当次唤醒为中心的增量因果视图」**，把排查一次异常行动所需的所有线索收拢在同一个抽屉内：

```mermaid
flowchart TD
    Click["在时间轴、热点榜或事件表点击任意异常线索"] --> Locate["定位所属 wakeup_id（或邻近唤醒）并打开右侧检查抽屉"]
    Locate --> Head["唤醒头部：上/下一条唤醒 · 异常唤醒快速跳转 · 唤醒时刻 · 唤醒原因与提醒事务"]
    Head --> Context["当刻客观处境卡：所在地点 · 身体数值与体感分级 · 余额 · 顶层门禁工具层 gate · 进行中活动与待办"]
    Context --> DeltaStream["日会话当轮增量推理流（只看本轮新增与交互）"]
    DeltaStream --> Incoming["入站边界载荷：触发或恢复本唤醒的 role=tool 差量变化与边界事件"]
    Incoming --> Turns["逐轮推理卡片：思考原文 -> 原生工具调用与参数 -> 沙盒即时回执或业务拒绝高亮"]
    Turns --> SubInline["内嵌子会话轨：若调用 search_world 或 ask_assistant 则原地展开子会话检索步与核验卡片"]
    Locate -.->|"按需切换开关"| FullAudit["完整七层与原始归档审计模式：system + 六层切片 + 工具层下钻 + 前后输入对照 + 原始 JSON"]
```

- **默认增量流去噪**：不再在每次点击请求时倾倒全天累积的几十条历史消息，默认只展示进入本唤醒的边界 `role: "tool"` 差量（各层新增与门禁变更），以及本唤醒内部产生的多轮思考（同时兼容归一的 `message.reasoning_content` 与 `provider_specific_fields.reasoning_content`）、`lookup_targets` / `search_memory` 检索、控制动作、边界动作与业务拒绝（突出显示 `error_code`、`reason` 与未核验 `self_note`）。
- **子会话原地内嵌不跳失**：遇到调用 `search_world` 或 `ask_assistant` 导致挂起时，抽屉在挂起位置直接内嵌可折叠的 `搜索子会话` 或 `个人助手子会话` 卡片（完整展示提问、多轮只读工具调用参数与返回值、终态回复、`Fact Guard` 核验商品与门店报价卡片），紧接着展示挂起恢复后的下一轮决策，排查「为什么搜完买成这个」无需在两张视图间来回跳转。
- **保留完整七层审计与前后对照**：提供一键切入「完整请求审计」的开关，按需从原库水合该轮完整 `model_request` 与前一轮对照，保留完整的 `系统层` 与六层切片、`工具层` 与 `进度层` 下钻、`日内 Compaction` 的 `折叠摘要` 核对、令牌与缓存命中明细及原始请求/响应 JSON。

### 4.3 记忆、足迹与长程诊断工作台及事件审计台

第二与第三主舞台视角同样受顶栏时间窗口与人物筛选联动控制，承载结构化长程盘点与底层审计：

| 序号 | 主舞台视角 | 核心子面板与能力 | 解决的旧版痛点 |
| --- | --- | --- | --- |
| 1 | **记忆、足迹与长程诊断** | **分层记忆与规划演进**：按 `年回顾 → 月回顾 → 日回顾` 三级联查饮食、工作、生活回顾及 `fallback` 标记，点击 `cited_event_ids` / `source_event_ids` 在右侧抽屉打开来源事件；同屏对照同期 `今日计划`、`个人事务` 生命周期、`memory_updated` 自述与运行目录 `MEMORY.md` | 补齐旧版完全缺失的回顾、日计划与事务闭环，支持直接核验回顾摘要是否忠实于底层经历 |
| 2 | **记忆、足迹与长程诊断** | **消费、履约与饮食胃口账本**：全量分页账户流水（补全逐笔 `balance_after_fen`）、订单与履约渠道、门店品质（好/中/坏）、外卖天气延误（`weather_delay_seconds`、`late_by_seconds`）与 `胃口结论` 时序 | 取消旧版 800 条截断与余额缺失，把消费账单、交付延误与吃腻/吃顺口规律连成完整饮食消费视图 |
| 3 | **记忆、足迹与长程诊断** | **长程模型成本与拒绝诊断**：按日与调用类别（`fresh_decision_turn`、`turn_with_history`、`truncation_retry`、`search_session`、`assistant_session`、`plan_day`、`memory_digest`）堆叠展示输入/缓存命中/输出令牌与 `day_session_compacted` 频次；聚合 `action_rejected` 错因排行榜并支持一键跳入对应唤醒 | 支撑数周至数月运行中的费用与缓存滑坡定位，直接从高频错因穿透至失败现场 |
| 4 | **事件流与只读 SQL 审计** | **虚拟滚动事件流与 SQL 控制台**：支持按类型、人物、时间窗、关键词及 `#序号` 服务端分页过滤（无前端数组瓶颈）；保留受控只读 SQL 控制台（限 `SELECT / WITH / EXPLAIN` 且执行在只读连接与行数上限内），点击任意结果行或事件行在右侧抽屉按需水合完整 JSON | 彻底消除大数据量下的页面渲染卡顿，同时完整保留开发者高级检索能力 |

---

## 5. 本地只读 HTTP 接口契约

后端服务仅监听本机回环地址，全部接口保持无状态查询语义（不更改数据源或服务端视图状态），明确区分轻量索引查询与按需原文水合（所有路径由 `python -m tools.run_viewer` 提供）：

| 序号 | 接口路径 | 输入参数 | 返回载荷与职责 |
| --- | --- | --- | --- |
| 1 | `GET /api/meta` | 可选 `sync=1` | 运行或导出身份、`window`、`lineage` 谱系、人物列表、冻结目录加载状态、`运行输入警告`、`liveness` 活性（仅运行目录）、当前索引水位 `indexed_through_seq` |
| 2 | `GET /api/overview` | `start`、`end`、`agent_id` | 选定时间窗口与人物的宏观诊断：日度令牌与缓存命中率序列、行动接受率与拒绝排行榜、Compaction 次数、活动与消费汇总 |
| 3 | `GET /api/timeline` | `start`、`end`、`agent_id`、`width_px` | 适配当前缩放尺度的多人物分轨图元：全局异常缩略带（首次或水位更新时返回）、各人物 `地点停留`、`主槽位`/`副槽位` 活动条块或 LOD 密度条、`唤醒` 与异常标记点 |
| 4 | `GET /api/series` | `start`、`end`、`agent_id`、`width_px` | 按画布像素宽度自适应聚合的身体四维曲线、余额曲线及餐食/胃口标记点（宏观返回 Min-Max 包络，微观返回原始观测点） |
| 5 | `GET /api/wakeups` | `start`、`end`、`agent_id`、`only_anomalies`、`cursor` | 分页或按异常过滤的唤醒目录，供抽屉顺序跳转与异常唤醒快速步进 |
| 6 | `GET /api/wakeup/{wakeup_id}` | 可选 `include_full=1` | 按需水合单次 `唤醒` 完整现场：当刻处境与 `工具层.gate`、当轮边界 `tool` 差量、各轮思考与工具/拒绝、内嵌 `搜索子会话` / `个人助手子会话`；开启 `include_full=1` 时附带完整七层与对照数据 |
| 7 | `GET /api/memories` | `start`、`end`、`agent_id` | 窗口内 `年/月/日回顾`（含来源与引用事件号）、`今日计划`、`个人事务`、`memory_updated` 条目及运行目录 `MEMORY.md` |
| 8 | `GET /api/commerce` | `start`、`end`、`agent_id`、`cursor` | 分页全量账户流水（含准确变动后余额）、商品履约与延误记录、门店品质及 `胃口结论` 事件 |
| 9 | `GET /api/events` 与 `GET /api/event/{seq}` | `start`、`end`、`agent_id`、`types`、`q`、`cursor` | 服务端分页事件骨架流，以及按 `event_seq` 现场解码观察分件或字节切片读取后的完整事件原文 |
| 10 | `POST /api/sql` | JSON `{sql, target}` | 只读 SQL 审计执行（`target` 可选外部观察索引或以只读方式打开的源 `footprints.sqlite`，严格校验只读语句与返回行数上限） |

---

## 6. 计划变更边界、旧代码清理与验收门禁

本提案获评审确认后，严格按照**「先修改所属模块 `docs/design/` 与 `docs/manual/` 正文，再同步实施代码、清理旧文件与补齐测试」**的顺序推进。依据不保留向后兼容与旧代码直接删除的原则，实施时不做双模式并存，全部遗留网页端脚本与测试夹具一并清除：

| 序号 | 动作 | 涉及路径 | 变更内容说明 |
| --- | --- | --- | --- |
| 1 | **新增工具包** | `tools/run_viewer/` | 承载本地回环 HTTP 服务、实时活性衔接、运行目录与导出目录只读适配器、目录外增量 SQLite 观察索引器、LOD 与包络降采样查询、`唤醒`/子会话/记忆/消费聚合，以及随附静态前端资源 `tools/run_viewer/static/`；`src/worldmock/` 零新增、零修改 |
| 2 | **修改文档** | [01-architecture.md](../../design/01-architecture.md)、[05-recording-engine.md](../../design/05-recording-engine.md)、[runtime.md](../../manual/runtime.md) | 更新设计说明书与用户手册中的运行查看器入口（`python -m tools.run_viewer`）、架构图与排查流程（无需改动 `cli.py` 与 `test_import_graph.py`） |
| 3 | **核对引导探针** | [bootstrap_environment.py](../../../scripts/bootstrap_environment.py) 及对应工程单测 | 核对并在确认不再需要浏览器/Node `sql.js` 查看器测试后清理已无消费方的 Node `node:sqlite` 能力探测门禁 |
| 4 | **彻底删除旧查看器** | `tools/run-viewer.html`、`tools/run-viewer-*.js`、`tools/run-viewer-*.css` 与 `tests/system/viewer/*.cjs` | 删除全套旧版纯前端查看器、重复的 JS `run-viewer-wording.js` 镜像及基于 `sql.js` 替身的 `.cjs` 测试脚本；在 `tests/` 下以真实运行目录、真实导出目录与真实宿主录音构建 Python 单元、集成与系统测试替代，确保 `tools/run_viewer/*.py` 同样遵守单行 ≤ 120 字符、单文件 ≤ 2000 行、单函数 ≤ 50 行且 ≤ 5 入参、中文 Doxygen 注释与英文错误日志 |

### 实施阶段验收门禁

- **引擎代码身份零扰动验证**：确认 `src/worldmock/` 与依赖锁零改动、`runtime_code_sha256` 与两份完整日基线原封不动，查看器变更不影响正在运行或待恢复的长周期模拟。
- **目标目录绝对零写入验证**：在查看运行目录与已认证导出目录前后比对目录文件清单、修改时间与哈希（并在导出目录执行完整 `validate_export` 认证），证明查看器不向源目录写入任何字节。
- **并发运行实时盯盘验证**：在并发写库过程中持续执行 `python -m tools.run_viewer` 增量同步与多维度接口查询，验证零 `database is locked` 错误且事件序列与 `FootprintStore` 严格一致。
- **大场景与长周期尺度验证**：构造或读取多人物、多城市、数十天至数 GB 规模的足迹运行，验证冷建索引速度、温打开秒开体验、跨周/月缩放的 Min-Max 包络极值保真度、单次 `唤醒` 穿透时延与浏览器端内存稳定边界。
- **全仓工程门禁**：满足生产与工具源码风格检查、静态导入边界检查、分支覆盖率与公共接口覆盖率要求、文档链接与设计构建检查（`documentation_gate.py`、`build_design_doc.py`），以及 `python -m pytest tests` 全量通过。
