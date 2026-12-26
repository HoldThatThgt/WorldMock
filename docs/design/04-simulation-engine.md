# WorldMock 产品设计说明书 — 模拟引擎

## 世界与请求

一个运行承载一名或多名数字人（由 `personas/*.toml` 声明）、一个全局离散时钟和一份唯一已提交世界 `WorldState`（结构版本 `WORLD_SCHEMA_VERSION = 23`）。加载完整环境并验证全部被 `[model_routing]` 引用的模型档案实际服务元数据后才创建运行资产。
公开引擎创建入口 `LifeEngine.create` 与恢复入口 `LifeEngine.open` 逐项核对环境身份 `environment_identity`、配置摘要 `config_sha256`、多人物 `persona_sha256s` 以及运行清单 `RUN_MANIFEST_SCHEMA_VERSION = 11` 中冻结的模型档案与路由表（`ModelIdentity.profiles` 与 `routing`，含 `compact_trigger_tokens`、`content_filter_validation_max_retries`、`prompt_cache_key`、常驻五阶段中的 `content_filter` 及可选 `assistant`、`assistant_apps` 路由）；派生及核对完整 `ModelIdentity`（含恒定纳入 `"content_filter"` 且按个人助手启用状态条件冻结的提示指纹 `prompt_sha256s`、工具指纹 `tool_schema_sha256s`）与代码指纹 `code_sha256` 则在运行装配边界（`setup.py` 与 `runner.py`）执行，确保 `simulation_engine` 不反向导入 `agents`。
结构合法但与实际输入不同的模型、端点、容量、预算、人物集合或提示工具身份同样拒绝；拒绝发生在创建任何运行文件之前。
运行开始时的初始 `session_open` 唤醒仅提供正常决策：那一刻没有一段睡眠结束，不触发唤醒类别回调；`run_start` 回调只执行一次。

`LifeEngine` 所有公共门面方法均为同步 `def`（新增 `prepare_interact_filters`、`prepare_push_filters` 与 `stage_content_filters` 三个按需内容过滤门面方法，并放宽 `record_failed_evidence` 支持 `wakeup_id: str | None`），绝不原地修改已提交 `self.context.state`（`CommittedWorldGuard`）。在时钟屏障循环中，运行宿主 `RunHost` 对到期搜索、到期个人助手、同刻就绪人物与按需内容过滤采用并发网络 I/O + 确定性单事务提交模式：

```mermaid
flowchart LR
    Clock["RunHost 调度离散时钟与屏障"] --> DueSearch{"存在到期搜索活动?"}
    DueSearch -->|"是"| RunSub["asyncio.gather 并发执行 LLM Search Session"]
    RunSub --> FactGuard["LifeEngine.complete_searches 执行 Fact Guard 与释放副槽位"]
    DueSearch -->|"否"| DueAssist{"存在到期个人助手活动?"}
    FactGuard --> DueAssist
    DueAssist -->|"是"| RunAssist["asyncio.gather 并发执行 AssistantSessionRunner"]
    RunAssist --> AssistGuard["LifeEngine.complete_assistants 执行混合式 Fact Guard 与释放副槽位"]
    DueAssist -->|"否"| ReadyCheck{"存在就绪唤醒人物?"}
    AssistGuard --> ReadyCheck
    ReadyCheck -->|"是"| Prepare["LifeEngine.prepare_barrier 生成只读 AgentWakeupInput"]
    Prepare --> SandboxLoop["asyncio.gather 并发运行人物 AgentLoop 与 AgentSandbox"]
    SandboxLoop --> PrepInteract["LifeEngine.prepare_interact_filters 提取非钉住内容 app 过滤任务"]
    PrepInteract --> RunInteract["asyncio.gather 并发运行 ContentFilterRunner 并经 stage_content_filters 暂存"]
    RunInteract --> Merge["LifeEngine.commit_barrier 经 BarrierMerger 按 agent_id 升序原子提交"]
    Merge --> Clock
    ReadyCheck -->|"否"| PrepPush["LifeEngine.prepare_push_filters 提取到期 app_push 过滤任务"]
    PrepPush --> RunPush["asyncio.gather 并发运行 ContentFilterRunner 并经 stage_content_filters 暂存"]
    RunPush --> Advance["LifeEngine.advance 推进共享时钟至下一边界"]
    Advance --> Clock
```

## 动作、名称与并行

开始主活动、开始副活动、发起世界搜索、咨询个人助手与显式维持当前活动使用边界退出原生工具（`BOUNDARY_TOOLS`）：`start_main_activity` 开始占**主槽位**的活动，`start_side_activity` 开始占**副槽位**的购买或内容 app 活动，`search_world` 在**副槽位**发起 `ActivityKind.SEARCH` 搜索活动并挂起当前唤醒会话，`ask_assistant`（仅在 `catalog.assistant_app_ids` 非空时启用）在**副槽位**发起 `ActivityKind.ASSISTANT` 个人助手活动并挂起当前唤醒会话，`continue_activity` 在已有进行中活动且无待收尾活动时显式结束本次唤醒并保持现有活动继续推进（已彻底废除 `can_finish_idle` 纯文本空闲退出）。
此外，只读查询工具集（`QUERY_TOOLS`）包含 `recall_task_summary`、`search_memory` 与零耗时按需目标检索工具 `lookup_targets`。
每个请求工具的每个参数都必须出现，多余字段拒绝；缺少必填字段时，纠错原因写明它在参数里的位置（`items.0.views`、`errands.0.item`），只写位置，不写该写什么。主工具的三个参数是 `action`、`target`、`detail`，副工具的四个参数是 `action`、`target`、`detail`、`prefer`（其中 `detail` 为必填可空字符串、非空时须含非空白字符：`purchase` 必须写 `null`，否则报 `detail must be null when action is purchase`；`interact` 打开内容 app 有明确目的时写去首尾空白 `1..200` 字简短意图，超限报 `detail must be at most 200 characters when action is interact`，随便浏览写 `null`），`search_world` 的参数是 `query` 与 `prefer`，`ask_assistant` 的参数是 `app`（非空白字符串，要打开的个人助手应用完整名称）、`prompt`（非空白字符串，去除首尾空白后长度 `1..1000`，超限抛 `ValueError("assistant prompt exceeds 1000 characters")`）与 `new_chat`（严格布尔值，开启新话题写 `true`，接着该应用当前对话追问写 `false`），`continue_activity` 的参数是 `reason: str | None`（无默认值；非 `None` 时去除首尾空白后长度须在 `1..200` 之间），`lookup_targets` 的参数是 `kind: Literal["location", "app", "product"] | None`、`keyword: str | None`（非 `None` 时去除首尾空白后长度 `1..100`）、`limit: int`（`1..30`）与 `offset: int`（`>= 0`）（均无默认值，配合工具回复信封携带 `self_note`）。删除 `start_activity`、旧 `start_side_activity` 的 `query` 分支、请求里的四个出行动作以及 `way`、`to`、`pay_app`（旧开始工具参数 `app` 亦已删除，仅 `ask_assistant` 具有个人助手应用名参数 `app`）。

| 工具 | `action` | `target` / `query` / `app` | `detail` / `prompt` | `prefer` / `new_chat` |
| --- | --- | --- | --- | --- |
| `start_main_activity` | `travel` | `target`：目的地的地点名 | `detail`：出行方式名称 | 没有这个参数 |
| `start_main_activity` | `interact` | `target`：当前所在地点的地点名 | `detail`：要做的那件事的名称 | 没有这个参数 |
| `start_main_activity` | `sleep` | `target`：要睡的分钟数，只写数字，例如 `"470"` | `detail`：`null` | 没有这个参数 |
| `start_side_activity` | `purchase` | `target`：商品名数组，一份一项 | `detail`：必须是 `null` | `prefer`：想用来下单的 app 名称，没有想法写 `null` |
| `start_side_activity` | `interact` | `target`：恰含一个登记了内容的内容 app 名的数组 | `detail`：有明确目的时写简短意图（1 至 200 字），随便浏览写 `null` | `prefer`：必须是 `null` |
| `search_world` | 没有这个参数 | `query`：非空白自然语言搜索意图，不超过 200 字 | 没有这个参数 | `prefer`：意向使用且合法登记的下单 app 显示名，没有想法写 `null` |
| `ask_assistant` | 没有这个参数 | `app`：已安装的个人助手应用完整显示名 | `prompt`：提问或追问正文（非空白，`1..1000` 字） | `new_chat`：开启新对话写 `true`，延续当前对话写 `false` |
| `continue_activity` | 没有这个参数 | 没有这个参数 | `reason`：继续原因或 `null`（非空时 1 至 200 字） | 没有这个参数 |
| `lookup_targets` | 没有这个参数 | `kind`（`location`/`app`/`product`/`null`）与 `keyword`（检索词或 `null`） | `limit`（1 至 30）与 `offset`（`>= 0`） | 没有这个参数 |

出行只有一个动作 `travel`，出行方式写在 `detail`：引擎自带步行，其余方式由数据集在 `travel-method.jsonl` 里定义（见[资源引擎](03-resource-engine.md)的「出行方式」），没有这个文件的环境包里人物只能步行。
`travel` 的 `detail` 只在出行方式的名称里解析；`walk`、`drive`、`take_taxi`、`take_bus` 不再是动作。
功能 app 由引擎选择，不供人物点选。

名称解析保留人物原始写法，以已登记的完整显示名解析，不按内容含义创造对象或动作，写得不准时返回候选而不替换。`prefer` 例外，它只是意向，见下文。
`action` 由枚举保证，表外值按参数错误拒绝并给出全部允许值。`target` 解析到对象：出行与主工具的 interact 只认地点，
购买只认商品，副工具的 interact 只认登记了内容的内容 app，睡眠的 `target` 不做名称解析；`search_world` 的 `query` 与 `ask_assistant` 的 `prompt` 均为自然语言正文，不做商品或地点名称解析。
`ask_assistant` 的 `app` 由 `resolve_assistant_app` 在 `catalog.assistant_app_ids` 对应的个人助手应用显示名列表中执行精确与无损归一匹配（`object_labels.resolve_name`）：环境未安装任何个人助手应用时报定位在 `("app",)` 的 `ACTION_NOT_OFFERED`；唯一命中个人助手应用时返回对应 `app_id`（写法变化记入 `details.resolved`）；匹配多个个人助手应用时报定位在 `("app",)` 的 `NAME_AMBIGUOUS` 并返回各匹配应用的完整 `ask_assistant` 候选调用；未命中个人助手但匹配已知内容 app 或功能 app 时报定位在 `("app",)` 的 `ACTION_NOT_OFFERED` 并返回已安装个人助手候选，其余未知名称报定位在 `("app",)` 的 `NAME_NOT_FOUND` 并返回近名或已安装个人助手候选。反之，`name_book` 将未与可打开内容应用重名的个人助手应用登记为 `ASSISTANT_APP_KIND = "assistant_app"`：若人物误调 `start_side_activity(action="interact", target=["ChatGPT"])`，当场返回 `ACTION_NOT_OFFERED` 引导改调 `ask_assistant`；同时 `business_feedback._affected_fields` 按 `("task_name", "goals", "query", "app", "target")` 次序将 `ask_assistant` 的领域拒绝定位至 `("app",)`。
`detail` 的名称解析仅用于 `start_main_activity`（`travel` 的出行方式名称与地点 `interact` 的内容单元名称），在该对象该动作列出的名称里先精确匹配，再按无损归一（全半角、括号、空白）逐级放宽，唯一才受理，写法实际变化时记入 `details.resolved`。引擎不默认步行，不替人物换成相近的方式，也不替人物补一件事；
出行的 `detail` 缺失、找不到或有歧义时这次出行不开始，候选是 `action` 为 `travel`、`target` 为目的地显示名、`detail` 为出行方式名称的完整调用。`start_side_activity(interact)` 的 `detail` 是自由意图短语，不做对象或内容标题名称解析，由按需内容过滤粗召回与 `ContentFilterRunner` 消费。

`prefer` 不走名称解析。它只在下单 app（定义见[资源引擎](03-resource-engine.md)「app、内容与候选呈现」）的名称里用与 `detail` 相同的规整判断，唯一对上的那个就是意向 app。写的是不存在的名称、功能 app、个人助手 app、不卖东西的内容 app，或规整后对上多个，都按没有意向处理：不退回，不给候选，不记 `details.resolved`，不算名称类拒绝。`prefer` 每次都要写，没有想法写 `null`，空白字符串按参数错误退回；`start_side_activity` 的 `action` 是 `interact` 时必须是 `null`，否则按参数错误退回，原因是 `prefer must be null when action is interact`。意向在购买里怎样用见「购买、付款与收货」，在搜索里怎样用见「出行、内容与搜索」。

| 结果 | 拒绝码 | 定位与允许值 |
| --- | --- | --- |
| 对象名找不到或对应多个对象 | `NAME_NOT_FOUND`、`NAME_AMBIGUOUS` | `target`（`ask_assistant` 定位在 `app`），副工具定位到数组里的那一项 |
| `detail` 找不到或对应多个名称 | `NAME_NOT_FOUND`、`NAME_AMBIGUOUS` | `detail`；允许值是该对象该动作列出的全部名称 |
| 对象在这个工具下不提供该动作（含用 `start_side_activity` 打开个人助手 app 或在 `ask_assistant` 中填写非个人助手 app） | `ACTION_NOT_OFFERED` | `action`（`ask_assistant` 定位在 `app`）；允许值是该对象在本工具下提供的动作或已安装个人助手候选 |
| `target` 里的名称唯一对上一个只用于下单的 app：打开、购买或主工具一字不差写了都一样 | `ACTION_NOT_OFFERED` | `action`；允许值为空，没有候选。`why` 是 `Write <app 全名> in prefer of purchase or search_world, not in target: this app only takes orders and has no content to open.`，`expected` 是 `A target that the written action accepts is required; an app that only takes orders is written in prefer.` |

对不是当前地点的地点写 interact、把当前地点写成出行目的地，都只得到 `ACTION_NOT_OFFERED`。
候选是可以照抄提交的完整调用 `{tool, arguments, note}`，至多三条；购买的候选只替换数组里出错的那一项。
副工具的候选恒为 `action`、`target`、`detail`、`prefer` 四个键：仅当原请求来自 `start_side_activity` 且候选动作是 `interact` 时，`detail` 照被退回请求原样保留，其余情况（包括 `purchase` 以及从 `start_main_activity` 改写为副工具的候选）`detail` 一律为 `null`（防止地点动作的 `detail` 泄漏进副工具候选）；候选动作是 `purchase` 时 `prefer` 照被退回请求原样带上，是 `interact` 时为 `null`。只用于下单的 app 不会成为近名候选。
名称类纠错发生在个人沙盒 `AgentSandbox` 与宿主校验内，结果直接以 `tool` 消息回传同一 `AgentLoop` 进程内纠偏，不耗用模拟时间。

主槽位与副槽位是引擎限制同一时刻最多做两件事的两个位置，一个槽位同一时刻只放一项活动。

| 槽位 | 放什么 | 新开始的活动由谁放进来 |
| --- | --- | --- |
| 主槽位 | 出行、睡眠、在地点做事 | 只有 `start_main_activity` |
| 副槽位 | 购买、搜索（`ActivityKind.SEARCH`）、个人助手（`ActivityKind.ASSISTANT`）、用内容 app | `start_side_activity`、`search_world` 与 `ask_assistant` |

进行中和刚结束待收尾的活动占槽位，暂停的活动不占。搜索与个人助手分别在计划结束时刻执行完 `LLM Search Session` 或 `AssistantSessionRunner` 后立即结算并写回 `concluded_at = current_time`，不留待收尾阶段，即刻让出副槽位。睡眠占主槽位，并要求副槽位没有进行中或待收尾的活动（也不得存在未结束的挂起搜索或个人助手咨询）；
睡着时不能开始或恢复副槽位活动。新开始才受开始工具约束，恢复用 `report_status`：点名暂停的活动，它回到原来的槽位，
该槽位须空着。地点系列换集和内容 app 休闲浏览沿已审队列 `approved_queue` 顺播下一条都留在原活动、原槽位，不经开始工具。

| 组合 | 能否同时进行 |
| --- | --- |
| 在地点做事 + 用内容 app | 可以 |
| 在地点做事 + 购买 | 可以，到店、外卖、快递都行 |
| 在地点做事 + 搜索 | 可以，但 `search_world` 独立提交并在受理时挂起当前唤醒会话 |
| 在地点做事 + 个人助手 | 可以，但 `ask_assistant` 独立提交并在受理时挂起当前唤醒会话 |
| 出行 + 用内容 app | 可以；出发前已在用的 app 可以带着走，也可以与出发同组开始 |
| 出行 + 购买 | 按履约方式而定，见「购买、付款与收货」 |
| 出行 + 搜索 | 不可以：人在路上不能发起搜索，搜索未结束或挂起状态未解决前不能出发 |
| 出行 + 个人助手 | 可以：人在路上随时可调用 `ask_assistant` 打开个人助手咨询；等待个人助手回复期间若因外部事件提前唤醒，进行中的个人助手也**不阻断出发**（`_keeps_here` 为 `False`） |
| 出行、睡眠、在地点做事之间两两组合 | 不可以，同占主槽位 |
| 睡眠 + 任何副槽位活动 | 不可以 |

开始组是模型同一次回复里的两个开始工具调用（`start_main_activity` 与 `start_side_activity` 各一次，先后不限）。`search_world`、`ask_assistant` 与 `continue_activity` 不参与开始组，各自只能单独提交，严禁与 `START_TOOLS`、`CONTROL_TOOLS` 或只读查询混批。
`continue_activity` 受理时按顺序执行两项前置检查：若存在任何待收尾活动（`activity_control.pending_conclusions` 非空），以 `ACTIVITY_CONCLUSION_REQUIRED` 拒绝；若当前没有任何进行中活动（`not active_activities(state, agent_id)`），以 `ACTIVITY_PRECONDITION_UNMET` 拒绝（禁止无活动空转）。受理后不改变活动槽位与身体资源状态，记录 `action_requested`、`action_accepted` 与 `action_result`（`status="completed"`，`data` 含维持中的 `activity_ids` 与可选 `reason`），返回 `ToolDispatchResult(accepted=True, terminal_exit=True, suspended=False)`。静默 `continue_activity`（唤醒提交窗口内仅有受理的 `continue_activity`、无已结算事实且 `reason is None` 与 `self_note is None`）在 `entries.py` 中过滤为 `TodayEntry | None = None` 并照常推进窗口下界；携带非空 `reason` 时渲染 `"续行：<reason>"` 并按主活动推导类别。

`lookup_targets` 在 `AgentSandbox` 内存中以零耗时、零足迹方式检索并分页返回当前城市可达地点、全部内容 app 或当前城市门店商品，不消费槽位、不推进时钟、不写事件也不改变世界状态，可与 `search_memory`、`recall_task_summary` 同批并行调用（严禁与 `START_TOOLS`、`search_world`、`ask_assistant`、`continue_activity` 或 `CONTROL_TOOLS` 混批）：
- `location`：当前城市全部地点及当前地点一步直达的异地枢纽，按直达可达性与显示名称排序；
- `app`：目录全部内容应用（`app.role == "content"` 且目录含对应内容），按应用名称排序；
- `product`：当前城市在售店铺商品（`discovery.product_bindings(layer)`），按商品名称排序；
- `kind is None`：按 `("location", "app", "product")` 顺序合并并按 `keyword`（忽略大小写子串匹配名称、类别、商品 `summary`、动作描述或时段摘要）过滤后分页切片 `[offset : offset + limit]`。
返回 `{"ok": true, "result": {"total": total, "has_more": offset + len(targets) < total, "next_offset": ..., "targets": [...], "loaded_count": len(targets)}}`（每项由 `_binding_target` 叠加 `intrinsic_refusal` 与 `compact_render` 压缩构造，严禁出现 `location_id`、`app_id`、`goods_id` 等黑名单键）；`AgentSandbox` 将命中条目的 `(kind, object_id)` 有序去重并入 `self._loaded_target_keys` 并同步刷新沙盒基准 `tool_layer`（持久化到 `DaySessionState.loaded_target_keys`，直至日内 Compaction 或跨日重置清零）。`search_world` 保持绝对正交：占副槽位、消耗 180–420 秒并执行 `LLM Search Session` 与 `Fact Guard`。
沙盒为每次开始动作登记一条请求，同一开始组的动作成一组，在同一个沙盒世界副本上整组核验。

```mermaid
flowchart LR
    Reply["模型的一次回复"] --> Main["start_main_activity 至多一次"]
    Reply --> Side["start_side_activity 至多一次"]
    Main --> Group["登记为同批开始组"]
    Side --> Group
    Group --> Check{"同一个沙盒世界副本上整组核验"}
    Check -->|"全部成立"| Start["副活动与主活动同一时刻开始，各自更新沙盒并退出唤醒"]
    Check -->|"任何一项不成立"| Reject["丢弃本组临时修改，将拒绝结果写入 tool 消息继续当前 AgentLoop"]
```

核验读请求前的沙盒世界，与出发同组的购买报价、收货地点和在场判断都按出发前的停留地点算。购买的报价按这条调用认出的意向 app 计算，核验与受理是同一条路线。
整组成立后派发，次序与两条调用的先后无关：主调用是出行时先取一次出发前的停留地点留给副活动的派发，再结束当前停留、开始路上会话，再开始副活动，再开始主活动。
每条动作恰好开始一项活动，活动回链开始它的那条动作。
任何一项不成立时整组不开始活动、不扣款、不消耗随机选择，顶层拒绝码取下表次序里第一条不成立的检查，并将拒绝与观察差量返回当前 `AgentLoop` 供人物即时改选。

| 检查（按次序） | 拒绝码 | 何时不成立 |
| --- | --- | --- |
| 请求形状 | `ACTION_REQUEST_INVALID` | 任一调用不通过请求模型 |
| 待收尾 | `ACTIVITY_CONCLUSION_REQUIRED` | 有刚结束而未收尾的活动 |
| 名称 | `ACTION_REQUEST_INVALID` | 任一调用名称解析失败 |
| 指名商品 | `SUPPLY_NOT_FOUND` | 购买数组里未展示的名称在全量商品中找不到唯一商品 |
| 同槽位占用 | `RESOURCE_CONFLICT` | 某条调用要占的槽位已有进行中的活动 |
| 睡眠约束 | `RESOURCE_CONFLICT` | 主调用是 `sleep`，而副槽位有进行中或待收尾的活动，或同组还有副调用 |
| 主调用的对象条件 | 按动作 | 出行：有进行中的到店购买或进行中的搜索（`ActivityKind.SEARCH`；进行中的个人助手 `ActivityKind.ASSISTANT` 不阻断出发），或路线检查不通过；在地点做事：见「出行、内容与搜索」；睡眠：见下文 |
| 副调用的对象条件 | 按动作 | 购买：逐份报价（按带意向的路线）的拒绝按数组次序取第一条，到店购买不能与出发同组；用内容 app：此刻没有合格内容，见「出行、内容与搜索」；独立提交的搜索与个人助手条件分别见「搜索（search_world 与 LLM Search Session）」与[个人助手](#simulation-engine-个人助手) |
| 余额 | `INSUFFICIENT_FUNDS`、`INSUFFICIENT_TRAVEL_FUNDS` | 余额少于全部货款、各配送组运费与同组车费之和；没有同组购买时少于车费；货款与运费按带意向的路线算，意向让商品分到两家店时多出的运费计入总额，不为余额放弃意向 |

整组只给一份拒绝，每条动作各写一条内容相同的拒绝结果。开始组有两条调用时 `reason` 末尾追加一句
` Neither start request was started.`（前面一个空格），只有一条调用时不追加。
明细只写在负责的调用上，路径以该调用在回复里的真实位置开头，没有问题的调用不出明细；世界条件造成的拒绝没有 `fix`。
同槽位占用的原因点名占用者：`The first activity slot is occupied by <活动名>.` 或
`The second activity slot is occupied by <活动名>.`；占用者此刻能暂停时下一步是 `Conclude or pause <活动名> first.`，
否则是 `Conclude <活动名> first.`，能否暂停见本节末尾。
睡眠约束的原因是 `Sleep requires the second activity slot to be empty.`。副槽位已被占时，占用者此刻能暂停时下一步是
`Conclude or pause the second activity first.`，否则是 `Conclude the second activity first.`，例如占着副槽位的是购买、搜索或个人助手；
冲突来自同组的副调用时没有下一步，改法是单独提交 `start_main_activity`。

睡眠由人物写时长：`target` 是 10 到 720 的整数分钟，只写数字，全角数字与空白先归一；
带单位、小数、正负号或越界的写法都拒绝，引擎不换算、不取整、不截断。
请求不写地点，睡在人物当前停留的地点；睡眠准入依次核验可睡资格、营业时段、住宿凭状态（`sleep_consumes_state`）与生理困意/跨日欠觉边界：

- **不可睡地点的同城就近引导**：当前地点 `sleepable` 为假时以 `ACTIVITY_PRECONDITION_UNMET` 拒绝（`unmet` 为 `sleepable_location`），优先在当前停留城市（`location.city_id`）内按下列优先序给出指引，只有当前城市既无自有住处也无任何酒店时再指往最近的可睡城市：
  - 本城已有处于有效期内的酒店（`current_time < agent.lodging_stays.get(location_id, 0)`）→ `next_step` 指引前往该酒店；
  - 本城标有 `is_home: true` 且 `sleepable: true` 的自有住处 → `next_step` 指引前往该住处；
  - 本城声明了 `sleep_consumes_state` 且人物当前持有该状态（`callback_states[state] >= 1`）的酒店 → `next_step` 指引前往该酒店；
  - 本城声明了 `sleep_consumes_state` 的酒店（当前状态为 `0`）→ `reason` 追加 `state_unavailable_reason` 提示购买对应的房晚商品，`next_step` 指引前往该酒店；
  - 当前城市既无自有住处也无酒店 → `next_step` 指引前往最近一座拥有 `sleepable: true` 自有住处或酒店的城市（同优先级按全图最短距离最小、同距按 `location_id` 升序；跨城时优先自有住处，其次酒店）。
- **营业时段**：声明了 `opens` 的地点关门时不能开始睡眠，以 `LOCATION_CLOSED` 拒绝；关门只卡开始，睡着后到了关门时刻照常睡到计划结束。
- **商业酒店房晚有效期与凭状态扣减（`AgentState.lodging_stays`）**：`AgentState` 维护持久化映射 `lodging_stays: dict[str, int]`（`location_id -> checkout_epoch`）。在声明了 `sleep_consumes_state` 的商业住宿地点请求 `sleep` 时：
  - 若 `state.current_time < agent.lodging_stays.get(location_id, 0)`，说明仍在该酒店已核销房晚的入住有效期内，直接准入且**不再扣减状态**（同一入住窗口内的午休与回店夜宿不重复扣费）；
  - 否则校验 `agent.callback_states[location.sleep_consumes_state] >= 1`：不足时以 `ACTIVITY_PRECONDITION_UNMET` 拒绝，沿用共享 `state_unavailable_reason`（按 `goods_id` 升序汇总该状态 `reset_on_goods` 与 `gain_on_goods` 的并集商品名以 ` or ` 连接）；
  - 扣减成立开始睡眠时，在同一事务内将该状态减 `1`（写出 `ConsumeOnStartResult(content_id=None)`，由 `AgentSandbox` 与 `BarrierMerger` 共用的 `_start_effects` 按实际动作绑定 `CallbackCause("action", "sleep", ...)` 与锚点 `<action_id>:consume`），并按本地钟面 `06:00` 日切规则写入 `lodging_stays[location_id] = checkout_epoch`：入住当地时刻在 `00:00` 至 `05:59` 之间设 `checkout_epoch` 为**当日 `12:00:00`**，在 `06:00` 及以后设为**次日 `12:00:00`**。
  - 入住有效期内即使睡着跨越 `12:00:00` 也照常睡到计划结束、不打断当次睡眠；在 `12:00:00` 及之后再次新开睡眠时有效期已过，须重新核验并扣减 `1` 点状态。
- **生理困意、生物夜迟滞与非生物夜小憩上限**：上述地点条件均成立后，若所写时长超过 `45` 分钟（`AWAKE_NAP_MAX_MINUTES = 45`），按观察同源本地时刻核验长睡资格（`long_sleep_allowed`）：当困意进入「有点乏」及以上（`sleepiness >= 0.80`）、存在至少一刻钟跨日净欠觉（`max(0, sleep_deficit_hours - sleep_need_hours) >= 0.25` 小时），或本地时刻处于锚定每日睡眠需要量的生物夜睡眠窗口 `[chronotype_midsleep - (sleep_need_hours / 2 + 1.25h), chronotype_midsleep + sleep_need_hours / 2]`（`BIOLOGICAL_NIGHT_ONSET_BUFFER_H = 1.25`，`in_biological_night(hour, sleep_need_hours, midsleep_hour)`）且困意仍在迟滞维持下界之上（`sleepiness >= 0.15`，`NOCTURNAL_HYSTERESIS_MIN = 0.15`）时，完整开放 `10` 至 `720` 分钟；否则按是否已进入生物夜分两条以 `ACTIVITY_PRECONDITION_UNMET` 拒绝（`unmet` 均为 `sleepiness`）：
  - **生物夜开始之前（`not in_biological_night(...)`）**：经 `sleep.biological_night_onset_clock(sleep_need_hours, midsleep_hour)` 计算向生物夜内取整的首个满足整分本地钟点 `HH:MM`，拒绝原因明确告知生物夜长睡窗口于 `<HH:MM>` 开放（除非此前已进入有点乏或存在跨日净欠觉）且身体此刻清醒，下一步引导先做其他活动待到 `<HH:MM>` 或犯困后再长睡，或先小憩至多 `45` 分钟；
  - **已进入生物夜但刚睡醒毫无睡意（`in_biological_night(...)` 且 `sleepiness < 0.15`）**：拒绝原因告知刚睡过、睡眠压力已接近醒来阈值，下一步引导先做其他活动恢复睡意后再长睡，或至多小憩 `45` 分钟（不再误报已过去的开窗钟点）。
  惯常入睡前 `2` 至 `3` 小时的禁睡维持带仍严格由 `sleepiness >= 0.80` 门控；`10` 至 `45` 分钟的小憩照常放行（因此可睡且营业中的地点在工具层 `sleep` 行仍保持 `available: true`）。

```mermaid
stateDiagram-v2
    state "未激活房晚 (需 callback_states >= 1)" as Unchecked
    state "入住有效期内 (current_time < checkout_epoch)" as ActiveStay
    state "退房过期 (current_time >= checkout_epoch)" as ExpiredStay

    [*] --> Unchecked
    Unchecked --> ActiveStay: "sleep 开始扣 1 点状态 (06:00 日切设为当日或次日 12:00)"
    ActiveStay --> ActiveStay: "有效期内再次 sleep (午休或夜宿) 直接放行不扣点"
    ActiveStay --> ExpiredStay: "时钟到达或越过 checkout_epoch (睡着中的一觉不断)"
    ExpiredStay --> ActiveStay: "再次新开 sleep 需状态 >= 1 并重新扣 1 点设新退房界"
```

睡眠在计划结束或睡中自然醒边界结束。计划结束在受理时定下：开始时刻加写的时长，再加多睡的时长；睡中若已睡满至少 `45` 分钟、睡眠不足账归零（`sleep_deficit_hours <= 0`）且 Borbély 睡眠压力降至当前时刻的醒来阈值及以下（`S(t) <= L(t)`，`is_naturally_awake`），则在早于计划结束的首个满足整秒（`natural_wake_seconds`）自然醒来并结束该睡眠活动（`status = "completed"`、`boundary_type = "natural_wake"`，终局说法为「自然醒」，仍以 `planned_end` 与 `session_open` 唤醒人物）。睡过头的时长说明仅在最终实际睡眠时长超过所写时长至少 1 分钟时展示。
会不会睡过头按这一觉开始的那一刻判定：受理时从开始时刻往回数 24 小时，合计本人在这 24 小时里睡了多久。
刚开始的这一觉不算在内，写多长都不影响判定；此前每段已结束的睡眠只计落在窗口内的那一截。
窗口早于运行开始时，按人设假定人物在惯常起床时刻
（睡眠中点加每日睡眠需要的一半）睡醒、此前睡满每日睡眠需要，只假定这一段，更早的时间按没睡算。
合计不足 4 小时才取随机流（键见[配置](08-configuration.md#configuration-随机键)）：先抽一位，
抽中再抽 20 到 60 的整数分钟作为多睡的时长；恰好 4 小时不抽。规则只看这 24 小时里睡了多久，不看欠的觉和每日睡眠需要。
每段睡眠只判一次，延长后的计划结束不再判；12 小时只限制人物写的数，多睡的那段不受它限制，一段睡眠最长 780 分钟。

下表以每晚 00:10 睡到 08:00 的人物为例，各行互不相关，除写明的以外此前都照常睡。

| 例子 | 开始时刻往回 24 小时里的睡眠 | 合计 | 结果 |
| --- | --- | --- | --- |
| 照常的一夜：00:10 睡 470 分钟 | 前一晚 00:10 到 08:00 | 7 小时 50 分 | 08:00 按时醒 |
| 办公室午睡：13:00 睡 60 分钟 | 当天 00:10 到 08:00 | 7 小时 50 分 | 14:00 按时醒 |
| 照常睡过一夜后熬到 01:00，睡 180 分钟 | 前一晚的睡眠落在窗口内的 01:00 到 08:00 | 7 小时 | 04:00 按时醒 |
| 上一行的短夜之后，当天 13:00 午睡 60 分钟 | 当天 01:00 到 04:00 | 3 小时 | 可能睡过头：一半 14:00 醒，一半 14:20 到 15:00 之间醒 |
| 同一个短夜之后白天没有再睡，次日 00:10 睡 470 分钟 | 短夜的 01:00 到 04:00 | 3 小时 | 可能睡过头：一半 08:00 醒，一半 08:20 到 09:00 之间醒 |
| 照常睡过一夜后通宵到 08:00，再睡 180 分钟 | 上一次睡眠恰在窗口起点 08:00 结束，计 0 | 0 | 可能睡过头：一半 11:00 醒，一半 11:20 到 12:00 之间醒 |
| 前一晚只睡 03:00 到 06:00，中午 12:00 睡 30 分钟 | 当天 03:00 到 06:00 | 3 小时 | 可能睡过头：一半 12:30 醒，一半 12:50 到 13:30 之间醒 |
| 前一晚只睡 02:00 到 06:00，中午 12:00 睡 30 分钟 | 当天 02:00 到 06:00 | 4 小时整 | 12:30 按时醒 |
| 运行从周一 08:00 开始，人物惯常 08:00 起床、每日睡眠需要 8 小时；周一 13:00 午睡 60 分钟 | 运行开始前的假定睡眠，周一 00:00 到 08:00 | 8 小时 | 14:00 按时醒 |

照常睡过一夜之后只睡三小时的那一夜自己按时醒，可能多睡的是它之后的一觉；那一觉写多长都一样，写 720 分钟并睡过头时活动长于 12 小时仍被接受。
写的时长和多睡的时长分别记在睡眠活动的 `data.declared_duration_seconds` 与 `data.oversleep_seconds`，
随受理结果的活动快照进入事件；恢复和重放读已写下的值，不再抽。到点时刻不是边界，那一刻不产生事件也不提供决策，
人物事先不知道这一觉会不会睡过头。身体按实际睡的时长结算，多睡的那段同样补觉。
睡过头的睡眠结束后，它的客观进度写成「已做约 8.5 小时，比打算的多睡了 40 分钟」，
收尾后的已结算文字用「比打算的多睡了 N 分钟」代替「按计划结束」；没有睡过头的仍写「按计划结束」。

开始工具之外的零耗时世界请求是 `report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan` 四个控制工具，
完整工具清单与一次回复的批次形状见[人物](06-agent.md)。
在地点做事和用内容 app 可以暂停，出行、睡眠、购买、搜索、个人助手不能；已结束活动必须由人物收尾，搜索与个人助手除外，二者到期完成时即自动结算并让出副槽位（`activity_control.finished_at` 对 `kind in {SEARCH, ASSISTANT} and status == COMPLETED` 不归入待收尾；未到期前若因外部事件提前唤醒，两者均允许调用 `conclude_activity` 提前取消，立即清空 `suspended_loop = None` 且不触发子会话模型调用）。
此外，正在进行中的**跨城出行**（`origin.city_id != destination.city_id`）禁止在到达前调用 `conclude_activity` 提前结束跳回出发枢纽：提交时以 `ACTIVITY_PAUSE_UNAVAILABLE` 拒绝，工具层活动目标行同步将该活动的 `conclude_activity` 标为不可用；同城出行（`origin.city_id == destination.city_id`）仍可提前结束回到出发地。

一次内容 app 使用进行中，在任何一次唤醒里都可以暂停（无论单次目的查看还是休闲顺播，均不受地点活动 180 秒临近结束限制）。
在地点做的事快做完时只能结束，不能暂停：进行中的在地点做的事离计划结束不足 180 秒时，`pause_activity` 以 `ACTIVITY_PAUSE_UNAVAILABLE` 拒绝，
世界不变；恰好还剩 180 秒可以暂停。`conclude_activity` 不受这条限制，任何时候都可以用它结束，也可以什么都不做等它做完。
计划结束取活动此刻的计划结束：系列按正在做的这一集算，恢复后的活动按恢复时重排的计划结束算。
整段计划时长不足 180 秒的在地点做的事从开始就不能暂停。

拒绝的文字看这一集做完之后活动会不会接着做下一集：会接的说正在做的这一集快做完、之后接下一集，其余的说活动快做完。

| 字段 | 会接着做下一集 | 其余 |
| --- | --- | --- |
| `error_code` | `ACTIVITY_PAUSE_UNAVAILABLE` | `ACTIVITY_PAUSE_UNAVAILABLE` |
| `reason` | `<活动名> cannot be paused while its current episode ends in under three minutes; it then continues with the next episode.` | `The activity <活动名> ends in under three minutes and cannot be paused.` |
| `next_step` | `Conclude <活动名>, or keep it running.` | `Conclude <活动名> or let it finish.` |
| `fix` | `Conclude this activity or keep it running instead.` | `Conclude this activity or let it finish instead.` |

会不会接着做下一集与系列接续用同一个函数 `content_select.next_episode`（见「出行、内容与搜索」的接续顺序）：
把当前这一集此刻的完成轮数加一当作做完后的轮数，并传入当前停留地点与本地时刻 `(stay_location, local_moment)`；找得到此刻满足前提且未受 `repeatable: false` 轮次限制的下一集就是会接，使暂停临近结束提示与实际接续完全同源。工具层活动目标行的 `pause_activity` 一行和提交后的拒绝都经
`activity_control.control_refusal` 取这段文字，一字不差。一次 app 使用不受 180 秒的限制，走不到这条拒绝。

能否暂停只有一处判定，`activity_control.pausable`：活动进行中、是 interact，并且是一次 app 使用（活动私有数据 `app_id` 非空）或离计划结束不少于 180 秒。
暂停的受理、工具层活动目标行里 `pause_activity` 的 `available` 与 `reason`、同槽位占用和睡眠约束的下一步写不写「暂停」、
槽位不够和恢复时占用冲突的下一步写不写「暂停」，读的都是它，所以人物看到的说明和沙盒结算的结果不会不一致。
在地点做的事暂停的那一刻因此至少还剩 180 秒。不到一分钟的余量仍会出现在 app 内容上：人物在一条 app 内容快放完时暂停，或用 `conclude_activity` 结束它，
没看完的那一点留在共享进度里，恢复时或下次被挑中照样从那里接着放，开始时不对余量设下限。在地点做的事用 `conclude_activity` 结束就记为做完，不留余量，见「出行、内容与搜索」。

## 出行、内容与搜索

出行使用受方式约束的图上路径：自带的 `walking` 与 `city_wide: true` 的方式在「全部城市的同城自由街区边（未声明 `travel_method_ids`）与显式列出该方式的声明边（含跨城与同城限定边）」并集子图上取确定性最短路，支持门到门多跳跨城与跨城步行，等长时取完整地点元组字典序最小的一条；
`city_wide: false` 的方式（如高铁、航班、摆渡专车）不得在自由街区边上寻路，也不参与多跳串联中转，只能走起终点之间显式包含它的单条声明边。
受理时冻结路径、距离、出行方式的身份、天气系数（`trip_weather_factor` 取路径途经全部去重城市当日天气系数的最小值，对全部方式生效、无天气豁免）、用时和车费，之后天气变化不改写已受理的行程；
恢复时按同一出行方式与冻结天气系数重算并核对，不符报 `Persisted travel plan does not match the published graph`。
用时与车费按[交换引擎](02-exchange-engine.md)的两条公式由所选出行方式的速度和价格算出；车费在出发受理时支付，余额不足以 `INSUFFICIENT_TRAVEL_FUNDS` 拒绝，原因 `The caller's available balance is below the route fare.`。
同一开始组里出发并购买时，开始前的余额核对用所选出行方式的车费。
不能把途中地点改成目的地。到达按真实计划结束时间登记，不提前结束同行的购买或内容活动；跨城出行到达目的枢纽并提交后切换停留会话、工具层城市视野及环境层城市天气。

核心常驻工具层出行视野与门户提示按当前停留地点所属城市隔离，并由顶层 `工具层.gate` 统一承载槽位、睡眠、在途与待收尾全局约束：
- **可见地点集合（`_target_visible` 核心常驻过滤）**：人物停留时，工具层仅收入满足以下任一条件的地点：人物当前所在地点（`agent.location_id`）、居住地（`home_location_ids[agent_id]`）或工作地点（`workplace_location_ids[agent_id]`，非 `None` 时）、当前所在城市全部驿站（`location.kind == "parcel_station"` 或目录定义的包裹自提站）及具备跨城直达出边的城市枢纽（`bool(graph.intercity_edges_from(location_id))`）、从当前地点存在跨城声明直达边的异地枢纽，以及位于本周期 `DaySessionState.loaded_target_keys` 中的地点（`("location", object_id)`）。其余同城与非邻接异地地点不占常驻篇幅，可通过 `lookup_targets` 零耗时按需加载，且 `catalog_bindings` 保留全量目录供名称解析直呼。
- **可选出行方式**：凡从当前位置经 `Graph.shortest_route(origin, destination, method_id, method.city_wide)` 存在有效路径的方式均展示（自带步行在前，其余按 `travel_method_id` 升序）：同城其他地点开放步行、`city_wide: true` 方式及该两点直连声明边允许的 `city_wide: false` 方式；直连异地枢纽与经 `lookup_targets` 载入的可达异地地点下展示所有对该起终点存在最短路的方式（连续路网多跳自驾/步行或单跳干线）。每行带车费、按路径途经全部城市较差天气系数算出的用时和「轻松」或「费力」（当路线按当前天气用时超出单日上限报 `ROUTE_DURATION_INVALID` 时，车费与用时为 `null`，保留体力说法与不可用原因）：体力档位是 `idle`、`light` 的方式写轻松，`moderate`、`heavy` 的方式和步行写费力。路线用时超出单日上限、余额不够付车费、途经限定边发车窗口外或累计票证状态不足的方式照样列出，标为此刻不可用，原因与受理一致；行级 `available` 与 `reason` 通过 `admission.intrinsic_refusal` 仅评估目标自身固有条件（跳过待收尾与全局槽位/睡眠检查）。关闭的地点照旧可以前往（受边 `opens` 发车窗口限制的限定边见下文）。
- **本城枢纽门户说明**：当前城市中连有跨城声明边的地点，其工具层 `state` 在营业时段之后自动追加 `；城际可达：<dest1>（<method1>、<method2>）、...`，按目的地点 `location_id` 升序排列。

出发受理（`_travel_refusal`）按下表次序检查对象条件，先遇到不成立的项即给出拒绝（紧接整组其余槽位与余额检查规则）：

| 次序 | 检查项 | 拒绝码与细节 |
| --- | --- | --- |
| 1 | `_keeps_here` 原地留守检查 | 有进行中或未解除挂起的搜索（`ActivityKind.SEARCH`），或含到店（`FulfillmentKind.PICKUP`）记录的购买活动时，报 `ACTIVITY_PRECONDITION_UNMET`（`Conclude <活动名> before departure.`） |
| 2 | 路径与方式可达检查 | 若所选方式对 `(origin, destination)` 不存在 `shortest_route`：存在直接限定声明边时按该边允许方式报 `ACTIVITY_PRECONDITION_UNMET`（`unmet=("travel_method",)`）；否则跨城时，若所选方式 `city_wide: true` 且存在其他已登记方式可达该目的地，按可达方式报 `ACTIVITY_PRECONDITION_UNMET`（`Travel using <可达方式>.`），其余（含 `city_wide: false` 或全方式均不可直达/多跳）按 `next_hub_toward` 报 `ACTIVITY_PRECONDITION_UNMET`（`Travel to <hub display_name> first.`，`unmet=("travel_route",)`）；同城 `city_wide: false` 非直连报方式不可用 |
| 3 | `planned_trip` 时长范围检查 | 按路径途经全部城市最小天气系数计算出的整段时长不在 `[1, 86400]` 秒内时，报 `ROUTE_DURATION_INVALID` |
| 4 | 路径途经限定边 `opens` 窗口检查 | 按 `trip.path` 行进顺序逐条核验途经限定声明边的 `opens`，任一边此刻未开放即报 `LOCATION_CLOSED`（指明该段起终点，复用 `content_prerequisite.time_phrase` 写明今日或未来七日窗口） |
| 5 | 路径途经限定边 `consumes_state` 累计状态检查 | 按 `trip.path` 行进顺序汇总各途经限定声明边所需 `consumes_state` 点数，若任一状态 `agent.callback_states[state] < 累计需求次数`，报 `ACTIVITY_PRECONDITION_UNMET`，原因复用共享 `state_unavailable_reason`（按 `goods_id` 升序以 ` or ` 连接 `reset_on_goods` 与 `gain_on_goods` 并集商品名） |

路径上每条声明了 `consumes_state` 的限定边在出发受理成立的同一次提交中按行进顺序逐条将本人对应状态减 `1`，各自写出 `ConsumeOnStartResult(content_id=None)`，并由 `AgentSandbox` 与 `BarrierMerger` 共用的 `_start_effects` 绑定 `CallbackCause("action", "travel", ...)`（锚点 `<action_id>:consume`）。

出行活动保存所用出行方式的 `travel_method_id`，判断一项活动是不是出行只看它的动作是否为 `travel`。
行程身份是 `<起点>-><终点>:<travel_method_id>`，步行例如 `home->office:walking`。
同一个出行方式名称用在所有人物可见的地方：活动名为「<出行方式名称>前往<地点显示名>（M月D日 HH:MM 起）」，环境层路上的位置和已核验的到达句也用它，引擎不维护另外的说法。

导航 app 是绑定了某种出行方式的功能 app。一趟出行选一个，整趟不换：候选是绑定了这趟出行方式的功能 app 按 `app_id` 升序，
等概率取一个；没有候选的出行不记任何导航记录，也不做下面的抽取。随机键见[配置](08-configuration.md)。
导航此刻是否在前台保存在人物状态的 `navigation_foreground` 里，字段见[状态与序列化](09-io-formats.md)；
它不放进出行活动的私有数据，因为活动快照是人物可见事件的内容，导航 app 不能出现在那里。
规则只有一处，由 `navigation_foreground.settle_navigation` 在每次世界提交之前执行一次，屏障提交和时钟推进提交都一样；
它比较提交前的世界和待提交的世界，不读别的东西。「进行中的出行」指人物状态为 `active` 的出行活动，
「进行中的副槽位活动」指人物状态为 `active`、占副槽位的活动，也就是购买、用内容 app 或咨询个人助手（`ActivityKind.ASSISTANT`）。
搜索不会与出行同时进行（人在路上不能发起搜索，搜索未完成前不能出发）；个人助手可以在出发前开启后随人带着出发，也可以在路上直接开启、完成或提前取消，因此同样按副槽位活动参与导航前后台切换。

| 先后 | 条件 | 做什么 |
| --- | --- | --- |
| 先关闭 | 导航在前台，而待提交的世界里已没有这趟进行中的出行，或者有进行中的副槽位活动 | 当前时刻晚于打开时刻时写一条 `step` 为 `navigation` 的 `app_foreground`，区间从打开时刻到当前时刻；然后把导航置为不在前台 |
| 再打开 | 导航不在前台，待提交的世界里有进行中的出行、没有进行中的副槽位活动，这趟出行有导航候选 | 这趟出行是本次提交里刚开始的就打开；否则，提交前的世界里有进行中的副槽位活动（它在本次提交里停止了执行）时抽一位，抽到 1 打开，抽到 0 留在后台；其余情况不变 |

打开只把 `navigation_foreground` 写成这趟出行、选定的导航 app 和当前时刻，不写事件；事件只在关闭时写，长度为 0 的区间不写。

| 情形 | 结果 |
| --- | --- |
| 出发时没有进行中的副槽位活动 | 导航从出发那一秒起在前台 |
| 出发时已有进行中的副槽位活动，或同一开始组一起开始了一项 | 导航一开始不在前台，不记零秒区间；那项活动停止执行时抽一次 |
| 路上开始副槽位活动（用内容 app、买线上商品或调用 `ask_assistant` 咨询个人助手） | 导航在那一秒关闭 |
| 路上一项副槽位活动停止执行：做完（含 `complete_assistants` 完结个人助手）、人物提前结束、付款失败、被暂停；内容 app 沿 `approved_queue` 顺播下一条不算停止 | 抽一次（`navigation-return:{travel_activity_id}:{side_activity_id}`），一半概率回到前台；按真实停止的那一秒算，不等人物收尾 |
| 上一次没抽中，之后又有一项副槽位活动停止执行 | 再抽一次，每项活动一个键，每次都是一半概率 |
| 抽中后同一秒人物又开始一项副槽位活动 | 区间长度为 0，不写事件 |
| 副槽位活动与出行在同一秒结束 | 不抽，也没有可关闭的区间 |
| 到达、人物途中提前结束出行、运行截止 | 导航在那一秒关闭 |
| 已结束待收尾的副槽位活动被收尾 | 不是停止执行，不抽，导航不变 |

例：08:20:00 驾车出发，高德地图被选中；08:31:00 开始用哔哩哔哩，08:40:00 人物结束使用并抽中，08:50:00 到达。
08:31:00 写一条高德地图 08:20:00–08:31:00，08:50:00 写一条 08:40:00–08:50:00；没抽中时只有第一条。
同一轮里既出发又开始用哔哩哔哩、08:31:00 结束使用并抽中时，只有 08:31:00–08:50:00 一条。

人物每进入、每离开一个地点各写一条停留事件，字段和起因见[记录引擎](05-recording-engine.md)「事件与来源」。
`stay_records.stay_events` 与导航规则在同一处执行，同样只比较提交前后的世界：待提交的世界比提交前多出一段路上会话，
就为提交前进行中的那段停留写 `location_left`；多出一段停留会话就写 `location_entered`，
会话的 `opened_by_action_id` 为空的是按计划到达，非空的是同城出行途中提前结束、回到出发地。
运行开始时人物所在的那一段停留随世界创建的首次提交写一条 `run_start`；运行截止不写离开。

在地点做哪件事由人物点名。内容单元是人物能点名的一件事，单元名写在 `start_main_activity` 的 `detail` 里。

| 单元 | 单元名 | 单元键（排序用） | 包含的内容 |
| --- | --- | --- | --- |
| 独立内容 | 该内容的 `title` | 该内容的 `content_id` | 自身 |
| 系列 | `series.title` | 集号最小一集的 `content_id` | 各集，按集号升序 |

只有绑定到地点类型的内容形成单元，一个地点可点名的是绑定到它的 `kind` 的全部单元；系列各集的 `title` 不能点名。
点名后开始单元的下一条内容：独立内容是它自己，系列是完成轮数最少的各集里集号最小的一集。
点名总是从头做起，计划时长是这条内容的全长：做到末尾和被人物结束都把位置归零，位置非零的内容只属于一项进行中或暂停中的活动：
进行中时主槽位被占着，暂停时这个单元被占着，都不能点名。能点名的系列各集轮数总是相同，所以总是从第一集做起。
工具层的可用性与受理一致；点名不抽随机数。
地点活动名为「进行<单元名>（M月D日 HH:MM 起）」，点名系列时用系列名，不用各集标题。

内容写了 `consumes_state`（字段见[资源引擎](03-resource-engine.md)「app、内容与候选呈现」）的单元凭状态，系列各集写的相同，取任一集；
凭状态的单元在本人这个回调状态的值小于 1 时未开放。此外，若地点单元（独立内容或系列）的 `repeatable` 为 `false` 且已完整做完至少一轮（单元内全部条目的最小完成轮数不小于 `1`），`unit_locked` 同样将其判为锁定/隐藏；若单元当前代表集 `unit_target_episode` 声明了 `prerequisite.city_ids` 且不含当前场馆所属城市 `location.city_id`，`unit_hidden_at_location` 亦在该异城场馆中隐藏该单元（不列在工具层、搜索地点单元与名称解析候选中，直接点名则由准入以 `CONTENT_PREREQUISITE_UNMET` 拒绝并引导至匹配城市的对应场馆）。仅因 `prerequisite.opens` 此刻不在开放时段内的本城地点单元不隐藏，在工具层保留该 `interact` 行并置 `available: false`，`reason` 与受理拒绝一字不差（附 `time_phrase` 开放时段说明）。开放与否只看本人此刻的状态值、完成轮数与场馆城市归属，与这个单元是否被暂停的活动占着无关：
暂停中凭状态的活动已在开始时用掉开放，状态为 0 时这个单元不列出，恢复照旧走待办层的 `report_status`；状态再次开放时单元照旧列出，被占着时按单元被占不可用。
未开放、已耗尽或异城不匹配的单元不列在工具层（见[人物](06-agent.md)「提示与工具」），其余单元照旧完整列出；照写它的名称仍能解析到它，交给受理拒绝，
与按名称购买未展示的商品同类；名称解析失败时给出的候选不含隐藏单元，即使它与写错的名称最接近。

受理时按下表次序检查对象条件，按序最先遇到的不成立条件给出拒绝。

| 检查（按次序） | 拒绝码 | 何时不成立 |
| --- | --- | --- |
| 营业 | `LOCATION_CLOSED` | 地点声明了营业时段而此刻不在其内 |
| 取件 | `PARCEL_NOT_READY` | 地点是驿站，而本人在此没有已到站的包裹；有包裹时这次受理同时取件，见「购买、付款与收货」 |
| 单元被占 | `RESOURCE_CONFLICT` | 该单元的某条内容是本人一项暂停中活动的当前内容；原因点名那项活动，其他单元不受影响 |
| 未开放或已耗尽 | `ACTIVITY_PRECONDITION_UNMET` | 单元凭状态而本人这个状态小于 1，或 `repeatable` 为 `false` 且已完成一轮 |
| 前提未满足 | `CONTENT_PREREQUISITE_UNMET` | 单元当前代表集 `unit_target_episode` 声明了 `prerequisite`（`opens` 或 `city_ids`）且此刻 `prerequisite_unmet` 非空；由 `location_prerequisite_refusal` 生成原因（复用 `time_phrase` 与匹配城市场馆指引），工具层与受理一字不差；地点系列单集完成后自动接续 `next_episode` 同步校验下一集 `prerequisite_unmet` |

单元被占排在未开放之前，人物照写一件已暂停的事时得到先恢复的原因，而不是没开放。未开放与状态不足的拒绝由地点内容、限制边出发与商业住宿共用 `state_unavailable_reason`：

| 字段 | 取值 |
| --- | --- |
| `error_code` | `ACTIVITY_PRECONDITION_UNMET` |
| `reason` | 状态的 `reset_on_goods` 与 `gain_on_goods` 升序并集非空时 `<名称> is not available now; receiving <商品名> makes it available.`，商品名按 `goods_id` 升序用 ` or ` 连接；并集为空时 `<名称> is not available now.` |
| `next_step` | 无 |
| `fix` | 无；这是世界条件造成的拒绝 |
| `unmet` | `callback_state` |

它是普通业务拒绝：整组不开始、不扣款、不消耗随机流、不改状态，直接在当前 `AgentLoop` 返回纠偏 `tool` 消息，不属于名称类拒绝。
未开放的单元不出现在工具层，所以这段文字只在受理结果里出现。

整组受理成立后，凭状态的单元开始时，在同一个沙盒世界副本里把本人这个状态减 1。
受理已保证减之前不小于 1，不钳位；减后小于 0 是运行故障 `Consumed state fell below zero`。
减 1 排在活动放进世界、驿站取件之后：同一次受理在驿站开始一件凭状态的事时先取件（收货可能把某个状态置为上限或累加），再减 1。
只在开始时减：恢复暂停的活动、系列自动接下一集、提前结束、运行截止都不减也不退，下次点名这个单元是新的开始，再减 1；
整组被拒时沙盒丢弃此次临时变更，不减。每次减 1 写一条 `consume_on_start` 回调效果（`ConsumeOnStartResult`：`content_id` 在地点内容开始时为非空内容身份，在跨城声明边出发和商业酒店入住开始时为 `None`），起因是这次开始调用的受理结果，由 `AgentSandbox` 与 `BarrierMerger` 共用的 `_start_effects` 绑定 `CallbackCause("action", action_kind, ...)`（`action_kind` 按实际动作取 `interact`、`travel` 或 `sleep`），锚点 `<action_id>:consume`；
正文见[记录引擎](05-recording-engine.md)「事件与来源」，阈值触发见「回调事务」。

家里做的饭叫得出名字。食品状态是至少被一条 `completion_effects.food` 不为空的内容凭着（`consumes_state`）的回调状态，
由 `Catalog.food_states()` 给出：系列各集凭同一状态，只要有一集写了 `food`，这个状态就是食品状态；全系统只按它判定食品状态。
食材包状态是食品状态中 `reset_on_goods` 非空的，由 `Catalog.kit_states()` 给出。
开始时用掉食材包状态的活动都写所用的食材包，是否属于系列不作条件；
`reset_on_goods` 为空的食品状态（例如和同事聚餐凭的状态，没有商品重置它）和不是食品状态的状态都不写。

所用的食材包存在人物与活动的状态里，形状见[状态与序列化](09-io-formats.md)「世界、人物与活动」。真实收货按 `reset_on_goods` 把一个食材包状态置为上限（`reset_to_cap`，状态原已在上限也算）时，同一刻在人物的 `kit_resets` 里、这个状态名下记下这件商品与收货时刻，后收到的顶掉先收到的，所以 cap 为 1 时先后收到两份，用的是后一份；`gain_on_goods` 的累加与不是食材包状态的重置都不记。开始一件凭食材包状态的地点内容时，在把状态减 1 的同一刻，把人物此刻这个状态名下的记录另建一份抄进这项活动的 `kit`；这个状态从未被商品重置过（运行开始时 `initial` 已不小于 1）时，抄进去的是商品与时刻都为空的记录，即家里原有的食材。减 1 排在驿站取件之后，所以同一次受理在驿站领到的食材包就是这次用的。抄进去以后，这项活动的 `kit` 在暂停、恢复、系列接下一集、结束与截断时都不变，之后再收到的食材包只改人物的记录。所用的食材包只有这一个出处：下面三种写法、口味表、日月年回顾的次数统计、零点计划输入与个人助手的上下文都读活动里的 `kit`，不从事件推导；两份记录随世界进检查点，恢复、重新打开存储和分支后逐值相同。

所用食材包有三种写法，这里是它们唯一的规范位置。M、D 是收到时刻在运行时区的本地月与日，不补零，
不论收到那天是不是今天都写；商品名取目录商品的 `name`。

| 写法 | 有食材包 | 家里原有的食材 | 用在哪里 |
| --- | --- | --- | --- |
| 完整式 | `，用的是M月D日收到的〈商品名〉` | `，用的是家里原有的食材` | 活动结束句的末尾：零点计划输入的「动作结果」 |
| 短式 | `，用M月D日收到的〈商品名〉` | `，用家里原有的食材` | 今天条目「核验」里消耗食材的做饭那一行的末尾 |
| 结果式 | `用的是M月D日收到的〈商品名〉。` | `用的是家里原有的食材。` | 接在开始结果与终结结果里一行内容的 `summary` 末尾，规则见下文 `details.content`、`details.contents` |

食材包句只写商品名与收到日期，不写状态名；`consumes_state`、状态的数值和 `consume_on_start` 事件本身都不进任何提示层。

正在地点做事时出发、睡觉或点名另一个单元不自动暂停，按同槽位占用拒绝；暂停或结束它让出主槽位后才可以，
离计划结束不足 180 秒时只能结束。

能打开的只有登记了内容的内容 app；打开只看内容，不显示商品，也不下单。
用内容 app 时人物写 `target = [app 名称]` 与可选简短意图 `detail`（有明确目的写 `1..200` 字，随便浏览写 `null`），`prefer` 必须为 `null`。具体消费哪一条、是否顺播以及到期推送哪一条，统一建立在**全集组单元、按代表集验前提**的基底候选池之上，并由**确定性粗召回（`Recall-K`）+ 隔离轻量过滤运行器（`ContentFilterRunner`）+ `Reroll` + 主线程 `Fact Guard`** 完成按需筛选与原子提交：
- **全集单元基底筛选（`content_select.eligible_contents`）**：先由 `content_prerequisite.content_units` 基于目录完整系列 `catalog.contents_by_series` 与绑定到该 app 的全部独立内容组装完整单元；淘汰声明了 `repeatable: false` 且最小完成轮数不小于 `1` 的已耗尽单元；在未耗尽单元上经 `unit_target_episode` 与 `representative(unit, agent)` 求唯一待播代表集 `target_episode`（完成轮数最少者中集号最小、集号相同时 `content_id` 最小的一集），仅保留此刻 `not prerequisite_unmet(target_episode, stay, local_moment)` 的合格代表集。
- **钉住推送直通（零模型调用）**：打开内容 app 且 `detail is None` 并命中 `pinned_push_content(contents, state, request)`（其中 `contents` 为 `eligible_contents(catalog, state, request)` 返回的合格内容元组）时，不经 `content_filter` 模型直接播放该已审推送条目，设置 `approved_queue = ()`、`autoplay_enabled = False`，播完该条即停等待收尾。
- **确定性粗召回与分批（`content_filter_recall.recall_batches`）**：其余非钉住 `interact` 打开与到期 `app_push` 由 `LifeEngine.prepare_interact_filters` / `prepare_push_filters` 调用 `recall_batches(catalog, state, request, query)` 生成 `ContentFilterTaskSpec`：
  - 预留排除按通道区分：`app_push` 与顺播 `_autoplay` 经 `content_select.reserved_content_ids(state, request)` 排除本人其他进行中或暂停的 `interact` 活动当前内容及当前会话内任意 app 未释放推送，`app_push` 通道硬排除全部预留且硬要求 `target_episode.pushable is True`；`interact` 主动打开通道经 `content_select.interact_reserved_content_ids(state, request)` 仅排除本人其他进行中或暂停的 `interact` 活动及其他 app 的未释放推送，**保留当前打开应用 `request.app_id` 自身的未释放推送进入候选池并参与词面召回**（在存在非预留代表集时排除其余预留且不限制 `pushable`，保证带 `detail` 点看本应用推送与 `pushable: false` 功能操作均可被召回）。
  - 词面相关性提升（仅 `interact` 通道且 `query_text = (intent or "").strip() or (self_note or "").strip()` 非空时）：提取 CJK 双字切片与小写 ASCII 词元计算命中分（命中 `title`/`series.title` 权重 `2`，命中 `summary` 权重 `1`，长度不少于 `2` 的词元精确命中 `title` 额外加 `3`）。
  - 确定性随机打散与互不相交切批：按稳定键 `f"{seed_key}:{target.content_id}"` 取 `random_stream(state.random_state, key).random()`（`interact` 的 `seed_key` 为 `f"content-filter:{action_id}"`，`app_push` 的 `seed_key` 为 `f"content-filter:{scheduled_id}:{app_id}"`），按 `(-lex_score, 0 if position > 0 else 1, 0 if completed_rounds == 0 else 1, rng_score, target.content_id)` 升序截取前 `(1 + CONTENT_FILTER_MAX_REROLLS) * CONTENT_FILTER_BATCH_SIZE = 48` 条，每批 `CONTENT_FILTER_BATCH_SIZE = 12` 条切为 `1..4` 个互不相交候选批次，并附 `build_persona_brief(persona)`、`initial_state.prior_facts`、`build_recent_memory(context, agent_id, moment, max_chars=1200)` 与可选 `config.world_context` 交给 `RunHost` 并发运行 `ContentFilterRunner`。
- **主线程 `Fact Guard` 二次核验与模式落盘**：`RunHost` 经 `LifeEngine.stage_content_filters` 将过滤结果暂存至 `EngineContext.staged_content_filters`（瞬态暂存，绝不序列化进 `WorldState`，并在 `commit_barrier` 与 `advance` 的 `finally` 中清空）。主线程权威重放 `InteractivityRuntime.start`（`ToolInvocation.sandbox_preview = False`）时弹出 `staged_content_filters["interact:{action_id}"]`：缺失暂存先记英文错误日志再抛 `ProtocolError`（零静默回退）；`mode == "empty"` 时按本次请求是否携带非空 `detail` 抛 `ContentFilterEmptyError(app.name, has_detail=bool((detail or "").strip()))` 交 `BarrierMerger` 走干净业务拒绝（见下文）；`mode in ("single", "browse")` 时二次核验 `staged.app_id == app_id` 且全部 `selected_ids` 属于当刻合法代表集，`single` 置 `approved_queue = ()`、`autoplay_enabled = False`，`browse` 置 `approved_queue = tuple(selected_ids[1:])`（至多 `CONTENT_FILTER_QUEUE_MAX_ITEMS = 5` 条含首条）、`autoplay_enabled = True`；若当次 `selected_ids[0]` 恰命中当前应用未释放的 `pinned_push_content`，同样绑定 `pinned_by_push_id = push_id` 并经 `open_app_push` 标记为已打开（足迹记录 `push_opened`、播完释放推送），与 `detail is None` 直通路径保持一致。
内容 app 的打开与顺播完全由上述按需过滤与已审队列驱动，不采用无语义盲抽或无限连播；活动名为「进行<app 名>（M月D日 HH:MM 起）」。

内容前提 `prerequisite` 的登记见[资源引擎](03-resource-engine.md)。判定只有一处，`content_prerequisite.prerequisite_unmet`：输入是内容行、停留地点和本地时刻，输出不满足的成员名，空即满足；它不读随机流，不改世界。
停留地点是人物当前停留会话所在的地点；人在路上时没有停留地点，既不算在出发地也不算在目的地。
本地时刻是世界当前时刻按运行时区换算的结果。没写前提的内容总是满足。

| 判定（按次序） | 记下的成员 | 何时不满足 |
| --- | --- | --- |
| 城市 | `content_location` | `city_ids` 非空，而人物没有停留地点，或停留地点的 `city_id` 不在其中 |
| 地点类型 | `content_location` | `location_kinds` 非空，而人物没有停留地点，或停留地点的 `kind` 不在其中；只比较 `kind` 原文，不看该地点此刻是否营业（与城市判定同归 `content_location` 并去重） |
| 时段 | `content_time` | 写了 `opens`，而本地时刻不在当天的时段内；时段含头不含尾，秒不参与 |

```mermaid
flowchart TD
    A["start_side_activity：action 为 interact，target 为内容 app，带可选 detail"] --> B{"这个 app 登记了内容吗"}
    B -- "没有" --> Refuse["名称解析退回 ACTION_NOT_OFFERED（只用于购买 prefer 与 search_world 引导）"]
    B -- "有" --> C["沙盒准入：按目录全集筛去 repeatable false 已读完单元并求 target_episode 验前提"]
    C --> D{"有代表集满足此刻前提的单元吗"}
    D -- "没有" --> X["沙盒内直接退回 CONTENT_PREREQUISITE_UNMET（列地点时段或无未读内容）"]
    D -- "有" --> P{"detail 为 null 且命中 pinned_push_content?"}
    P -- "是" --> Fast["钉住推送直通：零模型调用，autoplay_enabled = false，播完即停"]
    P -- "否" --> Recall["prepare_interact_filters 粗召回 1 至 4 批 + ContentFilterRunner 过滤与 Reroll"]
    Recall --> Stage["stage_content_filters 暂存，BarrierMerger 主线程 Fact Guard 二次核验"]
    Stage --> Mode{"过滤结论 mode"}
    Mode -- "empty" --> EmptyRej["ContentFilterEmptyError 原子提交 CONTENT_PREREQUISITE_UNMET 业务拒绝并同刻交付"]
    Mode -- "single" --> SingleRun["播放单条，autoplay_enabled = false，approved_queue = ()，播完即停"]
    Mode -- "browse" --> BrowseRun["播放首条并写 approved_queue，autoplay_enabled = true，零调用顺播至队列耗尽"]
```

登记了内容的 app 此刻没有任何合格单元时，沙盒对它的 interact 直接以 `CONTENT_PREREQUISITE_UNMET` 拒绝；此外，沙盒准入通过但非钉住推送经 `content_filter` 重抽耗尽返回 `mode == "empty"` 时，权威重放阶段由 `InteractivityRuntime.start` 抛出 `ContentFilterEmptyError(app.name, has_detail=...)`（`BusinessRuleError` 子类，`error_code = "CONTENT_PREREQUISITE_UNMET"`）：当请求带非空 `detail`（`has_detail = True`）时，`public_reason = "No content in <app 名称> currently matches this specific detail; other content in <app 名称> remains available."`、`next_step = "Browse <app 名称> with detail=null, try a broader topic, or choose another action."`；当请求为无细分浏览（`has_detail = False`，或沙盒预览无任何合格代表集）时，`public_reason = "No suitable new content is currently available in <app 名称>."`、`next_step = "Choose another action."`。该异常由 `StartGroups.dispatch` 原样透传给 `BarrierMerger` 原子提交业务拒绝（见「原子性与恢复」）。
它是副调用的对象条件，与 `LOCATION_CLOSED`、`PARCEL_NOT_READY` 同一层，判定发生在派发任何活动、开路上会话、收车费之前。
工具层这个 app 一行的 `reason` 与沙盒准入拒绝由同一个函数 `content_prerequisite.app_prerequisite_refusal` 产生，一字不差。
恢复暂停的活动、已审顺播和静默推送都不产生这个拒绝：顺播队列耗尽或余项不再合格时，这次 app 使用停下等收尾；没有登记内容的 app 在名称解析时已被退回，到不了这一步。
它是普通业务拒绝：不开始活动、不扣款、不改内容进度和推送状态，不产生 app 使用记录，不属于名称类拒绝（沙盒内拒绝即时回传当前 `AgentLoop`，`ContentFilterEmptyError` 经同刻 `rejection_feedback` 唤醒的配对 `role: "tool"` 回传主模型）。

`app_prerequisite_refusal` 与 `app_time_state` 只读取该 app 中**剩余未耗尽单元各自当前的代表集 `target_episode`**（按 `target_episode.content_id` 升序）：
- 若所有单元均因 `repeatable: false` 完整读完（剩余未耗尽单元为空）：`app_prerequisite_refusal` 返回 `CONTENT_PREREQUISITE_UNMET`，其 `reason` 为 `All content in <app 名称> has already been finished.`（`fix` 为 `null`）；`app_time_state` 返回 `无未读内容`。
- 若存在未耗尽单元但它们的代表集全都不满足前提：按每个未耗尽单元的代表集逐条生成分句（不再读取旧全集里已读完的前序集或被锁住的后序集之外的条目），字段取值如下表。

| 字段 | 取值 |
| --- | --- |
| `error_code` | `CONTENT_PREREQUISITE_UNMET` |
| `reason` | 未耗尽单元代表集都不满足前提时为 `Nothing in <app 名称> can start here now: <分句>.`（无任何代表集差地点时去掉 `here `）；全 app 单元均因 `repeatable: false` 读完时为 `All content in <app 名称> has already been finished.` |
| `fix` | `null`；这是世界条件造成的拒绝，改写请求不能让它成立 |
| `next_step` | 有内容差地点时 `Go to <地点>.`，取按序最先差地点的分句地点；都只差时间或全读完时是该码的默认下一步 `Choose another action.` |
| `unmet` | `content_location`、`content_time` 中实际出现过的，按这个次序；全读完时为空 |
| `items` | 一条，指向这次 `start_side_activity` 调用的 `target`，`expected` 与 `why` 都是 `reason`，没有候选 |

分句按这些未耗尽单元的代表集逐条写，按 `target_episode.content_id` 升序；文字相同的分句只保留首次出现的那条，其余按原次序用 `; or ` 连接，不截断。
`_clause` 筛选 `<地点>` 时同时按 `city_ids`（非空时要求 `loc.city_id in city_ids`）与 `location_kinds`（非空时要求 `loc.kind in location_kinds`）过滤登记地点；当当前停留地点 `stay` 已知且当前城市存在满足条件的候选地点时，优先只列出当前城市内匹配的地点显示名（否则列出全部满足 `city_ids` 与 `location_kinds` 的地点显示名），按 `location_id` 升序用 ` or ` 连接，人物从不看到 `kind` 或 `city_id` 原文。
`<时段>` 是该内容前提当天的时段，每个写成 `HH:MM–HH:MM`，用 `, ` 连接。

| 这条内容差什么 | 分句 |
| --- | --- |
| 只差地点 | `it requires presence at <地点>` |
| 只差时间 | `it is <时间短语>` |
| 两项都差 | 当天有时段时 `it requires presence at <地点> during <时段> today`；当天没有时段时 `it requires presence at <地点> and is <时间短语>` |

时间短语只由 `content_prerequisite.time_phrase` 一处写出：

| 情形 | 时间短语 |
| --- | --- |
| 当天有时段 | `available <时段> today` |
| 当天没有，之后七个本地日（明天到第七天）里有 | `not available today (next available <星期> <MM-DD> <时段>)`，取其中最早有时段的一天 |
| 当天和之后七个本地日都没有 | `not available today or in the next seven days` |

那一天的时段同样由 `OpeningHours.opening_intervals` 求，特殊日期照算；`<星期>` 取固定的 `Mon` 至 `Sun`，不随系统语言变，`<MM-DD>` 是补零的月和日。
下次开放写在括号里而不用分号，因为分句之间用 `; or ` 连接并去重。工具层内容 app 一行的 `state` 用同一个函数 `app_time_state`：全读完时返回 `无未读内容`，未耗尽代表集全都不合格且有代表集写了 `opens` 时返回去重拼接的 `time_phrase`，否则为 `null`，写法见[人物](06-agent.md)「提示与工具」。

例：钉钉只有一条只在办公室、工作日 08:00–10:00 与 17:00–20:00 能开始的打卡内容。人物在家时原因是
`Nothing in 钉钉 can start here now: it requires presence at 练秋湖研发中心.`，在办公室而时段已过时是
`Nothing in 钉钉 can start now: it is available 08:00–10:00, 17:00–20:00 today.`，周六（10 月 17 日）在办公室时是
`Nothing in 钉钉 can start now: it is not available today (next available Mon 10-19 08:00–10:00, 17:00–20:00).`。

前提只卡一条内容的开始。打开 app 时判定一次，开始之后到这条放完，时段结束、人离开那类地点、到达别处、播报边界都不再判定，照常结算到内容末端；
地点系列自动接下一集以及内容 app 休闲浏览从 `approved_queue` 弹出下一条时，均会按当前时刻与当前停留地点再次核验前提与 `repeatable` 轮数，见下文接续与顺播规则。
恢复不判定前提，接着做同一条内容。人物提前结束而留下进度的内容，下次打开属于再次开始：不合格时它不在合格单元代表集里；合格时在 `recall_batches` 排序中享未完成优先权，被 `content_filter` 选中后从保存的位置接着做。
从检查点恢复运行时，对持久活动和会话推送的核对不加前提这一项：进行中的内容、已审队列和已送达的推送此刻不满足前提都是合法状态（检查点仍经 `activity_validation.py` 校验 `approved_queue` 中每项 `cid` 均存在于目录且归属该 `app_id`，且非内容 app 活动恒满足 `approved_queue == ()` 与 `autoplay_enabled is True`，`autoplay_enabled is False` 时 `approved_queue == ()`）。

同一次开始组里出行和用内容 app 一起提交时，前提的停留地点取本组请求生效之前的停留地点，也就是出发地，目的地不参与判断；整组核验、粗召回和工具层读的都是出发前的世界，结论相同。
核验成立后派发在开路上会话之前取一次停留地点，经 `ContentRequest.stay_location_id` 传给启动与核验，不因为人物此时已经算在路上而把刚核验通过的内容筛掉。
已经在路上的人物没有停留地点，带 `city_ids` 或 `location_kinds` 地点前提的内容不能开始，只带时段前提的内容照常按时刻判定。
推送钉住仍读启动当时的会话，即路上会话：出发前工具层显示的「有推送」和余量在同一次开始组出发后不兑现，按非钉住推送路径经 `content_filter` 过滤启动。

整点推送处理分为推进前过滤与到期提交两步：
- **推进前粗召回与过滤（`LifeEngine.prepare_push_filters(target)`）**：在时钟推进至 `target` 之前，按 `(sequence, scheduled_id)` 升序扫描到期的 `ScheduledKind.APP_PUSH`（对恰在 `target` 到达的出行预先投影到达后的目标停留点与空推送会话），调用 `app_push._push_candidates` 选出当前会话尚无推送、经 `eligible_contents` 合格且标有 `pushable: true` 且**已排除 `reserved_content_ids`** 的候选内容 app；若候选非空，沿固定随机键 `scheduled_id` 确定性选定候选 `app_id`，再按 `RecallQuery(channel="app_push", seed_key=f"content-filter:{scheduled_id}:{app_id}")` 调用 `recall_batches` 构造 `ContentFilterTaskSpec`（`wakeup_id = None`、`action_id = None`、`scheduled_id = event.scheduled_id`），交由 `RunHost` 并发运行 `ContentFilterRunner` 并经 `stage_content_filters` 暂存。
- **到期核验与落盘（`app_push.issue_app_push`）**：时钟到达 `target` 执行 `apply_scheduled_effect` 时，无候选应用直接写静默不推 `{kind: "app_push", pushed: false, session_id}`；存在候选应用但缺失暂存结果时记英文错误日志并抛 `ProtocolError`（零静默回退）；暂存结果为 `mode == "empty"` 时同样写静默不推 `{kind: "app_push", pushed: false, session_id}` 且 `wake = None`，同时经 `ScheduledOutcome.filter_drafts` 在 `process_scheduled_events` 中将占位 `occurred_at == 0` 覆写为 `state.current_time` 后同事务落盘全部 `content_filter` 模型证据；暂存结果为 `mode == "push"` 时，主线程二次执行 `Fact Guard` 核验 `staged.app_id in candidates` 且 `staged.selected_ids[0]` 属于当刻合法未预留 `pushable` 代表集（违规记英文错误日志并抛 `ProtocolError`），通过后写入 `AppPush` 与 `app_push` 事件（每段会话每个 app 至多一条、完成释放不变）。
推送送达之后前提可能不再满足（或单元已消费完）。打开 app 时先筛后判，被推送的那条不在合格单元代表集里就不钉住，活动的 `pinned_by_push_id` 为 `null`，推送保持 `pending`，不记打开；筛后没有任何合格单元时照上面的拒绝处理。
推送不撤回，仍占着这段会话里该 app 的名额，停留结束时照旧过期；同一段停留里时段再次到来而它仍未释放时恢复直通优先。
是否会钉住由 `content_select.pinned_push_content` 一处判定：当前会话里这个 app 有未释放的推送，并且它指向的内容在合格单元代表集里（仅当 `detail is None` 时触发零模型调用直通）。

一条内容做到末端、进度保存之后，按活动容器类别分别决定接续与顺播：

| 活动类型 | 适用条件 | 下一条来源与校验 | 模型与随机调用 |
| --- | --- | --- | --- |
| 地点内容（`app_id is None`） | 刚做完的是系列的一集，且经 `content_select.next_episode(catalog, agent, content, rounds, (stay_location, local_moment))` 存在集号更大、完成轮数低于刚做完后轮数、未因 `repeatable: false` 耗尽且此刻 `prerequisite_unmet` 为空的紧邻集 | 取集号最小的一集从保存位置接着做；前提不满足或已耗尽则返回 `None` 停下不跳播 | 不抽、零模型调用 |
| 内容 app 单条或钉住推送（`autoplay_enabled is False`） | 本次打开由 `detail` 目的性过滤或随便浏览（`detail is None`）返回 `single`，或由钉住推送直通启动（`approved_queue = ()`） | 不顺播，直接返回当前活动进入 `completed`（边界 `planned_end`）等待人物收尾 | 不抽、零模型调用 |
| 内容 app 休闲浏览队列（`autoplay_enabled is True`） | 本次打开由 `detail is None` 经 `content_filter` 返回 `browse`（`selected_ids` 含 `1` 至 `5` 条，首条即刻播放，其余 `0` 至 `4` 条 `selected_ids[1:]` 写入 `ActivityState.approved_queue`） | 沿 `approved_queue` 顺序弹出下一条此刻仍满足 `present_location` 前提、未因 `repeatable: false` 耗尽且未被 `reserved_content_ids` 预留的 `content_id`，经 `_continue` 接续播放并写回剩余 `approved_queue`；队列耗尽或余项均不合格即返回进入 `completed` 等待收尾 | 不抽、零模型调用（绝不盲抽新内容） |
| 其余情形（非系列地点内容、系列末集或无后续条目） | 无后续条目 | 活动照旧做完：状态 `completed`，边界 `planned_end`，等人物收尾 | — |

顺播或系列接上的一条留在原活动、原槽位：状态回到 `active`，活动私有数据换成这一条（带上 `played` 与 `accepted_event_id`，`pinned_by_push_id` 为空，`draw_index` 递增仅作计数），
计划结束取上一次结算时刻加这一条的余量，计划时长取已做时长加余量，活动反馈重新排，进度播报的锚点不动。
停留地点取 `admission.present_location` 在这一秒结算活动时的值。到达的那一秒先结算全部活动、后切换会话，所以那一秒的顺播前提校验仍按路上算：没有停留地点，带地点前提的内容跳过。
接上的一条不打开也不释放推送；放完一条照旧释放指向它的推送。
各条之间的边界照常是结算边界：每条有自己的 `activity_progress`（`data.content` 是这一条）、自己的内容消费与已核验经历，按自己的缓解档位结算；这些边界不是唤醒原因，不增加决策。
地点系列的 `next_episode` 与 `activity_control._continues_with_next_episode` 均按当前 `(stay_location, local_moment)` 判定：若紧邻后序集受 `repeatable: false` 单轮约束或此刻 `prerequisite_unmet` 非空，立即返回 `None` 正常结束当次条目，不再击穿未来日期或异地前提。内容进度按人物与内容共享，跨 app 和地点不重新从零计算。
暂停不推进内容；通过 `report_status` 按活动名恢复时，要求当前人在实际开始地点，并读取最新共享进度，
不重新选内容，也不重新检查营业、包裹、单元被占和是否开放。暂停的活动没有进行中的结算区间，之后任何时刻、在原地或别处
都可以用 `conclude_activity` 结束。

结束与暂停对在地点做的事含义不同。人物用 `conclude_activity` 结束一项进行中或暂停中的在地点做的事时，这件事所在的单元记为做完一轮：
取当前这条内容的完成轮数加一作目标轮数，单元里轮数低于它的各条位置归零、轮数置为目标轮数。
独立内容就是位置归零、轮数加一；系列是本轮还没做的各集一并记为做完，下次点名从第一集做起。
已经做到末尾、等收尾的活动被收尾，以及运行截止时被截断，都不动进度。
活动的状态仍是 `cancelled`，终局说法仍是「提前结束」，不另记事件，也不结算完成效果。想留着进度回头接着做，用 `pause_activity`。
用内容 app 不变：结束后正在放的那条保留位置，下次被挑中接着放。
人物用 `conclude_activity` 结束一次进行中或暂停中的 app 使用时，状态同样是 `cancelled`，但终局说法（`activity_control.ending_phrase`）
和结束结果的 `details.outcome`（`evidence/activity.py` 的 `activity.conclusion_outcome`）统一记为「结束使用」；
单条播完或 `approved_queue` 播完而自然结束的仍是「按计划结束」与「完成」，运行截止时被截断的仍是「提前结束」。

正秒结算产生真实内容证据。
绑定到地点类型的内容写了 `completion_effects`（成员与档位见[资源引擎](03-resource-engine.md)「app、内容与候选呈现」）时，
这条内容做到末端的那一秒、在同一次提交里结算一次完成效果，取的是这一秒共同身体结算之后的身体；
三个成员按 `food`、`relaxation_relief`、`social_relief` 的次序结算，互不影响，
数额、利用率与上限见[交换引擎](02-exchange-engine.md)「收货与费用」「放松与社交需要」。
系列读刚做完的那一集自己写的效果，没写的那集没有。暂停后恢复做完照算；提前结束（含被结束而记为做完一轮）和运行截止时没做完都不算，
不按做了多久折算；恰在运行截止那一秒做完照常结算；从检查点恢复不重复结算；同一件事再做一遍再算一次，不设每天次数限制。做完的这一集写了 `food`（供一餐或一份零食，即供餐的事）时，同一秒在三个成员之后再结算一份口味：系列取刚做完的那一集，`kit` 怎样存下见上文；条件与上面的完成效果相同（做完才算，提前结束和运行截止时没做完不算，再做一遍再算一次，从检查点恢复不重复）。记在哪一行、商铺行与品质、胃口结论、放松需要的一笔与口味表的写法见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」，证据见[记录引擎](05-recording-engine.md)「事件与来源」。
完成效果不是唤醒原因，不发通知；证据见[记录引擎](05-recording-engine.md)「事件与来源」。

显式内容不设单次时长上限，开始与恢复读取实际剩余内容秒数；开始结果的 `details.content` 只含
`{app, title, summary, duration, pushed}`，`title` 是实际开始那条内容的标题，地点内容的 `app` 为 `null`。
活动事件快照只为实际内容附 `content_title`，不写退役 `title`；控制观察行的 `title` 为 `null`。

活动终结时写下的结果（自然做完、被人物结束、运行截止时截断，或失败）另带 `details.contents`：按做的先后列出这项活动放过或做过的每一条内容，
每行恰为 `{title, summary, duration, finished}`，`duration` 是这条内容登记的全长。
行取活动快照 `data.played` 的各项，`finished` 为真；快照状态不是 `completed` 且当前这条确有推进时再加一行，`finished` 为假，排在最后。
这样得到的行多于三行时只写按先后的前三行，另写 `details.contents_omitted`「还有 N 条没列」，N 是没写出的行数；不多于三行时不写 `contents_omitted`。
三与标题列表只列三条是同一个上限，见[记录引擎](05-recording-engine.md)「显示写法与检查工具」。终结事件里的活动快照照旧带完整的 `data.played`。
一行都没有时这两个键都不写。只对 interact 活动写；开始结果仍只带 `details.content`。
`details.content` 与 `details.contents` 每行的键集不变，`summary` 是目录摘要原文；这项活动的 `kit` 不为空时，每一行的摘要后接结果式食材包句，见上文。受理当刻沙盒回传的开始结果与收尾结果用同一个投影，同样带这句。

每一项用 app 的活动都有内容，活动数据的 `content_id` 不为空；登记了内容而此刻都不合格的 app 不可用。
打开 app 的结果不带商品。想找这个 app 卖的东西或同城门店，用原生工具 `search_world` 搜索，用 `start_side_activity(purchase)` 加 `prefer` 买。

核心常驻工具层仅保留上述锚点地点、进行中与待收尾活动、当前地点内容单元（凭状态未开放或 `repeatable: false` 已耗尽的单元除外）、当前具备有效内容或含置顶推送（`pinned_push_content(...) is not None`）的内容 app，以及通过 `lookup_targets` 显式载入 `DaySessionState.loaded_target_keys` 的目标。已彻底删除商品轮转窗口（原 `rotation.py`、`presentation.py`、`ObservationBuilder._product_window` 及 `pending_presentation`）：工具层不再主动列出静态商品窗口，仅保留 `loaded_target_keys` 中的商品与 `callable_index` 汇总（其中 `goods` 按品类汇总当前城市在售门店商品，`online_goods` 按下单 app 固定汇总冻结目录 `catalog.goods_by_app` 内的线上在售商品品类与例名，跨唤醒与跨城保持恒定，不增加日内 `callable_index` 差量）；全量 `catalog_bindings` 仍保留在内部观察证据中，支持人物按完整名称直接调用。

### 搜索（`search_world` 与 `LLM Search Session`）

搜索是一项占**副槽位**的活动，种类为 `ActivityKind.SEARCH`（`"search"`），由独立原生工具 `search_world` 发起（请求模型 `SearchWorldRequest`）。
入参为 `query: str`（非空白自然语言搜索意图，去除首尾空白后 1 至 200 字，描述想找的商品特征、预算或同城地点诉求）与 `prefer: str | None`（意向使用的下单应用完整显示名，没有意向写 `null`），配合工具回复信封携带 `self_note`。

搜索活动的时长在受理时由随机流 `random_stream(random_state, f"search-duration:{action_id}").randint(180, 420)` 抽取 180 至 420 整数秒（两端均可取）；计划结束等于受理时刻加该时长，恢复和重放沿用已存储值，不可暂停。
开始受理阶段，`prefer` 照「动作、名称与并行」的规整规则在全部合法登记的下单应用中匹配：
**活动私有载荷 `data.app_id` 仅当 `prefer` 为非空且匹配目录中真实存在并开放的下单应用 `app_id` 时写入解析后的应用身份，否则写入 `None`（绝不从所在地点推断或猜测默认 app）**，`data.scoped` 仅在锁定 `app_id` 时为真。

```mermaid
flowchart TD
    Start["受理 search_world：占副槽位，抽 search-duration 180 至 420 秒"] --> Save["保存 SuspendedLoopState 无栈挂起载荷并提交"]
    Save --> Wait{"搜索到期前是否被提前取消?"}
    Wait -->|"是（conclude_activity）"| Cancel["置为 cancelled 并立刻清空 suspended_loop，零子模型调用"]
    Wait -->|"否，到达 planned_end_at"| Eval["due_searches 绑定实时 SearchCatalogView 并运行 LLM Search Session"]
    Eval --> Fact["complete_searches 执行 Fact Guard 投影、写执念浏览脉冲与胃口/执念标签、写 app_use 归属，置 concluded_at 释放副槽位"]
    Fact --> Resume["注入结构化结果与事件差量，唤醒原挂起上下文"]
```

受理 `search_world` 后，沙盒保存无栈挂起载荷 `AgentState.suspended_loop`（含 `wakeup_id`、`action_id`、`activity_id`、`pending_tool_call_id`、`turn_used`、`memory_search_count` 及沙盒连续恢复字段；对话消息流与五层基准分别保存在 `AgentState.day_session.messages` 与 `DaySessionState.last_observed_layers`，`SuspendedLoopState` 不再冗余持有 `messages` 与 `base_layers`）连同 `AgentState.day_session` 交由 `BarrierMerger` 原子提交，随后推进全局时钟。

搜索活动有四种结局：

| 结局 | 活动的 `status` | `concluded_at` | 副槽位 | 答案 |
| --- | --- | --- | --- | --- |
| 进行中 | `active` | 空 | 占着 | 没有 |
| 做完 | `completed`，`boundary_type` 为 `planned_end` | 等于 `ended_at` | 已让出 | 有（`Fact Guard` 确定性投影） |
| 提前结束：人物在提前唤醒中用 `conclude_activity` 取消 | `cancelled`，`interruption_reason` 为 `agent_cancelled` | 结束的那一秒 | 已让出 | 没有（且立刻清空 `suspended_loop`，不调用搜索子模型） |
| 被截断：运行截止 | `truncated`，`interruption_reason` 为 `experiment_end` | 空 | 运行已结束 | 没有 |

`search_world` 搜索的计划结束是离散时钟边界。时钟推进至 `planned_end_at` 且活动仍处于 `ACTIVE` 时，`RunHost` 通过 `LifeEngine.due_searches()` 在最新已提交世界状态上绑定只读 `SearchCatalogView`（按 `SearchTaskSpec` 仅注入本次 `query`、锁定的 `scoped_app_id`、当前停留地点与所属城市 `city_id`、当地时刻、当前城市天气标签、当前整数摄氏气温 `temperature_c` 与目录品类概览；人物人设、记忆与余额绝不进入子会话），并发运行隔离上下文的 `LLM Search Session`。

子会话使用纯内存确定性只读工具集（`search_goods`、`inspect_goods_offers`、`search_places`、`submit_search_results`，见[人物](06-agent.md)），并仅在**当前停留城市（`store.city_id == current_city`）**范围内检索门店商品，在**当前停留城市、从当前地点存在跨城声明边直达的异地枢纽，以及从当前地点经任一已登记出行方式存在 `shortest_route` 可达路径的异地地点（`place_in_scope`，与主循环 `lookup_targets` 共用同一作用域判定）**范围内检索地点（绑定 `app_ids` 的线上商品含 `instant: true` 电子凭证全图可检索）。`build_search_task` 不再读取模型档静态 `max_react_turns`，而是调用 `search_scope_counts` 统计当次搜索作用域内的可达商品数 $G_{\text{scope}}$（当前城市门店商品与全图线上商品并集，若指定 `scoped_app_id` 则收缩至该应用可售范围）与可达地点数 $L_{\text{scope}}$（满足 `place_in_scope` 的全部地点），按对数公式确定性派生 `SearchTaskSpec.turn_budget = clamp(4 + ceil(2 * log2(1 + G_scope / 25)) + ceil(1.5 * log2(1 + L_scope / 8)), 6, 32)`。子会话每轮只读查询回执末尾均附带 `remaining_turns`（执行完本轮后仅剩 1 轮时额外标记 `wrap_up_required: true`），引导模型在预算内经 `submit_search_results(goods_ids, place_ids, summary)` 交回候选身份清单（至多 20 个 `goods_id` 与 10 个地点 `location_id`）。若在预算用尽前未能通过提交，直接抛出 `ProtocolError("Search session turn budget exhausted")` 并由 `record_failed_evidence` 将占位时间戳对齐至 `state.current_time` 后保留完整子会话交互证据，**严禁静默回退旧版静态截断列表**。

`search_goods` 的商品候选次序：此刻可下单的排在前面，同一组之内按这次搜索的确定性打散。每件候选商品按随机键 `search-order:{action_id}:{goods_id}` 抽一个数（键与取法见[配置](08-configuration.md#configuration-随机键)），按它升序，相同时按 `goods_id` 升序。次序不看单价、商铺评分、人设、记忆、口味表和余额，子会话的隔离不变。同一次搜索里翻页、换筛选条件时，同一件商品的相对先后不变；换一次搜索，次序就换；恢复和重放得到同一次序。人物想要便宜的，就在搜索意图里写预算，子会话用 `search_goods` 现有的单价上限 `max_price_yuan` 筛选。`search_places` 仍按最短路距离排。人物经 `lookup_targets` 按名称检索的商品目标只列名称、不带价格，次序照旧。下单后的选店规则不变，见「购买、付款与收货」。

随后 `LifeEngine.complete_searches(outcomes)` 在单次主线程事务内完成确定性结算：

- **`Fact Guard` 事实投影**：对子会话提交的 `goods_ids` 与 `place_ids` 执行二次白名单核验（校验门店商品在当前城市有售、地点满足 `place_in_scope` 可达作用域、线上商品与店铺商品均符合 `scoped_app_id` 约束），按搜索结束那一秒的实时 `WorldState` 调用 `quote_goods` 与 `project_goods_row` 统一生成结构化商品报价行 `goods_rows`（与实时购买报价共用价格、商铺评分、当前城市当天天气一半延长与同城不可下单原因口径；`Goods.summary` 参与关键词匹配，并仅在目录行声明时在 `inspect_goods_offers`、`goods_rows` 与记忆卡片全文 `format_card_lines` 中原样透传；`instant: true` 线上商品走 `fulfillment="instant"` 即时到账、`store_id=None`、`delivery_fee_fen=0`、`rating=None`；搜索恰在本地日期切换时完结则按当前城市新一天的天气报价）和地点行 `place_rows`（含营业状态、当日营业时段、商铺评分、已过滤未开放、已耗尽及异城不匹配单元的当前可点名地点单元及从当前位置出发受 `city_wide` 与 `MapEdge` 限制的可行出行方式概览）；子会话自身不被允许输出价格、运费、评分、时长或可买状态。
- **胃口结论**：生成 `goods_rows` 之后，按搜索结束那一秒对本人口味表只读换算（[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」），给每一行写机器键 `palate`。只对食品商品判断（类别是 `meal`、`snack`、`drink` 的商品与食材包，定义见[人物](06-agent.md#agent-记忆的类别)「记忆的类别」），其余行为 null；对食品商品依次取第一个成立的：这件商品的行腻为 `fatigued`；这一行有实际卖出商铺 `store_id` 且这家店的行腻为 `store_fatigued`；这件商品的行顺口为 `familiar`；口味表里没有这件商品的行为 `untried`；都不成立为 null。只读，不写口味表，也不改别的结算。子会话的 `search_goods` 与 `inspect_goods_offers` 回执用的是同一个报价行构造，不带 `palate`；结论只在完结结算交还人物时附加，交给人物的短语写法见[人物](06-agent.md)「进度、待办与记忆」。
- **`app_use` 归属结算**：若开始时 `data.app_id` 已由 `prefer` 锁定，沿用该 `app_id`；若开始时 `data.app_id` 为 `None`（`prefer` 为空或未匹配到合法下单应用），完成阶段按提交的 `goods_ids` 所属当前城市及线上关联下单应用（`local_selling_app_ids(catalog, gid, current_city)`）多数票归属 `data.app_id`（平手按 `app_id` 字典序取最小）；若未提交商品或所提商品仅支持纯线下到店无关联下单 app，不再抽取随机流兜底，直接保持 `app_use = None`（`data.app_id = None`）。凡 `data.app_id` 非空者，按该 `search` 活动执行区间登记 `app_use` 足迹（不写 `app_foreground`）；`data.app_id` 仍为 `None` 的纯地点或纯线下搜索不写 `app_use` 行。
- **释放副槽位与安排恢复唤醒**：同时写入 `ended_at = current_time` 与 `concluded_at = current_time` 立刻释放副槽位，置 `agent.next_decision_at = current_time`。在同日恢复（`day_session` 非 `None`）时，`BarrierMerger._resume_search_payload` 直接以 `day_session.last_observed_layers` 为基准调用 `ObservationBuilder.layer_changes(day_session.last_observed_layers, obs)` 生成 `{"ok": true, "result": public_result(...), "search": search_details(...), "boundary": ..., "changes": ...}` 并经 `pending_tool_call_id` 对应的 `role: "tool"` 消息恢复原挂起上下文；若搜索跨越本地零点在 `D+1` 完成恢复（此时 `decide_midnight_rhythm` 已将 `day_session` 置为 `None`），则以当日纯净 `[system, init_user]` 开启新日会话（`进度层` 已直接包含本次完成的搜索结果），不追加孤立的 `role: "tool"` 消息。

人在路上不能搜索，发起或挂起的搜索未结束前也不能出发：

| 情形 | 码 | `reason` | `next_step` | 未满足条件 |
| --- | --- | --- | --- | --- |
| 人在路上时提交搜索 | `ACTIVITY_PRECONDITION_UNMET` | `A search cannot start while travelling.` | `Start the search after arriving at a location.` | `stay_location` |
| 搜索未结束时提交出发 | `ACTIVITY_PRECONDITION_UNMET` | `Conclude <搜索的活动名> before departure.` | `Conclude <搜索的活动名>.` | `activities_before_departure` |

「人在路上」指人物当前没有停留会话。人在路上提交搜索为副槽位条件拒绝；有未结束搜索时提交出发为主槽位出行条件拒绝。搜索因此从不在路上进行，导出里导航的前台区间不会与搜索的执行区间重叠。

搜索的活动名是「搜索」加搜索意图与开始时刻；受理 `search_world` 不触发任何动作回调，见「回调事务」。答案的机器形式见[状态与序列化](09-io-formats.md)「世界、人物与活动」；
人物读到的形状见[人物](06-agent.md)「进度、待办与记忆」；导出里这几分钟的 `app_use` 行见[记录引擎](05-recording-engine.md)「数字足迹」；
两个随机键（搜索时长、搜索候选次序）见[配置](08-configuration.md#configuration-随机键)；代谢当量见[交换引擎](02-exchange-engine.md)「身体共同结算」。

<a name="simulation-engine-个人助手"></a>
### 个人助手（`ask_assistant` 与 `AssistantSessionRunner`）

个人助手是一项占**副槽位**的活动，种类为 `ActivityKind.ASSISTANT`（`"assistant"`），在冻结目录 `catalog.assistant_app_ids` 非空时由独立原生工具 `ask_assistant` 发起（请求模型 `AskAssistantRequest`，载体位于 `simulation_engine/activities/assistant/`）。
与 `search_world` 隔离私有信息且限制原地停留不同，个人助手代表数字人手机上安装的随身参谋应用（如 ChatGPT、Claude），支持**地点停留**与**出行在途**双场景调用（`ActivityState.location_id` 记 `agent.location_id`，不设 `present_location` 非空门槛，且 `_keeps_here` 对 `ActivityKind.ASSISTANT` 返回 `False`，等待回复期间不阻断出发），按应用独立持久化跨唤醒与跨本地午夜的**个人助手会话历史**，并在到期时运行多源只读的 `AssistantSessionRunner`。

受理 `ask_assistant` 时存在待收尾活动报 `ACTIVITY_CONCLUSION_REQUIRED`，处于睡眠或副槽位已被占用报 `RESOURCE_CONFLICT`。准入通过后，时长由随机流 `random_stream(random_state, f"assistant-duration:{action_id}").randint(60, 240)` 在 `60` 至 `240` 整数秒闭区间内确定性抽取；`advance_activity_shared` 对 `ActivityKind.ASSISTANT` 与 `SEARCH` 同样不在时钟推进内提前标为 `COMPLETED`，留交 `complete_assistants` 统一结算。活动名为「咨询<个人助手应用名>（M月D日 HH:MM 起）」，不可暂停，同样具有四种结局：

| 结局 | 活动的 `status` | `concluded_at` | 副槽位 | 答案 |
| --- | --- | --- | --- | --- |
| 进行中 | `active` | 空 | 占着 | 没有 |
| 做完 | `completed`，`boundary_type` 为 `planned_end` | 等于 `ended_at` | 已让出 | 有（自然语言解答 + `Fact Guard` 权威报价卡片） |
| 提前结束：人物在外部事件提前唤醒中用 `conclude_activity` 取消 | `cancelled`，`interruption_reason` 为 `agent_cancelled` | 结束的那一秒 | 已让出 | 没有（清空 `suspended_loop`，保持会话轮次不变，零子会话模型调用） |
| 被截断：运行截止 | `truncated`，`interruption_reason` 为 `experiment_end` | 空 | 运行已结束 | 没有 |

`AgentState.assistant_threads` 按 `app_id` 维护跨唤醒与跨日的个人助手会话历史状态机（单应用滑窗上限 `MAX_ASSISTANT_THREAD_TURNS = 12`）：

```mermaid
stateDiagram-v2
    state "未开启会话 (app_id 不在 assistant_threads)" as Unopened
    state "新开启空会话 (turn_count = 0, turns = ())" as ResetThread
    state "活跃多轮会话 (turn_count >= 1, 1 <= len(turns) <= 12)" as ActiveThread

    [*] --> Unopened
    Unopened --> ResetThread: "start_assistant (无论 new_chat 真假)：分配确定性 thread_id"
    ResetThread --> ActiveThread: "complete_assistants：写入首轮 AssistantTurnRecord (turn_count = 1)"
    ResetThread --> ResetThread: "conclude_activity 提前取消：保持 turn_count = 0，不残留半截轮次"
    ActiveThread --> ActiveThread: "start_assistant(new_chat = false) -> complete_assistants：追加新轮，超 12 轮淘汰最旧轮"
    ActiveThread --> ActiveThread: "跨本地午夜 00:00 / 检查点 resume / 反事实分支：原样保留会话历史"
    ActiveThread --> ResetThread: "start_assistant(new_chat = true)：分配新 thread_id，重置 turn_count = 0 与 turns = ()"
```

受理后沙盒保存 `SuspendedLoopState(kind="assistant", ...)`。若等待回复期间因外卖送达或行程到站触发了提前 `regular` 唤醒并提交了新边界调用（原 `suspended_loop.pending_tool_call_id` 已被该次唤醒消费配对、不在最新 `day_session.pending_boundary_calls` 中），`AgentSandbox.finish_wakeup` 与 `BarrierMerger._finish_committed_agent` 自动清空旧 `suspended_loop = None`；待个人助手到达 `planned_end_at` 完成结算后，人物以 `planned_end` 常规差量唤醒并从进度层带入记录无损读取回复与核验卡片，严守 `DaySessionState` 工具调用配对不变量。

时钟推进至 `planned_end_at` 且活动仍为 `ACTIVE` 时，`RunHost` 调用 `LifeEngine.due_assistants()` 为每项到期活动构造 `AssistantTaskSpec`（通过 `persona_role = compile_persona_role(persona)` 注入与 `生活决策` 逐字节相同的统一静态 `Role`）与纯只读 `AssistantContextView`（实现 `AssistantContextHandle` 协议，零世界状态副作用）：

- **在途目的地城市锚定**：人物停留时（`present_location` 非空）取 `anchor_location_id = agent.location_id`；人物出行在途时（`present_location` 为空）取当前进行中 `ActivityKind.TRAVEL` 活动的 `destination_id` 作为 `anchor_location_id`。`SearchCatalogView` 与 `project_goods_row(inputs, state, origin, goods_id, scoped_app_id)`（`origin` 支持传入 `(agent_id, anchor_location_id)`）统一以 `anchor_location_id` 锚定门店城市范围与可达地点起点：线上商品在途直接报 `available = True, now = "可以下单"`；实体门店商品在途按目的地门店此刻是否营业返回 `"当前在途，抵达目的地后可到店或外卖下单"` 或 `"当前在途需抵达后下单，且目的地门店此刻未营业"`，并在 `inspect_goods_offers` 在途响应中附带 `buyable_in_transit: bool`。个人助手的 `search_goods` 用与「搜索」相同的商品候选次序，随机键里的 `action_id` 是开始这次 `ask_assistant` 咨询的那条动作；同一次咨询里各次查询的次序一致。
- **只读记忆与看法查询（`query_memories`）**：复用 `observation/memory/search.py::search_memory` 读取 `cutoff_seq` 及以前本人已发布今天条目全文与日/月/年回顾（不受主循环单次唤醒三次检索上限限制，时间或关键词规则错误转为工具错误字典回传纠偏）；`include_views = True` 时附加脱敏后的本人 `views: {"relationships": [...], "preferences": [...]}`（剥离内部条目 ID）。
- **只读数字足迹统计与分页查询（`query_footprints`）**：位于 `simulation_engine/activities/assistant/footprint_queries.py`，模块顶层直接复用 `recording_engine.projections.*` 对 `event_seq <= cutoff_seq` 的本人事件做确定性投影，支持 `[start_date, end_date]` 与忽略大小写 `keyword` 过滤并按时间倒序分页（`limit` 为 `1..50`）：

| `domain` 域 | 复用投影函数 | `summary` 区间汇总统计 | `items` 单行公开字段 | 强制剥离的内部与隐私字段 |
| --- | --- | --- | --- | --- |
| `"purchases"` | `project_purchase_facts` | `total_orders`、`total_spent`（元字符串）、`by_channel`、`by_store`、`by_category` | `purchased_at`、`product`、`category`、`quantity`、`unit_price`、`delivery_fee`、`total_price`、`channel`、`store`、`fulfillment`、`received_at`、`quality` | `order_id`、`action_id`、`source_event_id`、`request_event_id`、`payment_app_id` |
| `"stays"` | `project_location_stays` | `total_stays`、`total_duration`、`by_location`（地点显示名到次数与累计时长） | `location`、`kind`、`entered_at`、`left_at`、`duration`、`ongoing` | `session_id`、`location_id`、`enter_source_event_id`、`leave_source_event_id`、`entry_kind` |
| `"app_usage"` | `project_app_usage` | `total_screen_seconds`、`total_screen_duration`、`by_app`（应用显示名到累计时长、段数与已看标题） | `app`、`started_at`、`ended_at`、`duration`、`status`、`consumed_titles` | `activity_id`、`app_id`、`source_event_id`、`push_id`、`session_id`、`content_id` |
| `"activities"` | `reconstruct_activities` | `total_activities`、`by_kind`（中文活动类型到次数与累计时长） | `name`、`kind`、`place`、`started_at`、`ended_at`、`duration`、`status` | `activity_id`、`origin_action_id`、`origin_wakeup_id`、`origin_request_event_id`、`session_ids`、`source_event_ids`、进行中睡眠 `oversleep_seconds` 暗骰与隐藏回调数值 |

子会话结束后，`LifeEngine.complete_assistants(outcomes)` 在主线程单次事务内完成混合式 `Fact Guard` 结算：
- **双重事实守卫与实时卡片投影**：循环内 `AssistantContextView.validate_submission` 调 `validate_fact_ids(catalog, None, req.referenced_goods_ids, req.referenced_place_ids, task.anchor_location_id)` 对未知或越界编号返回 `ASSISTANT_FACT_INVALID` 供模型在剩余回合修正；主线程 `complete_assistants` 再次核验白名单与 `not contains_hex_identity(outcome.reply)`（违者抛 `ProtocolError`），再按完成当刻最新 `WorldState`（若同一秒出行恰好到站则已更新为抵达状态）调用 `project_goods_row` 与 `project_place_row` 生成权威 `goods_rows` 与 `place_rows`，商品卡片按「搜索」的胃口结论规则另写 `palate`（按完成那一秒换算，地点卡片不写），写入 `activity.data["answer"] = {"reply": outcome.reply, "goods_rows": goods_rows, "place_rows": place_rows}`。
- **更新会话滑窗、登记足迹与恢复唤醒**：追加 `AssistantTurnRecord` 至 `agent.assistant_threads[app_id]`（超出 12 轮淘汰最旧轮），立即置 `status = COMPLETED`、`ended_at = concluded_at = current_time` 释放副槽位并置 `agent.next_decision_at = current_time`；因 `"assistant"` 属于 `APP_BOUND_ACTIONS` 且恒带真实 `app_id`，其执行区间直接投影为 `app_use` 足迹（不写 `app_foreground`）；同日挂起未消解时以 `mode = "resume_assistant"` 及 `resume_result_payload` 配对 `role: "tool"` 消息恢复日会话，跨午夜 `D+1` 完成时以纯净 `[system, init_user]` 开启新日会话。

子会话提示快照与六工具协议见[人物](06-agent.md#agent-assistant-session)，状态与会话模型见[状态与序列化](09-io-formats.md)「世界、人物与活动」，足迹与显示写法见[记录引擎](05-recording-engine.md)，随机键见[配置](08-configuration.md#configuration-随机键)，代谢当量见[交换引擎](02-exchange-engine.md)「身体共同结算」。

## 购买、付款与收货

`start_side_activity` 的 `purchase` 把 `target` 的每个元素当作一份商品：同一个名称写两次就是两份，件数不设上限。
每一份各解析成商品、各做一次履约报价、各生成一条数量为 1 的商品履约记录。同一个 `prefer` 用于每一份，各判各的。
`order_id` 为 `order-{action_id}-{序号:04d}`，序号按配送组的键升序、组内按 `goods_id` 升序从 1 编号；
`order_id` 的先后一律按字符串比较。全部商品合成一个占**副槽位**的购买活动，
活动名为「购买<商品名列表>（M月D日 HH:MM 起）」，列表按 `goods_id` 升序，相邻的同名商品合写成「<商品名>×N」。

一次购买里的商品履约记录有三种分组，键的写法见[配置](08-configuration.md)：

| 名词 | 含义 | 按它算什么 |
| --- | --- | --- |
| 订单 | 下单的内容 app（`app_id`）相同的全部记录；到店当场买的记录 `app_id` 为 null，合成一张到店订单 | 付款：一张订单只用一种付款方式、一段付款时间、一条付款事件 |
| 配送组 | 店铺、收货地、下单 app、履约方式都相同的记录 | 运费：每组只收一次，记在组内第一条记录上；到店购买没有运费 |
| 一趟配送 | 同一个配送组里预计到达时刻相同的外卖或快递记录 | 到达排程：每趟一条到达事件 |

每个配送组、每趟配送恰好属于一张订单；一张订单可以含多个配送组。同一个内容 app 上点了两家店的外卖，付款一次、配送两趟、运费两份。

一件商品怎样到手、经哪个 app 下单，按下表的次序定；同一次购买的每一份各判各的，用的是同一个 `prefer`。
意向 app 是人物写在 `prefer` 里、被认出的那个下单 app（见「动作、名称与并行」），认不出就是没有意向。

| 次序 | 情形 | 结果 |
| --- | --- | --- |
| 先 | 绑定在 app 上的线上商品（`app_ids` 非空） | 意向 app 在商品登记的 app 之内就用它，否则按商品与本地日期抽取。若商品声明 `instant: true`，`quote_goods` 返回即时电子履约报价（`fulfillment="instant"`、`store_id=None`、`delivery_fee_fen=0`、`destination_id=present_location(state, agent_id) or agent.location_id`、`path=()`、`distance_meters=0`、`prep_seconds=0`、`weather_delay_seconds=None`），工具层预览写 `运费0元，付款即收货`；若 `instant: false`，走快递（`station_pickup`），寄往对应人物 `home_location` 所属城市（`home_location.city_id`）内最近驿站，到站天数和运费按最终的 app 取。两类线上商品人在路上都能下单 |
| 再 | 人停在卖这件店铺商品的地点 | 营业就到店购买，不看 `prefer`，没有下单 app；已打烊以 `LOCATION_CLOSED` 拒绝，不改成外卖 |
| 再 | 人在路上购买店铺商品 | 以 `ACTIVITY_PRECONDITION_UNMET` 拒绝，不看 `prefer` |
| 最后 | 外卖（店铺商品远程送达） | 候选店仅筛选**当前停留城市（`store.city_id == current_city`）**内卖这件商品、登记了至少一个内容 app、此刻营业的地点；没有候选店时由 `_require_store` 在当前城市内按四分支拒绝（不看 `prefer`）：本城无售门店报 `ACTIVITY_PRECONDITION_UNMET`（`unmet = ["required_location_id"]`，`No stores in the current city sell this item.`）；存在此刻营业的纯到店自提门店（`not apps_by_store[k]`）时取最近一家报 `ACTIVITY_PRECONDITION_UNMET`（`unmet = ["required_location_id"]`，`Purchase requires presence at <店名> while it is open.`）；无营业纯到店门店但存在至少一家已登记外卖 app 的门店（此刻均打烊）时取最近一家外卖门店报 `LOCATION_CLOSED`（`unmet = ["opening_hours"]`，`No delivery store is open right now; <店名> is <time_phrase>.`，复用 `content_prerequisite.time_phrase`）；仅存在已打烊的纯到店自提门店时取最近一家报 `ACTIVITY_PRECONDITION_UNMET`（`unmet = ["required_location_id"]`，`Purchase requires presence at <店名> while it is open (<time_phrase>).`）。候选店里有登记了意向 app 的，只在这些店里按（价款加运费，距离，店铺身份）取最小，下单 app 就是意向 app，不抽取，可以因此换到更远的店；没有，或没有意向，就在全部本城候选店里取最小，下单 app 按「店铺、本地日期」等概率抽取 |

意向从不产生拒绝，也从不消除拒绝；用不上时不退回、不给候选、不写任何提示。一次购买里同一家店仍只有一个下单 app、一个配送组、一份运费；
同一家店同一天的两次购买可以落在不同的 app 上。意向让商品分到不同的 app 或店时，订单、配送组、付款段和通知跟着变多，运费按配送组各收一份。
工具层商品行按没有意向的路线预览，给出实际商铺名称、评分和适用的运费、预计到达（即时电子履约商品显示 `运费0元，付款即收货`），实际以购买结果为准。

购买受理派生到店（`pickup`）、外卖（`delivery`）、快递（`station_pickup`）或即时电子履约（`instant`），冻结目的地、商品、报价、各张订单的付款方式与付款时长、购买时长和各段的起止。
`prepare_purchase` 为到店（`PICKUP`）与即时电子履约（`INSTANT`）记录同样冻结 `expected_at = state.current_time + duration`。
每条记录的下单 app 也在受理时冻结；意向只在受理时用一次，恢复和重放读记录，不重选店、不重抽 app。
外卖按受理时的天气和店铺到收货地的最短距离冻结公开预计送达和天气总延长。
途中变天、跨零点或恢复运行时均沿用这次报价。工具结果、在途待办和日计划只显示公开预计送达。
整组受理先按请求前的真实停留点计算全部购买报价与合并运费，再加同组出行的即时车费核对余额；
任一不足都拒绝整组，不会只买其中几件，两条调用的先后不影响结果。

| 履约 | 与出行的关系 |
| --- | --- |
| 到店（`pickup`） | 不能与出发同组开始；进行中的到店购买须先结束才能出发 |
| 外卖（`delivery`） | 只能在出发前已经开始，或与出发同组开始；收货地点是出发前的停留地点，人在路上时下不了单 |
| 快递（`station_pickup`） | 不依赖当前停留点，路上也能下单；不阻断出发 |
| 即时到账（`instant`） | 不依赖当前停留点，路上也能下单；不阻断出发 |

付款按订单抽取，订单一律按键升序处理，到店订单排在最后。付款方式的候选是绑定了 `purchase` 的功能 app 按身份升序、
末尾加一个 null，一张订单等概率取一次：抽到功能 app 表示跳到这个 app 付款；抽到 null 表示直付，
带下单 app 的订单就在下单的内容 app 里用绑定的银行卡付，到店订单没有 app 可开。
每张订单的付款占 10 至 20 秒，在内容 app 里直付也占这段时间；只有到店订单抽到直付时付款时长为 0，没有付款段。

购买时长抽 60 至 300 秒，一次购买只抽一次，付款包在里面：实际购买时长取抽到的时长与各张订单付款时长合计中较大的一个，
总时长减去付款时长合计即是下单时间。下单时间从购买开始起按订单键升序分给带下单 app 的订单：前面每张各得「下单时间整除张数」秒，
最后一张拿剩下的全部，长度为 0 的段不存在；到店订单不参与，只有到店订单时这段时间没有 app 在前台。
付款段紧接下单时间之后，按订单键升序首尾相接，最后一段结束于购买的计划结束。
下单段的前台 app 是这张订单的下单 app；付款段的前台 app 是抽到的支付 app，直付时是这张订单的下单 app。
一至两张订单时购买是 60 至 300 秒；四张以上订单的付款合计可以超过抽到的时长，这时购买按付款合计结束、没有下单段。
购买时长、分段和付款方式在受理时全部冻结，恢复和重放不重抽。

购买进行中，每个段的开始和结束都是时钟边界，下一次推进不得越过其中任何一个；
越过是运行故障 `Purchase phase boundary was skipped`。
付款段开始的那一秒把 `payment_started_at` 写到这张订单的全部记录上，走完的那一秒写 `payment_ended_at`；
第一个付款段恰好从购买开始那一秒起时，开始时刻在受理的同一次提交里写入。付款段结束不扣款。

受理时不扣款。购买走到计划结束的那一秒重新核验整次总额：余额不足则全部记录取消、购买活动记为失败，不付款也不收货。
余额足够时在同一次提交里按订单键升序逐张结算（`_pay_order`）：从人物账户转出这张订单的货款加它名下各配送组的运费，
把 `paid_at` 写到这张订单的全部记录上，写一条 `purchase_payment`，账户差额只记在这条事件上，起因是购买受理的结果；
再写这张订单的 `ORDER_PLACED`（「订单已下单」）和 `payment_notification`（「支付成功」）；到店（`FulfillmentKind.PICKUP`）与即时电子履约（`FulfillmentKind.INSTANT`）订单的记录随后在**同一次事务内于 `paid_at` 当秒立即调用 `settle_receipt` 完成收货**，起因是这张订单的 `purchase_payment` 事件（即时电子履约记录因此直接触发 `gain_on_receipt` 与 `reset_on_goods` 状态更新，且不登记任何发货或到站事件）。
订单之间不插入回调或其他结算，全部订单的 `paid_at` 都等于购买完成的时刻。
完成时只有一部分记录已付款是运行故障 `Purchase contains partially paid orders`；
有付款段没有走完是运行故障 `Purchase completion requires actual payment operation evidence`。
购买不能暂停。提前收尾或截止截断取消全部未付款记录，不付款、不收货、不产生任何通知，也不登记到达排程和发货排程；
那一秒正在进行的付款段就此截断，只留下开始时刻。恰在 stop_time 完成的购买先正常结算。

购买的每个带前台 app 的段在结束那一秒写一条 `app_foreground`，由 `purchase_phases.foreground_events` 在世界提交之前比较提交前后的世界得出。
下单段的 `step` 是 `ordering`，app 是这张订单的下单 app；付款段的 `step` 是 `payment`，app 是抽到的支付 app，直付时是这张订单的下单 app；
到店直付没有 app 可开，不写。只有一张订单时，下单 app 从购买开始开到进入付款，支付 app 从进入付款开到付款走完；
直付时下单 app 的下单与付款两条事件首尾相接，导出时并成一段。
购买被提前结束或运行截止时，正在进行的那一段在该秒截断并写出，之前走完的段不回删；余额不足导致购买失败时各段都已走完，记录保留。
到店订单没有下单段；只有到店订单的购买，在付款段之前没有任何 app 记录。

订单相关的通知共四种，人物都看不到，也不因此被叫醒。「订单已下单」「订单已发货」「订单已送达」是 `order_notification`，
「支付成功」是 `payment_notification`，字段见[记录引擎](05-recording-engine.md)。

| 通知 | 每什么一条 | 时刻 | 发送的 app | 记录集合 | 起因 | 正文 |
| --- | --- | --- | --- | --- | --- | --- |
| 订单已下单（`ORDER_PLACED`） | 每张带下单 app 的已付款订单（含外卖、快递与即时电子履约） | 付款时刻 | 订单的下单 app | 这张订单的全部记录 | 这张订单的付款事件 | `已下单：{商品名列表}` |
| 支付成功（`payment_notification`） | 每张已付款订单；支付 app 与下单 app 都为空的不发 | 付款时刻 | 支付 app，直付时是订单的下单 app | 同上 | 同上 | `已消费 {金额} 元，购买{商品名列表}` |
| 订单已发货（`ORDER_SHIPPED`） | 每趟配送，外卖和快递都发；到店与即时电子履约不发 | 付款后经过「付款到公开预计送达的剩余秒数」的十分之一，向上取整到秒 | 这趟配送的下单 app | 这一趟的记录 | 所属订单的付款事件 | `{商品名列表}已发货` |
| 订单已送达（`ORDER_DELIVERED`） | 每趟外卖配送；快递、到店与即时电子履约不发 | 真实送达的时刻 | 这趟配送的下单 app | 这一趟的记录 | 这一趟的到达事件 | `{商品名列表}已送达`，有延误时附该趟的延误说明 |

付款时刻是购买完成、真正扣款的那一秒；一次购买的全部「订单已下单」「支付成功」在这一秒发出，每张订单先写「订单已下单」再写「支付成功」。
付款时公开预计送达已过就当秒发货。距公开预计送达还有 60 秒就在付款后 6 秒发货，还有 700 秒就在付款后 70 秒发货。
商品名列表是这条通知所含记录的商品名，按 `goods_id` 升序用「、」连接，同一商品多份写成「名称×份数」。
发货通知用一条预排事件实现：种类 `order_shipped`，身份 `shipped-{这一趟里最小的 order_id}`，与到达排程取同一条记录，
载荷是这一趟的记录身份，起因是所属订单的付款事件。`delivery_events` 跳过到店（`PICKUP`）与即时电子履约（`INSTANT`），仅为外卖与快递排程。到期时只写这一条 `order_notification`，不写别的事件，不求值回调，
不唤醒人物，也不算进人物下一次决策时刻的候选；人物睡着时照写，到期时刻晚于运行截止的不发。
一次购买的排程序号从现有最大序号加一开始，先按趟的顺序分给各趟的发货排程，再按同样的顺序分给各趟的到达排程，
所以同一秒到期时发货通知先于到达处理。外卖送达时先写人物可见的到达事件，若人物清醒则同刻结算收货，再写「订单已送达」；若人物正在睡眠，到达只将记录置为 `arrived`（写入 `arrived_at`，`received_at` 保持为空）并发出「订单已送达」，不唤醒人物、不结算进食与收货（`settle_receipt` 拒绝在睡眠中执行），待该人物睡醒当刻在同一时间推进边界内按 `(arrived_at, order_id)` 顺序自动结算收货（`status` 置为 `delivered`、`received_at` 为醒来时刻、`recipient_asleep = false`，`goods_received` 的起因指向先前的 `delivery_arrival` 事件）；若运行在人物醒来前截止，记录保持 `arrived` 状态且不产生收货。
快递到站不发「订单已送达」，沿用到站取件通知，照发「订单已下单」「支付成功」「订单已发货」。
即时电子履约（`FulfillmentKind.INSTANT`）订单有下单 app 而无物流：只发「订单已下单」（`ORDER_PLACED`）与「支付成功」（`payment_notification`），不发「订单已发货」与「订单已送达」，并在付款同次事务中当秒完成收货。
到店当场买的订单只有「支付成功」，由支付 app 发；抽到直付时一条通知都没有。
付款后到店订单与即时电子履约订单当秒收货（`status` 立即置为 `delivered`），外卖在到期时真实送达（清醒当刻收货、睡中暂存 `arrived` 并在睡醒当刻收货），快递先到`home_location.city_id` 内最近驿站，再由本人到站后在本站开始一件事时领取。
已付款、状态为 `pending`（外卖或快递在路上）、`arrived`（外卖在睡中已送达、待醒来收货）或 `ready_for_pickup`（快递已到驿站、等本人领取）的商品履约记录是本人的在途订单；
未付款的 `pending` 记录是进行中购买的报价，不算在途；即时电子履约记录在付款当秒即收货，不留在途订单中。待办层的 `orders` 与零点计划的「在途订单」都用同一个函数按这一条选出，
见[人物](06-agent.md)「进度、待办与记忆」与「零点计划」。
外卖商品履约记录的 `trip_id` 写成 `<店铺>-><收货地>:delivery`；后缀 `delivery` 不是出行方式身份，与数据集定义了哪些出行方式无关。
外卖送达和快递到站按一趟配送各登记一条到达事件，起因恰为这一趟所属订单的那条付款事件。
各趟按预计到达时刻、`group_key` 升序排程，排程身份是 `delivery-{这一趟里最小的 order_id}`，
外卖实际应送达时刻计入受理时冻结的全部天气延长，快递按公开预计到站，这两类实际到达时刻均不能早于付款。
付款时已经到期的配送在购买完成的同一次推进里到达。外卖在公开预计和实际应送达之间仍处于在途，尚不能收货。
送达事件按趟说明天气总共延长多久、实际送达比下单预计晚多久。付款等待只影响后一项。
没有延误时省去说明，不足一分钟的延误写实际秒数。该趟多件商品共用一次说明。
预计到达时刻、履约方式和目的地都相同而配送组不同的记录不并成一趟，排出的到达事件不再被改写起因。
在驿站无论点名哪个单元，这一次受理都领取本站全部到站包裹并开始所点名的单元，取件时长就是该单元的内容时长；
没有到站包裹时本站的任何 interact 都返回 `PARCEL_NOT_READY`。
驿站取件的动作结果带着所领取的商品履约记录在领取后的快照；人物可见的购买明细和已结算文字只写这条动作自己下的订单。
购买明细的每一行带 `channel`：下单 app 的完整名称，或「到店」；取自记录上的下单 app，不取人物写的 `prefer`；这次请求的受理与终结结果都带。已结算的购买句不写渠道。
到店和外卖的购买明细另带实际卖出商铺的名称和评分。搜索和购买受理时尚未产生这份商品的品质。

真实付款生成信封资金变化；真实收货应用[交换效果](02-exchange-engine.md)、回调状态重置（`reset_to_cap`）与收货累加（`gain_on_receipt`）和个人事务累计。一份收货依次结算：这一份原有的效果（结算前记录收货前放松需要）；品质（只到店与外卖）；口味或执念（食品、零食与饮料结算口味：胃口结论、放松需要的一笔、写口味表，到店与外卖写商品行与实际卖出商铺行，快递取件与即时电子履约只写商品行，规则见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」；`category == "goods"` 且非食材包商品结算执念：用收货前放松需要与已付等效余额求圆梦结论、施加 `craving:fulfilled` 额外缓解并清零该商品执念存量，食材包商品 `craving` 恒为 `null`，规则见[交换引擎](02-exchange-engine.md)「心里惦记与心痒难耐」）；收货事件；回调状态重置与收货累加，重置的是食材包状态时同一刻记下人物的 `kit_resets`（见「出行、内容与搜索」）。
声明了 `sale_window` 的商品在报价准入（`purchase_offers.quote_goods`）时按运行时区核验：早于 `starts` 或到达及晚于 `ends` 均以 `ACTIVITY_PRECONDITION_UNMET`（`unmet = ["sale_window"]`）拒绝；搜索目录投影（`search_catalog`）仍保留该商品可见并分别标注「`M月D日 HH:MM 开售`」或「`已截止售卖`」。
执念表只在四类权威提交时刻写入（实现归属 `simulation_engine/body/craving.py`，只读投影绝不回写状态）：`complete_searches` 与 `complete_assistants` 在投影 `answer_goods_rows` 前为返回的去重非饮食非食材包商品叠加浏览脉冲 `CRAVING_SEARCH_PULSE`；`InteractivityRuntime.settle_completion` 在应用或地点内容完整播完时为标题或摘要不区分大小写命中 `cue_keywords` 的商品叠加 `CRAVING_CONTENT_PULSE`（`_push_preview_state` 丢弃式预览不写入）；`settle_receipt` 结算圆梦缓解并清零存量；共享时钟步长（`TimeAdvanceCoordinator._next_epoch` 纳入满足 `w(ends) >= 1.0` 的未购商品 `ends` 边界，并在 `advance` 结算）跨过 `sale_window.ends` 且该人物从未购买该商品、截止存量不低于 `1.0` 时清零存量、结算 `+0.15` 放松需要（`cause = "craving:missed"`）并写 `craving_expired` 环境事件（睡中不唤醒）。
到店拿到或外卖送到时，每条商品履约记录在这次收货事件上登记一项品质，抽样依据是这份商品的实际卖出商铺评分。
同款多份分别结算，后一份按前一份写进口味表之后的存量判断；重复处理已收货的记录直接返回原状态，不再写口味表，也不再结算放松需要的那一笔。快递到站、本人取件、即时电子履约与取消购买均不抽品质（即时电子履约既无 `store_id` 也无 `quality`，其收货起因指向该订单的 `purchase_payment` 事件）。
在地点做完写了完成效果的事只结算完成效果（写了 `food` 的另结算一份口味，见「出行、内容与搜索」），不是收货，不重置回调状态，不累计个人事务。
取件、付款、前台区间与通知的原因均指向真实源事件，重复请求、恢复与重放不重新选择或重复应用效果。

<a name="simulation-engine-唤醒-日计划与个人事务"></a>
## 唤醒、日计划与个人事务

共享时钟推进到一个边界后，命中唤醒表里至少一个原因才请人物决策。唤醒表是代码里的唯一声明，
原因的名称、类别和先后都以它为准；「能否叫醒睡着的人」一列就是代码读的 `can_wake_sleep`。

| 序 | 名称 | 类别 | 能否叫醒睡着的人 |
| --- | --- | --- | --- |
| 1 | `planned_end` | `time_boundary` | 能 |
| 2 | `felt_band_change` | `state_change` | 不能 |
| 3 | `delivery_arrival` | `event_arrival` | 不能 |
| 4 | `reconsideration_interval` | `time_boundary` | 不能 |
| 5 | `rejection_feedback` | `outcome_feedback` | 不能 |
| 6 | `session_open` | `time_boundary` | 能 |
| 7 | `progress_report_due` | `time_boundary` | 不能 |
| 8 | `no_active_activity` | `time_boundary` | 不能 |
| 9 | `reminder_due` | `reminder_due` | 不能 |
| 10 | `duty_boundary` | `duty_boundary` | 不能 |
| 11 | `app_push` | `reminder_due` | 不能 |

人物醒着时命中的原因都保留。人物睡着时只保留能叫醒睡着的人的行，`planned_end` 一行还要求结束的是睡眠本身。
所以睡眠只在自己的计划结束或睡中自然醒边界结束：日计划提醒、个人事务提醒、推送、外卖送达、快递到站、班次起止、
重估间隔和进度播报都不叫醒睡着的人，人物也不能暂停或提前结束进行中的睡眠。
睡着时到点的提醒不交付，醒后同一本地日内补交付。
`planned_end` 所说的活动做完，包括做完自己结束的搜索（`ActivityKind.SEARCH`）与个人助手咨询（`ActivityKind.ASSISTANT`）：两者做完那一秒分别由 `complete_searches` 或 `complete_assistants` 写回 `concluded_at`、不留待收尾，同样记 `planned_end` 并分别以 `mode = "resume_search"` 或 `mode = "resume_assistant"`（挂起已被穿插唤醒消费时为 `regular`）恢复唤醒继续决策。

系统层用平常的话告诉醒着的人物哪些事会再请他决策，睡着时能叫醒他的写在讲睡眠的那一条里；转述和怎样核对系统层与唤醒表一致见[人物](06-agent.md)「提示与工具」。
这张表增删行，或改了某行能否叫醒睡着的人，系统层的说法要在同一个变更里跟着改。

睡醒那一刻同时记 `planned_end` 和 `session_open`：`session_open` 的含义是本人有一段睡眠恰在本边界完成，
运行开始时由初始待处理原因表达。体感分级没有变化时，睡醒的原因列表是 `planned_end`、`session_open`、
`no_active_activity`；这一觉不短于重估间隔时，照醒着时的规则还多一项 `reconsideration_interval`。
同一边界同一类别只计一次，`planned_end` 与 `session_open` 同属 `time_boundary`，
按类别订阅的回调只执行一次。`rejection_feedback` 出现在两类同刻再唤醒场景：跨人物资源冲突被 `BarrierMerger` 回滚后，以及非钉住内容 app 打开经 `content_filter` 重抽耗尽由 `BarrierMerger` 原子提交 `ContentFilterEmptyError`（`CONTENT_PREREQUISITE_UNMET`）业务拒绝后（沙盒内业务拒绝直接在当前 `AgentLoop` 内部纠偏）。

天气与气温由冻结 `Catalog` 统一提供（优先读取 `catalog/weather.jsonl` 声明的分城逐日实况；未配置或零行时由 `Catalog` 按种子确定性合成），`WorldState` 不再保存 `weather_by_date`。
各运行入口通过 `Catalog.daily_weather(city_id, local_date)` 读取当日条件与极值，并通过[交换引擎](02-exchange-engine.md)的跨零点分段半余弦插值求出整数当前气温 `temperature_c`（在途时人物主循环`环境层`锚定出发城并随到达提交切换目的城，而`个人助手子会话`在途即按 `resolve_anchor_location` 前瞻锚定目的城）。每个实际本地午夜，按目录已登记的全部 `city_id` 升序各自写出一条 `environment_event`（`kind = "weather"`，`scheduled_id = weather-{city_id}-{local_date}`，封闭字段集 `{kind, city_id, local_date, condition, speed_factor, min_temp_c, max_temp_c, scheduled_id}`）。
日历同样在实际本地午夜登记，时间回调只在数据集声明的时间登记；
绝对时钟在夏令时变化时仍单调推进。停止时先完成真实结算和正常 run_end 回调，再写终态。

零点边界（不是运行终点）的推进提交之后依次执行：日回顾（输入对象首键为与 `生活决策` 逐字节相同的统一静态 `人设层`）、月回顾（每月第一个零点，零人设注入）、年回顾（每年第一个零点，零人设注入）、零点计划（`day_plan_inputs` 按固定前缀顺序依次注入与 `生活决策` 逐字节相同的统一静态 `人设层`、`initial_state.prior_facts` 对应的 `既往事实`、非空时写入的 `当前阶段目标` 与由 `[sociology.work_schedule]` 生成的 `上班安排`，再接 `计划日期`、`回顾时段`、`生成时刻`、`当前可用余额`、上一天目标与已核验经历自然驱动跨月演进），随后 `LifeEngine.decide_midnight_rhythm()` 在提交新一天世界状态时将全员 `agent.day_session` 置为 `None` 完成跨日重置（各人物手机应用内的 `agent.assistant_threads` 个人助手会话历史原样保留跨日延续）；`prepare_plan_day` 与 `memory_digest` 均不使用 `sort_keys=True`，保留静态字段前置、动态字段置后的构造顺序以配合网关前缀缓存。
最后判定这一秒的唤醒与下一次唤醒时间，所以这一秒的第一次唤醒看得到刚登记的回顾与计划；运行宿主每次提交共同检查点之后（新建运行的初始检查点、反事实分支的干预检查点与每一步的检查点），以及普通恢复启动时、首次唤醒之前，
按同一次序补做（触发点见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」）；运行到终点时都不做。回顾与计划都不是决策、不经人物，规则见[人物](06-agent.md#agent-日月年回顾)
「日、月、年回顾」与[人物](06-agent.md#agent-零点计划)「零点计划」。

日计划保存自然语言目标和可选提醒，人物通过 revise_day_plan 或个人事务收尾控制状态。
删除根据自然语言目标自动判定进展、完成时间和奖励的路径；内容与行程的实际进度仍保留。
个人事务只根据真实收货和明确人物请求变化，不依据付款推断已经收到。
个人事务只记要取得的商品：新增一条时 `item` 写商品名，在全部商品的名称里解析到唯一一件才受理，`quantity` 写份数；
解析不到唯一一件时，宿主退回整条控制请求，环境用同一个函数复核，各条问题合并成一次 `ACTION_REQUEST_INVALID`，明细是 `errands[j].item` 上的 `NAME_NOT_FOUND` 或 `NAME_AMBIGUOUS`，不带候选。
打电话、做家务这类没有商品的打算不是个人事务。

<a name="simulation-engine-归日"></a>
## 归日

一个事件按它的发生时刻 `occurred_at` 在场景时区的本地日期归日，零点整（00:00:00）算新的一天：23:59:59 的事件属于前一天，
00:00:00 的时点事件和恰在 00:00:00 结束的区间都属于新的一天。全系统只用这一条规则：日期由 `foundation/time/readable.py` 的
`local_date` 算出，一天的窗口由 `simulation_engine/observation/memory/days.py` 的 `day_window` 给出；今天条目与零点收尾条目、「近三天」与日、月、年回顾的期次、检索记忆的日期、
进度层的当日拒绝和零点计划的回顾时段都用它。

一天的窗口左闭右开：从这一天的本地零点起，到下一个本地日的零点为止，不含后一个零点；夏令时那天不强定为二十四小时。
D 日的零点界 B_D 是 D 日本地零点之前最后一个事件的序号，没有这样的事件时为 0；全仓的零点界只经 `day_bound` 一处求出。
事件按发生时刻单调追加，所以序号落在 (B_D, B_{D+1}] 的事件恰是 D 日发生的事件。
B_D 只有时钟到达 D 日零点之后才确定，在那之前读取是完整性故障 `Day bound is read before the day starts`。

时钟推进的候选边界含场景本地零点，所以一次提交不跨零点，同一次推进的事件都在同一个本地日。
活动在哪天结束就记在哪天：23:30 入睡、次日 07:30 醒来的睡眠，开始记在入睡那天，结束句记在醒来那天；
跨过零点仍在进行的事，前一天只记开始，写法见[人物](06-agent.md)「进度、待办与记忆」。00:10 的决策和它的自述属于新的一天。

零点计划的回顾时段按同一个窗口取，同样左闭右开：零点时是刚过去的那一天，到这次零点为止、不含零点那一秒；
运行开始、恢复或分支时是当天零点到生成时刻，不含生成时刻那一秒，起点恰为零点时为空时段。
恰在零点那一秒结算的结果、送达、结束、收尾和经历只进新一天的计划，不被前后两天各算一次。

## 回调事务

回调状态与规则的数据声明归[配置](08-configuration.md)和[资源引擎](03-resource-engine.md)。
动作触发能订阅哪些动作只写在[资源引擎](03-resource-engine.md)「声明式回调」；搜索（`search_world`）与个人助手（`ask_assistant`）均不在其中，受理后不触发任何动作回调。
真实收货除触发 `reset_on_goods`（`reset_to_cap`）外，还为声明了 `gain_on_goods` 包含该 `goods_id` 的状态触发累加（`StateGainResult`：`kind="callback_effect"`、`type="gain_on_receipt"`、`rule_id=None`、`state`、`goods_id`、`before`、`after`，其中 `after = min(cap, before + 1)`），起因均为 `goods_received` 事件。重置的是食材包状态时，同一刻在人物的 `kit_resets` 里记下这件商品与收货时刻，见「出行、内容与搜索」。
凭状态开始（`consume_on_start`）覆盖地点内容（`Content.consumes_state`）、声明边出行（`MapEdge.consumes_state`）与商业酒店睡眠（`Location.sleep_consumes_state`）三类开始扣除：`ConsumeOnStartResult` 的 `content_id` 为 `str | None = None`（地点内容为非空内容身份，跨城边出行与酒店住宿睡眠为 `None`），`AgentSandbox` 与 `BarrierMerger` 共用的 `_start_effects` 按实际动作绑定 `CallbackCause("action", action_kind, ...)`（`action_kind` 取 `"interact"`、`"travel"` 或 `"sleep"`，锚点 `<action_id>:consume`），和状态增量一样可以成为阈值触发的来源。
执行按规则身份排序，真实触发和效果落在同一事务；每日次数和运行起止的一次性标记持久化。
阈值回调每次提交最多触发一次，不级联。状态提示比较整个触发后的净可见结果，抵消变化不提示。
支出余额不足记录 paid=false，账户不变，后续效果继续；所有效果都有唯一真实原因。
回调提醒只在清醒且本地允许时段登记，当日一次，不选择内容、不唤醒人物。

## 原子性与恢复

观察只能读取已提交版本。`LifeEngine` 全部公共方法均为同步 `def`，绝不原地修改 `self.context.state`（由 `CommittedWorldGuard` 守卫）：写观察事件之前、每一步
世界推进或屏障提交之前各与已提交世界规范 JSON 比较一次（检查点的比较见[记录引擎](05-recording-engine.md)「权威事实与投影」），不同即运行故障，
报 `Engine world differs from the committed world`，不写这条观察、不调用模型、不提交这一步；运行失败事件不比较，
照常写入。模型请求与响应、记忆更新、行动请求和零点计划与回顾失败时的模型证据只追加证据，不比较。

`AgentSandbox` 为每位就绪人物持有深拷贝沙盒世界（候选世界）：活动与已处理动作两个集合各换一个新容器，与当前世界共享没有变的条目，其余部分完整复制，并通过 `lookup_targets`、`compact_snapshot` 与 `finish_wakeup` 同步接口维护 `_loaded_target_keys` 与 `_delivered_layers`（仅在初始化、`lookup_targets`、非终结 `dispatch_world_tool` 与 Compaction 时更新，终结边界工具不覆盖）。沙盒派发开始调用时构造 `ToolInvocation(..., sandbox_preview=True)`：对非钉住推送的内容 app 打开仅完整执行请求校验、名称解析与 `app_prerequisite_refusal` 准入校验并以首个合格代表集生成丢弃式沙盒预览活动使边界退出 `AgentLoop`，绝不调用过滤模型也不向主模型回传该预览内容。
候选世界改动条目一律换成新条目、从不原地修改（见[状态与序列化](09-io-formats.md)「世界、人物与活动」），所以沙盒尝试
被丢弃、冲突回滚或正常提交，已提交世界都保持原样，推进与提交前后的比较（阈值回调、导航前台、购买前台区间、停留进出）总能看到真实的
提交前世界。`ObservationBuilder.layer_changes(before, after)` 将内部观察键 `("environment_layer", "memory_layer", "todo_layer", "progress_layer", "tool_layer")` 映射为公开层键 `("环境层", "记忆层", "待办层", "进度层", "工具层")` 计算精细子键级差量（全等层完全省略）：`环境层` 逐键比对 `observed_at`、`body`（仅含发生分级变化的体感子键）、`palate`（变了整份输出）、`craving`（变了整份输出）、`balance`、`location`、`weather`、`temperature_c`、`duty`、`tomorrow`；`记忆层` 比对 `可查`、`既往事实`、`近三天`（三者日内恒定不产生冗余差量）与 `今天`（严格前缀追加输出 `今天_append`，同日搜索或个人助手恢复尾部覆写输出 `今天_tail`）；`待办层` 逐键比对 `paused_activities`、`errands`、`orders`、`day_plan`；`进度层` 逐键比对 `session_started_at`、`events`（严格前缀追加输出 `events_append`）与 `rejected_today`（严格前缀追加输出 `rejected_today_append`）；`工具层` 比对 `gate`、`callable_index` 并按 `(kind, name)` 对比 `targets` 生成 `group_deltas`（对 `added`/`updated` 显式调用 `tool_groups.compact` 压缩并省去空列表键）。

各人物在 `AgentLoop` 内部仅把草稿缓存在私有沙盒 `AgentSandbox` 内，待并发协程全部退出后交由 `BarrierMerger` 处理：
- `BarrierMerger._build_wakeup`：从只读存储预装配 `AgentWakeupInput`（含 `run_id`、`local_date`、`day_session`、`boundary_delta_payload`、`resume_result_payload` 与 `settled_day_events`），若检测到 `agent.day_session` 存在且 `local_date != 当前本地日期`，一律按过期会话丢弃置为 `None`。当 `"rejection_feedback" in obs.get("wake_reasons", ())` 时，`_regular_boundary_delta(context, agent_id, day_session, obs)` 从当前秒的已提交 `action_result(status="rejected")` 读取最新拒绝结果，构造 `{"ok": False, "result": public_result(...), "boundary": ..., "changes": ...}` 经配对 `role: "tool"` 交付主模型（成组开始拒绝时 `LifeAgent._boundary_tool_messages` 向组内全部挂起调用传递 `ok: False`）。
- `BarrierMerger.prepare_interact_filters` 与 `stage_content_filters`：扫描沙盒产出的非钉住内容 app 打开任务，由 `RunHost` 并发运行 `ContentFilterRunner` 后校验 `task_key` 非空无重复且 `mode` 与 `selected_ids` 自洽，通过后写入瞬态 `EngineContext.staged_content_filters`（违规先记英文错误日志再抛 `ProtocolError`）。
- `BarrierMerger.commit_barrier`：按 `agent_id` 升序以 `ToolInvocation(..., sandbox_preview=False)` 进行权威重放并核验跨人物冲突。重放前先按动作收集关联 `staged_content_filters` 中的全部 `filter_drafts` 并将占位 `occurred_at == 0` 覆写为 `staged.current_time`，保证无论成功还是空结果拒绝，过滤模型证据一律同事务落盘。无冲突分支将 `SandboxOutcome.day_session`（`AgentState.day_session`）连同证据草稿在单次 SQLite 事务中原子合入，并将 `SandboxOutcome.compaction_records` 写为 `environment_event`（`kind="day_session_compacted"`，`visibility="system"`，`source_kind="environment"`）及 `"DAY_SESSION_COMPACTED"` 运维日志。若单条或成组边界在权威重放中捕获 `StartGroups.dispatch` 透传的 `ContentFilterEmptyError`，保留该次唤醒中在边界操作前已重放成功的零耗时控制操作与前序草稿，排空失败边界草稿后经 `group_rejection` 为失败边界写出 `action_requested`、`action_rejected`、`action_result(status="rejected", error_code="CONTENT_PREREQUISITE_UNMET")` 与已收集的 `filter_drafts`，原样落盘 `outcome.day_session` 并附加 `"rejection_feedback"` 调度同刻再唤醒（不触发跨人物冲突回滚）。若后位人物的前置条件已被前位人物的提交改变，`_conflict_rollback(before, agent_id)` 直接保留回滚基准 `before.agents[agent_id]` 中本轮唤醒开始前的 `day_session`，彻底丢弃失败沙盒内的全部中间推理、Compaction 变更与局部目标加载，重置 `next_decision_at = before.current_time`（附加 `"rejection_feedback"` 唤醒原因，不写入工作区 `MEMORY.md`），由下一次同刻屏障重新以干净的唤醒前会话状态重算。`commit_barrier` 与 `TimeAdvanceCoordinator.advance` 均在 `finally` 块清空 `staged_content_filters`。
- `BarrierMerger.record_failed_evidence(agent_id, wakeup_id: str | None, drafts)`：放宽 `wakeup_id` 支持 `None`，使 `app_push` 触发的 `content_filter`（`occurred_at = 0`）在异常中止时可无损对齐至已提交 `state.current_time` 补写失败证据。

共享时钟结算与事件在同一事务提交，共同检查点保存共同世界（含各人物 `AgentState.assistant_threads`、`AgentState.suspended_loop`、`AgentState.day_session` 及内容活动 `ActivityState.approved_queue` / `autoplay_enabled`，不含瞬态 `staged_content_filters`）和全体人物工作区。
恢复严格核对原始 `personas/*.toml`、`config.toml`、目录、内存地图和完整 `ModelIdentity`；反事实干预 `apply_counterfactual` 强制清空全部人物的 `suspended_loop = None` 与 `day_session = None`（保留检查点前已提交的 `assistant_threads`）；只读重放只消费冻结事实。

唤醒身份 `wakeup_id` 为 `f"{run_id}:wake:{current_time}:v{state.version}:a{agent_id}"`，动作身份 `action_id` 为 `{wakeup_id}:action:{序号:04d}`，由人物一侧在唤醒会话内形成（见[人物](06-agent.md)「宿主模型协议」）。沙盒与屏障登记时
核对这个形式，不符直接抛出 `ProtocolError`。由于移除了批处理决策轮外壳与同秒续接重建，废弃 `decision_id`、`round_id`、`same_moment_rounds`、`same_moment_stage` 与 `DECISION_ROUND_ABORTED`；单次主唤醒与个人助手子会话内的回合预算由对应模型档案的 `max_react_turns` 约束，搜索子会话由可达目录规模自适应派生 `turn_budget`，用尽直接抛出 `ProtocolError`。

世界状态的 `processed_actions` 以动作身份为键，保存已结算动作的状态与即时结果，只留规则还会读取的条目：

- 沙盒本刻或本次唤醒内已结算的结果：拒绝脉冲与沙盒差量计算读它；
- 开始了进行中、挂起中或暂停活动的那条动作：活动终结（自然结束、搜索或个人助手到期、被控制工具结束或在实验终点截断）时核对它仍在，
  不在是协议故障 `Activity origin action is missing from processed actions`。

时钟每推进一次，先删去其余条目，再结算这次推进；在这次推进中或其后的唤醒里终结的活动，开始动作留到下一次推进才
删去。活动终结不改写开始动作存下的结果。每条动作的完整记录始终在 `action_requested` 与 `action_result` 事件里。
