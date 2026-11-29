# 数字人个人助手应用与多源上下文问答架构提案

- 状态：提案，待评审；本文不改变当前运行规则与代码实现
- 基线提交：`1b1d8b2b`（`RULES_VERSION = 7`、`WORLD_SCHEMA_VERSION = 18`、`RUN_MANIFEST_SCHEMA_VERSION = 9`、`EXPORT_SCHEMA_VERSION = 10`）
- 相关模块设计：[概述](../../design/00-overview.md)、[总体架构](../../design/01-architecture.md)、[资源引擎](../../design/03-resource-engine.md)、[模拟引擎](../../design/04-simulation-engine.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[行为评估](../../design/07-evaluation.md)、[配置](../../design/08-configuration.md)、[状态与序列化](../../design/09-io-formats.md)、[运行装配与决策循环](../../design/10-runtime.md)
- 前序架构背景：[主活动循环与搜索子会话提案](../agent-loop-and-search-session/PROPOSAL.md)、[日会话连续上下文提案](../day-session-and-prefix-cache/PROPOSAL.md)

---

## 1. 心智模型与设计目标

在真实生活里，人们手机上既有美团、淘宝这类**公共商城与地图搜索框**，也有 ChatGPT、Claude 这类**个人助手应用**。两者虽然都在手机上操作、都会花掉几分钟时间，但扮演的角色截然不同：公共搜索框只认关键词和当前定位，不懂用户的私人日记与历史开销，只返回商品和门店列表；个人助手应用则像一位熟悉用户生活脉络的随身参谋，能够结合用户的过往记忆、消费与行程数字足迹以及眼前的天气、班次和周边供给，回答开放性的个人问题，并在多次打开之间延续先前的对话。

```mermaid
flowchart LR
    subgraph Phone["数字人的手机（同占副槽位，消耗模拟时间并记录应用使用数字足迹）"]
        Search["世界搜索 search_world（美团 / 淘宝等公共搜索框）"]
        Assistant["个人助手应用 ask_assistant（ChatGPT / Claude 等随身参谋）"]
    end

    Search -->|"隔离私有记忆与余额，限制原地停留"| SearchSub["搜索子会话：仅检索目录并返回结构化报价表"]
    Assistant -->|"支持原地与在途使用，延续个人助手会话历史"| AssistSub["个人助手子会话：独立参谋模型"]

    subgraph Context["个人助手子会话只读权限面"]
        Mem["记忆与待办：人设、今日计划、今天条目、往日回顾与看法"]
        Foot["数字足迹：历史订单账单、地点停留轨迹、应用与内容消费时长"]
        Env["实时环境：时刻、位置或在途行程、天气、班次及同城商品与地点目录"]
    end

    Mem --> AssistSub
    Foot --> AssistSub
    Env --> AssistSub
    AssistSub -->|"自然语言参谋解答 + 事实守卫核验报价卡片"| Resume["无栈挂起恢复至数字人当前日会话继续决策"]
```

本方案面向长期架构演进，确立以下核心边界：

- **真实的手机安装与动态显隐体验**：个人助手应用在环境目录 `app-catalog.jsonl` 中以独立的 `assistant` 角色显式登记（如同时安装 ChatGPT 与 Claude）；若环境未登记任何个人助手应用，系统自动隐藏个人助手工具与对应提示词规则，对无个人助手环境保持零侵入、零多余配置。
- **副槽位手机交互与跨次对话连续性**：向个人助手提问占用**副槽位**，每次提问挂起推进真实模拟时钟并走全局时钟屏障；收到回复后数字人可在同一日会话中自主决定直接行动（如下单、出发、改计划）或继续追问，个人助手按应用独立保留跨次、跨日的**个人助手会话历史**。
- **多源只读工具链与事实守卫结合**：背后的个人助手模型通过只读工具按需检索数字人的记忆、客观数字足迹与实时环境目录，既避免将数周账单与足迹全量塞入提示词，又通过**事实守卫**（`Fact Guard`）校验推荐商品与地点标识并附带权威实时报价卡片，杜绝虚构店铺与价格幻觉。
- **高价值数字足迹沉淀**：个人助手的每次前台使用自然进入 `app-usage.jsonl`，数字人提问、个人助手内部多轮检索轨迹、最终回复以及数字人随后的真实行动全链路留痕，直接为下游 `LabelKit-DataSet` 提供长周期、可溯源、带真实生活处境的个人助手训练与评测数据。

---

## 2. 现行架构缺口诊断

对照当前代码与模块设计，现有工具体系无法承载个人助手沟通体验的根因如下表所示：

| # | 能力维度 | 现行设计归属与行为 | 面对个人助手场景的结构性缺口 |
| --- | --- | --- | --- |
| 1 | **上下文隔离契约** | [人物设计](../../design/06-agent.md)与 [search_prompt.py](../../../src/worldmock/agents/search/search_prompt.py) 强制隔离人设、记忆与余额 | 搜索子会话模拟公共商城搜索引擎，天然看不见数字人的日记、偏好看法、待办计划与资金状况，无法回答个性化问题 |
| 2 | **行为数字足迹盲区** | [记录引擎](../../design/05-recording-engine.md)仅在导出与评估阶段投影账单、停留与应用时长；数字人自身仅靠 `search_memory` 读主观回顾 | 系统内缺少面向个人参谋的结构化数字足迹统计与明细查询接口，无法基于真实账单、常去地点与屏幕使用时间做盘点分析 |
| 3 | **输出形态与交互单轮化** | [search_requests.py](../../../src/worldmock/state/interaction/search_requests.py) 仅允许提交商品与地点编号及三百字无数值说明，且不保存历史会话 | 无法输出针对生活安排、健康作息或消费取舍的完整自然语言解答，也无法像聊天软件一样在同一会话里追问“换个便宜点的呢” |
| 4 | **在途准入限制** | [模拟引擎](../../design/04-simulation-engine.md)禁止在出行在途阶段调用 `search_world`，搜索未完结也禁止出发 | 数字人在地铁、出租车或城际高铁通勤途中明明可以使用手机内容应用或网购，却无法掏出手机与个人助手商量到达后的安排 |
| 5 | **应用目录角色闭集** | [资源引擎](../../design/03-resource-engine.md)与 [models.py](../../../src/worldmock/resource_engine/catalog/models.py) 限定应用角色仅为 `content` 与 `function` | 内容应用必须绑定静态消费内容或售卖商品，功能应用仅用于支付与导航自动抽取，无法表达无预置静态语料但可实时对话的个人助手应用 |

---

## 3. 总体架构与端到端交互流

个人助手完全复用 WorldMock 现有的**全局确定性时钟屏障 + 人物级沙盒 `AgentLoop` + 无栈挂起恢复 + 只读隔离子会话**骨架，不破坏 `LifeEngine` 全同步门面与单向模块依赖图。

```mermaid
sequenceDiagram
    participant Agent as "数字人主循环 (LifeAgent)"
    participant Engine as "模拟引擎同步门面 (LifeEngine)"
    participant Host as "运行宿主 (RunHost)"
    participant Assist as "个人助手子会话 (AssistantSessionRunner)"
    participant View as "只读个人上下文视图 (AssistantContextView)"

    Agent->>Engine: 调用 ask_assistant(app="Claude", prompt="...", new_chat=false)
    Engine->>Engine: 核验副槽位空闲，抽取 60~240 秒耗时，保存无栈挂起恢复载荷并提交屏障
    Host->>Engine: 推进全局共享时钟至个人助手活动计划结束边界

    Host->>Engine: due_assistants() 构造只读任务规格与 AssistantContextView
    Host->>Assist: asyncio.gather 并发运行到期个人助手子会话（按应用与人物路由模型档）
    loop 回合预算内按需调阅
        Assist->>View: query_memories / query_footprints / search_goods / inspect_goods_offers / search_places
        View-->>Assist: 返回脱敏记忆、客观数字足迹统计与实时环境目录事实
    end
    Assist->>View: submit_assistant_reply(reply, referenced_goods_ids, referenced_place_ids)
    View-->>Assist: 事实守卫核验引用编号合法性，结束子会话

    Host->>Engine: complete_assistants() 事实守卫生成核验报价卡片、追加个人助手会话历史、释放副槽位并登记 app_use
    Host->>Agent: 将个人助手回复、核验卡片与跨时间环境差量注入配对 tool 消息，恢复日会话
    Agent->>Agent: 在原思考链中直接衔接下单、出发、改计划，或再次调用 ask_assistant 追问
```

### 3.1 模块归属与依赖方向守卫

```mermaid
flowchart TB
    Config["configuration：解析含 assistant 路由的 config.toml 与模型注册表"] --> Runtime["runtime (RunHost)：调度 due_assistants、并发子会话与 complete_assistants"]
    Resource["resource_engine：登记 role=assistant 应用与 assistant_app_ids 索引"] --> Sim["simulation_engine：受理 ask_assistant、维护会话历史、构造只读足迹与环境视图、执行事实守卫结算"]
    State["state：定义 AskAssistantRequest、AssistantTaskSpec、AssistantThreadState 与内部工具模型"] --> Sim
    State --> Agents["agents：主循环动态挂载 ask_assistant，agents/assistant/ 运行个人助手子会话"]
    Runtime --> Sim
    Runtime --> Agents
    Sim --> Record["recording_engine：落盘 assistant_session 模型证据、投影 app-usage 与活动时间线"]
```

模块静态导入铁律保持不变：`worldmock.simulation_engine` 不导入 `agents` 或 `runtime`；`worldmock.agents` 不导入 `simulation_engine` 或 `runtime`，仅通过 `agents/protocol/engine_handle.py` 新增的 `AssistantContextHandle` 抽象协议与 `state/` 数据传输对象通信。

---

## 4. 环境目录声明、模型路由与无配置自动隐藏

### 4.1 环境应用目录 `app-catalog.jsonl` 与模型路由声明

为了真正实现“给数字人手机装上 ChatGPT 或 Claude 应用”的体验，同时允许同一世界中对比不同模型驱动的个人助手应用，应用安装与模型绑定分别由资源目录与运行配置声明：

```mermaid
flowchart LR
    AppCat["catalog/app-catalog.jsonl：声明 role = assistant 的个人助手应用"] --> Check{"catalog.assistant_app_ids 是否非空?"}
    Check -->|"为空（未安装任何个人助手应用）"| Hide["隐藏模式：主循环保持 11 个原生工具、系统层不含助手规则、config.toml 禁止配置多余助手路由"]
    Check -->|"非空（已安装一个或多个个人助手应用）"| Enable["启用模式：主循环恒定下发 12 个原生工具、工具层展示已装助手与会话轮数、核验全部助手模型元数据"]
    Enable --> Route["ModelRegistry：按 人物覆盖 -> 应用覆盖 -> assistant 阶段默认 解析模型档"]
```

| # | 配置位置 | 字段与变更设计 | 校验与准入规则 |
| --- | --- | --- | --- |
| 1 | `catalog/app-catalog.jsonl` | `App.role` 扩展为 `Literal["content", "function", "assistant"]`，可选保留 `memory_category` | `role == "assistant"` 的应用不得携带 `actions` 或 `travel_method_ids`，也不得被地点、商品、静态内容或回调规则引用（违者报 `APP_ROLE_BINDING_INVALID`）；无需绑定静态内容即合法成立，`Catalog` 导出升序 `assistant_app_ids` |
| 2 | `config.toml` `[model_routing]` | 新增可选阶段键 `assistant: str \| None = None` 与按应用绑定表 `assistant_apps: dict[str, str] = {}`；`agent_overrides` 同步支持可选 `assistant` | 当目录存在个人助手应用时，每个 `app_id` 必须可通过「人物覆盖 → `assistant_apps[app_id]` → `model_routing.assistant`」明确解析到已声明的 `[models.*]` 档案，否则报 `RUN_CONFIG_INVALID`；当目录无个人助手应用时，`assistant` 与 `assistant_apps` 必须省略，防止悬空死配置 |
| 3 | 主循环工具面与系统提示词 | `LifeAgent` 与 `life_prompt` 接收由冻结目录决定的布尔开关 `has_assistant = bool(catalog.assistant_app_ids)` | 单次运行全生命周期恒定不变：未配置时仅下发原有工具集与原系统层，对无个人助手数据集完全透明；已配置时全回合恒定纳入 `ask_assistant`，并在 `工具层.callable_index` 常驻列出 `assistant_apps`（含应用名与当前会话状态摘要） |
| 4 | 运行身份 `ModelIdentity` | 当 `has_assistant` 为真时，`prompt_sha256s` 与 `tool_schema_sha256s` 额外冻结 `"assistant"` 键 | 启动准入与 `resume` / `replay` 恢复逐字节核对全部激活模型档元数据，以及主唤醒、世界搜索与个人助手的提示及工具指纹 |

**多个人助手配置示例（同时安装 ChatGPT 与 Claude 并绑定不同模型档）**：

```json
{"app_id":"chatgpt","name":"ChatGPT","role":"assistant"}
{"app_id":"claude","name":"Claude","role":"assistant"}
```

```toml
[model_routing]
action = "deepseek_reasoner"
search = "fast_search"
assistant = "claude_sonnet"
plan_day = "fast_search"
digest = "fast_search"

[model_routing.assistant_apps]
chatgpt = "gpt_assistant"
claude = "claude_sonnet"
```

---

## 5. 数字人侧交互体验：副槽位挂起与跨次会话延续

### 5.1 原生工具 `ask_assistant` 与槽位并行规则

`ask_assistant` 归属**边界退出工具**（`BOUNDARY_TOOLS`），单独提交（不与开始组、控制工具或只读查询混批），在副槽位启动 `ActivityKind.ASSISTANT`（`"assistant"`）活动并通过无栈挂起恢复推进时钟：

| # | 维度 | 精确契约 | 设计理由与现实映射 |
| --- | --- | --- | --- |
| 1 | **请求参数** | `app: str`（已安装的个人助手应用显示名）、`prompt: str`（`1..1000` 字非空白提问或追问正文）、`new_chat: bool`（是否开启新对话，无默认值） | 支持长问题倾诉与多条件咨询；`new_chat = false` 在该应用当前对话流继续追问，`new_chat = true` 清空该应用当前上下文开启新话题 |
| 2 | **名称解析** | `app` 在已登记的个人助手应用显示名中做精确与无损归一解析；填错或填成普通内容应用、功能应用时按名称或动作不匹配退回并给出候选 | 保持与 `start_side_activity` 完全一致的沙盒零耗时纠错体验 |
| 3 | **槽位与并行** | 占用**副槽位**（`second`）；允许在**地点停留做事**时并行调用，也允许在**出行在途（`travel`）**时并行调用，且不阻断出发；与睡眠或副槽位已有活动互斥 | 坐地铁、打车、坐高铁或在家做事时拿起手机问 ChatGPT / Claude 完全符合真实手机使用场景；在途打开个人助手时，导航应用按既有副槽位规则自动切入后台 |
| 4 | **耗时与中断** | 由随机流 `assistant-duration:{action_id}` 在 `60..240` 整数秒内确定性抽取；不可暂停；等待期间若因送达、到站等外部事件提前唤醒，允许调用 `conclude_activity` 提前取消 | 1 至 4 分钟符合手机打字提问、等待流式思考与阅读回答的真实耗时；提前取消时立即清空挂起载荷且不发起子模型调用 |
| 5 | **自动结算恢复** | 时钟到达 `planned_end_at` 执行完个人助手子会话后，立即写入 `concluded_at = ended_at` 释放副槽位，并以配对 `role: "tool"` 消息恢复数字人挂起上下文 | 与 `search_world` 一致，读完消息无需再做多余的手动收尾动作，数字人可当场衔接下一步行动或继续追问 |

### 5.2 跨唤醒与跨日的个人助手会话历史状态机

个人助手应用与公共搜索框最大的体验差异在于**会话记忆连续性**。`AgentState` 新增持久化映射 `assistant_threads: dict[str, AssistantThreadState]`（以 `app_id` 为键）：

```mermaid
stateDiagram-v2
    state "无活跃会话" as Empty
    state "活跃会话（保留最近 12 轮问答摘要与原文）" as ActiveThread

    [*] --> Empty
    Empty --> ActiveThread: "首次调用 ask_assistant（不论 new_chat 真假）分配确定性 thread_id"
    ActiveThread --> ActiveThread: "new_chat = false：携带历史轮次进入子会话，完成后追加本轮问答（超 12 轮淘汰最旧轮）"
    ActiveThread --> ActiveThread: "跨本地午夜 00:00：个人助手会话历史保留在手机应用内，次日可继续追问"
    ActiveThread --> ActiveThread: "new_chat = true：重置为新 thread_id，新对话从零开始（历史轮次仍永久保存在事件库）"
```

- **为什么跨午夜保留会话而设滑窗上限**：真实手机里的 ChatGPT / Claude 不会在半夜零点清空聊天窗口，昨晚聊到的周末出游或饮食调整第二天早上打开应用仍能接着聊；同时以最近 `12` 轮（`MAX_ASSISTANT_THREAD_TURNS = 12`）作为活跃上下文滑窗上限，保证长程 12 周模拟中检查点体积与子会话令牌开销严格有界，更早的对话历史仍可通过数字人记忆或足迹工具回溯。

---

## 6. 个人助手子会话架构：多源上下文、只读工具集与事实守卫

### 6.1 轻量初始快照与按需工具检索分工

借鉴成熟个人助手产品（ChatGPT Memory、Claude MCP 工具链与 Gemini Personal Context）的上下文工程实践，个人助手子会话不把数字人数周的事件流水一次性倾倒进提示词，而是采用**「轻量当前处境快照 + 按需只读检索工具」**结构：

```mermaid
flowchart TB
    subgraph Init["初始 User 消息（约 1.5k~2.5k 字轻量快照）"]
        Meta["应用身份、回合预算与当前会话历史轮次 prior_turns"]
        Profile["人设基座摘要：身份、作息习惯、饮食与内容口味、已知人际关系"]
        Now["即时环境与状态：本地时间、当前停留点或在途起止点、城市天气、今日与明日班次、身体体感分级、当前账户余额"]
        Todo["当前待办概览：进行中与暂停活动、今日计划、未完结个人事务、在途订单"]
        Prompt["本次数字人发来的问题原文 prompt"]
    end

    Init --> Loop["AssistantSessionRunner (复用通用 AgentLoop)"]

    subgraph Tools["子会话只读工具集（零世界状态副作用）"]
        TMem["query_memories：检索今天条目全文、日/月/年回顾与沉淀看法"]
        TFoot["query_footprints：统计并分页查询消费账单、地点停留轨迹与应用内容使用足迹"]
        TCat["search_goods / inspect_goods_offers / search_places：直接复用环境目录与实时报价出行计算"]
        TSub["submit_assistant_reply：提交自然语言回复与推荐对象编号，触发事实守卫核验"]
    end

    Loop --> TMem
    Loop --> TFoot
    Loop --> TCat
    Loop --> TSub
```

### 6.2 个人助手子会话内部严格工具集

所有内部工具定义在 `state/interaction/assistant_requests.py`，严格遵守 `deepseek_strict_schema`（无默认值、无禁用关键字），并在 `AssistantContextView` 上纯只读执行：

| # | 工具名称 | 核心参数 | 数据源复用与返回内容 | 隐私与防泄漏边界 |
| --- | --- | --- | --- | --- |
| 1 | `query_memories` | `category`（饮食/工作/生活/全部）、`time`（今天/单日/区间/月/年/全部）、`keyword`、`include_views: bool` | 直接复用 `observation/memory/search.py` 与观察 `persona_views`，返回匹配的今天条目全文、日/月/年回顾及人际与事物偏好看法（不受主循环单次唤醒检索次数上限限制） | 仅限当前数字人本人已发布记忆，严禁暴露事件十六进制身份或其他数字人记忆 |
| 2 | `query_footprints` | `domain`（`purchases` / `stays` / `app_usage` / `activities`）、`start_date`、`end_date`、`keyword`、`limit`、`offset` | 直接复用 `recording_engine/projections/` 对截止序号前本人事件做确定性投影，返回**区间汇总统计**（如总消费金额、各店与各渠道笔数、各地点累计停留时长、各应用累计使用时长与已看内容标题）及分页明细 | 严格剥离 `event_id`、`order_id`、`session_id`、随机种子、睡过头暗骰及系统隐藏回调数值 |
| 3 | `search_goods` | 与搜索子会话完全一致 | 100% 复用 `SearchCatalogView.search_goods`（若数字人当前在途，门店范围锚定此行目的地所在城市，线上商品全图可查） | 不暴露未开放异地门店与内部种子 |
| 4 | `inspect_goods_offers` | `goods_ids: list[str]` | 100% 复用 `SearchCatalogView.inspect_goods_offers` 试算实时单价、运费、营业时段与可买性（在途时清晰返回线上可立即买、门店商品需抵达后下单） | 报价与真实 `purchase` 引擎完全同源 |
| 5 | `search_places` | 与搜索子会话完全一致 | 100% 复用 `SearchCatalogView.search_places` 查询同城及直达邻城枢纽的营业时段、评分、可用地点单元与实时天气下的出行耗时车费 | 地点可见性与主循环规则一致 |
| 6 | `submit_assistant_reply` | `reply: str`（`1..2000` 字自然语言解答）、`referenced_goods_ids: list[str]`（至多 10 项）、`referenced_place_ids: list[str]`（至多 10 项） | 校验 `reply` 非空白且不含八位以上十六进制内部串；对 `referenced_goods_ids` 与 `referenced_place_ids` 执行白名单核验，非法编号在循环内当场退回纠偏，通过后结束子会话 | 回合预算用尽仍未合法交卷时直接抛 `ProtocolError("Assistant session turn budget exhausted")`，不合成伪造结果 |

### 6.3 面向对话场景的混合式事实守卫（`Fact Guard`）

个人助手既要有自然流畅的对话能力（分析账单、安排作息、回应情绪、权衡利弊），又不能破坏 WorldMock“模型叙述不替代客观事实、禁止价格与门店幻觉”的铁律。因此 `complete_assistants` 采用**「对话正文 + 权威核验卡片」**双轨投影：

```mermaid
flowchart LR
    Sub["submit_assistant_reply 提交 reply + referenced_goods_ids + referenced_place_ids"] --> Check{"Fact Guard 白名单核验"}
    Check -->|"存在未知或越界 ID / 含内部十六进制串"| Reject["子会话内返回 tool 错误消息要求重交"]
    Check -->|"全部合法（纯问答时引用列表可为空）"| Project["complete_assistants 按完成当刻真实 WorldState 调用 project_goods_row / project_place_row"]
    Project --> Payload["组装返回给数字人的结果：{app, thread_turn, reply, goods_rows, place_rows}"]
```

- 当数字人问纯个人复盘或规划问题（如*“帮我看看我最近三天外卖花了多少、今天下班怎么安排节奏更轻松”*）时，引用列表为空，个人助手依据 `query_footprints` 与 `query_memories` 给出有据可查的分析与建议。
- 当数字人问具体消费或出行推荐（如*“我有点胃胀想吃清淡点，预算二十五以内帮我挑挑”*）时，个人助手不仅在 `reply` 中结合其口味与近期饮食给出贴心理由，还必须把推荐商品或地点填入 `referenced_goods_ids` / `referenced_place_ids`，由引擎自动附上与 `search_world` 同源的 `goods_rows` 与 `place_rows` 权威报价卡片，数字人照抄商品名即可零误差下单。

---

## 7. 数字足迹、记忆归并与下游数据价值

### 7.1 足迹、进度层、今天条目与查看器全链路契约

| # | 归属层 | 记录形态与投影规则 |
| --- | --- | --- |
| 1 | **模型调用证据（`events.jsonl`）** | 个人助手子会话内部每次模型请求与响应写入 `model_request` / `model_response`，信封绑定 `activity_id = assistant_activity_id`，`data.purpose = "assistant_session"`，`call_id = "{action_id}:assistant:{turn:04d}:attempt:1"`；自动纳入 `quality.json` 的 `CALL_CLASSES`、`token_stats` 与 `recorded_response_run.py` 逐字节重放 |
| 2 | **活动快照（`activities.jsonl`）** | `activity_type = "assistant"`，`data` 记录 `{action: "assistant", app_id, thread_id, thread_turn, new_chat, prompt, answer: {reply, goods_rows, place_rows}}`；提前取消或截止截断时无 `answer` 字段 |
| 3 | **应用使用数字足迹（`app-usage.jsonl`）** | `assistant` 纳入 `APP_BOUND_ACTIONS`，因其恒带真实 `app_id`（如 `"chatgpt"`、`"claude"`），`project_app_usage` 直接按正秒结算区间生成标准 `app_use` 记录；下游通过关联 `activities.jsonl` 的 `activity_type == "assistant"` 即可精确识别个人助手使用段 |
| 4 | **进度层与日会话恢复载荷** | 同日恢复时配对 `role: "tool"` 消息携带 `{"ok": true, "result": ..., "assistant": assistant_details(...), "boundary": ..., "changes": ...}`；本段停留或路程内已完成的个人助手问答保留在进度层带入记录中，切换会话后移出 |
| 5 | **记忆层「今天条目」与日、月、年回顾** | 与 `search_world` 共用 `(wakeup_id, local_date)` 归并规则：核验短句记录 `咨询〈应用名〉〈问题摘要〉：已获答`，条目全文的 `当时咨询` 保存提问与回复摘要及核验卡片行，供当日 `search_memory` 检索与零点日回顾自然吸收参谋结论；记忆类别由引用商品/地点及提问语义在饮食、工作、生活间确定性推导 |
| 6 | **统一显示写法（查看器与时间线）** | `display_wording.py` 与 `tools/run-viewer-wording.js` 同步新增 `assistant` 分支，渲染为 `咨询〈应用名〉：〈提问摘要〉`，并在运行查看器上下文画面支持展开查看个人助手子会话内部多轮工具检索轨迹 |

---

## 8. 所属模块变更范围与工程验收门禁

本方案不保留向后兼容或旧结构分支，获授权实施时同步升级规则号与结构版本号（`RULES_VERSION: 7 → 8`、`format_version: 7 → 8`、`config.toml schema_version: 4 → 5`、`WORLD_SCHEMA_VERSION: 18 → 19`、`RUN_MANIFEST_SCHEMA_VERSION: 9 → 10`、`EXPORT_SCHEMA_VERSION: 10 → 11`、`quality.json schema_version: 12 → 13`），严格遵循**「先修订 `docs/design/` 模块设计正文，再修改源码与测试」**的顺序：

| # | 模块与对应设计正文 | 核心变更职责 |
| --- | --- | --- |
| 1 | `resource_engine` / [03-resource-engine.md](../../design/03-resource-engine.md) | `App.role` 新增 `"assistant"` 及准入排他校验，`Catalog` 构建升序 `assistant_app_ids` 索引，升级 `RULES_VERSION` 与目录 `format_version` |
| 2 | `configuration` / [08-configuration.md](../../design/08-configuration.md) | `ModelRoutingConfig` 新增可选 `assistant` 阶段与 `assistant_apps` 应用路由表；环境准入交叉校验目录 `assistant_app_ids` 与路由配置完备性；`ModelRegistry` 支持按人物与应用解析个人助手模型绑定 |
| 3 | `state` / [09-io-formats.md](../../design/09-io-formats.md) | 新增 `ActivityKind.ASSISTANT`、`AskAssistantRequest`、`AssistantThreadState`、`AssistantTaskSpec`、`AssistantSessionOutcome` 及子会话内部工具严格请求模型；`SuspendedLoopState` 泛化支持 `search` 与 `assistant` 无栈挂起 |
| 4 | `simulation_engine` / [04-simulation-engine.md](../../design/04-simulation-engine.md) | 实现 `ask_assistant` 副槽位准入（含在途放行）、`assistant-duration` 随机流、跨次会话历史滑窗维护、`AssistantContextView`（封装记忆、数字足迹统计与环境目录只读查询）及 `complete_assistants` 事实守卫投影 |
| 5 | `agents` / [06-agent.md](../../design/06-agent.md) | 新增 `agents/assistant/`（`AssistantSessionRunner` 与系统提示词）；`LifeAgent`、`life_prompt` 与 `prompt_schemas` 按 `has_assistant` 动态显隐 `ask_assistant` 工具、系统规则与 `callable_index.assistant_apps` |
| 6 | `runtime` / [10-runtime.md](../../design/10-runtime.md) | `RunHost.step` 增加到期个人助手屏障（`due_assistants` → 并发 `AssistantSessionRunner` → `complete_assistants`），`setup.py` 在启用个人助手时同步冻结 `"assistant"` 提示与工具指纹 |
| 7 | `recording_engine`、`tools` 与手册 / [05-recording-engine.md](../../design/05-recording-engine.md)、[07-evaluation.md](../../design/07-evaluation.md)、[manual/](../../manual/README.md) | 扩展 `assistant_session` 模型证据计量、`app-usage.jsonl` 投影、`display_wording` 与查看器渲染、`metrics.py` 决策轮过滤排除 `assistant_session`，同步更新环境制作与运行配置手册 |

### 验收门禁

- **无配置零侵入与动态显隐验证**：在不声明任何 `role = "assistant"` 应用的环境包中，验证 `LifeAgent` 发送给模型的 `tools`、系统层与工具层与未引入个人助手前逐项对齐，且 `config.toml` 无需填写个人助手模型路由；一旦在 `config.toml` 残留多余路由或在目录配置助手却缺路由，均由 `worldmock validate` 精确拦截。
- **多轮追问、在途并发与时钟屏障确定性**：构造安装 ChatGPT 与 Claude 两个异构模型助手的多数字人环境，验证数字人在通勤在途及居家停留时连续多轮追问（`new_chat = false`）与新开会话（`new_chat = true`），导航前台切换、`app-usage.jsonl` 执行区间、跨检查点 `worldmock resume` 恢复会话历史以及 `asyncio.gather` 乱序返回下的事件序号完全确定可复现。
- **多源数字足迹查询与事实守卫防幻觉**：验证个人助手通过 `query_footprints`、`query_memories` 与目录工具准确回答历史消费账单、地点停留统计、屏幕时间与实时营业报价问题；向子会话注入虚构 `goods_id`、`location_id` 或十六进制内部标识时当场拦截纠偏，回合耗尽按协议错误停机。
- **全套工程门禁**：通过 `python -m pytest tests`（单元、集成、系统全层测试）、源码静态边界检查、分支覆盖率门禁（`>= 85%` 且公共接口覆盖率 `100%`）、`recorded_response_run.py` 跨阶段零偏差重放、`build_design_doc.py` 设计文档构建，并按双候选规程重冻基线。
