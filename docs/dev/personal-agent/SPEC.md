# 数字人个人助手应用与多源上下文问答工程规格说明

> 上游提案：[PROPOSAL.md](PROPOSAL.md)
> 工程守则：[AGENTS.md](../../../AGENTS.md)
> 基线提交：`1b1d8b2b`
> 文档状态：冻结规格（供多轨道并行实施与验收合门使用）

---

## 1. 架构总览、核心不变量与冻结版本常数表

### 1.1 心智模型与端到端架构全貌

本规格严格执行 [PROPOSAL.md](PROPOSAL.md) 确立的心智模型：数字人手机上同时存在美团、淘宝等**公共搜索框**（`search_world`）与 ChatGPT、Claude 等**个人助手应用**（`ask_assistant`）。两者同样占用**副槽位**、消耗真实模拟时间并在 `app-usage.jsonl` 沉淀前台使用数字足迹，但职责边界截然不同：公共搜索框隔离私有记忆与余额、仅限原地停留检索商品与同城地点报价；个人助手应用支持原地停留与出行在途随时打开，按应用独立持久化跨唤醒、跨午夜的**个人助手会话历史**，并在隔离的**个人助手子会话**中通过只读工具按需调阅数字人的记忆、客观数字足迹与实时环境目录，经混合式**事实守卫**（`Fact Guard`）核验推荐对象编号并附带权威实时报价卡片后，无栈挂起恢复至数字人当前**日会话**继续决策。

```mermaid
flowchart LR
    subgraph EnvPkg["冻结环境包与运行配置"]
        Cat["catalog/app-catalog.jsonl (role = assistant)"]
        Cfg["config.toml (assistant / assistant_apps / agent_overrides)"]
    end

    Cat --> HasGate{"catalog.assistant_app_ids 非空?"}
    Cfg --> HasGate
    HasGate -->|"否：隐藏模式"| Hidden["主循环恒定 11 工具 · 原 22 条系统规则 · 禁止残留助手路由"]
    HasGate -->|"是：启用模式"| Enabled["主循环恒定 12 工具 (+ask_assistant) · 23 条系统规则 · 常驻 assistant_apps"]

    Enabled --> MainLoop["LifeAgent 主循环 (日会话连续前缀)"]
    MainLoop -->|"副槽位受理 ask_assistant (停留与在途均放行, 60~240s)"| Barrier["全局确定性时钟屏障 (RunHost.step)"]
    Barrier -->|"due_assistants -> asyncio.gather 并发"| SubRunner["AssistantSessionRunner (独立参谋模型档)"]

    subgraph ReadOnlyView["AssistantContextView 只读权限面 (零世界状态副作用)"]
        MemView["query_memories: 今天条目全文 + 日/月/年回顾 + 看法"]
        FootView["query_footprints: 订单账单 + 地点停留 + 应用内容时长 + 活动记录"]
        CatView["SearchCatalogView: 同城/目的地商品报价与可达地点"]
    end

    SubRunner --> MemView
    SubRunner --> FootView
    SubRunner --> CatView
    SubRunner -->|"submit_assistant_reply"| Guard["混合式 Fact Guard: 拦截虚构 ID 与十六进制串 + 投影实时报价卡片"]
    Guard -->|"complete_assistants 更新会话滑窗并释放副槽位"| MainLoop
```

### 1.2 刚性工程不变量

- **心智模型零漂移与零向后兼容**：完整实现 [PROPOSAL.md](PROPOSAL.md) 全部契约，不增设未声明特性，不留延后项；不保留旧版本号分支、兼容层、迁移脚本、双写逻辑或字段别名，过时单用途字段直接替换删除。
- **单向静态依赖守卫**：严格遵守 `tests/unit/engineering/test_import_graph.py` 边界：
  - `worldmock.simulation_engine` 禁止导入 `worldmock.agents` 或 `worldmock.runtime`；允许在模块顶层导入 `worldmock.recording_engine.projections.*` 与 `worldmock.recording_engine.export.export` 复用单一事实投影，严禁未登记的函数内局部导入。
  - `worldmock.agents` 禁止导入 `worldmock.simulation_engine` 或 `worldmock.runtime`，仅通过 `agents/protocol/engine_handle.py` 中的 `AssistantContextHandle` 抽象协议及 `state/` 冻结模型交互。
  - `worldmock.state` 归属 `FOUNDATION` 基础层，仅依赖标准库、`pydantic` 与 `FOUNDATION` 内模块，严禁形成循环导入。
- **同步门面与确定性并发**：`LifeEngine` 全部公开方法保持纯同步（新增 `due_assistants` 与 `complete_assistants`）；`RunHost` 使用 `asyncio.gather` 并发执行模型网络请求，在主线程按确定性顺序单事务提交状态与事件。
- **生产代码风格硬约束**：`src/worldmock` 与 `tools/analysis` 所有函数及方法（含私有函数）不超过 `50` 行、入参不超过 `5` 个（不计 `self` / `cls`）、单行不超过 `120` 字符、单文件不超过 `2000` 行；接口声明具备中文 Doxygen `@brief` 文档字符串，数据模型成员具备 `#:` 中文语义注释，所有异常分支先输出英文错误日志再抛出对应异常。

### 1.3 冻结版本常数总表

| # | 版本常数或字段 | 所属模块与位置 | 基线版本 | 升级版本 | 升版触发原因 |
| --- | --- | --- | --- | --- | --- |
| 1 | `RULES_VERSION` | `src/worldmock/exchange_engine/definitions/constants.py` | `7` | `8` | 新增 `ActivityKind.ASSISTANT`、`App.role = "assistant"`、在途副槽位并行与个人助手路由规则 |
| 2 | `CatalogManifest.format_version` | `src/worldmock/resource_engine/catalog/models.py` | `Literal[7]` | `Literal[8]` | `app-catalog.jsonl` 支持 `role = "assistant"` 角色准入与排他绑定校验 |
| 3 | `PersonaConfig.schema_version` | `src/worldmock/configuration/inputs/models.py` | `Literal[3]` | `Literal[3]` | 人物档案结构保持不变，零改动维持 `Literal[3]` |
| 4 | `RunConfig.schema_version` | `src/worldmock/configuration/inputs/models.py` | `Literal[4]` | `Literal[5]` | `[model_routing]` 扩展可选 `assistant`、`assistant_apps` 与人物级 `assistant` 覆盖 |
| 5 | `WORLD_SCHEMA_VERSION` | `src/worldmock/state/world/world.py` | `18` | `19` | `AgentState.assistant_threads` 跨日会话历史映射与 `SuspendedLoopState.kind` 泛化 |
| 6 | `RUN_MANIFEST_SCHEMA_VERSION` | `src/worldmock/state/identity.py` | `9` | `10` | `ModelIdentity` 按个人助手启用状态条件冻结 `"assistant"` 提示与工具指纹及激活档案 |
| 7 | `EXPORT_SCHEMA_VERSION` | `src/worldmock/recording_engine/export/export.py` | `10` | `11` | `activities.jsonl` 新增 `assistant` 活动快照、`app-usage.jsonl` 纳入个人助手前台区间 |
| 8 | `build_quality_report` `schema_version` | `src/worldmock/recording_engine/reports/quality.py` | `12` | `13` | `CALL_CLASSES` 与 `by_call_class` 新增 `assistant_session` 模型调用分类计量 |

---

## 2. 所属设计文档与用户手册修订清单（先改设计正文，再改代码）

遵循 `AGENTS.md`「接口和行为先改所属模块正文，再改实现」与「每条规则只维护一处」铁律，设计规则按模块单一归属划分如下：

```mermaid
flowchart TB
    R03["03-resource-engine.md: RULES_VERSION=8, format_version=8, App.role=assistant 与排他校验"]
    R02["02-exchange-engine.md: ActivityKind.ASSISTANT 代谢当量 1.0 与无心理缓解"]
    R08["08-configuration.md: config.toml v5, 三级助手模型路由与 assistant-duration 随机流"]
    R09["09-io-formats.md: WORLD v19, MANIFEST v10, AssistantThreadState 与严格工具模型"]
    R04["04-simulation-engine.md: ask_assistant 副槽位在途准入, AssistantContextView 与 Fact Guard 结算"]
    R06["06-agent.md: 11/12 动态工具面, AssistantSessionRunner, 今天条目与当时咨询归类"]
    R10["10-runtime.md: RunHost.step 到期个人助手屏障与运行身份指纹冻结"]
    R05["05-recording-engine.md: EXPORT v11, quality v13, app_use 投影, 显示写法与查看器轨迹"]
    R07["07-evaluation.md: 决策轮过滤排除 assistant_session 与 M9.restarted 目标键"]

    R03 --> R04
    R02 --> R04
    R08 --> R10
    R09 --> R04
    R09 --> R06
    R04 --> R10
    R06 --> R10
    R04 --> R05
    R05 --> R07
```

### 2.1 设计正文、导航与手册逐文件修订矩阵

`AGENTS.md`、`docs/manual/README.md` 与 `docs/manual/personas.md` 经核查不含受影响版本号或操作变化，保持零修改。在 `docs/design/*.md` 中提及本次新建源码路径（如 `` `src/worldmock/agents/assistant/` ``、`` `src/worldmock/state/interaction/assistant_requests.py` ``、`` `src/worldmock/simulation_engine/activities/assistant/` ``）时统一使用反引号行内代码包裹，保留全部既有 `<a name="..."></a>` 显式锚点与 `04-simulation-engine.md` 的 `## 出行、内容与搜索` 标题文字不变，确保 `scripts/documentation_gate.py` 与 `scripts/build_design_doc.py` 零断链通过。

| # | 文档路径 | 目标章节与显式锚点 | 唯一维护的规则内容或导航变更 |
| --- | --- | --- | --- |
| 1 | `README.md` | `## 目录结构`（`#readme-目录结构`）、`## 实验与数据`（`#readme-实验与数据`） | `agents/` 说明补充个人助手子会话；`[model_routing]` 简介补充按阶段、个人助手应用与人物维度的异构模型绑定 |
| 2 | `docs/INDEX.md` | `## 当前系统设计`（`#index-worldmock-文档入口`） | `04-simulation-engine.md` 补「个人助手」；`06-agent.md` 改为「原生工具动态显隐（11/12 个）、个人助手子会话」；`08-configuration.md` 改为「多维模型路由」；`09-io-formats.md` 补「个人助手会话历史」 |
| 3 | `docs/design/00-overview.md` | `#overview-解决方案`、`#overview-核心术语`、`#overview-设计决策`、`#overview-设计假设-若不成立需回到设计层`、`#overview-参考文献` | `app` 词条扩为内容 app、功能 app 与个人助手 app（`role = "assistant"`）；`动作` 词条补充动态启用的 `ask_assistant`；内核决策补充多源只读个人助手子会话与对话式 `Fact Guard` |
| 4 | `docs/design/01-architecture.md` | `#architecture-总体架构`、`#architecture-职责与交接`、`#architecture-状态归属与写入边界`、`#architecture-观察-行动与执行`、`#architecture-检查点-恢复与反事实分支`、`#architecture-现有代码与职责的对应关系`、`#architecture-实际生产依赖与状态归属`、`#architecture-工程验证` | 登记 `LifeEngine` 门面 `due_assistants` / `complete_assistants`、`AssistantContextHandle` 协议、`AgentState.assistant_threads` 归属、`WORLD_SCHEMA_VERSION = 19`、`quality.json` v13 与 `recorded_response_run.py` 覆盖 `assistant_session` |
| 5 | `docs/design/02-exchange-engine.md` | `## 资源与账户`、`## 身体共同结算`、`## 放松与社交需要` | `RULES_VERSION` 字面量去重并链接至 `03-resource-engine.md#resource-engine-环境目录文件`；代谢当量表新增 `个人助手（ActivityKind.ASSISTANT） = 1.0`；无内容缓解列表新增 `个人助手（ActivityKind.ASSISTANT）` |
| 6 | `docs/design/03-resource-engine.md` | `#resource-engine-环境目录文件`、`#resource-engine-注册校验与错误`、`#resource-engine-地点发现与候选呈现`、`#声明式回调`、`#resource-engine-验证边界` | 唯一维护 `RULES_VERSION = 8` 与 `format_version = 8`；定义 `App.role = Literal["content", "function", "assistant"]`、`Catalog.assistant_app_ids`、`APP_ROLE_BINDING_INVALID` 排他规则（禁带动作/出行方式，禁被地点/商品/内容/状态提醒/回调足迹池引用）与免静态内容绑定规则 |
| 7 | `docs/design/04-simulation-engine.md` | `## 世界与请求`、`## 动作、名称与并行`、`## 出行、内容与搜索`、新增 `<a name="simulation-engine-个人助手"></a>` `### 个人助手（ask_assistant 与 AssistantSessionRunner）`、`#simulation-engine-唤醒-日计划与个人事务`、`## 原子性与恢复` | 唯一维护 `ask_assistant` 副槽位在途并行与不阻断出发规则、名称解析与候选退回、在途导航退让与恢复、`assistant-duration` 抽取、跨日 `assistant_threads` 状态机、`due_assistants` / `AssistantContextView` 多源查询与在途目的地城市锚定、`complete_assistants` 混合式 `Fact Guard` 结算与挂起恢复 |
| 8 | `docs/design/05-recording-engine.md` | `## 权威事实与投影`、`## 事件与来源`、`## 数字足迹`、`## 显示写法与检查工具`、`## 冻结输入、检查点与分支`、`## 完整导出认证` | 唯一维护 `EXPORT_SCHEMA_VERSION = 11`、`quality.json` `schema_version = 13`、`purpose = "assistant_session"` 模型证据、`by_call_class` 新增 `assistant_session`、`APP_BOUND_ACTIONS` 投影 `app_use`、`咨询〈应用名〉：〈提问摘要〉` 写法与查看器 `assistant_session` 多轮轨迹 |
| 9 | `docs/design/06-agent.md` | `## 提示与工具`、`## 进度、待办与记忆`、`#agent-记忆的类别`、`#agent-日月年回顾`、`#agent-回合协议`、新增 `<a name="agent-assistant-session"></a>` `### 个人助手子会话（AssistantSessionRunner）与混合式 Fact Guard` | 唯一维护 `has_assistant` 恒定 11/12 工具显隐、`ASSISTANT_SYSTEM_RULE`、`callable_index.assistant_apps`、`details.assistant`、进度层带入本段已完成个人助手咨询、今天条目 `咨询〈应用名〉〈问题摘要〉：已获答` 与全文 `当时咨询`、记忆类别推导及个人助手子会话提示与六工具协议 |
| 10 | `docs/design/07-evaluation.md` | `#evaluation-报告项-reports`、`#evaluation-试点指标的输入`、`#evaluation-试点指标的共用口径`、`#evaluation-M1到M12` | 唯一维护行为指标 `_decision_model_requests` 排除 `assistant_session`、试点指标输入版本（清单 v10、导出 v11、质量 v13）与 `M9.restarted` 个人助手目标键 `["assistant", app_id, prompt]` |
| 11 | `docs/design/08-configuration.md` | `#configuration-运行配置`、`#configuration-模型配置`、`#configuration-模型客户端`、`#configuration-上下文核验`、`#configuration-随机键` | 唯一维护 `config.toml` `schema_version = 5`、`model_routing` 三级个人助手解析优先级、启用/隐藏双向准入交叉校验、`assistant_session` 不注入日会话缓存键、以及 `assistant-duration:{action_id}` 随机键 |
| 12 | `docs/design/09-io-formats.md` | `## 单一状态归属`、`## 世界、人物与活动`、`## 输入与模型身份`、`## 提示层的机器形状`、`## 事件与检查点` | 唯一维护 `WORLD_SCHEMA_VERSION = 19`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`AssistantThreadState` / `AssistantTurnRecord`、`SuspendedLoopState.kind`、`AgentWakeupInput.resume_result_payload`、`AssistantTaskSpec` / `AssistantSessionOutcome`、`assistant_requests.py` 严格模型与 `ModelIdentity` 条件指纹 |
| 13 | `docs/design/10-runtime.md` | `## 运行装配`、`## 时钟屏障与并发唤醒循环`、`## 运行与恢复`、`## 原生模型与工具` | 唯一维护 `RunHost.step` 同刻「到期搜索 → 到期个人助手 → 就绪人物唤醒 → 时钟推进」顺序、`setup.model_identity` 条件冻结 `"assistant"` 指纹及 `resume` / `replay` 会话历史恢复规则 |
| 14 | `docs/manual/resources.md` | `#resources-目录总览与版本铁律`、`#resources-编写-app-catalog-jsonl`、`#resources-编写-callbacks-jsonl`、`#resources-排错码速查` | 更新 `format_version: 8` / `rules_version: 8`，增补 `role = "assistant"` 写法示例（ChatGPT / Claude）、回调排他约束与手机前台时间线说明 |
| 15 | `docs/manual/runtime.md` | `#runtime-编写-config-toml`、`#runtime-检查工具交互` | 更新 `schema_version = 5`、无助手零配置与多助手 `[model_routing.assistant_apps]` 示例、`ask_assistant` 参数说明与运行查看器 `assistant_session` 筛选操作 |
| 16 | `docs/manual/rules.md` | 副槽位并行与活动规则小节 | 更新活动并行图与不可暂停说明，对比阐述 `ask_assistant`（支持停留与在途、跨次对话、多源上下文与核验卡片）与 `search_world` 的分工 |
| 17 | `docs/manual/evaluation.md` | 导出工件与质量报告核查小节 | 同步 `EXPORT_SCHEMA_VERSION = 11`、清单 v10、`quality.json` `schema_version = 13` 与 `by_call_class` 中 `assistant_session` 用量阅读口径 |

---

## 3. 资源目录准入、模型路由与无配置自动隐藏契约

### 3.1 应用目录 `App.role = "assistant"` 与 `APP_ROLE_BINDING_INVALID` 排他准入

- **`src/worldmock/resource_engine/catalog/models.py`**：
  - `CatalogManifest.format_version` 升级为 `Literal[8]`（与 `RULES_VERSION = 8` 同步）。
  - `App.role` 类型扩展为 `Literal["content", "function", "assistant"]`；保留 `actions: tuple[FunctionAction, ...] = ()`、`travel_method_ids: tuple[NonEmptyString, ...] = ()` 与 `memory_category: MemoryCategory | None = None`。
  - `@dataclass(frozen=True) class Catalog` 新增只读字段 `assistant_app_ids: tuple[str, ...]`，保存按 `app_id` ASCII 升序排列的全部 `role == "assistant"` 应用标识（无个人助手应用时为空元组 `()`）。
- **`src/worldmock/resource_engine/catalog/loader.py`**：
  - 在 `_catalog_view` 构造 `Catalog(...)` 时直接传入 `assistant_app_ids=tuple(a.app_id for a in rows["apps"] if a.role == "assistant")`（不放入会将值转为 `MappingProxyType` 的 `_indexes`）。
- **`src/worldmock/resource_engine/registration/admission.py`**（保持 `REGISTRATION_REASONS["APP_ROLE_BINDING_INVALID"]` 英文固定文案不变）：

| # | 校验位置 | 非法绑定情形 | 拒绝错误码与日志要求 |
| --- | --- | --- | --- |
| 1 | `_check_apps` | `app.role == "assistant"` 携带非空 `actions` / `travel_method_ids`，或在 JSONL 行中显式声明了空的 `"actions"` / `"travel_method_ids"` 字段（`{"actions", "travel_method_ids"} & app.model_fields_set`） | 记录 `_LOGGER.error` 并抛出 `RegistrationError("APP_ROLE_BINDING_INVALID")` |
| 2 | `_check_apps` | `app.role == "assistant"` 未被任何 `content-catalog.jsonl` 或 `merchant-catalog.jsonl` 引用 | **合法放行**：在 `APP_UNBOUND` 检查前 `if app.role == "assistant": continue` |
| 3 | `_check_apps` | `app.name` 与任一地点 `display_name` 冲突，或与其他应用 `app_id` / 归一名称重复，或未按 `app_id` 升序排列 | 与既有应用一致，分别抛 `APP_NAME_COLLIDES_LOCATION`、`ENVIRONMENT_ID_DUPLICATE`、`ENVIRONMENT_KIND_INVALID` |
| 4 | `_check_content_apps` | `Location.app_ids`、`Goods.app_ids`、`Content.app_ids` 或回调 `StateReminder.app_id` 引用了 `role == "assistant"` 的应用 | 因 `role != "content"` 记录错误日志并抛出 `RegistrationError("APP_ROLE_BINDING_INVALID")` |
| 5 | `_check_callbacks` | 回调规则 `FootprintStep.app_pool` 中任一 `app_id` 的 `apps[key].role == "assistant"` | 记录 `_LOGGER.error` 并抛出 `RegistrationError("APP_ROLE_BINDING_INVALID")` |
| 6 | 回调动作触发闭集 | `callbacks.jsonl` 的 `trigger.kind == "action"` 填写 `key = "assistant"` | 由动作触发键闭集拦截，抛出 `RegistrationError("ENVIRONMENT_KIND_INVALID")` |

### 3.2 三维个人助手模型路由与双向准入交叉校验

```mermaid
flowchart TD
    Start["加载 catalog 与 config.toml (schema_version = 5)"] --> HasApps{"catalog.assistant_app_ids 非空?"}
    HasApps -->|"为空 (隐藏模式)"| CheckOmit{"has_assistant_routing(model_routing) 为假?"}
    CheckOmit -->|"否 (残留 assistant / assistant_apps / agent_overrides.*.assistant)"| ErrDangling["抛出 RUN_CONFIG_INVALID: 禁止残留悬空个人助手路由"]
    CheckOmit -->|"是"| ValidHidden["准入通过: ModelIdentity 仅冻结 {action, search}"]

    HasApps -->|"非空 (启用模式)"| CheckKeys{"assistant_apps 键集 <= set(assistant_app_ids)?"}
    CheckKeys -->|"否 (含未知或非助手 app_id)"| ErrKey["抛出 RUN_CONFIG_INVALID: assistant_apps 含未知个人助手 app_id"]
    CheckKeys -->|"是"| CheckPairs{"每个 (agent_id, app_id) 三级解析非空且存在于 [models.*]?"}
    CheckPairs -->|"否"| ErrMissing["抛出 RUN_CONFIG_INVALID: 存在无法解析模型档的个人助手绑定"]
    CheckPairs -->|"是"| ValidEnabled["准入通过: 核验全部激活档案元数据并冻结 {action, search, assistant}"]
```

- **`src/worldmock/configuration/inputs/models.py`**（保持在 `FOUNDATION` 层，零外部包新增依赖）：
  - `MODEL_STAGES = ("action", "search", "plan_day", "digest")`（四项常驻必填阶段）。
  - `OVERRIDE_MODEL_STAGES = ("action", "search", "assistant", "plan_day", "digest")`。
  - `ModelStageOverride(InputModel)`：新增字段 `assistant: NonBlankText | None = None`；`validate_non_empty_override` 检查 `OVERRIDE_MODEL_STAGES` 至少一项非 `None`。
  - `ModelRoutingConfig(InputModel)`：保留必填 `action`、`search`、`plan_day`、`digest`，新增：
    - `assistant: NonBlankText | None = None`
    - `assistant_apps: dict[NonBlankText, NonBlankText] = Field(default_factory=dict)`
  - `RunConfig.schema_version` 升级为 `Literal[5]`。
  - 模块级纯函数（均满足 `<= 5` 参数、`<= 50` 行）：
    - `has_assistant_routing(routing: ModelRoutingConfig) -> bool`：当 `routing.assistant is not None`、`bool(routing.assistant_apps)` 或任意 `ovr.assistant is not None` 时返回 `True`。
    - `resolve_assistant_profile_id(routing: ModelRoutingConfig, app_id: str, agent_id: int) -> str | None`：严格按以下优先级返回首个非 `None` 模型档案名：
      - 人物级覆盖：`routing.agent_overrides.get(str(agent_id)).assistant`
      - 应用级覆盖：`routing.assistant_apps.get(app_id)`
      - 阶段默认：`routing.assistant`
    - `referenced_profile_ids(routing: ModelRoutingConfig) -> tuple[str, ...]`：按稳定顺序去重收集四项常驻阶段、非空 `routing.assistant`、按键排序的 `routing.assistant_apps` 值以及按人物编号升序遍历 `OVERRIDE_MODEL_STAGES` 的全部非空覆盖档案名。`RunConfig` 模型校验自动核对返回集合中每个档案名均存在于 `self.models`。
- **`src/worldmock/configuration/inputs/environment.py` 与 `validation.py`**：
  - 新增 `validate_assistant_routing(config: RunConfig, personas: tuple[PersonaConfig, ...], catalog: Catalog) -> None` 并在 `load_environment` 与 `validate_environment` 中统一调用：
    - 当 `not catalog.assistant_app_ids` 且 `has_assistant_routing(config.model_routing)` 为真时，记录错误日志并报 `EnvironmentInputError("config.toml", "RUN_CONFIG_INVALID", "model_routing must omit assistant settings when catalog has no assistant apps")`。
    - 当 `catalog.assistant_app_ids` 非空时：若 `set(routing.assistant_apps) - set(catalog.assistant_app_ids)` 非空，报 `RUN_CONFIG_INVALID` 指明未知个人助手 `app_id`；再对每位已加载人物与每个 `app_id in catalog.assistant_app_ids` 核验 `resolve_assistant_profile_id(routing, app_id, persona.agent_id) is not None`（`validate_environment` 在人物文件本身校验失败未产出人物列表时，仍对每个 `app_id` 核验 `app_id in routing.assistant_apps or routing.assistant is not None` 以一次报齐配置错误），不满足时报 `RUN_CONFIG_INVALID`。
- **`src/worldmock/configuration/model/model_registry.py`**：
  - 保持二维 `ModelStage = Literal["action", "search", "plan_day", "digest"]` 与 `resolve(self, stage: ModelStage, agent_id: int | None = None) -> ResolvedModelBinding` 签名不变。
  - 新增专用方法 `resolve_assistant(self, app_id: str, agent_id: int) -> ResolvedModelBinding`：调用 `resolve_assistant_profile_id(self._routing, app_id, agent_id)`，未命中或不在 `self._bindings` 时记录错误日志并抛 `IntegrityError`，命中时返回共享连接池的 `ResolvedModelBinding`。
- **`src/worldmock/state/identity.py` 与 `src/worldmock/runtime/framework/setup.py`**：
  - `RUN_MANIFEST_SCHEMA_VERSION = 10`。
  - `ModelIdentity.validate_model_identity` 由 `include_assistant = has_assistant_routing(routing)` 决定预期阶段集合：`include_assistant` 为假时 `prompt_sha256s` 与 `tool_schema_sha256s` 键集必须严格等于 `{"action", "search"}`；为真时必须严格等于 `{"action", "search", "assistant"}`。
  - `setup.model_identity(config: RunConfig, metadata: Mapping[str, ModelMetadata]) -> ModelIdentity` 保持双参数签名：由 `has_assistant = has_assistant_routing(config.model_routing)` 决定传给 `life_prompt_sha256(has_assistant)` 与 `life_tool_schema_sha256(has_assistant)` 的开关，并通过函数内局部导入 `from worldmock.agents.assistant.assistant_prompt import assistant_prompt_sha256, assistant_tool_schema_sha256`（精确登记 `('worldmock.runtime.framework.setup', 'model_identity', 'worldmock.agents.assistant.assistant_prompt')` 至 `test_import_graph.py` 的 `DELAYED_IMPORTS`）在 `has_assistant` 为真时写入 `"assistant"` 的提示与工具指纹。

### 3.3 动态显隐契约、提示层机器 Schema 与静态门禁精确文案

单次运行内 `has_assistant = bool(catalog.assistant_app_ids)` 由冻结目录唯一决定，整次运行恒定不变：

| # | 受控位置 | `has_assistant = False`（隐藏模式） | `has_assistant = True`（启用模式） |
| --- | --- | --- | --- |
| 1 | `PersonInputs` 与 `person_inputs`（`life_agent.py`） | `person_inputs(persona, *, has_assistant: bool = False)` 默认 `False`（保持 `vars(LifeAgent)` 单属性 `{"inputs"}`） | `runner.py` 在 `_prepare_new_run` 与 `_prepare_resume` 传入 `has_assistant=True` |
| 2 | 主循环原生工具集（`life_agent.py`） | `life_action_tool_names(False)` 排除 `ASSISTANT_TOOL`；恒定下发原有 `11` 个工具，`life_tool_schema_sha256(False)` 保持 `2be1732f...` 逐字节不变 | `life_action_tool_names(True)` 返回全量 `frozenset(REQUEST_MODELS)`；恒定下发 `12` 个工具（在 `search_world` 后加入 `ask_assistant`） |
| 3 | 主循环系统层与提示指纹（`life_prompt.py`） | `life_system_layer(False)` 原封不动返回 `22` 条 `LIFE_SYSTEM_LAYER`，`system_message(False)` 摘要保持 `f2ce4f2a...` 逐字节不变；`life_prompt_sha256(False)` 因绑定含新增可选字段的 `LAYER_SCHEMAS` 而同步刷新 | `life_system_layer(True)` 返回追加 `ASSISTANT_SYSTEM_RULE` 后的 `23` 条规则，`system_message(True)` 与 `life_prompt_sha256(True)` 绑定启用态系统层 |
| 4 | `工具层.callable_index`（`callable_index.py`） | 仅输出 `{"goods": [...], "prefer_apps": [...]}`，**完全省略** `"assistant_apps"` 键 | 输出 `{"goods": [...], "prefer_apps": [...], "assistant_apps": [{"app": app.name, "session": "未开启对话" \| "已聊 N 轮"}, ...]}` |
| 5 | `ModelIdentity` 指纹键集 | `{"action", "search"}` | `{"action", "search", "assistant"}` |

- **`src/worldmock/agents/prompt/prompt_schemas.py` 跨轨道机器 Schema 精确定义**：
  - `_CALLABLE_INDEX`：扩展可选键 `"assistant_apps"`（`optional=("assistant_apps",)`），其元素 Schema 为 `_object({"app": _TEXT, "session": {"type": "string", "pattern": r"^(未开启对话|已聊 [1-9][0-9]* 轮)$"}})`。
  - `_ASSISTANT` 与 `_RESULT_DETAILS`：新增完成态 `_ASSISTANT_ANSWERED = _object({"app": _TEXT, "thread_turn": {"type": "integer", "minimum": 1}, "new_chat": {"type": "boolean"}, "reply": _TEXT, "goods_rows": {"type": "array", "items": _SEARCH_ROW}, "place_rows": {"type": "array", "items": _PLACE_ROW}})` 与联合定义 `_ASSISTANT = {"oneOf": [_ASSISTANT_ANSWERED, _object({"app": _TEXT, "state": {"const": "没有答完"}})]}`，挂载至 `_RESULT_DETAILS` 可选键 `"assistant"`。
  - `PROGRESS_LAYER_SCHEMA`：`events` 中 `tool_call` 记录的 `tool` 枚举扩为 `[*START_TOOLS, SEARCH_TOOL, ASSISTANT_TOOL]`。

为确保无需豁免直接通过 `tests/unit/agent_protocol/test_tool_description_references.py`（禁止 `parent.field`、禁止 `_PROTOCOL_PHRASES` 与 `_RULE_PHRASES` 禁用词、禁止 `FORBIDDEN_OBSERVATION_KEYS`、禁止未放行的三字母以上拉丁词、强制单句句号结尾）与 `tests/unit/start_interfaces/test_system_layer_text.py`（禁止 `_RETIRED_MECHANISMS` 退场词），工具用途句、参数说明与系统规则定稿如下：

- **`TOOL_DESCRIPTIONS["ask_assistant"]`**（位于 `src/worldmock/agents/prompt/life_prompt.py`，紧随 `"search_world"` 之后）：
  - `"打开手机上的个人助手应用提问或继续追问。"`
- **`AskAssistantRequest` 字段说明**（位于 `src/worldmock/state/interaction/requests.py`，继承 `ToolRequestModel`）：
  - `app: str = Field(pattern=r"\S", description="要打开的个人助手应用完整名称。")`
  - `prompt: str = Field(pattern=r"\S", description="向个人助手提出的问题或继续追问的正文。")`
  - `new_chat: bool = Field(description="是否开启新对话，开启新话题写布尔真值，接着当前对话追问写布尔假值。")`
- **`ASSISTANT_SYSTEM_RULE`**（位于 `src/worldmock/agents/prompt/life_prompt.py`，仅在 `life_system_layer(has_assistant=True)` 时追加至 `rules` 末尾）：
  - `"想结合个人情况商量安排、复盘开销作息或请参谋挑商品和去处时，单独调用 ask_assistant，填 app、prompt 与 new_chat：app 照工具层 callable_index 里 assistant_apps 列出的个人助手应用完整名称写，prompt 写具体问题或追问，接着该应用当前对话追问时 new_chat 写 false，换新话题重开对话时写 true。ask_assistant 占槽位 2，在地点停留或出行在途都可调用且不阻断出发，与睡眠或槽位 2 已有活动互斥；发起后约需 1 到 4 分钟，本次唤醒先挂起等待，个人助手答完后自动收尾并带回自然语言解答及核验过的 goods_rows 与 place_rows 恢复到同一对话继续决策，各应用的对话历史跨唤醒与跨零点保留。ask_assistant 不会替你下单、出行或改计划，要买、要去或要改计划再按核验结果调用对应工具。"`

---

## 4. 副槽位个人助手活动、在途并行与跨日会话历史状态机

### 4.1 动作闭集、名称解析与副槽位在途并行规则

- **枚举与动作分类**：
  - `src/worldmock/state/world/kinds.py`：`ActivityKind.ASSISTANT = "assistant"`。
  - `src/worldmock/state/observation/labels.py`：`ACTION_LABELS["assistant"] = "咨询"`，`ACTIVITY_KIND_LABELS["assistant"] = "个人助手"`，`ACTIVITY_DOING_LABELS["assistant"] = "咨询"`；同时单源定义 `PROMPT_SUMMARY_LIMIT = 24` 与纯函数 `prompt_summary(text: str, limit: int = PROMPT_SUMMARY_LIMIT) -> str`（折叠连续空白为单空格、半角 `|` 替换为全角 `｜`，超 `limit` 个 Unicode 码点截断加 `…`，登记至 `test_single_source.py::OWNERS` 供 `entries.py` 与 `display_wording.py` 共享调用）。
  - `src/worldmock/state/interaction/actions.py`：`ASSISTANT_TOOL = "ask_assistant"`，`BOUNDARY_TOOLS = (*START_TOOLS, SEARCH_TOOL, ASSISTANT_TOOL, "continue_activity")`。
  - `src/worldmock/exchange_engine/conditions/activity_rules.py`：`ACTIVITY_ACTIONS = ("travel", "purchase", "sleep", "interact", "search", "assistant")`，`APP_BOUND_ACTIONS = ("interact", "search", "assistant")`，`activity_slot` 对 `"assistant"` 返回 `"second"`。
  - `src/worldmock/exchange_engine/definitions/body_constants.py`：`BodyConstants.activity_met` 新增 `"assistant": 1.0`。
- **`AskAssistantRequest` 本地校验与领域错误定位**（`src/worldmock/state/interaction/requests.py` 与 `src/worldmock/simulation_engine/actions/business_feedback.py`）：
  - `ASSISTANT_PROMPT_MAX_CHARS = 1000`；`@field_validator("prompt")` 校验 `len(prompt.strip()) <= ASSISTANT_PROMPT_MAX_CHARS`（超限记录错误日志并抛 `ValueError("assistant prompt exceeds 1000 characters")`）；无缺省值，严格满足 `deepseek_strict_schema`。
  - 纳入 `ActionRequest` 联合类型与 `REQUEST_MODELS[ASSISTANT_TOOL] = AskAssistantRequest`。
  - `business_feedback._affected_fields` 探测顺序扩为 `("task_name", "goals", "query", "app", "target")`，使 `ask_assistant` 触发领域拒绝（如 `ACTIVITY_CONCLUSION_REQUIRED`、`RESOURCE_CONFLICT`）时错误明细精确定位至 `("app",)`。
- **名称解析与错位调用防护**（`src/worldmock/simulation_engine/actions/name_resolution.py`）：
  - 新增 `ASSISTANT_APP_KIND = "assistant_app"`，并在 `name_book` 末尾将 `callable_index.get("assistant_apps", ())` 中未与可打开内容应用重名的应用登记为 `Target(row["app"], ASSISTANT_APP_KIND, None, (), False)`；若数字人误调 `start_side_activity(action="interact", target=["ChatGPT"])`，`_resolve_item` 返回 `ACTION_NOT_OFFERED`（提示改用 `ask_assistant`），在沙盒内零耗时纠错。
  - 新增 `resolve_assistant_app(catalog: Catalog, request: AskAssistantRequest) -> tuple[str | None, tuple[dict[str, str], ...], Refusal | None]`：
    - 若 `not catalog.assistant_app_ids`：返回定位在 `("app",)` 的 `ACTION_NOT_OFFERED` 拒绝。
    - 在已安装个人助手显示名列表中调用 `object_labels.resolve_name(request.app, assistant_names)`：唯一命中时返回 `(app_id, resolved_records, None)`（若所写文本与标准显示名不同则记录 `{"written": request.app, "as": matched_name}`）；多命中时返回 `NAME_AMBIGUOUS` 并附带各匹配应用的完整 `Candidate(ASSISTANT_TOOL, ...)`。
    - 未命中个人助手时检查是否匹配目录中 `role != "assistant"` 的应用：若命中已知内容或功能应用，返回定位在 `("app",)` 的 `ACTION_NOT_OFFERED` 并给出已安装个人助手候选；否则返回 `NAME_NOT_FOUND` 并给出近名或已安装个人助手候选。
- **槽位准入、在途联动与生命周期控制**：

| # | 交互场景 | 精确行为契约 | 代码归属 |
| --- | --- | --- | --- |
| 1 | **批次提交规则** | `ask_assistant` 必须作为单条世界动作独立提交；与只读查询、控制工具或开始活动混批时由 `validate_life_batch` 返回 `TOOL_CALL_REQUIRED` | `agents/life_agent.py` |
| 2 | **待收尾与副槽位互斥** | 存在 `pending_conclusions` 时报 `ACTIVITY_CONCLUSION_REQUIRED`；副槽位已被占用或正处于 `SLEEP` 时由 `admission.assistant_refusal` 报 `RESOURCE_CONFLICT` | `actions/admission.py`、`assistant_activity.py` |
| 3 | **原地停留与出行在途双放行** | 允许在 `stay`（主槽位空闲或在地点 `interact`）与 `transit`（主槽位 `travel` 在途）时启动；`ActivityState.location_id` 记 `agent.location_id`（满足持久化地点校验），不设 `present_location` 非空门槛 | `actions/admission.py`、`assistant_activity.py` |
| 4 | **不阻断出发** | `admission._keeps_here` 对 `ActivityKind.ASSISTANT` 返回 `False`；若等待个人助手回复期间因外卖送达等外部事件唤醒，数字人可直接调用 `start_main_activity(action="travel")` 带手机出发 | `actions/admission.py` |
| 5 | **在途导航应用前后台切换** | 在途启动 `ask_assistant` 时副槽位变为 `ACTIVE`，`settle_navigation` 自动关闭导航前台并写 `app_foreground`；在途完成（`complete_assistants`）或取消（`conclude_activity`）释放副槽位时调用 `settle_navigation`，按 `navigation-return:{travel_activity_id}:{assistant_activity_id}` 50% 概率恢复导航前台 | `navigation_foreground.py`、`assistant_activity.py` |
| 6 | **耗时抽取与时钟推进拦截** | 由随机流 `assistant-duration:{action_id}` 在 `60..240` 秒闭区间内 `randint` 抽取；`advance_activity_shared` 中 `ActivityKind.ASSISTANT` 与 `SEARCH` 同样不在 `advance` 内提前标 `COMPLETED`，留交 `complete_assistants` 结算 | `assistant_activity.py`、`lifecycle/activities.py` |
| 7 | **不可暂停、自动收尾判定与提前取消** | `pausable` 对 `ASSISTANT` 为 `False`（调 `pause_activity` 报 `ACTIVITY_PAUSE_UNAVAILABLE`）；`activity_control.finished_at` 将自动收尾终态判定扩为 `kind in {SEARCH, ASSISTANT} and status == COMPLETED`，`activity_validation._target_is_valid` 校验 `action == "assistant"`、`app_id in catalog.assistant_app_ids` 及会话与提问字段；中途外部唤醒时允许调 `conclude_activity` 取消，置 `status = CANCELLED`、`ended_at = concluded_at = now`、清空 `owner.suspended_loop = None`、不写 `answer`、不发起子会话模型调用 | `activity_control.py`、`activity_validation.py`、`actions/dispatcher.py` |

### 4.2 跨唤醒与跨日的个人助手会话历史状态机

为避免 `agent.py -> barrier.py -> world.py -> agent.py` 循环导入，新建 `FOUNDATION` 模块 `src/worldmock/state/decisions/assistant_thread.py`（并在 `barrier.py` 重导出）：

```mermaid
stateDiagram-v2
    state "无会话记录 (app_id 不在 assistant_threads)" as Unopened
    state "新开启空会话 (turn_count = 0, turns = ())" as ResetThread
    state "活跃多轮会话 (turn_count >= 1, 1 <= len(turns) <= 12)" as ActiveThread

    [*] --> Unopened
    Unopened --> ResetThread: "start_assistant (无论 new_chat 真假): 分配确定性 thread_id"
    ResetThread --> ActiveThread: "complete_assistants: 写入首轮 AssistantTurnRecord (turn_count = 1)"
    ResetThread --> ResetThread: "conclude_activity 提前取消: 保持 turn_count = 0, 不残留半截轮次"
    ActiveThread --> ActiveThread: "start_assistant(new_chat = false) -> complete_assistants: 追加新轮, 超 12 轮淘汰最旧轮"
    ActiveThread --> ActiveThread: "跨本地午夜 00:00 / 检查点 resume / 反事实分支: 原样保留会话历史"
    ActiveThread --> ResetThread: "start_assistant(new_chat = true): 分配新 thread_id, 重置 turn_count = 0 与 turns = ()"
```

| # | 模型或字段 | 精确类型与约束 | 语义说明 |
| --- | --- | --- | --- |
| 1 | `MAX_ASSISTANT_THREAD_TURNS` | `int = 12` | 单个个人助手应用活跃上下文保留的最大已完成问答轮数 |
| 2 | `AssistantTurnRecord.turn_index` | `int = Field(ge=1)` | 当前会话内单调递增轮次号（从 1 开始） |
| 3 | `AssistantTurnRecord.asked_at` | `int = Field(ge=0)` | 数字人发起本次提问的世界时钟（UTC 纪元秒） |
| 4 | `AssistantTurnRecord.answered_at` | `int = Field(ge=0)` | 个人助手完成回复的世界时钟（校验 `answered_at >= asked_at`） |
| 5 | `AssistantTurnRecord.prompt` | `str = Field(min_length=1)` | 数字人提问原文（非空白且去首尾空白后 `<= 1000` 字） |
| 6 | `AssistantTurnRecord.reply` | `str = Field(min_length=1)` | 个人助手解答正文（非空白、去首尾空白后 `<= 2000` 字且不含八位以上十六进制串） |
| 7 | `AssistantTurnRecord.referenced_goods_ids` | `tuple[str, ...] = ()` | 本轮经事实守卫核验的商品标识元组（至多 10 项且互不重复） |
| 8 | `AssistantTurnRecord.referenced_place_ids` | `tuple[str, ...] = ()` | 本轮经事实守卫核验的地点标识元组（至多 10 项且互不重复） |
| 9 | `AssistantThreadState.app_id` | `str = Field(min_length=1, pattern=r"\S")` | 所属个人助手应用 `app_id` |
| 10 | `AssistantThreadState.thread_id` | `str = Field(min_length=1, pattern=r"\S")` | 确定性非十六进制会话标识 `f"assistant-thread:{agent_id}:{app_id}:{now}:{seq}"` |
| 11 | `AssistantThreadState.created_at` | `int = Field(ge=0)` | 当前会话创建或最近一次 `new_chat = True` 重置时刻 |
| 12 | `AssistantThreadState.updated_at` | `int = Field(ge=0)` | 最近一次变更时刻（校验 `updated_at >= created_at`） |
| 13 | `AssistantThreadState.turn_count` | `int = Field(default=0, ge=0)` | 当前会话累计已完成总轮数（超出 12 轮滑窗淘汰旧轮后仍单调递增） |
| 14 | `AssistantThreadState.turns` | `tuple[AssistantTurnRecord, ...] = ()` | 最近至多 12 轮已完成问答记录（校验 `turn_index` 严格连续、末项等于 `turn_count`、`len(turns) == min(turn_count, 12)`） |
| 15 | `AgentState.assistant_threads` | `dict[str, AssistantThreadState] = Field(default_factory=dict)` | 按 `app_id` 索引的持久化会话历史映射；`EngineContext._validate_world_keys` 核验全部键均属于 `catalog.assistant_app_ids` 且 `thread.app_id == key` |

### 4.3 泛化无栈挂起恢复状态契约

- **`SuspendedLoopState`（`src/worldmock/state/decisions/suspended.py`）**：
  - 新增必填判别字段 `kind: Literal["search", "assistant"]`，其余字段保持不变。
  - `AgentSandbox._dispatch_result` 对 `tool_name in (SEARCH_TOOL, ASSISTANT_TOOL)` 置 `suspended = True, terminal_exit = True`；`AgentSandbox._apply_suspend` 核验 `act.kind == (ActivityKind.SEARCH if suspended.kind == "search" else ActivityKind.ASSISTANT)` 且 `act.status == ActivityStatus.ACTIVE`。
- **`AgentWakeupInput`（`src/worldmock/state/decisions/barrier.py`）**：
  - `mode` 扩展为 `Literal["regular", "resume_search", "resume_assistant"]`。
  - 删除单用途旧字段 `search_result_payload`，直接替换为通用字段 `resume_result_payload: dict[str, Any] | None = None`。
  - `validate_resume_state` 核验：当 `mode == "resume_search"` 时要求 `suspended_loop is not None and suspended_loop.kind == "search"`；当 `mode == "resume_assistant"` 时要求 `suspended_loop is not None and suspended_loop.kind == "assistant"`；当 `mode == "regular"` 时要求 `resume_result_payload is None`。
- **挂起恢复与穿插外部常规唤醒的配对保护（`LifeAgent`、`AgentSandbox` 与 `BarrierMerger`）**：
  - `_WakeupRunner` 对 `wakeup.mode in ("resume_search", "resume_assistant")` 对称恢复 `turn_used + 1`、`_initial_action_seq`、已累积动作/记忆/拒信计数，并追加 `tool_message(suspended.pending_tool_call_id, wakeup.resume_result_payload or {}, render_layer_json)`。
  - 将 `_has_active_search` 泛化为 `_has_active_suspension(state: WorldState, agent_id: int) -> bool`（检查 `act.kind in {ActivityKind.SEARCH, ActivityKind.ASSISTANT} and act.status == ActivityStatus.ACTIVE`）。
  - 若挂起等待期间因外卖送达或到站触发了提前 `regular` 唤醒并提交了新边界调用（此时原 `suspended_loop.pending_tool_call_id` 已被该次 `regular` 唤醒的 `_boundary_tool_messages` 消费配对，不在最新 `day_session.pending_boundary_calls` 中），`AgentSandbox.finish_wakeup` 与 `BarrierMerger._finish_committed_agent` 同步清空旧 `suspended_loop = None`；待个人助手活动到达 `planned_end_at` 完成结算后，人物以 `planned_end` 常规差量唤醒，个人助手完整回复与核验卡片经进度层带入记录无损送达，严守 `DaySessionState` 的 `tool_call_id` 严格配对不变量。

---

## 5. 个人助手子会话、多源只读上下文视图与混合式事实守卫（Fact Guard）

### 5.1 跨模块协议句柄与边界传输模型

- **`AssistantContextHandle`（`src/worldmock/agents/protocol/engine_handle.py`）**：
  - 定义 6 个纯只读协议方法（每个方法仅接收 `self` 与单个严格请求模型 `request: BaseModel`，返回 `dict[str, Any]`）：`query_memories`、`query_footprints`、`search_goods`、`inspect_goods_offers`、`search_places`、`validate_submission`；并在 `tests/unit/agents/test_life_agent_shape.py` 校验 `AssistantContextHandle` 与 `AssistantContextView` 方法签名一致。
- **屏障传输模型（`src/worldmock/state/decisions/barrier.py` 与 `src/worldmock/state/model/exchange.py`）**：
  - `ASSISTANT_SESSION_PURPOSE = "assistant_session"`（位于 `state/model/exchange.py`）。
  - `AssistantTaskSpec(StateModel)`：
    - 内部调度与锚定字段（不直接拼入提示词根对象）：`action_id: str`、`agent_id: int`、`activity_id: str`、`origin_wakeup_id: str`、`app_id: str`、`thread_id: str`、`anchor_location_id: str`、`in_transit: bool`。
    - 面向子会话首条用户消息的公开字段：`app_name: str`、`thread_turn: int`、`new_chat: bool`、`turn_budget: int`、`prior_turns: tuple[dict[str, Any], ...] = ()`、`persona_summary: str`、`environment_snapshot: dict[str, Any]`、`todo_snapshot: dict[str, Any]`、`open_apps: tuple[str, ...] = ()`、`category_overview: dict[str, int] = Field(default_factory=dict)`、`prompt: str`。
  - `AssistantSessionOutcome(StateModel)`：`action_id: str`、`agent_id: int`、`activity_id: str`、`reply: str`、`referenced_goods_ids: tuple[str, ...] = ()`、`referenced_place_ids: tuple[str, ...] = ()`、`evidence_drafts: tuple[EventDraft, ...] = ()`。
  - `AssistantCommitReceipt(StateModel)`：`completed_count: int = Field(ge=0)`、`activity_ids: tuple[str, ...] = ()`、`event_seq_last: int = Field(ge=0)`。

### 5.2 首条用户消息轻量处境快照（约 1.5k–2.5k 字）

`assistant_user_message(task: AssistantTaskSpec)`（位于 `src/worldmock/agents/assistant/assistant_prompt.py`）组装单对象 JSON 并经 `render_layer_json(payload)` 序列化（自动执行 `narration.FORBIDDEN_OBSERVATION_KEYS` 黑名单检查，严禁出现 `app_id`、`goods_id`、`location_id`、`activities`、`balance_fen`、`persona_views` 等禁键）：

| # | 顶层键名 | 值类型与精确结构 | 数据来源与脱敏规则 |
| --- | --- | --- | --- |
| 1 | `app_name` | `str` | 当前打开的个人助手显示名（如 `"ChatGPT"`、`"Claude"`） |
| 2 | `thread_turn` | `int` | 当前对话轮次序号（`>= 1`） |
| 3 | `new_chat` | `bool` | 本次提问是否开启了全新会话 |
| 4 | `turn_budget` | `int` | 子会话最大可用模型回合数（取所绑定模型档 `max_react_turns`） |
| 5 | `prior_turns` | `list[dict]` | `new_chat = False` 时按序携带滑窗内各轮 `{"turn": int, "asked_at": ISO, "prompt": str, "reply": str, "referenced_goods": list[str], "referenced_places": list[str]}`（商品与地点均转为显示名，不含内部 ID）；首轮或 `new_chat = True` 为 `[]` |
| 6 | `persona` | `str` | `render_card(persona_card(persona))` 生成的人设摘要文本（身份、作息习惯、饮食与内容口味、已知人际关系） |
| 7 | `environment` | `dict` | 含 `observed_at`（ISO）、`local_date`（`YYYY-MM-DD`）、`weather`（中文天气标签）、`position`（停留时 `{"mode": "stay", "place": display_name}`；在途时 `{"mode": "transit", "origin": str, "destination": str, "method": str, "eta": ISO, "remaining": str}`）、`duty`、`tomorrow`、`body`（四项体感分级文字，严禁数值）与 `balance`（`money_phrase` 可读元字符串，如 `"128.5元"`） |
| 8 | `todo` | `dict` | 含 `ongoing_activities`（当前其他进行中活动的名称与 `objective_progress`）、`paused_activities`、`day_plan`（当日可见目标列表）、`errands`（未完结个人事务公开行）与 `in_transit_orders`（公开在途订单摘要，剥离 `order_id`） |
| 9 | `open_apps` | `list[str]` | 目录中全部可下单应用显示名列表 |
| 10 | `category_overview` | `dict[str, int]` | 各商品品类中文名到商品总数的映射 |
| 11 | `prompt` | `str` | 数字人本次发来的提问或追问原文 |

### 5.3 子会话六个严格内部工具与单源复用契约

新建 `FOUNDATION` 模块 `src/worldmock/state/interaction/assistant_requests.py`。为确保 `tests/unit/engineering/test_single_source.py` 零克隆告警：
- 在 `requests.py` 导出 `MEMORY_TIME_PATTERN`、`validate_memory_keyword(keyword: str | None) -> str | None` 与 `contains_hex_identity(text: str) -> bool`；
- 在 `search_requests.py` 将 `_validate_limit`、`_validate_offset`、`_validate_distinct_ids` 重命名导出为 `validate_page_limit`、`validate_page_offset`、`validate_distinct_ids`，并直接将 `SearchGoodsRequest`、`InspectGoodsOffersRequest`、`SearchPlacesRequest` 导入 `assistant_requests.py` 复用；所有跨模型复用的 `@field_validator` 函数体均保持单语句委托（`return validate_...(value)`，脱离 docstring 后 `len(body) == 1`）。

| # | 工具名 | 请求模型类 | 严格参数字段（全部必填无默认值，符合 `deepseek_strict_schema`） | 本地校验规则 |
| --- | --- | --- | --- | --- |
| 1 | `query_memories` | `QueryMemoriesRequest` | `category: Literal["饮食", "工作", "生活", "全部"]`、`time: str = Field(pattern=MEMORY_TIME_PATTERN)`、`keyword: str \| None`、`include_views: bool` | `keyword` 单行委托 `validate_memory_keyword`（非空白、`<= 40` 字、`<= 4` 词） |
| 2 | `query_footprints` | `QueryFootprintsRequest` | `domain: Literal["purchases", "stays", "app_usage", "activities"]`、`start_date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] \| None`、`end_date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] \| None`、`keyword: Annotated[str, Field(pattern=r"\S")] \| None`、`limit: int`、`offset: int` | `start_date` / `end_date` 经 `date.fromisoformat` 校验真实日历日且同时非空时 `start_date <= end_date`；`keyword` 去空白 `1..100` 字；`limit` 委托 `validate_page_limit`（`1..50`）；`offset` 委托 `validate_page_offset`（`>= 0`） |
| 3 | `search_goods` | `SearchGoodsRequest` | 直接复用 `state/interaction/search_requests.py::SearchGoodsRequest` | 与搜索子会话 100% 同源 |
| 4 | `inspect_goods_offers` | `InspectGoodsOffersRequest` | 直接复用 `state/interaction/search_requests.py::InspectGoodsOffersRequest` | 与搜索子会话 100% 同源（`1..20` 个去重商品编号） |
| 5 | `search_places` | `SearchPlacesRequest` | 直接复用 `state/interaction/search_requests.py::SearchPlacesRequest` | 与搜索子会话 100% 同源 |
| 6 | `submit_assistant_reply` | `SubmitAssistantReplyRequest` | `reply: str = Field(pattern=r"\S")`、`referenced_goods_ids: list[Annotated[str, Field(pattern=r"\S")]]`、`referenced_place_ids: list[Annotated[str, Field(pattern=r"\S")]]` | `reply` 去首尾空白 `1..2000` 字且 `not contains_hex_identity(reply)`；两个引用列表分别单行委托 `validate_distinct_ids(value, 0, 10, ...)`（`0..10` 项去重） |

`ASSISTANT_SESSION_MODELS` 按上述固定顺序映射全部六个工具，由 `agents/assistant/assistant_prompt.py` 构造严格工具 Schema 并计算 `assistant_prompt_sha256()` 与 `assistant_tool_schema_sha256()`。

### 5.4 多源上下文只读执行、在途目的地锚定与脱敏边界

- **`query_memories`（`AssistantContextView.query_memories`）**：
  - 直接调用 `observation/memory/search.py::search_memory(context, task.agent_id, SearchMemoryRequest(category=req.category, time=req.time, keyword=req.keyword), cutoff_seq=cutoff_seq, occurred_at=state.current_time)`，不受主循环每次唤醒三次检索上限限制；遇到 `BusinessRuleError`（如 `MEMORY_TIME_INVALID`、`MEMORY_KEYWORD_REQUIRED`）转为循环内工具错误字典回传模型纠偏。
  - 当 `req.include_views` 为 `True` 时，附加截止序号前本人已沉淀的公开 `views: {"relationships": [...], "preferences": [...]}`（仅含对象名、看法文本、更新日期与重要度，剥离内部条目 ID）。
- **`query_footprints`（`simulation_engine/activities/assistant/footprint_queries.py`）**：
  - 仅读取 `event_seq <= cutoff_seq` 的当前 `agent_id` 事件流，按场景时区可选过滤 `[start_date, end_date]` 与不区分大小写的 `keyword`，按发生时间倒序分页返回 `{"domain": ..., "total": int, "offset": int, "limit": int, "has_more": bool, "summary": {...}, "items": [...]}`：

| # | `domain` 取值 | 复用的记录引擎投影函数 | `summary` 区间汇总统计字段 | `items` 单行公开字段 | 强制剥离的敏感与内部字段 |
| --- | --- | --- | --- | --- | --- |
| 1 | `"purchases"` | `project_purchase_facts` | `total_orders`、`total_spent`（元字符串）、`by_channel`（渠道名→笔数与金额）、`by_store`（店名→笔数与金额）、`by_category` | `purchased_at`、`product`、`category`、`quantity`、`unit_price`、`delivery_fee`、`total_price`、`channel`、`store`、`fulfillment`、`received_at`、`quality` | `order_id`、`action_id`、`source_event_id`、`request_event_id`、`payment_app_id` |
| 2 | `"stays"` | `project_location_stays` | `total_stays`、`total_duration`、`by_location`（地点显示名→停留次数与累计时长） | `location`、`kind`、`entered_at`、`left_at`、`duration`、`ongoing` | `session_id`、`location_id`、`enter_source_event_id`、`leave_source_event_id`、`entry_kind` |
| 3 | `"app_usage"` | `project_app_usage` | `total_screen_seconds`、`total_screen_duration`、`by_app`（应用显示名→累计时长、使用段数与已消费内容标题列表） | `app`、`started_at`、`ended_at`、`duration`、`status`、`consumed_titles` | `activity_id`、`app_id`、`source_event_id`、`push_id`、`session_id`、`content_id` |
| 4 | `"activities"` | `reconstruct_activities` | `total_activities`、`by_kind`（中文活动类型→次数与累计时长） | `name`、`kind`、`place`、`started_at`、`ended_at`、`duration`、`status` | `activity_id`、`origin_action_id`、`origin_wakeup_id`、`origin_request_event_id`、`session_ids`、`source_event_ids`、进行中睡眠的 `oversleep_seconds` 暗骰与隐藏回调数值 |

- **在途目的地城市锚定（`SearchCatalogView` 扩展）**：
  - 当数字人处于出行在途（`present_location(state, agent_id) is None`）时，`build_assistant_task` 取当前进行中 `ActivityKind.TRAVEL` 的 `destination_id` 作为 `anchor_location_id`（停留时取 `agent.location_id`）。
  - `SearchCatalogView` 与 `project_goods_row(inputs, state, origin, goods_id, scoped_app_id)`（`origin` 支持传入 `agent_id: int` 或 `(agent_id, anchor_location_id)` 元组，保持 `5` 参数上限）统一以 `anchor_location_id` 确定同城门店范围与可达地点起点：
    - 线上商品（`goods.app_ids` 非空）在途可直接报价 `available = True, now = "可以下单"`；
    - 实体门店商品在途无法立即到店或按停留点叫外卖，`_unavailable_reason` 按目的地门店此刻是否营业明确返回 `"当前在途，抵达目的地后可到店或外卖下单"` 或 `"当前在途需抵达后下单，且目的地门店此刻未营业"`，并在 `inspect_goods_offers` 在途响应中附带 `buyable_in_transit: bool`。

### 5.5 `AssistantSessionRunner` 与混合式事实守卫（`Fact Guard`）

```mermaid
flowchart LR
    Turn["AssistantSessionRunner 单轮输出"] --> Batch{"批次校验: 全为只读查询 或 单条 submit_assistant_reply?"}
    Batch -->|"混批或空工具"| BatchErr["返回 TOOL_CALL_REQUIRED 协议反馈继续循环"]
    Batch -->|"只读工具组"| ExecRead["AssistantContextView 执行只读工具并返回 JSON"]
    ExecRead --> Turn
    Batch -->|"submit_assistant_reply"| Guard1{"循环内 Fact Guard: validate_submission"}
    Guard1 -->|"存在未知/越界 goods_id 或 place_id"| InLoopReject["返回 ASSISTANT_FACT_INVALID 错误消息要求重交"]
    InLoopReject --> Turn
    Guard1 -->|"通过 (纯问答允许空引用列表)"| Done["产出 AssistantSessionOutcome"]
    Done --> Guard2["complete_assistants 主线程复核白名单 + 按当刻 WorldState 投影权威 goods_rows 与 place_rows"]
```

- **`AssistantSessionRunner`（`src/worldmock/agents/assistant/assistant_session.py`）**：
  - 复用通用 `AgentLoop`：`call_kind = "assistant"`（生成 `"{action_id}:assistant:{turn:04d}:attempt:1"`）、`max_turns = task.turn_budget`、`allow_thinking = True`（遵循所路由模型档 `ModelProfileConfig.thinking` 配置）、`prompt_cache_key = None`、`purpose = ASSISTANT_SESSION_PURPOSE`（`"assistant_session"`）、`activity_id = task.activity_id`、`exhausted_message = "Assistant session turn budget exhausted"`。
  - 在 `agents/protocol/agent_loop.py` 提取共用 `SubSessionEvidenceCollector(action_id, activity_id, purpose)`，供 `SearchSessionRunner` 与 `AssistantSessionRunner` 共享，消除 AST 函数体克隆。
  - 回合预算耗尽仍未通过 `submit_assistant_reply` 核验时，直接抛出 `ProtocolError("Assistant session turn budget exhausted")`，将已产生的 `model_request` / `model_response` 证据草稿挂载至 `error.evidence_drafts` 供 `RunHost` 落库，严禁合成兜底回答。
- **双重事实守卫与完成态投影（`complete_assistants`）**：
  - 循环内 `AssistantContextView.validate_submission` 调用 `validate_fact_ids(catalog, None, req.referenced_goods_ids, req.referenced_place_ids, task.anchor_location_id)`：存在未知或越界编号时记录错误日志并返回 `{"valid": False, "error_code": "ASSISTANT_FACT_INVALID", "invalid_goods_ids": [...], "invalid_place_ids": [...], "message": ...}` 让模型在剩余回合修正。
  - 主线程 `complete_assistants` 二次执行 `validate_fact_ids` 与 `not contains_hex_identity(outcome.reply)` 复核（越权或伪造直接抛 `ProtocolError`），随后以完成当刻最新 `WorldState`（若同一秒出行恰好到站则已更新为抵达状态）调用 `project_goods_row` 与 `project_place_row` 生成权威核验卡片，写入 `activity.data["answer"] = {"reply": outcome.reply, "goods_rows": goods_rows, "place_rows": place_rows}`，追加 `AssistantTurnRecord` 至 `agent.assistant_threads[app_id]`（超 12 轮淘汰最旧轮），并立即置 `status = COMPLETED, ended_at = now, concluded_at = now` 释放副槽位。

---

## 6. 运行宿主屏障、数字足迹、今天条目归并、评估与运行查看器契约

### 6.1 `LifeEngine` 同步门面与 `RunHost.step` 屏障步序

- **`LifeEngine` 新增两个同步门面入口**（同步登记至 `test_engine_facade_boundary.py::_SYNC_FACADE_METHODS` 与 `tests/fixtures/layering-public-api.json`）：
  - `due_assistants(self) -> tuple[tuple[AssistantTaskSpec, AssistantContextView], ...]`
  - `complete_assistants(self, outcomes: Sequence[AssistantSessionOutcome]) -> AssistantCommitReceipt`
- **`BarrierMerger._require_barrier_window` 与 `TimeAdvanceCoordinator._require_ready_to_advance`**：
  - 同时检查 `due_search_activities(state)` 与 `due_assistant_activities(state)`；任一非空时拒绝进入人物决策屏障或推进世界时钟（分别抛 `"Due searches must complete before decision barrier"` / `"Due assistants must complete before decision barrier"` 与 `"World time cannot advance while a due assistant is pending"`）。
- **`RunHost.step` 确定性调度顺序**：

```mermaid
flowchart TD
    StepStart["RunHost.step 开始"] --> DueSearch{"engine.due_searches() 非空?"}
    DueSearch -->|"是"| SearchBar["_search_barrier: asyncio.gather 并发 SearchSessionRunner -> complete_searches"]
    DueSearch -->|"否"| DueAssist{"engine.due_assistants() 非空?"}
    SearchBar --> DueAssist
    DueAssist -->|"是"| AssistBar["_assistant_barrier: 按 (app_id, agent_id) 解析模型档 -> asyncio.gather 并发 AssistantSessionRunner -> complete_assistants"]
    DueAssist -->|"否"| ReadyCheck{"scheduling_state().ready_agent_ids 非空?"}
    AssistBar --> ReadyCheck
    ReadyCheck -->|"是"| DecBar["_decision_barrier: prepare_barrier -> asyncio.gather 并发 LifeAgent -> commit_barrier -> 落盘记忆"]
    ReadyCheck -->|"否"| AdvCheck{"无就绪人物 且 无到期搜索 且 无到期个人助手 且 next_event_at 非空?"}
    DecBar --> AdvCheck
    AdvCheck -->|"是"| Adv["_advance(next_event_at) (跨零点重置 day_session, 保留 assistant_threads)"]
    AdvCheck -->|"否"| Ckpt["step_count += 1 并写入共同检查点 _checkpoint()"]
    Adv --> Ckpt
```

### 6.2 全链路足迹、恢复载荷、今天条目归并与查看器契约

| # | 归属层与工件 | 精确记录格式与下游消费规则 |
| --- | --- | --- |
| 1 | **模型调用证据（`events.jsonl`）** | `AssistantSessionRunner` 每次调用生成 `model_request` / `model_response`，信封绑定 `agent_id`、`wakeup_id = origin_wakeup_id`、`action_id`、`activity_id = assistant_activity_id`，`data.purpose = "assistant_session"`，`data.call_id = "{action_id}:assistant:{turn:04d}:attempt:1"`；异常中断时经 `RunHost._gather_barrier` 调 `record_failed_evidence` 保全现场证据 |
| 2 | **活动终态快照（`activities.jsonl`）** | `EXPORT_SCHEMA_VERSION = 11`；`activity_type = "assistant"`，`data` 含 `{"action": "assistant", "app_id": str, "thread_id": str, "thread_turn": int, "new_chat": bool, "prompt": str, "accepted_event_id": str}`，正常完成时附加 `"answer": {"reply": str, "goods_rows": [...], "place_rows": [...]}`，提前取消或实验截止截断时不含 `"answer"` |
| 3 | **手机应用足迹（`app-usage.jsonl`）** | 因 `"assistant"` 纳入 `APP_BOUND_ACTIONS` 且起始即绑定真实 `app_id`（如 `"chatgpt"`、`"claude"`），`project_app_usage` 自动将 `activity_progress` 正秒结算段投影为标准 `fact_kind = "app_use"` 记录，`invariants.py` 自动校验与导航、下单、支付前台区间零重叠 |
| 4 | **日会话恢复与进度层** | 同日恢复时 `mode = "resume_assistant"`，`resume_result_payload` 结构为 `{"ok": True, "result": public_result(...), "assistant": assistant_details(...), "boundary": ..., "changes": ...}`；`assistant_details` 完成态为 `{"app": app_name, "thread_turn": int, "new_chat": bool, "reply": str, "goods_rows": [...], "place_rows": [...]}`，未答完态为 `{"app": app_name, "state": "没有答完"}`；本段停留或路程内已完成的个人助手咨询保留在 `进度层.events` 带入记录中，切换会话后移出 |
| 5 | **今天条目、记忆检索与日回顾** | 与 `search_world` 共用 `(wakeup_id, local_date)` 归并窗口；完成行（`line.kind = "assistant"`）核验短句复用 `labels.prompt_summary` 输出 `咨询〈应用名〉〈问题摘要〉：已获答`（非同刻前缀带 `HH:MM `），被拒动作对象为 `咨询〈app 原文〉`；`entry_full` 键序扩展为 `("核验", "当时查到", "当时咨询", "自述")`，其中 `当时咨询` 存 `[f"{clock} 问{app_name}：{excerpt_60}", f"答：{reply_excerpt_120}", *card_lines]`；`observation/memory/search.py` 关键词匹配纳入 `当时咨询`；`memory_digest.py` 在 `has_assistant` 为真时在日回顾模板说明 `「当时咨询」` 语义；记忆类别优先取 `App.memory_category` 显式覆盖，未声明时复用食品/工作日班次/生活确定性推导 |
| 6 | **质量报告与行为分析** | `quality.py` `schema_version = 13`，`CALL_CLASSES` 扩为 `("fresh_decision_turn", "turn_with_history", "truncation_retry", "search_session", "assistant_session", "consolidation", "reflection", "plan_day", "memory_digest")`；`metrics.py::_decision_model_requests` 保持排除所有 `purpose` 非空调用；`memory_pilot.py::_target` 新增 `["assistant", app_id, prompt]` |
| 7 | **统一显示写法与运行查看器** | `display_wording.py` 直接复用 `state/observation/labels.py` 的 `PROMPT_SUMMARY_LIMIT = 24` 与 `prompt_summary`，`tools/run-viewer-wording.js` 按相同算法同步实现（折叠连续空白为单空格、`|` 替换为全角 `｜`，超 24 个 Unicode 码点截断加 `…`），统一输出 `咨询〈应用名〉：〈提问摘要〉`；`run-viewer.html`、`run-viewer-context.js` 与 `run-viewer-context-view.js` 新增 `ask_assistant: '咨询个人助手'`、`assistant_session: '个人助手子会话'` 筛选与按 `activity_id` 隔离的内部多轮工具检索轨迹卡片；`scripts/recorded_response_run.py::_purpose` 纳入 `"assistant_session"` |

---

## 7. 并行实施轨道与完整文件变更清单（互不重叠）

全仓待修改与待新建文件按目录前缀作严格数学划分，切分为 **六个两两完全不相交（Pairwise-Disjoint）的实施轨道**，确保多智能体并行修改时零文件冲突：

```mermaid
flowchart LR
    subgraph Wave1["基础契约波次 (可并行启动)"]
        T1["Track Docs (README.md, docs/**)"]
        T2["Track Foundation-Resource-Config-State (exchange_engine, resource_engine, configuration, state)"]
    end

    subgraph Wave2["核心实现波次 (依赖 T2 模型契约就绪, 三轨并行)"]
        T3["Track Simulation-Engine (simulation_engine/**)"]
        T4["Track Agents-Runtime (agents/**, runtime/**)"]
        T5["Track Recording-Tools-Scripts (recording_engine/**, tools/**, scripts/**)"]
    end

    subgraph Wave3["集成合拢与基线重冻波次"]
        T6["Track Tests-Fixtures (tests/** 全量夹具、单测/集测/系测、变异锚点与双候选基线重冻)"]
    end

    T2 --> T3
    T2 --> T4
    T2 --> T5
    T1 --> T6
    T3 --> T6
    T4 --> T6
    T5 --> T6
```

### 7.1 `Track Docs`（管辖范围：`README.md`、`docs/INDEX.md`、`docs/design/**`、`docs/manual/**`）

- **修改文件（共 17 个，新建 0 个）**：
  - `README.md`
  - `docs/INDEX.md`
  - `docs/design/00-overview.md`
  - `docs/design/01-architecture.md`
  - `docs/design/02-exchange-engine.md`
  - `docs/design/03-resource-engine.md`
  - `docs/design/04-simulation-engine.md`
  - `docs/design/05-recording-engine.md`
  - `docs/design/06-agent.md`
  - `docs/design/07-evaluation.md`
  - `docs/design/08-configuration.md`
  - `docs/design/09-io-formats.md`
  - `docs/design/10-runtime.md`
  - `docs/manual/resources.md`
  - `docs/manual/runtime.md`
  - `docs/manual/rules.md`
  - `docs/manual/evaluation.md`

### 7.2 `Track Foundation-Resource-Config-State`（管辖范围：`src/worldmock/{exchange_engine,resource_engine,configuration,state}/**`）

- **修改文件（共 21 个）**：
  - `src/worldmock/exchange_engine/definitions/constants.py`
  - `src/worldmock/exchange_engine/definitions/body_constants.py`
  - `src/worldmock/exchange_engine/conditions/activity_rules.py`
  - `src/worldmock/resource_engine/catalog/models.py`
  - `src/worldmock/resource_engine/catalog/loader.py`
  - `src/worldmock/resource_engine/registration/admission.py`
  - `src/worldmock/configuration/inputs/models.py`
  - `src/worldmock/configuration/inputs/environment.py`
  - `src/worldmock/configuration/inputs/validation.py`
  - `src/worldmock/configuration/model/model_registry.py`
  - `src/worldmock/state/identity.py`
  - `src/worldmock/state/world/kinds.py`
  - `src/worldmock/state/observation/labels.py`
  - `src/worldmock/state/world/agent.py`
  - `src/worldmock/state/world/world.py`
  - `src/worldmock/state/decisions/suspended.py`
  - `src/worldmock/state/decisions/barrier.py`
  - `src/worldmock/state/interaction/actions.py`
  - `src/worldmock/state/interaction/requests.py`
  - `src/worldmock/state/interaction/search_requests.py`
  - `src/worldmock/state/model/exchange.py`
- **新建文件（共 2 个）**：
  - `src/worldmock/state/decisions/assistant_thread.py`
  - `src/worldmock/state/interaction/assistant_requests.py`

### 7.3 `Track Simulation-Engine`（管辖范围：`src/worldmock/simulation_engine/**`）

- **修改文件（共 23 个）**：
  - `src/worldmock/simulation_engine/engine.py`
  - `src/worldmock/simulation_engine/decisions/merger.py`
  - `src/worldmock/simulation_engine/decisions/sandbox.py`
  - `src/worldmock/simulation_engine/actions/admission.py`
  - `src/worldmock/simulation_engine/actions/business_feedback.py`
  - `src/worldmock/simulation_engine/actions/name_resolution.py`
  - `src/worldmock/simulation_engine/actions/dispatcher.py`
  - `src/worldmock/simulation_engine/activities/search/search_activity.py`
  - `src/worldmock/simulation_engine/activities/search/search_catalog.py`
  - `src/worldmock/simulation_engine/activities/lifecycle/activities.py`
  - `src/worldmock/simulation_engine/activities/lifecycle/activity_control.py`
  - `src/worldmock/simulation_engine/activities/lifecycle/activity_validation.py`
  - `src/worldmock/simulation_engine/scheduling/clock/time_advance.py`
  - `src/worldmock/simulation_engine/world/context.py`
  - `src/worldmock/simulation_engine/observation/targets/callable_index.py`
  - `src/worldmock/simulation_engine/observation/targets/tool_layer.py`
  - `src/worldmock/simulation_engine/observation/layers/search_projection.py`
  - `src/worldmock/simulation_engine/observation/layers/result_projection.py`
  - `src/worldmock/simulation_engine/observation/layers/progress_layer.py`
  - `src/worldmock/simulation_engine/observation/memory/entries.py`
  - `src/worldmock/simulation_engine/observation/memory/search.py`
  - `src/worldmock/simulation_engine/observation/memory/categories.py`
  - `src/worldmock/simulation_engine/evidence/memory_digest.py`
- **新建文件（共 5 个）**：
  - `src/worldmock/simulation_engine/activities/assistant/__init__.py`
  - `src/worldmock/simulation_engine/activities/assistant/assistant_activity.py`
  - `src/worldmock/simulation_engine/activities/assistant/assistant_context.py`
  - `src/worldmock/simulation_engine/activities/assistant/footprint_queries.py`
  - `src/worldmock/simulation_engine/observation/layers/assistant_projection.py`

### 7.4 `Track Agents-Runtime`（管辖范围：`src/worldmock/agents/**`、`src/worldmock/runtime/**`）

- **修改文件（共 9 个）**：
  - `src/worldmock/agents/protocol/engine_handle.py`
  - `src/worldmock/agents/protocol/agent_loop.py`
  - `src/worldmock/agents/search/search_session.py`
  - `src/worldmock/agents/prompt/life_prompt.py`
  - `src/worldmock/agents/prompt/prompt_schemas.py`
  - `src/worldmock/agents/life_agent.py`
  - `src/worldmock/runtime/framework/setup.py`
  - `src/worldmock/runtime/lifecycle/run_host.py`
  - `src/worldmock/runtime/lifecycle/runner.py`
- **新建文件（共 3 个）**：
  - `src/worldmock/agents/assistant/__init__.py`
  - `src/worldmock/agents/assistant/assistant_prompt.py`
  - `src/worldmock/agents/assistant/assistant_session.py`

### 7.5 `Track Recording-Tools-Scripts`（管辖范围：`src/worldmock/recording_engine/**`、`tools/**`、`scripts/**`）

- **修改文件（共 11 个，新建 0 个）**：
  - `src/worldmock/recording_engine/export/export.py`
  - `src/worldmock/recording_engine/reports/quality.py`
  - `src/worldmock/recording_engine/projections/presentation/display_wording.py`
  - `src/worldmock/recording_engine/projections/activities/app_usage.py`
  - `tools/analysis/behavior/metrics.py`
  - `tools/analysis/memory_pilot.py`
  - `tools/run-viewer-wording.js`
  - `tools/run-viewer.html`
  - `tools/run-viewer-context.js`
  - `tools/run-viewer-context-view.js`
  - `scripts/recorded_response_run.py`

### 7.6 `Track Tests-Fixtures`（管辖范围：`tests/**`）

- **夹具、基线与测试底座辅助修改文件（共 14 个）**：
  - `tests/fixtures/dataset-environment/catalog/manifest.json`（保持零个人助手应用，作为隐藏模式标准夹具；仅升 `format_version: 8`、`rules_version: 8`）
  - `tests/fixtures/dataset-environment/config.toml`（仅升 `schema_version = 5`，不配个人助手路由）
  - `tests/fixtures/multi-agent-environment/catalog/app-catalog.jsonl`（新增 `chatgpt` 与 `claude` 两个 `role = "assistant"` 应用，作为多助手启用模式标准夹具）
  - `tests/fixtures/multi-agent-environment/catalog/manifest.json`（升 `format_version: 8`、`rules_version: 8` 并刷新目录摘要）
  - `tests/fixtures/multi-agent-environment/config.toml`（升 `schema_version = 5`，配置 `gpt_assistant` 与 `claude_assistant` 档案及 `model_routing.assistant` / `assistant_apps`）
  - `tests/fixtures/display-wording-cases.json`（新增个人助手短句、超长换行与竖线截断、缺失应用异常共享用例）
  - `tests/fixtures/layering-public-api.json`（新增 `LifeEngine.due_assistants` 与 `complete_assistants` 门面契约）
  - `tests/fixtures/dayrun-activity-baseline.json`（全门禁通过后由 `scripts/freeze_rrs_baseline.py` 双候选重冻）
  - `tests/fixtures/dayrun-callback-baseline.json`（全门禁通过后由 `scripts/freeze_rrs_baseline.py` 双候选重冻）
  - `tests/conftest.py`（环境拷贝辅助同步 `format_version`、`rules_version` 与 `schema_version`）
  - `tests/life/conftest.py`（新增 `ASSISTANT_TOOL` 与 `ask_assistant` 请求构造辅助）
  - `tests/life/environment_runtime.py`（`_suspended_for` 补齐必填 `kind`，推进辅助同步结算到期个人助手）
  - `tests/dataset_acceptance.py`（新增个人助手源码变异锚点 `SourceMutation`）
  - `tests/dayrun_baseline.py`（基线核验适配新版本常数）
- **既有单元、集成与系统测试同步更新文件（共 86 个）**：
  - 工程门禁测试：`tests/unit/engineering/test_import_graph.py`、`tests/unit/engineering/test_engine_facade_boundary.py`、`tests/unit/engineering/test_layering_acceptance.py`、`tests/unit/engineering/test_single_source.py`、`tests/unit/engineering/test_dayrun_baseline.py`、`tests/unit/engineering/test_freeze_rrs_baseline.py`、`tests/unit/engineering/test_recorded_response_run.py`
  - 目录与输入准入测试：`tests/unit/exchange/test_constants.py`、`tests/unit/exchange/test_environment_travel.py`、`tests/unit/catalog/test_admission.py`、`tests/unit/catalog/test_dataset_catalog.py`、`tests/unit/catalog/test_dataset_negative_contract.py`、`tests/unit/catalog/test_engine_package_resources.py`、`tests/unit/catalog/test_food_states.py`、`tests/unit/catalog/test_identity.py`、`tests/unit/catalog/test_loader.py`、`tests/unit/catalog/test_location_content_declarations.py`、`tests/unit/catalog/test_manifest_version.py`、`tests/unit/catalog/test_mapgen.py`、`tests/unit/catalog/test_memory_category_declarations.py`、`tests/unit/catalog/test_multi_city_and_edge_admission.py`、`tests/unit/test_environment_inputs.py`、`tests/unit/test_environment_engine_admission.py`
  - 协议、提示词与运行时单测：`tests/unit/agent_protocol/test_action_bindings.py`、`tests/unit/agent_protocol/test_activity_schema.py`、`tests/unit/agent_protocol/test_decision_context_protocol.py`、`tests/unit/agent_protocol/test_search_requests.py`、`tests/unit/agent_protocol/test_start_request_models.py`、`tests/unit/agent_protocol/test_tool_description_references.py`、`tests/unit/agent_protocol/test_tool_surface.py`、`tests/unit/agents/test_agent_loop.py`、`tests/unit/agents/test_day_session_and_compaction.py`、`tests/unit/agents/test_life_agent_shape.py`、`tests/unit/runtime/test_decision_round_types.py`、`tests/unit/runtime/test_model_identity.py`、`tests/unit/runtime/test_model_registry.py`、`tests/unit/runtime/test_run_host_order.py`、`tests/unit/start_interfaces/test_batch_shapes.py`、`tests/unit/start_interfaces/test_location_units.py`、`tests/unit/start_interfaces/test_running_series_note.py`、`tests/unit/start_interfaces/test_system_layer_text.py`
  - 模拟规则、足迹与评估单测：`tests/unit/life/test_environment_contract.py`、`tests/unit/life/test_error_contract.py`、`tests/unit/life/test_memory_digest_output.py`、`tests/unit/life/test_native_environment_contract.py`、`tests/unit/life/test_order_apps.py`、`tests/unit/life/test_sandbox_and_merger.py`、`tests/unit/life/test_search_rules.py`、`tests/unit/footprints/test_display_wording.py`、`tests/unit/footprints/test_quality.py`、`tests/unit/evaluation/memory_pilot_fixtures.py`、`tests/unit/evaluation/test_behavior_metrics.py`、`tests/unit/evaluation/test_memory_pilot.py`
  - 集成测试：`tests/integration/footprints/test_acs_export.py`、`tests/integration/footprints/test_autoplay_export.py`、`tests/integration/footprints/test_branch_lineage.py`、`tests/integration/footprints/test_export.py`、`tests/integration/footprints/test_phone_record_export.py`、`tests/integration/footprints/test_search_export.py`、`tests/integration/life/test_committed_world_guard.py`、`tests/integration/life/test_creation_model_identity.py`、`tests/integration/life/test_instant_fulfillment_and_gain.py`、`tests/integration/life/test_memory_digest_runtime.py`、`tests/integration/life/test_memory_search_sources.py`、`tests/integration/life/test_progress_layer_schema.py`、`tests/integration/life/test_search_activity.py`、`tests/integration/life/test_state_serialization.py`、`tests/integration/life/test_today_entries.py`、`tests/integration/runtime/test_agent_branch_coverage.py`、`tests/integration/runtime/test_conclude_memories.py`、`tests/integration/runtime/test_environment_identity.py`、`tests/integration/runtime/test_life_agent_protocol.py`、`tests/integration/runtime/test_native_dataset_lifecycle.py`、`tests/integration/runtime/test_output_truncation.py`、`tests/integration/runtime/test_runtime_inputs_contract.py`、`tests/integration/runtime/test_seven_layer_request.py`、`tests/integration/runtime/test_wakeup_roundtrip.py`
  - 系统与查看器测试：`tests/system/environment/test_validation.py`、`tests/system/lifecycle/test_complete_day_baseline.py`、`tests/system/lifecycle/test_complete_day_scripts.py`、`tests/system/lifecycle/test_multi_agent_search_lifecycle.py`、`tests/system/lifecycle/test_run_manifest.py`、`tests/system/viewer/run_viewer.test.cjs`、`tests/system/viewer/run_viewer_activities.test.cjs`、`tests/system/viewer/run_viewer_context.test.cjs`、`tests/system/viewer/run_viewer_wording.test.cjs`
- **新建专项测试文件（共 7 个）**：
  - `tests/unit/agent_protocol/test_assistant_requests.py`
  - `tests/unit/agent_protocol/test_assistant_prompt.py`
  - `tests/unit/agents/test_assistant_session.py`
  - `tests/unit/life/test_assistant_rules.py`
  - `tests/integration/runtime/test_assistant_prompt_contract.py`
  - `tests/integration/footprints/test_assistant_export.py`
  - `tests/system/lifecycle/test_multi_agent_assistant_lifecycle.py`

---

## 8. 无人值守推荐决策记录表 & 全量测试与门禁矩阵

### 8.1 无人值守微观工程决策记录表

以下微观实现细节均在严格忠实于 [PROPOSAL.md](PROPOSAL.md) 心智模型的前提下，基于现行源码约束选取最简长期方案：

| # | 决策议题 | 背景与源码约束 | 选定的推荐方案 | 收益与代价权衡 |
| --- | --- | --- | --- | --- |
| 1 | `AssistantThreadState` 模块归属与 `turn_count` 单调计数 | `barrier.py` 导入 `WorldState`（其导入 `AgentState`），若将线程状态定义在 `barrier.py` 会触发 `test_import_graph.py` 循环依赖告警；且 12 轮滑窗淘汰旧轮后需保持轮次号连续 | 新建 `state/decisions/assistant_thread.py` 定义 `AssistantTurnRecord` 与含 `turn_count` 的 `AssistantThreadState`，由 `barrier.py` 重导出 | 保持 `FOUNDATION` 零环路，超出滑窗上限后 `thread_turn` 仍精确递增；仅多一个极小状态文件 |
| 2 | 挂起恢复唤醒载荷字段替换 | 原 `AgentWakeupInput.search_result_payload` 仅面向搜索命名，而 `resume_search` 与 `resume_assistant` 共享完全同构的配对 `role: "tool"` 恢复管线 | 删除 `search_result_payload`，直接替换为通用字段 `resume_result_payload` | 严守 `AGENTS.md` 零向后兼容与最简实现原则，消除双字段分支；需同步更新既有单测与集测调用点 |
| 3 | 挂起等待期间穿插外部常规唤醒的日会话配对保护 | 等待个人助手回复（60–240s）中途若因外卖送达触发 `regular` 唤醒，原挂起 `pending_tool_call_id` 已被该次唤醒消费配对并压入新边界调用 | `BarrierMerger._finish_committed_agent` 在原 `pending_tool_call_id` 已不在最新 `pending_boundary_calls` 时清空 `suspended_loop`，到期后走 `planned_end` 常规差量唤醒并由进度层交付回复 | 100% 守住 `DaySessionState` 工具调用配对不变量，同时允许等待期间自由处理送达或出发；无需引入复杂嵌套挂起栈 |
| 4 | `ModelRegistry` 个人助手解析入口签名 | 常驻四阶段路由为二维 `(stage, agent_id)`，而个人助手路由为三维 `(agent_id, app_id, assistant)` 且在无助手环境中合法缺省 | 保留二维 `resolve(stage, agent_id)` 不变，新增强类型 `resolve_assistant(app_id: str, agent_id: int)` | 编译期杜绝漏传 `app_id`，保持既有调用点零侵入；在 `ModelRegistry` 增加一个 12 行方法 |
| 5 | 个人助手子会话思考模式与缓存键策略 | 提案支持使用强推理模型档充当个人助手参谋，而子会话消息流与主循环日会话完全隔离 | `AssistantSessionRunner` 的 `LoopConfig` 设 `allow_thinking = True`（按所绑定档案 `thinking` 布尔值启停）且 `prompt_cache_key = None` | 充分发挥推理型个人助手模型的分析规划能力，同时绝不污染数字人主循环日会话前缀缓存 |
| 6 | 测试夹具隐藏模式与启用模式分工 | `dataset-environment` 支撑单日确定性基线、`viewer-context.json` 与十余个 11 工具断言；同时验收要求多助手异构模型并发环境 | `dataset-environment` 保持零个人助手应用（覆盖无配置自动隐藏），`multi-agent-environment` 安装 `ChatGPT` 与 `Claude` 并绑定双模型档（覆盖多助手启用模式） | 零破坏验证隐藏模式零侵入契约，同时提供开箱即用的双助手多人标准夹具 |
| 7 | `ask_assistant` 描述文案与跨语言提问摘要截断 | `test_tool_description_references.py` 严禁未登记拉丁词与协议词；1000 字长提问若原样拼入时间线表格会撑破 Markdown 列与 120 字今天条目预算 | 工具与参数描述采用纯中文单句用途说明；Python 与 JS 统一按 24 个 Unicode 码点折叠空白、替换半角竖线并截断加 `…` | 零白名单豁免一次通过静态描述门禁，导出时间线与查看器逐字符对齐 |
| 8 | 日回顾系统提示按 `has_assistant` 条件说明 `当时咨询` | 无个人助手环境中不存在 `当时咨询` 字段，且 `test_memory_digest_output.py` 对基线日回顾模板有逐字核验 | `DigestInputs` 携带 `has_assistant = bool(catalog.assistant_app_ids)`：为假时保持原 `DAY_DIGEST_PROMPT` 逐字不变，为真时插入 `「当时咨询」` 说明 | 对无助手环境保持 100% 字节级零侵入，同时让启用助手环境的零点日回顾准确理解参谋问答记录 |

### 8.2 全量测试、覆盖率与工程门禁验收矩阵

所有代码与文档轨道合拢后，按以下顺序完整执行全套门禁（零跳过、零延后项）：

| # | 验收层级 | 执行命令或核验入口 | 通过标准 |
| --- | --- | --- | --- |
| 1 | **设计构建与文档断链门禁** | `python scripts/build_design_doc.py && python scripts/documentation_gate.py` | 生成 `.work/docs/design/worldmock-design.html` 零错误；全部现行文档链接、显式 `<a name>` 锚点与 Mermaid 语法校验零违规 |
| 2 | **静态架构、单源与风格门禁** | `python -m pytest tests/unit/engineering tests/unit/agent_protocol tests/unit/start_interfaces` | `test_import_graph.py` 零越界/零未登记局部导入/零环路；`test_engine_facade_boundary.py` 全同步门面匹配；`test_single_source.py` 零函数克隆与零规则表克隆；`test_style_gate.py` 零超长行/超长函数/超参/缺中文注释；工具描述与系统层门禁全绿 |
| 3 | **个人助手专项单元与集成验证** | `python -m pytest tests/unit tests/integration` | 完整覆盖：无助手环境隐藏模式零侵入、悬空或缺失路由 `RUN_CONFIG_INVALID` 拦截、`role = "assistant"` 排他绑定 `APP_ROLE_BINDING_INVALID`、停留与在途副槽位准入、导航前后台切换、跨唤醒与跨午夜 12 轮会话滑窗、`new_chat` 重置、`conclude_activity` 提前取消、`query_memories` 与四域 `query_footprints` 统计分页与脱敏、在途目的地城市锚定报价、循环内外双重 `Fact Guard` 拦截虚构 ID 与十六进制串、回合耗尽 `ProtocolError`、`activities.jsonl` / `app-usage.jsonl` / `quality.json` v13 / 今天条目 `当时咨询` 归并 |
| 4 | **查看器跨语言一致性与轨迹展开** | `node --test tests/system/viewer/*.test.cjs` | Python `display_wording.py` 与 JS `run-viewer-wording.js` 在 `display-wording-cases.json` 全用例逐字一致；查看器正确筛选 `assistant_session` 并按活动展开多轮工具检索轨迹 |
| 5 | **多人异构助手系统生命周期与录音重放** | `python -m pytest tests/system`（含 `test_multi_agent_assistant_lifecycle.py` 与 `recorded_response_run.py`） | 多数字人同刻并发到期搜索与到期个人助手（ChatGPT + Claude 异构模型档）确定性提交、检查点 `worldmock resume` 跨日延续对话、`recorded_response_run.py` 逐字节无偏差重放 `assistant_session` 请求 |
| 6 | **源码变异杀死率与双候选基线重冻** | `python scripts/freeze_rrs_baseline.py`（双候选比对重冻 `dayrun-activity-baseline.json` 与 `dayrun-callback-baseline.json`）及 `tests/dataset_acceptance.py` 新增个人助手 `SourceMutation` | 新增不少于 8 处针对个人助手准入、路由交叉校验、动态显隐、到期屏障锁钟、事实守卫白名单、足迹脱敏与质量分类的源码变异全部被对应测试杀死；双候选行为签名 100% 一致 |
| 7 | **全量回归与公共接口覆盖率总门禁** | `python -m pytest tests && python scripts/coverage_gate.py` | 单元、集成、系统全套测试 100% 通过；`src/worldmock` 与 `tools/analysis` 整体分支覆盖率 `>= 85%`，未覆盖公共函数与方法数为 `0` |
