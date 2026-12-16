# WorldMock 产品设计说明书 — 运行装配与决策循环

## 运行装配

WorldMock 自有的并发屏障、搜索子会话、个人助手子会话与按需内容过滤架构驱动整次运行：runner 负责环境纯加载、身份冻结与分支恢复；运行宿主 `RunHost` 驱动全局离散时钟屏障并调度多数字人并发唤醒、搜索子会话、个人助手子会话与按需内容过滤；每个就绪人物通过 `LifeAgent`、`AgentLoop` 与个人沙盒 `AgentSandbox` 请求模型并累积草稿；`SearchSessionRunner`、`AssistantSessionRunner` 与 `ContentFilterRunner` 分别并发运行隔离的 `LLM Search Session`、多源只读的个人助手子会话与无状态按需内容过滤重抽；主线程上同步门面 `LifeEngine` 及其 `BarrierMerger` 担任唯一世界状态与事件存储写入者。
完整环境纯加载先核对 `personas/*.toml`、`config.toml`、目录（含目录 `assistant_app_ids` 与 `model_routing` 个人助手路由的双向交叉校验）及每个引用模型档的实际服务元数据（新运行读实际服务，恢复与重放读父运行清单 `model_identity.profiles` 冻结的那一份）；运行资产只能在这些核验通过后创建。
模型通道通过 `ModelRegistry`（[configuration/model/model_registry.py](../../src/worldmock/configuration/model)）按阶段、个人助手应用与人物编号绑定 `[models.*]` 与 `[model_routing]` 声明的服务与模型档，凭据按各模型档的 `api_key_env` 从进程环境变量读取，不能换到其他未冻结的模型或端点。
运行装配不写进程环境变量，也不改导入路径。命令可以在任何目录启动，只需要引用到的模型档对应的凭据环境变量；恢复先打开父运行、取到检查点并校验检查点世界，然后才加载环境、读取凭据和复制任何文件，凭据缺失时不建分支目录；父运行的数据库、清单或检查点不对时不访问网络、不建分支目录。
运行宿主建立或打开引擎时，用 runner 已加载的那份完整环境，不再读第二遍。

```mermaid
flowchart LR
    Inputs["完整环境纯加载（personas/*.toml 与 config.toml）"] --> Registry["ModelRegistry（按阶段、个人助手应用与人物绑定模型档）"]
    Inputs --> Host["运行宿主 RunHost"]
    Registry --> Host
    Host --> Search["asyncio.gather 并发 SearchSessionRunner"]
    Host --> Assist["asyncio.gather 并发 AssistantSessionRunner"]
    Host --> Agents["asyncio.gather 并发 AgentLoop 与 AgentSandbox"]
    Host --> Filter["asyncio.gather 并发 ContentFilterRunner"]
    Host --> Engine["同步门面 LifeEngine 与 BarrierMerger"]
    Engine --> State["唯一生活世界、SQLite 与检查点"]
```

每个生效模型档的 `metadata_url` 必须与实际 `base_url` 属于同一服务，模型唯一匹配且容量满足声明。
多模型档配置、路由表、重试预算（含 `content_filter_validation_max_retries`）、实际元数据、思考开关、日内 Compaction 触发阈值、前缀缓存路由开关、回合上限、恒定纳入 `"content_filter"` 并按 `has_assistant_routing` 条件冻结的提示与工具指纹以及代码身份共同冻结于清单 v11（`RUN_MANIFEST_SCHEMA_VERSION = 11`）的 `model_identity`（`setup.model_identity` 经已登记延迟导入 `worldmock.agents.content_filter.filter_prompt` 写入 `"content_filter"` 指纹，并在启用个人助手时经 `worldmock.agents.assistant.assistant_prompt` 写入 `"assistant"` 指纹）；恢复逐项核对，不用静态容量估计。
主唤醒、搜索子会话、个人助手子会话、按需内容过滤、零点日计划与零点回顾统一经 `ModelRegistry.resolve(stage, agent_id)` 或 `ModelRegistry.resolve_assistant(app_id, agent_id)` 复用按网关与重试策略共享的 `ModelClient` 连接池，输出纠错是独立逻辑请求。
模型客户端、模型注册表、停放与单次发送整次期限的规则，以及两种服务失败预算的详细合同，归[配置](08-configuration.md)。

## 时钟屏障与并发唤醒循环

### 一个进程，一个事件循环，同步核心写面

一次 `worldmock run`、`resume` 或 `replay` 只有一个进程、一个事件循环：命令行的 `asyncio.run` 驱动整次运行，`ModelRegistry` 管理的网络请求、并发 `AgentLoop`、并发 `SearchSessionRunner`、并发 `AssistantSessionRunner`、并发 `ContentFilterRunner` 与零点任务协程都在这个事件循环里执行；同步 `LifeEngine` 门面只在主线程屏障汇聚点顺序调用。
运行不另起子进程、进程池、线程池或嵌套的事件循环；进程里唯一的后台线程是驱动心跳。
运行宿主是 [run_host.py](../../src/worldmock/runtime/lifecycle/run_host.py) 的 `RunHost`，三种启动、步进、整次运行与关闭都是它的协程。

唯一写入者与严格模块边界由程序结构共同保证：
- `LifeEngine`（[engine.py](../../src/worldmock/simulation_engine/engine.py)）全部公共方法均为**同步 `def`**（绝不使用 `async def`），内部绝不直接原地修改已提交 `self.context.state`，而是经由不可变复制或 `BarrierMerger` 事务替换。
- 包导入拓扑单向闭环：`worldmock.simulation_engine` 绝不导入 `agents` 或 `runtime`；`worldmock.agents` 绝不导入 `runtime` 或 `simulation_engine`；全仓库仅 `runtime.lifecycle.run_host` 导入 `simulation_engine.engine`。
- 并发执行期间，每个人物拥有独立的深拷贝沙盒 `WorldState` 与私密证据草稿缓冲（`AgentSandbox`，实现 `agents/protocol/engine_handle.py` 定义的 `SandboxHandle` 协议），搜索子会话仅持只读 `SearchCatalogView`，个人助手子会话仅持只读 `AssistantContextView`（实现 `AssistantContextHandle` 协议），按需内容过滤仅消费不可变 `ContentFilterTaskSpec`；所有网络模型调用通过 `asyncio.gather` 并发完成，待全部退出后回到主线程依次完成 `complete_searches`、`complete_assistants`、`stage_content_filters` + `commit_barrier` 或 `stage_content_filters` + `advance` 确定性提交，零数据库并发写锁。

运行宿主与模拟引擎按固定步序循环推进（同刻严格遵循「到期搜索 → 到期个人助手 → 就绪人物唤醒（含交互内容过滤） → 时钟推进（含推送内容过滤）」顺序）：

```mermaid
flowchart TD
    CheckSearch["due_searches() 检查到期搜索"] --> DueSearch{"due_searches 非空?"}
    DueSearch -->|"是"| RunSearch["asyncio.gather 并发执行 SearchSessionRunner -> complete_searches"]
    RunSearch --> CheckAssist["due_assistants() 检查到期个人助手"]
    DueSearch -->|"否"| CheckAssist
    CheckAssist --> DueAssist{"due_assistants 非空?"}
    DueAssist -->|"是"| RunAssist["按 (app_id, agent_id) 路由模型档 -> asyncio.gather 并发执行 AssistantSessionRunner -> complete_assistants"]
    RunAssist --> QueryReady["scheduling_state() 读取就绪人物与下一边界"]
    DueAssist -->|"否"| QueryReady
    QueryReady --> Ready{"ready_agent_ids 非空?"}
    Ready -->|"是"| Prepare["LifeEngine.prepare_barrier 为全员分配 AgentWakeupInput"]
    Prepare --> RunAgents["asyncio.gather 并发运行 LifeAgent（AgentLoop + AgentSandbox）"]
    RunAgents --> InteractFilter["prepare_interact_filters -> 并发 ContentFilterRunner -> stage_content_filters"]
    InteractFilter --> CommitBarrier["LifeEngine.commit_barrier：BarrierMerger 按 agent_id 升序核验冲突并落盘"]
    CommitBarrier --> Tail["仅对无冲突且非挂起人物调用 save_step 更新 MEMORY.md"]
    Tail --> PostCheck{"无就绪人物且无到期搜索与到期个人助手，且 next_event_at 非空?"}
    PostCheck -->|"是"| PushFilter["prepare_push_filters -> 并发 ContentFilterRunner -> stage_content_filters"]
    PushFilter --> Advance["LifeEngine.advance 推进共享时钟至下一边界"]
    PostCheck -->|"否"| StepEnd["写共同检查点，补零点回顾与日计划，跨午夜重置 day_session（保留 assistant_threads）"]
    Ready -->|"否"| AdvReady{"无到期搜索与到期个人助手且 next_event_at 非空?"}
    AdvReady -->|"是"| PushFilter
    AdvReady -->|"否"| StepEnd
    Advance --> StepEnd
    StepEnd --> CheckSearch
```

### 三种启动顺序

| 启动 | 依次 |
| --- | --- |
| 新建（`run`） | 为全员人物依次建出工作区目录（`agents/agent_NNNN/`，此时为空，已存在即失败，见[状态与序列化](09-io-formats.md)「人物工作区」）；建引擎；核对配置的起始时刻与引擎时钟相同，不同时先关闭引擎，再以 `ProtocolError("Run host start time disagrees with the engine")` 停止，不登记运行故障；写初始检查点；补全员回顾、零点计划 |
| 普通恢复（`resume`） | 打开引擎；在首次唤醒之前补全员回顾、零点计划；不写检查点 |
| 反事实（`replay`） | 打开引擎；施加干预（`apply_counterfactual` 清除全部人物 `suspended_loop = None` 与 `day_session = None`，保留检查点前已提交的 `assistant_threads`）；核对收据的干预摘要与干预文件的摘要相同、模拟时间不变、世界版本恰好加一，不成立时分别以 `RuntimeError("Environment confirmed a different counterfactual identity")`、`RuntimeError("Counterfactual intervention changed simulation time")`、`RuntimeError("Counterfactual intervention did not advance one world version")` 停止；写干预检查点；补全员回顾、零点计划 |

### 步序、子会话完结与同刻再唤醒

运行宿主的一步依次执行：

| 序 | 动作 |
| --- | --- |
| 1 | 调用 `LifeEngine.due_searches()` 检查是否存在 `ended_at <= current_time` 且 `status == ACTIVE` 的搜索活动；若非空，并发执行 `SearchSessionRunner`（通过 `ModelRegistry.resolve("search", agent_id)` 绑定搜索模型档），随后主线程调用 `LifeEngine.complete_searches(outcomes)` 完成 `Fact Guard` 二次核对、`app_use` 归属结算、释放副槽位并调度恢复 |
| 2 | 调用 `LifeEngine.due_assistants()` 检查是否存在 `ended_at <= current_time` 且 `status == ACTIVE` 的个人助手活动；若非空，按 `(task.app_id, task.agent_id)` 调用 `ModelRegistry.resolve_assistant(app_id, agent_id)` 解析对应参谋模型档，并发执行 `AssistantSessionRunner`，随后主线程调用 `LifeEngine.complete_assistants(outcomes)` 完成混合式 `Fact Guard` 二次核对与权威报价卡片投影、追加 `agent.assistant_threads[app_id]` 滑窗记录、释放副槽位并调度恢复 |
| 3 | 调用 `LifeEngine.scheduling_state()` 读取当前时钟与就绪人物 `ready_agent_ids`（`BarrierMerger._require_barrier_window` 强制校验到期搜索与到期个人助手均已结清）：若 `ready_agent_ids` 非空，遇到未知人物编号先以 `RuntimeError("Environment returned unknown ready agents: [<人物编号>, …]")` 停止；否则主线程调用 `LifeEngine.prepare_barrier(ready_agent_ids)` 生成只读 `AgentWakeupInput`（附带 `run_id`、`local_date`、`day_session`、跨唤醒 `boundary_delta_payload`、`settled_day_events` 与通用挂起恢复字段 `resume_result_payload`，按 `suspended_loop.kind` 区分 `"regular"`、`"resume_search"` 与 `"resume_assistant"`；若 `day_session.local_date != 当前本地日期` 则按过期丢弃置为 `None`） |
| 4 | 通过 `asyncio.gather` 按每个 `AgentWakeupInput` 并发实例化 `LifeAgent`（按 `has_assistant` 传入动态工具开关，绑定 `AgentLoop` + `AgentSandbox` + `ModelRegistry.resolve("action", agent_id)`）并执行单次唤醒多回合循环（复用同日 `DaySessionState.messages` 前缀，达到 `compact_trigger_tokens` 时执行日内 Compaction），收集全部 `SandboxOutcome` |
| 5 | 调用 `LifeEngine.prepare_interact_filters(outcomes)` 提取非钉住推送的内容 app 打开过滤任务；若非空，经 `_content_filter_barrier` 复用 `_gather_barrier` 按 `ModelRegistry.resolve("content_filter", task.agent_id)` 并发执行 `ContentFilterRunner().run(task, binding)`，再调用 `LifeEngine.stage_content_filters(filter_outcomes)` 校验并暂存至瞬态 `staged_content_filters` |
| 6 | 主线程调用 `LifeEngine.commit_barrier(outcomes)`：委托 `BarrierMerger` 按 `agent_id` 升序以权威模式重放、执行主线程 `Fact Guard` 二次核验并检查跨人物共享资源冲突，对 `committed_agent_ids` 单事务原子落盘 `AgentState.day_session`、已审 `approved_queue` / `autoplay_enabled`、过滤证据与草稿、写入 `day_session_compacted` 事件与 `"DAY_SESSION_COMPACTED"` 日志并随后执行 `save_step` 更新 `MEMORY.md`（读 `role_markdown.strip()`）与 `memory_updated`；若非钉住内容 app 过滤返回 `empty` 抛 `ContentFilterEmptyError`，保留前序控制动作与 `day_session` 原子提交 `CONTENT_PREREQUISITE_UNMET` 业务拒绝并置 `rejection_feedback` 同刻再唤醒；对 `search_world` 或 `ask_assistant` 挂起分支原子落盘 `SuspendedLoopState` 与 `DaySessionState`（不做 `save_step`）；对跨人物冲突人物整分支回滚保留唤醒前 `before.agents[id].day_session` 并重置 `next_decision_at = current_time`；结束经 `finally` 清空 `staged_content_filters` |
| 7 | 若既无就绪人物、无到期搜索亦无到期个人助手（`TimeAdvanceCoordinator._require_ready_to_advance` 同时拦截未结清搜索与个人助手）且存在下一事件边界，先调用 `LifeEngine.prepare_push_filters(target)` 提取到期 `app_push` 过滤任务；若非空，经 `_content_filter_barrier` 并发执行 `ContentFilterRunner` 并经 `stage_content_filters` 暂存；随后调用 `LifeEngine.advance(tick, target)` 推进共享时钟（主线程二次 `Fact Guard` 核验推送或静默不推、顺播消费 `approved_queue`，并在 `finally` 清空 `staged_content_filters`） |
| 8 | 步数加一；写一个共同检查点（封存全员工作区与最新 `WorldState` v22，含 `assistant_threads`、`day_session`、`suspended_loop` 与 `ActivityState.approved_queue` / `autoplay_enabled`），随后在主时钟推进后补做零点日/月/年回顾与零点日计划；当跨过本地 `00:00` 边界并结清上述零点任务后，调用 `LifeEngine.decide_midnight_rhythm()` 将全员 `agent.day_session` 重置为 `None`（保留 `agent.assistant_threads`） |

搜索与个人助手完成在同刻即刻恢复唤醒（未被中途外部唤醒消费配对时沿用原挂起 `wakeup_id`），共享资源冲突回滚后不推进模拟时钟、在下一步屏障重算并随推进后的世界版本产生新 `wakeup_id`。

### 共同检查点

每一步恰好写一个共同检查点，只推进不决策的步也写；新建运行另有初始检查点，反事实分支另有干预检查点，普通恢复启动时不写。
写检查点时取全员每个人物工作区 `agents/agent_NNNN/` 的快照，连同引擎状态（含 `AgentState.assistant_threads`、`AgentState.suspended_loop` 与 `AgentState.day_session`）交给引擎提交；人物集合由引擎核对。快照与检查点的格式归[记录引擎](05-recording-engine.md)「冻结输入、检查点与分支」。

### 推进与结束

推进的目标只取引擎给出的下一个事件边界，推进量是它与当前时刻之差；边界与推进量由引擎核对。
运行宿主只有一个时钟：它不保存当前时刻，每次从引擎读；`result.json` 的 `current_time` 与运维日志 `RUN_ENDED` 的模拟时刻取引擎时钟，`RUN_CRASHED` 在引擎打开时也取它、引擎没有打开时取准备阶段定下的起始时刻（新建是配置的开始时刻，恢复与重放是检查点的时刻）；`step_count` 是这个进程里运行宿主完成的步数，启动不计。
引擎时钟到达结束时刻时运行结束；结束时刻本来就在引擎的边界候选里，运行宿主不另核边界是否越过它。

### 身份

唤醒身份、动作身份与模型调用身份按以下确定性格式生成，彻底移除旧 `round_id`、`round_order` 与 `decision_id`：

| 身份 | 格式与作用范围 |
| --- | --- |
| `wakeup_id` | `f"{run_id}:wake:{current_time}:v{state.version}:a{agent_id}"`：`prepare_barrier` 在屏障起点为每位就绪人物分配的唯一确定性身份；因 `search_world` 或 `ask_assistant` 挂起后未穿插外部边界提交而直接恢复时沿用同一 `wakeup_id`；因冲突回滚并在下一次同刻屏障重试时因已提交兄弟人物推高了 `state.version` 而获得新 `wakeup_id` |
| `action_id` | 人物唤醒沙盒内为每次世界动作请求分配的确定性动作身份，关联 `StoredAction`、`ActivityState.origin_wakeup_id` 以及随机键 `search-duration:{action_id}` / `assistant-duration:{action_id}` 等 |
| 主唤醒 `call_id` | `f"{wakeup_id}:model:{t:04d}:attempt:1"`（`t` 从 1 起连续递增，含截断重试与协议纠错回合）；当主循环 `action` 绑定档案启用 `prompt_cache_key` 时，请求在 `extra_body` 内注入 `"prompt_cache_key": f"{run_id}:a{agent_id}:{local_date}"` |
| 搜索子会话证据归属 | 子会话内部模型交互不占用主唤醒 `wakeup_id` 轮次计费归类：事件信封设置 `EventDraft.activity_id = search_activity_id`、`data.purpose = "search_session"`、`call_id = f"{action_id}:search:{turn:04d}:attempt:1"` |
| 个人助手子会话证据归属 | 子会话内部模型交互在事件信封设置 `EventDraft.activity_id = assistant_activity_id`、`wakeup_id = origin_wakeup_id`、`action_id`、`data.purpose = "assistant_session"`、`call_id = f"{action_id}:assistant:{turn:04d}:attempt:1"` |
| 内容过滤证据归属 | `ContentFilterRunner` 产生的所有证据在信封设置 `activity_id = None`、`data.purpose = "content_filter"`；`interact` 通道填所属 `wakeup_id`、`action_id` 与 `call_id = f"{action_id}:content-filter:b{batch_index}:attempt:{attempt}"`，`app_push` 通道填 `wakeup_id = None`、`action_id = None` 与 `call_id = f"{scheduled_id}:content-filter:b{batch_index}:attempt:{attempt}"` |

动作请求、观察、结果与记忆更新等全部决策事件均记录 `wakeup_id`。具体构造见[人物](06-agent.md)「提示与工具」与[人物](06-agent.md#agent-回合协议)「回合协议」。

### 零点任务的触发点

| 时机 | 依次 |
| --- | --- |
| 每个共同检查点提交之后：新建运行的初始检查点、反事实分支的干预检查点与每一步的检查点 | 按 `agent_id` 升序分别为全员执行日、月、年回顾（`ModelRegistry.resolve("digest", agent_id)`），再做零点计划（`ModelRegistry.resolve("plan_day", agent_id)`） |
| 零点边界的推进提交之后 | 依次日、月、年回顾、零点计划，随后由 `decide_midnight_rhythm` 将全员 `agent.day_session` 置为 `None`（保留 `agent.assistant_threads`），再判定这一秒的唤醒 |
| 普通恢复启动时、首次唤醒之前 | 日、月、年回顾，零点计划；不写检查点 |
| 并发唤醒、搜索子会话、个人助手子会话或内容过滤执行中 | 从不 |

没有待办（运行已到终点、没有待生成的期次、没有缺当日计划的人物）时，零点任务不调用模型客户端，不写请求证据与调用运维日志。
新登记的回顾与计划由下一个共同检查点封存。回顾与计划的内容归[人物](06-agent.md)「日、月、年回顾」与「零点计划」。

### 中止与停止

并发人物循环、搜索子会话、个人助手子会话或按需内容过滤运行器抛出的异常（含 `ProtocolError` 或网络服务错误）原样到达 `RunHost`，不包装、不改类型；由于沙盒分支、过滤暂存与草稿尚未由 `commit_barrier`、`complete_searches`、`complete_assistants` 或 `advance` 落盘，不会污染已提交的 `WorldState`。
在中止运行之前，若异常发生在 `AgentLoop`、子会话或 `ContentFilterRunner` 内部且已收集部分 `model_request`、`model_response` 或失败证据草稿，`RunHost._flush_failed_evidence` 调用同步方法 `LifeEngine.record_failed_evidence(agent_id, wakeup_id: str | None, drafts)` 将占位时间戳（`occurred_at == 0`）对齐至当前已提交 `state.current_time` 后把现场证据补写落库（其中 `_BarrierJob.wakeup_id` 与全链路补写放宽支持 `None`，保证 `app_push` 触发的 `content_filter` 异常也能无损补写）。
随后（以及取调度状态、推进、共同检查点、零点任务、反事实干预、关闭引擎出错时）主线程调用 `LifeEngine.fail_run` 登记 `run_failed`，原因为原异常的 `repr`（库里已有 `run_failed` 时不再写），再把原异常原样传出；引擎尚未建立或已经关闭时不登记。
补写或登记失败时保留复合异常 `ExceptionGroup("Run and failure recording both failed", …)`。
`KeyboardInterrupt` 与任务取消不登记 `run_failed`，原样传出。

### 状态阶段

运行宿主用 `status.json` 的 `phase` 写四个阶段：开屏障并发唤醒、执行搜索或个人助手子会话之前写 `deciding`，进入交互内容过滤（`prepare_interact_filters` 与 `_content_filter_barrier`）及 `commit_barrier`、`complete_searches` 或 `complete_assistants` 提交之前写 `resolving`，每次写共同检查点之前（含初始与干预检查点）写 `checkpointing`，每次推进（含推进前的推送内容过滤 `_content_filter_barrier` 与 `advance`）之前写 `advancing`。
零点任务不另写阶段；普通恢复启动时的零点任务不写任何阶段。`completed`、`failed`、`interrupted` 由命令行写。

### 关闭与模型注册表的寿命

runner 在运行的事件循环里、驱动心跳之内，从运行清单冻结的 `model_identity`（v11）与各档凭据环境变量构造唯一 `ModelRegistry`，交给 `RunHost`；全部人物的主唤醒、`SearchSessionRunner`、`AssistantSessionRunner`、`ContentFilterRunner`、零点日计划与零点回顾均经 `ModelRegistry.resolve(stage, agent_id)` 或 `ModelRegistry.resolve_assistant(app_id, agent_id)` 取用共享连接池的 `ModelClient`。
运行结束时（正常、故障或中断），运行宿主在同一个事件循环里先关闭引擎 `engine.close()`，再异步关闭模型注册表 `await registry.close()`，各一次；引擎没有建立时也关闭模型注册表。关闭引擎失败时先登记运行故障。
两步都失败时两项异常保留在 `ExceptionGroup("Run host close failed", …)` 里；运行本身已经失败而关闭又失败时，这两项异常均保留在 `WorldMock run and cleanup failed` 异常组里。

## 运行与恢复

`run` 按全员 `personas/*.toml` 创建多人物世界与 `N+1` 账本及工作区，按「时钟屏障与并发唤醒循环」的新建顺序启动，再由运行宿主推进实际时钟边界。
每位人物的统一静态 `Role` 与 `role_markdown` 由对应 `personas/*.toml` 经 `configuration/persona/role.py` 直接编译，新建运行不为它发任何模型请求。
`resume` 从父共同检查点恢复到新分支，复制全员人物快照（含 `assistant_threads`、`suspended_loop`、`day_session` 与 `ActivityState.approved_queue` / `autoplay_enabled`）及冻结环境，保留个人助手会话历史、活动选择、进度、订单和回调幂等标记。
`replay` 从同一认证检查点构造干预分支，清除 `suspended_loop` 与 `day_session`、保留检查点前已提交的 `assistant_threads` 并沿用冻结模型与输入身份；只读历史查询不访问生成服务。
`run`、`resume`、`replay` 启动命令已彻底删除废弃的 `--same-second-continuation` 参数；成功后写 `result.json`，其中 `token_stats` 是数组，每个模型一行 `{model, responses, responses_with_usage, input_tokens, cached_input_tokens, uncached_input_tokens, cache_hit_ratio, output_tokens, total_tokens}`，由已落盘的模型响应累计（`cached_input_tokens` 兼容汇总 `prompt_cache_hit_tokens` 与 `prompt_tokens_details.cached_tokens`，全部缺失时返回 `None`；`uncached_input_tokens` 与 `cache_hit_ratio` 同理），与 `worldmock status` 的 `observed_model_usage` 是同一个函数的结果，含零点的日计划、回顾、搜索子会话、个人助手子会话与内容过滤重抽（`content_filter`）；恢复与重放的数字覆盖分支库的整段历史，含继承自父运行的响应。

运行中可以执行 `worldmock status`、`python -m tools.run_viewer <运行目录>`、`scripts/inspect_run.py` 与 `scripts/render_day.py`：它们不开长读事务（各类事件条数
走类型表达式索引，墙钟时间取第一条与最后一条事件，`inspect_run.py` 按事件序号窗口分页），最长的一条语句是 `status`
的模型用量合计，只读经类型索引找到的模型响应。其中 `python -m tools.run_viewer <运行目录>` 与 `worldmock status` 共同复用 `status.py`（`worldmock.runtime.monitoring.status`）的只读监控能力（`read_status`、`event_type_counts`、`HEARTBEAT_INTERVAL_SECONDS` 与 `HEARTBEAT_STALE_INTERVALS`）报告运行活性与心跳年龄，并严格遵循 `EVENT_PAGE_SIZE = 256` 锁安全分页窗口与 `?mode=ro`、`PRAGMA query_only=ON` 只读连接增量同步事件（页间立即释放读锁，观察索引建在目录外 `.work/viewer-cache/`，不向目标运行目录写入任何字节），仅当 `liveness` 为 `running` 或 `waiting_for_model` 时默认激活前端实时定时同步。引擎的足迹库连接遇到读者持锁时最多等 120 秒再提交，而不是 5 秒后失败；
日志模式仍是回滚日志，运行结束后运行库是一个自足的文件。
恢复与重放怎样复制父库见[记录引擎](05-recording-engine.md)「冻结输入、检查点与分支」。

失败诊断：运行目录的 `status.json` 恰含 `status`、`phase`、`error_type` 与 `error_message`，是规范 JSON。`error_type` 是使运行停下、原样传到命令行的异常的类名；
`error_message` 是一行可读的失败原因：异常组逐项以「 | 」连接，其余为「类型名: 文本」，连续空白折成一个空格，不截断。运行宿主写阶段时与成功结束时这两项为 `null`。

心跳：驱动进程在 `run`、`resume`、`replay` 运行期间先写一次、之后每 60 秒原子重写 `heartbeat.json`，是规范 JSON，恰含
`heartbeat_at`、`pid`、`started_at`（UTC 的 ISO 8601 文本）。写失败记 `Driver heartbeat write failed` 并继续；运行结束
文件保留。

`worldmock status` 另报告：
- `heartbeat`：心跳文件三项加距今秒数 `age_seconds`，没有文件为 `null`；内容不是 JSON 对象或 `heartbeat_at` 不带时区时报
  `Run heartbeat is invalid`；
- `liveness`：没有 `status.json` 为 `null`；不是 `running` 为 `stopped`；`running` 而心跳缺失或超过 180 秒为 `stale`，表示驱动
  进程已不在，不表示世界停在哪里；最后一条事件是模型请求为 `waiting_for_model`，即停放或长思考；其余为 `running`；
- `waiting_for_model_since`：最后一条事件是模型请求时它的落盘时刻，否则为 `null`；
- `wall_time.last_event_age_seconds`：最后一条事件距今秒数。

墙钟在 `running` 与 `waiting_for_model` 时止于此刻，失联时止于最后一次心跳，其余止于最后一条事件。首末事件按主键读取。
心跳新鲜而最后一条事件很旧，表示驱动还在、环境或模型调用很慢；零点计划与回顾的请求与响应一起落盘，它们的停放显示为 `running`。
判断只看心跳的新旧，`pid` 只作参考：Windows 上探测进程会结束它。

写文件：原子写在 Windows 上遇到拒绝访问（同步或杀毒软件短暂占用目标）按 0.05 秒起倍增的八个间隔重试，共约 13 秒，
第九次仍被拒绝才失败（issue #7）；其他平台与其他错误立即失败。状态、心跳、检查点素材、工作区快照与导出都经它写。

运维日志：`logs/ops-*.jsonl` 只用于定位长运行问题，不参与审计：屏障提交、检查点、日内 Compaction 与工作区记忆保存分别记录 `BARRIER_COMMITTED`、`CHECKPOINT_COMMITTED`、`DAY_SESSION_COMPACTED`（级别 `info`）与 `MEMORY_UPDATED`；
模型传输重发记录 `MODEL_TRANSPORT_WAIT`（失败发送数、累计等待毫秒数与最后的错误链）；零点计划与回顾调用分别记录 `PLAN_DAY_CALL` 与 `MEMORY_DIGEST_CALL`（携带耗时 `call_ms`）；
运行起止与故障另记 `RUN_STARTED`、`RUN_RESUMED`、`RUN_ENDED`、`RUN_FAILED` 与 `RUN_CRASHED`。

用户通过 `--environment` 显式指定完整环境根，删除 `--scenario` 生活运行输入和地图生成命令。
环境验证、导出和状态查询使用原有公开入口；独立行为分析由仓库工具读取事实。
命令是 `validate`、`run`、`resume`、`replay`、`status`、`export`，没有 `profile` 子命令：
统一静态 `Role` 编译是纯确定性计算，`worldmock validate` 按 `agent_id` 升序检查 `personas/*.toml` 中每份人物表的全部字段，
也检查各自编译出的 `Role` 不超过 `2000` 汉字（以及 `[physiology].constitution` 钟点禁令），见[人物](06-agent.md)；通过 `validate` 的人设表不会在 `run` 编译 `Role` 时被拒绝。
失败记录英文诊断，实际存在的输出目录才写失败状态；输入拒绝不能留下假的运行资产或成功回执。

## 原生模型与工具

主唤醒循环按 `has_assistant` 动态显隐的原生工具（隐藏模式 `11` 个，启用模式 `12` 个：边界退出工具 `start_main_activity`、`start_side_activity`、`search_world`、条件启用的 `ask_assistant`、`continue_activity`，四个控制工具 `report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan`，以及三个只读查询工具 `recall_task_summary`、`search_memory`、`lookup_targets`）、七层提示、全回合恒定工具与恒定思考（取消末轮工具收窄与截断关思考）、原生 `tool_calls` 无 `user` 纠偏（废除 `can_finish_idle` 纯文本空闲退出），搜索子会话 `LLM Search Session` 使用的四个内部严格工具（`search_goods`、`inspect_goods_offers`、`search_places`、`submit_search_results`），个人助手子会话 `AssistantSessionRunner` 使用的六个内部严格工具（`query_memories`、`query_footprints`、`search_goods`、`inspect_goods_offers`、`search_places`、`submit_assistant_reply`），以及按需内容过滤运行器 `ContentFilterRunner` 使用的唯一严格工具 `submit_content_filter` 均归[人物](06-agent.md)；主要开始、维持、检索、搜索与个人助手工具的参数与受理归[模拟引擎](04-simulation-engine.md)。
工具定义指纹在 `ModelIdentity.tool_schema_sha256s` 中按 `"action"`、`"search"`、`"content_filter"` 以及启用个人助手时的 `"assistant"` 分别冻结。

单次唤醒期间，人物沙盒 `AgentSandbox` 经由 `SandboxHandle`（`agents/protocol/engine_handle.py`，该模块同时定义个人助手只读协议 `AssistantContextHandle`）封装全部工具分发（含 `lookup_targets`、`compact_snapshot` 与 `finish_wakeup` 同步接口）：只读工具（`recall_task_summary`、`search_memory` 与零耗时按需目标检索 `lookup_targets`）直接在沙盒与只读引擎接口上求值并返回（`lookup_targets` 同步更新 `_loaded_target_keys` 与沙盒 `tool_layer`，不写事件、不推进时间、不消耗随机流）；控制工具与业务拒绝在沙盒世界副本上求值并返回含精细 `changes` 的消息推进 `AgentLoop` 下一回合；持续开始动作、开始组或 `continue_activity` 受理后将末尾 `assistant`（含 `boundary tool_calls`）及 `pending_boundary_calls` 写入 `DaySessionState` 并退出，受理 `search_world` 或 `ask_assistant` 则挂起保存 `SuspendedLoopState` 与 `DaySessionState`（已彻底废除 `can_finish_idle` 无工具调用退出）；步尾记忆写入点经 `FootprintStore.read_wakeup_events` 按同一 `wakeup_id` 全程（含搜索或个人助手挂起前片段）的已提交请求核对。全部请求模型分别由共享的 `REQUEST_MODELS`（`state/interaction/requests.py`）、`SEARCH_SESSION_MODELS`（`state/interaction/search_requests.py`）、`ASSISTANT_SESSION_MODELS`（`state/interaction/assistant_requests.py`）与 `CONTENT_FILTER_MODELS`（`state/interaction/content_filter_requests.py`）提供并由单元测试强核对一致。

模型服务也可以是开发工具在本机起的录音应答服务（`scripts/recorded_response_run.py`）。它从运行冻结的输入素材复原一份输入，把 `config.toml` 中全部 `[models.*]` 配置段的 `base_url` 与 `metadata_url` 改到 127.0.0.1，各凭据变量给占位值，真实密钥不进入子进程，并对主循环、`search_session`、`assistant_session` 与 `content_filter` 请求逐值核对；运行代码不为它留任何入口或开关。

## 安装与工程放行

使用仓库锁定 Python 与依赖，先核对已有库实际能力，再决定新增组件。
`python -m pytest tests` 是统一完整放行入口，不允许用 skip 或 xfail 满足验收。
验证保持模块边界、生产代码风格、当前文档链接、分支覆盖率及有效源码变异检查。
测试与覆盖率执行报告、安装回执和设计 HTML 放在 .work；当前测试只消费 tests 中的输入、期望和必要基线。
