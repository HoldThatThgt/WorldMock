# WorldMock 产品设计说明书 — 状态与序列化

## 单一状态归属

完整环境由不可变输入对象承载，世界由唯一已提交 `WorldState` 承载。运行状态结构版本 `WORLD_SCHEMA_VERSION` 为 `23`，运行清单结构版本 `RUN_MANIFEST_SCHEMA_VERSION` 为 `11`；
`personas/*.toml` 与 `config.toml` 各自的 `schema_version` 写在[配置](08-configuration.md)「人物声明」与「运行配置」的字段表里。
不接受旧结构、兼容字段、迁移和 fallback；所有当前模型拒绝未知字段，原始 JSONL/TOML 输入规则归
[配置](08-configuration.md)与[资源引擎](03-resource-engine.md)。
一个结构号只守一种结构：字段集合、取值闭集或可接受的取值域变了才升号，只有取值变了不升号。
运行清单结构版本不是 `11` 的运行不能打开、恢复或重放，报 `Runtime environment identity mismatch`；
导出里冻结的运行清单不是 `11` 时，导出认证报 `Export frozen run manifest or environment identity is invalid`。

```mermaid
flowchart LR
    Input["不可变完整环境输入"] --> Context["EngineContext（全员人设与身体）"]
    State["唯一已提交 WorldState"] --> Context
    Context --> Barrier["prepare_barrier 生成只读唤醒快照"]
    Barrier --> Sandbox["AgentSandbox 沙盒分支与草稿"]
    Sandbox --> Merge["BarrierMerger 核验并发冲突"]
    Merge --> State
```

## 世界、人物与活动

世界保存完整环境身份、`persona_sha256s`（全员人物原字节摘要映射）、`config_sha256`、唯一种子与随机根（分城每日天气与昼夜气温归冻结 `Catalog` 持有，不再存入 `WorldState`）、
共同时钟、全员人物集合（`len(agents) >= 1`）、N+1 个资金账户（`external:scenario` 加每位注册人物的 `agent:{agent_id}`）、活动、订单、调度边界、`processed_actions`（`StoredAction` 已移除 `receipt` 字段）、跨模块屏障状态与调度视图 `SchedulingState`（`state/decisions/round.py`；已彻底删除 `WorldState.presentation_state` 与商品呈递状态）。跨模块边界传输对象统一在 `state/decisions/barrier.py`、`state/decisions/assistant_thread.py`（由 `barrier.py` 重导出）、`state/decisions/day_session.py` 与 `state/decisions/content_filter.py`（均归属 `FOUNDATION`，同时导出 `FIVE_LAYER_KEYS` 供 `observe.py` 复用）定义，配套请求模型归属 `state/interaction/requests.py`、`state/interaction/search_requests.py`、`state/interaction/assistant_requests.py` 与 `state/interaction/content_filter_requests.py`（共用 `state/interaction/schema.py` 的 `ToolRequestModel`、`NonBlankWireStr` 与 `deepseek_strict_schema`：线上严格工具 Schema 仅允许 `^...$` 全串锚定的固定格式 `pattern`，全部非空白文本与标识参数通过 `NonBlankWireStr` 线上输出纯 `string`、本地执行严格非空白校验），模型调用用途常量（含 `CONTENT_FILTER_PURPOSE = "content_filter"`）归属 `state/model/exchange.py`：包括 `DaySessionState`、`AssistantThreadState`、`AssistantTurnRecord`、`SuspendedLoopState`、`AgentWakeupInput`（`mode` 取 `Literal["regular", "resume_search", "resume_assistant"]`，以通用字段 `resume_result_payload: dict[str, Any] | None = None` 取代已删除的单用途 `search_result_payload`，并持有 `run_id`、`local_date`、`day_session`、`boundary_delta_payload`、`settled_day_events`）、`ToolDispatchResult`（含 `activity_id: str | None = None`）、`SandboxOutcome`（含 `day_session: DaySessionState` 与 `compaction_records: tuple[dict[str, Any], ...] = ()`）、`SearchTaskSpec`、`SearchSessionOutcome`、`SearchCommitReceipt`、`AssistantTaskSpec`、`AssistantSessionOutcome`、`AssistantCommitReceipt`、`ContentFilterCandidate`、`ContentFilterTaskSpec`、`ContentFilterOutcome`、`BarrierCommitReceipt`。
人物保存实际地点、身体、当前槽位活动、内容共享进度、个人事务、日计划、回调状态、每日幂等标记、已激活商业住宿有效期（`AgentState.lodging_stays` 为 `dict[str, int]`，映射 `location_id -> checkout_epoch`）、跨唤醒与跨日持久化的个人助手会话历史 `assistant_threads: dict[str, AssistantThreadState] = Field(default_factory=dict)`（以已登记个人助手 `app_id` 为键，跨本地午夜、检查点恢复与反事实分支均原样保留）、可选的无栈挂起载荷 `suspended_loop: SuspendedLoopState | None`、日会话连续状态 `day_session: DaySessionState | None = None`（初建为 `None`，日内首次唤醒提交后赋值，午夜零点重置与反事实干预时置为 `None`）、口味表 `taste_table`、执念表 `craving_table` 以及各食材包状态最近一次被商品重置的记录 `kit_resets`。
已删除 `same_moment_rounds`、`same_moment_stage`、`same_second_continuation` 与 `search_result_payload`。

口味表 `taste_table` 恰为 `{goods, contents, stores}` 三个对象，分别以商品身份、地点内容身份、实际卖出商铺的地点身份为键；每一行恰为 `{fatigue_stock, habit_stock, last_eaten_at}`：两个存量是有限非负数，`last_eaten_at` 是纪元整数秒。新建世界时三个对象都为空，行只增不删；写入时刻与换算见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」。执念表 `craving_table`（模型 `CravingTable`）恰为 `{rows}`，以非饮食非食材包商品身份 `goods_id` 为键，每行（模型 `CravingRow`）恰为 `{craving_stock, last_cued_at}`：`craving_stock` 是落在 `[0.0, CRAVING_MAX_STOCK]` 内的有限浮点数，`last_cued_at` 是非负纪元整数秒；新建世界时为空字典，写入时刻与换算见[交换引擎](02-exchange-engine.md)「心里惦记与心痒难耐」。`kit_resets` 以食材包状态名为键，值恰为 `{goods_id, received_at}`，两项都不为空；从没被商品重置过的状态没有条目，新建世界时为空对象。心理驱力档位（口味两档与冲动敏感度）不存进世界，结算时读冻结的对应 `personas/*.toml`。所用的食材包记录 `{goods_id, received_at}` 在人物与活动上是同一个形状，抄进活动时另建对象。形状不合的值在写入与加载检查点时由模型拒绝：`KitUse` 两项一空一不空以 `kit goods_id and received_at must both be set or both be null` 拒绝，`kit_resets` 的值没有商品以 `kit_resets entries must name the resetting goods` 拒绝，口味表的存量为负或非有限、时刻为负或带未知字段由 pydantic 拒绝；恢复不另按冻结目录核对口味表、`kit_resets` 与活动 `kit`。

`DaySessionState`（定义于 `state/decisions/day_session.py`，继承 `StateModel` 的 `FrozenModel` 配置，确保 `model_dump(mode="json")` 与 `canonical_json` 往返无损）显式持有十个字段：

| 字段 | 类型与默认 | 约束与语义 |
| --- | --- | --- |
| `local_date` | `str`（`^\d{4}-\d{2}-\d{2}$`） | 绑定当前日会话对应的规范 ISO 本地日期；跨午夜重置时销毁旧对象 |
| `system_prompt` | `str`（`min_length=1`） | 日会话建立时固化的 `系统层` 紧凑 JSON；日内恒定不变，供 Compaction 原样复用 |
| `tools_digest` | `str`（`^[a-f0-9]{64}$`） | 等于当前 `life_tool_schema_sha256()`，恢复或复用会话时核验工具定义一致性 |
| `messages` | `tuple[dict[str, Any], ...]` | 长度至少为 `2`；`messages[0]["role"] == "system"` 且 `messages[1]["role"] == "user"`；索引 `>= 2` 严禁出现 `role == "user"` |
| `pending_boundary_calls` | `tuple[str, ...] = ()` | 非空白去重字符串；若非空则 `messages[-1]["role"] == "assistant"` 且包含对应的 `tool_calls` ID（开始组退出时含两个 ID） |
| `last_observed_layers` | `dict[str, Any]` | 仅允许包含 `FIVE_LAYER_KEYS = {"tool_layer", "todo_layer", "environment_layer", "memory_layer", "progress_layer"}` 的纯字典快照；由 `AgentSandbox` 维护已交付模型基准 |
| `loaded_target_keys` | `tuple[tuple[str, str], ...] = ()` | 每项为 `(kind, object_id)`（`kind in {"location", "app", "product"}`），经 `lookup_targets` 懒加载进入 `工具层` 的目标键集合；Compaction 或跨日重置清零 |
| `compaction_count` | `int = 0`（`ge=0`） | 本本地日内已触发日内 Compaction 的次数 |
| `compacted_through_seq` | `int = 0`（`ge=0`） | 最近一次 Compaction 折叠覆盖的最大已提交 `event_seq` |
| `last_prompt_tokens` | `int \| None = None`（`ge=0`） | 上一次模型调用观测到的输入令牌数（估算与诊断参考） |

`AssistantThreadState` 与 `AssistantTurnRecord`（定义于 `state/decisions/assistant_thread.py`，滑窗上限常量 `MAX_ASSISTANT_THREAD_TURNS = 12`；`EngineContext._validate_world_keys` 校验 `AgentState.assistant_threads` 全部键均属于 `catalog.assistant_app_ids` 且 `thread.app_id == key`）字段定义如下：

| 模型与字段 | 类型与默认 | 约束与语义 |
| --- | --- | --- |
| `AssistantTurnRecord.turn_index` | `int`（`ge=1`） | 当前会话内从 `1` 开始单调递增的已完成轮次号 |
| `AssistantTurnRecord.asked_at` | `int`（`ge=0`） | 数字人发起本次提问的世界时钟 UTC 秒 |
| `AssistantTurnRecord.answered_at` | `int`（`ge=0`） | 个人助手完成回复的世界时钟 UTC 秒（校验 `answered_at >= asked_at`） |
| `AssistantTurnRecord.prompt` | `str`（`min_length=1`） | 数字人提问原文（非空白且去首尾空白后 `<= 1000` 字） |
| `AssistantTurnRecord.reply` | `str`（`min_length=1`） | 个人助手自然语言解答正文（非空白、去首尾空白后 `<= 2000` 字且不含八位以上十六进制内部串） |
| `AssistantTurnRecord.referenced_goods_ids` | `tuple[str, ...] = ()` | 本轮经 `Fact Guard` 核验的商品标识元组（`0..10` 项去重） |
| `AssistantTurnRecord.referenced_place_ids` | `tuple[str, ...] = ()` | 本轮经 `Fact Guard` 核验的地点标识元组（`0..10` 项去重） |
| `AssistantThreadState.app_id` | `str`（`min_length=1`，`\S`） | 所属个人助手应用 `app_id` |
| `AssistantThreadState.thread_id` | `str`（`min_length=1`，`\S`） | 确定性非十六进制会话标识 `f"assistant-thread:{agent_id}:{app_id}:{now}:{seq}"` |
| `AssistantThreadState.created_at` | `int`（`ge=0`） | 当前会话创建或最近一次 `new_chat = True` 重置时刻 |
| `AssistantThreadState.updated_at` | `int`（`ge=0`） | 最近一次变更时刻（校验 `updated_at >= created_at`） |
| `AssistantThreadState.turn_count` | `int = 0`（`ge=0`） | 当前会话累计已完成总轮数（超出 `12` 轮滑窗淘汰最旧轮后仍单调递增） |
| `AssistantThreadState.turns` | `tuple[AssistantTurnRecord, ...] = ()` | 最近至多 `12` 轮已完成问答记录（校验 `turn_index` 严格连续、末项等于 `turn_count` 且 `len(turns) == min(turn_count, 12)`） |

`SuspendedLoopState`（定义于 `state/decisions/suspended.py`，随 `AgentState.suspended_loop` 序列化到世界状态与检查点；已删除冗余的 `messages` 与 `base_layers` 字段）显式持有十四个字段，统一承载世界搜索与个人助手两类无栈挂起：

| 字段 | 类型 | 语义 |
| --- | --- | --- |
| `kind` | `Literal["search", "assistant"]` | 挂起来源判别字段（`AgentWakeupInput.validate_resume_state` 核对 `resume_search` 与 `resume_assistant` 模式严格匹配对应 `kind`） |
| `wakeup_id` | `str` | 触发本次唤醒的确定性身份 |
| `action_id` | `str` | 发起挂起搜索或个人助手咨询的动作身份 |
| `activity_id` | `str` | 对应的 `ActivityKind.SEARCH` 或 `ActivityKind.ASSISTANT` 活动身份 |
| `pending_tool_call_id` | `str` | 挂起模型回合里等待回填的 `search_world` 或 `ask_assistant` `tool_call_id` |
| `turn_used` | `int` | 挂起前已消耗的主循环回合数 |
| `memory_search_count` | `int` | 挂起前已触发的记忆检索次数 |
| `accepted_action_ids` | `tuple[str, ...]` | 挂起前沙盒内已受理的零耗时动作身份集合 |
| `pending_memories` | `tuple[dict[str, Any], ...]` | 挂起前累积、待最终屏障提交后再写工作区的记忆草稿 |
| `verified_experiences` | `tuple[dict[str, Any], ...]` | 挂起前累积的已核验经历记录 |
| `local_rejection_counts` | `dict[str, int]` | 沙盒内本地拒绝计数 |
| `observation_event_id` | `str` | 初始唤醒观察事件身份 |
| `observation_parts` | `dict[str, str]` | 观察分件摘要索引 |
| `suspended_at` | `int` | 发起挂起时的世界时钟 UTC 秒 |

个人助手屏障传输对象（定义于 `state/decisions/barrier.py`，模型调用用途常量 `ASSISTANT_SESSION_PURPOSE = "assistant_session"` 定义于 `state/model/exchange.py`）包括：
- `AssistantTaskSpec`：内部调度与锚定字段为 `action_id`、`agent_id`、`activity_id`、`origin_wakeup_id`、`app_id`、`thread_id`、`anchor_location_id`、`in_transit`；面向子会话首条用户消息的公开字段为 `app_name`、`thread_turn`、`new_chat`、`turn_budget`、`prior_turns`、`persona_role: dict[str, Any]`（与 `生活决策` 逐字节相同的统一静态 `Role`）、`environment_snapshot`、`todo_snapshot`、`open_apps`、`category_overview`、`prompt`。
- `AssistantSessionOutcome`：`action_id`、`agent_id`、`activity_id`、`reply`、`referenced_goods_ids`、`referenced_place_ids`、`evidence_drafts`。
- `AssistantCommitReceipt`：`completed_count`（`ge=0`）、`activity_ids`、`event_seq_last`（`ge=0`）。

按需内容过滤屏障传输对象与工具请求模型（纯 `FOUNDATION`，模型调用用途常量 `CONTENT_FILTER_PURPOSE = "content_filter"` 定义于 `state/model/exchange.py`）包括：
- `ContentFilterCandidate`（`state/decisions/content_filter.py`）：`content_id`、`title`、`summary`、`duration_seconds`、`completed_rounds`、`position_seconds`、`series_title: str | None = None`、`series_episode: int | None = None`、`repeatable: bool = True`。
- `ContentFilterTaskSpec`（`state/decisions/content_filter.py`）：`task_key`（`"interact:<action_id>"` 或 `"push:<scheduled_id>"`）、`channel`（`"app_push" | "interact"`）、`agent_id`、`app_id`、`app_name`、`occurred_at`、`local_date`、`local_clock`、`location_name`、`in_transit`、`wakeup_id`、`action_id`、`scheduled_id`、`intent`、`self_note`、`persona_brief`、`prior_facts`、`recent_memory`、`world_context`、`candidate_batches`。
- `ContentFilterOutcome`（`state/decisions/content_filter.py`）：`task_key`、`channel`、`agent_id`、`app_id`、`mode`（`"push" | "single" | "browse" | "empty"`）、`selected_ids`、`reason`、`batch_index`（`ge=0`）、`evidence_drafts: tuple[Any, ...] = ()`。
- `SubmitContentFilterRequest(ToolRequestModel)`（`state/interaction/content_filter_requests.py`）：对应 `CONTENT_FILTER_TOOL = "submit_content_filter"` 与 `CONTENT_FILTER_MODELS`，含必填无默认值字段 `selected_ids`（`list[NonBlankWireStr]`）、`mode`、`reason`（`NonBlankWireStr`）（线上仅输出纯 `string`、无裸 `pattern`，中文用途描述；本地校验非空白与去重、`empty` 必为空、`push`/`single` 恰 `1` 项、`browse` 为 `1..CONTENT_FILTER_QUEUE_MAX_ITEMS` 项，违规记英文错误日志并抛 `ValueError`）。

人物状态的 `navigation_foreground` 记录导航 app 此刻是否在前台：`null` 表示不在前台；非空时是
`{activity_id, app_id, opened_at}`，分别是所属的出行活动、这趟出行选定的导航 app 和这一段回到前台的时刻。
非空而所指出行不是该人物进行中的出行、`opened_at` 早于出行开始或晚于当前时刻，或者同时存在进行中的副槽位活动，
世界状态在写入和加载检查点时以 `navigation foreground disagrees with active activities` 拒绝。
不保存消息、邮件、闹钟、聊天对象、燃油、自然语言目标自动进展和已删除的情绪参数。

活动种类为 `sleep`、`travel`、`interact`、`purchase`、`search`（`ActivityKind.SEARCH`）、`assistant`（`ActivityKind.ASSISTANT`）。活动保存原请求身份、`origin_wakeup_id`（取代 `origin_decision_id`）、当前状态、真实结算区间、
计划时长、暂停和终局，以及相应路径、内容、搜索、个人助手或订单数据；详细生命周期归[模拟引擎](04-simulation-engine.md)。
活动的 `resource_claims` 保存它占的槽位，取值保持 `first`（主槽位）与 `second`（副槽位）：
出行、睡眠和地点 `interact` 占 `first`，购买、搜索、个人助手和内容 app 的 `interact` 占 `second`，占用与此不符的活动由世界状态拒绝。
睡眠活动的私有数据记录 `declared_duration_seconds`（人物写的时长，600 到 43200 秒）和 `oversleep_seconds`
（多睡的时长，0，或 1200 到 3600 之间 60 的整数倍）；计划时长是两项之和，受理时定下，恢复后不重新抽取。
出行活动保存所用出行方式的 `travel_method_id`（自带的步行是 `walking`，其余是数据集的身份），其他活动为空；开始时用掉食材包状态的地点 `interact` 活动保存所用的食材包 `kit`，恰为 `{goods_id, received_at}`，两项同为 null 表示家里原有的食材，两项同不为 null 表示那件商品与收到时刻，其他活动的 `kit` 为 null；出行活动的动作是 `travel`，私有数据的 `exertion` 记录受理时取的代谢当量键。
搜索活动（`ActivityKind.SEARCH`）由 `SearchWorldRequest`（`query`、`prefer` 与 `self_note`）发起：开始受理阶段私有数据记下 `action`（`"search"`）、`query`、`prefer`、`accepted_event_id`，且 `app_id` **仅当 `prefer` 非空并解析匹配到开放下单 app 时才填入对应 `app_id`（`scoped = True`），否则为 `None`（`scoped = False`）**；搜索子会话内部工具（`search_goods`、`inspect_goods_offers`、`search_places`、`submit_search_results`）模型定义在 `state/interaction/search_requests.py`（全部遵守 `deepseek_strict_schema`）。做完的搜索在 `complete_searches` 阶段完成 `app_use` 归属（原 `data.app_id` 为 `None` 时按提交 `goods_ids` 所属当前城市及线上关联下单 app 多数票写回 `data.app_id`，无关联下单 app 时保持 `None`，不再抽取随机流；保持原 `data.scoped`），并由 `Fact Guard` 写入确定性回答 `data.answer`（含 `query`、`prefer`、`scoped`、`goods_rows`、`place_rows`、`summary`：其中 `goods_rows` 保持 `{goods_id, name, category, category_label, summary?, price_fen, price_yuan, selling_app_ids, selling_apps, available, reason, fulfillment, total_price_fen, delivery_fee_fen?, selling_app_id, selling_app, store_id, store, rating, expected_at, palate, craving?}`（`summary` 仅当目录商品声明 `summary` 时写入，`palate` 是胃口结论 `fatigued`、`store_fatigued`、`familiar`、`untried` 或 null，`craving` 是执念结论 `on_mind`、`itching` 或 null，两项互斥，均由完结结算写入；子会话工具回执里的行没有这两个键），`fulfillment` 取 `pickup`、`delivery`、`station_pickup`、`instant` 或 `None`，门店商品限定当前城市、地点限定当前城市及从当前地点直达的异地枢纽，地点行 `place_rows` 含 `{location_id, name, kind, open_now, today_hours, rating, sleepable, accepts_parcels, units, travel_options}`）；提前取消或被截断的搜索没有回答字段。
个人助手活动（`ActivityKind.ASSISTANT`）由 `AskAssistantRequest`（定义于 `state/interaction/requests.py`：`app`、`prompt` 去首尾空白 `1..1000` 字、`new_chat: bool`，配合回复信封携带 `self_note`，全部无缺省值）发起：开始受理阶段私有数据记录 `{"action": "assistant", "app_id": str, "thread_id": str, "thread_turn": int, "new_chat": bool, "prompt": str, "accepted_event_id": str}`（其中 `app_id` 必属于 `catalog.assistant_app_ids`）；个人助手子会话内部六个严格工具模型定义于 `state/interaction/assistant_requests.py`（`ASSISTANT_SESSION_MODELS`：依次映射 `query_memories` -> `QueryMemoriesRequest`、`query_footprints` -> `QueryFootprintsRequest`、`search_goods` -> `SearchGoodsRequest`、`inspect_goods_offers` -> `InspectGoodsOffersRequest`、`search_places` -> `SearchPlacesRequest`、`submit_assistant_reply` -> `SubmitAssistantReplyRequest`，直接单源复用 `requests.py` 与 `search_requests.py` 的校验器及目录查询模型，全部符合 `deepseek_strict_schema`）。做完的个人助手活动在 `complete_assistants` 阶段经混合式 `Fact Guard` 二次校验并写入 `data.answer = {"reply": str, "goods_rows": [...], "place_rows": [...]}`（报价行与地点行同构于 `search`）；提前取消或运行截止截断的个人助手活动不含 `answer` 字段。
`StartSideActivityRequest`（`state/interaction/requests.py`）含四个必填无默认值字段 `action`、`target`、`detail`（可空字符串，非空含非空白字符：`purchase` 必须为 `None`，`interact` 允许 `None` 或去首尾空白 `1..200` 字）与 `prefer`。
`interact` 活动的私有数据恒带非空的 `content_id`。`ActivityState`（`state/world/activity.py`）新增两个持久化字段（随 `WORLD_SCHEMA_VERSION = 22` 落盘检查点）：`approved_queue: tuple[str, ...] = ()`（经 `content_filter` 核验的待顺播内容标识元组，每项非空白、去重且长度不超过 `CONTENT_FILTER_QUEUE_MAX_ITEMS = 5`）与 `autoplay_enabled: bool = True`（目的性单条与钉住推送置为 `False`，此时 `approved_queue` 必须为空，否则记英文错误日志并抛 `ValueError("approved_queue must be empty when autoplay_enabled is false")`）；`activity_validation.py` 另核验非内容 app 活动恒满足 `approved_queue == ()` 与 `autoplay_enabled is True`，内容 app 活动 `approved_queue` 每项 `cid` 均存在于 `catalog.contents` 且归属该 `app_id`。
商品履约记录（`DeliveryState`）的履约方式 `FulfillmentKind` 闭集为 `delivery`、`pickup`、`station_pickup`、`instant`，状态闭集为 `cancelled`、`pending`、`arrived`、`ready_for_pickup`、`delivered`；`pending` 状态允许尚未付款，只有实际付款才有 `paid_at`；`arrived` 仅属于睡中送达待醒来收货的外卖（已写入 `paid_at` 与 `arrived_at`，`received_at` 为空）；`ready_for_pickup` 仅属于到站待取的快递；已取消的记录永不收货。
商品履约记录的付款字段按订单取值：同一次购买里 `app_id` 相同的记录是一张订单，`payment_app_id`、`payment_duration_seconds`、
`payment_started_at`、`payment_ended_at` 在同一张订单的记录上相同。`payment_app_id` 为 `null` 表示直付；
`payment_duration_seconds` 是 0 或 10 至 20，只有 `app_id` 与 `payment_app_id` 都为 `null` 的到店直付为 0，
这时两个付款时刻恒为 `null`；其余订单在付款段真实开始、真实走完时各写一次。
订单由购买活动的 `data.order_ids` 和记录上的 `app_id` 得出：购买活动列出了世界里没有的记录，
或者同一张订单的记录在这四个付款字段上取值不同，世界状态在写入和恢复时都被拒绝。
`paid_at` 在一次购买的全部记录上同时写入，等于购买完成的时刻；到店（`pickup`）与即时电子履约（`instant`）记录的 `expected_at` 都是购买开始时刻加实际购买时长（其中 `instant` 在付款完成当秒直接结算收货，写 `arrived_at`、`received_at` 与终态 `delivered`）。
外卖的 `expected_at` 是人物看到的预计送达，私有字段 `weather_delay_seconds` 是受理时冻结的天气总延长，单位为秒，取非负整数。
到店、快递与 `instant` 在世界状态上该字段为空。动作结果、活动进度和到达事件里的订单快照都省去该字段。
排程与收货按同一个规则从订单推出实际应送达时刻，见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」。
`arrived_at` 只在实际发生时写入。商品品质保存在收货事件，搜索和购买结果里的商铺评分从冻结目录取。
内容共享进度以人物与内容身份保存，报告不新增进度。位置归零、轮数加一有两种来源：内容做到末尾，和在地点做的事被人物结束，规则见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。

`activities` 与 `processed_actions` 的条目是不可变值：活动或已处理动作的任何变化（包括 `data`、`result`、
`session_ids`、`note_history`、`resource_claims` 等嵌套字段）都换成一个新条目，不原地修改已有条目；同一个条目对象可以
同时属于已提交世界和候选世界。同一个对象不同时挂在条目与世界的其他字段下。

世界状态的 `activities` 在 JSON 里是数组，按活动加入世界的先后排列，每项是一个完整活动对象；读回时按数组先后还原为以
`activity_id` 为键的映射。规范 JSON 只给对象的键排序、不改变数组次序，所以从检查点恢复的世界与不中断的运行有相同的
活动先后，人物在恢复后看到的工具层与进行中活动也是同样的先后。这个字段只接受数组：不是活动对象的数组、或有一项缺少
字符串 `activity_id`，报 `world activities must be an array of activity objects`；两项的 `activity_id` 相同，报
`world activities repeat an activity identity`；写入与加载都拒绝。`worldmock status` 只读已存世界、不复校它，
遇到 `activities` 不是数组的运行目录（由更早的引擎写下）报
`Run directory was written by an older engine: world activities are not an array`。
世界状态里其余以身份为键的集合仍是 JSON 对象。
`processed_actions` 以动作身份为键（`StoredAction` 不含 `receipt`），保留哪些条目见[模拟引擎](04-simulation-engine.md)「原子性与恢复」。

## 输入与模型身份

五项环境身份是 `environment_id`、`environment_version`、`rules_version`、`catalog_content_sha256`、`map_sha256`。
全部人物 `personas/*.toml` 按 `agent_id` 映射各自原字节摘要进 `persona_sha256s: dict[int, str]`，`config.toml` 保存 `config_sha256`，生成地图按规范 JSON 加 LF 冻结。
新建运行的清单顶层字段包含 `schema_version`（`11`）、`run_id`、`source_group_id`、`environment_identity`、`environment_assets`、
`persona_sha256s`、`config_sha256`、`agent_ids`、`code_sha256`、`git_commit`、`git_dirty`、`model_identity`、`input_warnings`、`window` 与 `lineage`。新建运行的
`lineage` 为空数组；恢复与重放分支另带分支来源字段，`lineage` 是父运行的 `lineage` 加一项父运行这一段，见
[记录引擎](05-recording-engine.md)「冻结输入、检查点与分支」。
清单不再包含退场的 `persona_sha256`、`stage_model_identity` 或顶层零散 `model_metadata`：其中 `model_identity` 为 `ModelIdentity` 模型（[identity.py](../../src/worldmock/state/identity.py)），包含四个字段（恒定冻结 `"content_filter"` 阶段指纹，并由 `include_assistant = has_assistant_routing(routing)` 条件控制是否冻结 `"assistant"` 阶段指纹）：

| `ModelIdentity` 字段 | 形状与内容 |
| --- | --- |
| `profiles` | `dict[str, StageProfileIdentity]`，仅冻结被 `referenced_profile_ids(model_routing)`（含常驻五阶段、可选 `assistant`、`assistant_apps` 与 `agent_overrides`）实际引用的配置段 |
| `routing` | `dict[str, Any]`，冻结 `action`、`search`、`plan_day`、`digest`、`content_filter`、可选 `assistant`、`assistant_apps` 与 `agent_overrides` |
| `prompt_sha256s` | `dict[str, str]`：隐藏模式键集严格等于 `{"action", "search", "content_filter"}`（取 `life_prompt_sha256(False)`、`search_prompt_sha256()` 与 `content_filter_prompt_sha256()`）；启用个人助手时键集严格等于 `{"action", "search", "assistant", "content_filter"}`（另含 `assistant_prompt_sha256()`） |
| `tool_schema_sha256s` | `dict[str, str]`：隐藏模式键集严格等于 `{"action", "search", "content_filter"}`（取 `life_tool_schema_sha256(False)`、`search_tool_schema_sha256()` 与 `content_filter_tool_schema_sha256()`）；启用个人助手时键集严格等于 `{"action", "search", "assistant", "content_filter"}`（另含 `assistant_tool_schema_sha256()`） |

其中每个 `StageProfileIdentity` 冻结该模型档的全部身份与运行时参数（严禁包含 `api_key_env` 凭据值）：

| `StageProfileIdentity` 字段 | 精确类型与约束 | 语义 |
| --- | --- | --- |
| `provider` | `str` | 协议身份（`openai_compatible`） |
| `base_url`、`requested_model`、`metadata_url` | `str` | 服务端点、模型名与元数据接口 |
| `context_window` | `int`（`>= 262144`） | 模型档声明总上下文容量 |
| `thinking` | `bool` | 是否启用深度思考与思考内容校验 |
| `max_output_tokens` | `int`（`> 0`） | 配置档单次输出预留上限 |
| `compact_trigger_tokens` | `int`（`strict=True, ge=16384`，且 `< int(context_window * 0.85)`） | 日内 Compaction 触发阈值，与 `ModelProfileConfig` 同步冻结 |
| `prompt_cache_key` | `StrictBool = False` | 是否为主循环 `action` 请求注入 `extra_body.prompt_cache_key` |
| `max_retries`、`transport_max_retries` | `int`（`0..10`） | 非传输与传输服务重试预算 |
| `max_react_turns` | `int`（`1..64`） | 单次唤醒或个人助手子会话最大回合预算（搜索子会话按可达目录规模自适应派生 `turn_budget`） |
| `reflection_validation_max_retries`、`day_plan_validation_max_retries` | `int`（`0..5`） | 回顾与日计划输出校验重试预算 |
| `content_filter_validation_max_retries` | `int`（`0..5`） | 按需内容过滤协议与 Fact Guard 校验重试预算 |
| `model_metadata` | `dict[str, Any]` | 从服务元数据接口冻结的真实 `context_window`（`int > 0`）与可选 `max_output_tokens`（`int > 0 \| None`） |
| `effective_max_tokens` | `int` | `effective_max_tokens(max_output_tokens, model_metadata)`（服务端未提供输出上限时等于 `max_output_tokens`，否则取两者较小值） |

清单不保存由人设换算出的数值：`[psychology.drives]` 中的社交需要每小时增长在冻结的对应 `personas/*.toml` 里，世界创建时直接读它；`[psychology.drives]` 的两项口味档位与冲动敏感度 `impulse_sensitivity` 同样只在冻结的 `personas/*.toml` 里，结算时直接读。
`code_sha256` 覆盖 `src/` 下的全部 Python 源码与根目录的 `pyproject.toml`、`uv.lock`；项目根由已导入的 `worldmock` 包位置推出（包目录 `src/worldmock` 往上两级）。
引擎包里没有 Python 源码以外的规则文件，`src/` 下其他类型的文件不进代码身份。
每位人物的统一静态 `Role` 与 `role_markdown`（经 `configuration/persona/role.py` 的 `compile_persona_role` 与 `format_role_markdown` 编译）在每次运行开始时由各自 `personas/*.toml` 直接派生，不写进人物工作区，也不另存副本；
没有单独的编译产物文件和结构号，见[人物](06-agent.md)。
发布目录可以含声明距离的 `map.jsonl`，但不含生成的地图；冻结的目录素材跟随目录清单的文件表。
`api_key_env` 只是输入中的凭据环境变量名称；凭据正文绝不序列化。

## 提示层的机器形状

### 记忆层

记忆层的顶层按顺序包含下表五个必选键与日内 Compaction 时可选的 `折叠摘要` 键。
行为与上限见[人物](06-agent.md)「记忆层的形状与上限」。

| 键 | 形状 |
| --- | --- |
| `layer` | 常量「记忆层」 |
| `可查` | 对象，唯一的键 `最早日期`（`YYYY-MM-DD`）；还没有可查的日期时是空对象 |
| `既往事实` | 字符串数组（来自 `initial_state.prior_facts`，允许空数组 `[]`），整次运行不变，Compaction 重建时原位深拷贝保留 |
| `近三天` | 对象，键是饮食、工作、生活的子集并按此次序，值是格子数组 |
| `今天` | 数组，每项是一条今天条目（已彻底废除按小时合成的 `计数行`） |
| `折叠摘要`（可选） | 仅日内 Compaction 重建 `messages[1]` 时附带，含 `folded_through_seq`、`folded_until_clock`、`completed_activities`、`places_visited`、`purchases`、`body_and_balance_notes`、`open_commitments` |
| 今天条目 | 封闭对象（由 `WakeupCommit` 按 `(wakeup_id, local_date)` 归并产生，静默 `continue_activity` 返回 `None` 不写入）：键 `时刻`（`HH:MM`）、`类别`（类别串），可选 `核验`、`自述`（至少有一），各是至少一项的非空字符串数组；渲染时键序为时刻、类别、核验、自述；条目全文按 `时刻`、`类别`、`核验`、`当时查到`、`当时咨询`、`自述` 键序另存已终结搜索活动与个人助手活动的权威载荷，不进渲染提示 |
| 近三天格子 | `近三天` 的键是启用的类别、按饮食、工作、生活的次序，值是至多三格、按日期升序的数组；饮食格、生活格是封闭对象，键依次为 `日期`（YYYY-MM-DD）、`星期`（`WEEKDAY_NAMES` 之一）、`回顾`（1–1000 字）；工作格在 `星期` 与 `回顾` 之间另有必有的 `安排`（工作日或休息日）；未整理的格 `回顾` 为 `null`，末尾带 `未整理: true`；那天这一类没有记录时不写这一格；Schema 是 `_RECENT_CELLS` |

类别串是饮食、工作、生活里互不相同的一到三项，以「、」相连。记忆层经 `render_layer_json` 渲染：键序即构建顺序，中文不转义，`null`、空列表与空对象原样保留；
Schema 是 [prompt_schemas.py](../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `MEMORY_LAYER_SCHEMA`。

### 工具层

工具层的顶层按顺序为 `layer`（常量「工具层」）、`gate`（顶层全局门禁闭集对象，含 `main_slot_busy`、`side_slot_busy`、`sleeping`、`in_transit`、`pending_conclusions` 五键）、`targets`（紧凑形式为 `groups`）与 `callable_index`（含必填键 `goods`、`online_goods`、`prefer_apps`，其中 `online_goods` 为直接绑定线上商品的 app 静态货架摘要 `{"app", "count", "categories", "examples"}`，以及在 `has_assistant` 为真时附带可选键 `assistant_apps`，每项为 `{"app": str, "session": "未开启对话" | "已聊 N 轮"}`；`has_assistant` 为假时完全省略 `assistant_apps`）。Schema 见 [prompt_schemas.py](../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `TOOL_LAYER_SCHEMA` 与 `COMPACT_TOOL_LAYER_SCHEMA`；行为见[人物](06-agent.md)「提示与工具」。

### 待办层

待办层的顶层键依次为 `layer`（常量「待办层」）、`paused_activities`、`errands`、`orders`、`day_plan`；`paused_activities`、`errands`、
`day_plan` 的行形状见[人物](06-agent.md)「进度、待办与记忆」与[模拟引擎](04-simulation-engine.md)「唤醒、日计划与个人事务」。
行为见[人物](06-agent.md)「待办层」。

| 键 | 形状 |
| --- | --- |
| `orders` | 数组，至多 7 项：至多 6 行订单行，多出时末尾再接一行合成行 |
| 订单行 | 封闭对象，恰为四个键，次序固定：`order`（订单标签「〈商品名〉 〈份数〉 份（〈购买时刻〉 购买）」，与进度层送达记录的 `order` 同一写法）、`status`（`pending`、`arrived` 或 `ready_for_pickup`）、`destination`（送到的地点的显示名）、`expected_at`（带时区的 ISO 8601 时刻） |
| 合成行 | 恰为 `{"order": "另有 N 笔在途"}`，N 是正整数（十进制，两边各一个半角空格），只出现在 6 行订单行之后 |

Schema 是 [prompt_schemas.py](../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `TODO_LAYER_SCHEMA`。

## 事件与检查点

事件编码为确定性 UTF-8 JSON，资金只在信封 `resource_changes` 中记录。事件信封与派生结构使用 `wakeup_id`（取代 `decision_id`/`round_id`/`round_order`）；`DECISION_STARTED_FIELDS = frozenset({"wakeup_id", "world_state_version", "wake_reasons"})`，`MEMORY_UPDATE_KEYS` 与 `ModelCallEvidence`/`MemoryUpdateEvidence` 同理使用 `wakeup_id`。搜索子会话与个人助手子会话的内部模型交互草稿分别在信封设置 `activity_id = search_activity_id`（`data.purpose = "search_session"`）与 `activity_id = assistant_activity_id`（`data.purpose = "assistant_session"`）；按需内容过滤运行器的模型交互草稿设置 `activity_id = None`、`data.purpose = "content_filter"`（`interact` 通道填所属 `wakeup_id` 与 `action_id`，`app_push` 通道填 `wakeup_id = None` 与 `action_id = None`，草稿占位 `occurred_at = 0` 由主线程提交或失败补写时覆写为当刻已提交世界时间）。
运行目录里的 `manifest.json`、`status.json`、`heartbeat.json`、`result.json` 和反事实干预文件一律按 UTF-8 读写，不依赖系统默认编码。
`status.json` 与 `heartbeat.json` 是规范 JSON，字段见[运行装配与决策循环](10-runtime.md)「运行与恢复」；其中的时刻都是 UTC 的 ISO 8601 文本。
运行库的观察分件表 `parts` 与观察的存储形式归[记录引擎](05-recording-engine.md)「事件与来源」，编码同样是确定性 UTF-8 JSON。
回调、时间、天气、提醒、两种停留事件、回顾事件 `memory_digest_generated` 与日内 Compaction 证据 `day_session_compacted` 使用当前闭合模型，写入和读取时都校验，旧事件种类立即拒绝；字段见[记录引擎](05-recording-engine.md)「事件与来源」。
预排事件的种类闭集含发货通知排程 `order_shipped`，它与到达排程一样保存在世界状态的调度边界里。
检查点与导出字段及认证规则统一归[记录引擎](05-recording-engine.md)，不在状态层维护第二份事件合同。

## 人物工作区

每位数字人（编号 N）的工作区是运行目录下的 `agents/agent_NNNN/`，NNNN 是补足四位的人物编号，例如 `agents/agent_0001/`、`agents/agent_0002/`。新建运行在建引擎之前按全员 `personas/*.toml` 为每人建出空工作区，目录已存在时以 `FileExistsError("Agent workspace already exists: <路径>")` 停止。
某位人物第一次唤醒提交步尾保存之前，其对应工作区为空；提交成功后恰有两个普通文件：`MEMORY.md` 与 `memory/episodes.jsonl`，没有别的文件。在 `AgentLoop` 内部回合、`search_world` 或 `ask_assistant` 挂起、或跨人物资源冲突回滚时，绝不提前写入这两个文件。
两个文件都按 UTF-8 编码、LF 换行直接写字节；新内容的字节与现有文件相同时不写。人物第一次步尾保存时还没有条目，条目文件写成空文件。
全员人物工作区随每个共同检查点快照，快照格式与恢复时的校验见[记录引擎](05-recording-engine.md)「冻结输入、检查点与分支」。

`MEMORY.md` 是给人看的已核验视图，恰为下面的模板，不写任何英文模板：

```text
# Memory

## 身份
> format_role_markdown(role) 生成的 role_markdown 去掉首尾空白后的每一行，各加前缀「> 」

## 已核验经历
每条已核验经历一行；没有时恰为「- 暂无已核验经历。」

## 人物自述（未经核验）
> 暂无人物自述。
```

整份视图按 Python `len` 至多 10000 字，超过时以 `ValueError("Verified memory view exceeds its character budget")` 停止；视图在写任何文件之前渲染，所以超过时两个文件都不写。已核验经历一行的写法见 [life_memory.py](../../src/worldmock/agents/memory/life_memory.py) 的 `render_memory_view`。

`memory/episodes.jsonl` 每行一条人物收尾时写下的主观记忆，按编号顺序，每行是 `json.dumps(条目, ensure_ascii=False)`（缺省分隔符）加 `\n`。条目恰为十个键，次序固定：

| 键 | 取值 |
| --- | --- |
| `id` | 第 n 行恰为 `m_` 加六位的 n，从 `m_000001` 起连续；新条目的编号是当前条目数加一，合并不占编号 |
| `agent_id` | 人物编号，整数 |
| `time` | 新建或最近一次合并时那次唤醒的观察时刻，带偏移的 ISO 8601 文本 |
| `type` | 主观记忆类型，属于 `SUBJECTIVE_TYPES` |
| `importance` | 0 到 1 的数 |
| `keywords` | 字符串列表：每项去掉首尾空白，去掉空串，按首次出现去重 |
| `text` | 正文，连续空白折成一个空格 |
| `source` | 常量 `activity_conclusion` |
| `merge_count` | 至少为 1 的整数，新建为 1，每合并一次加一 |
| `epistemic_status` | 常量 `subjective` |

合并：每条新记忆按输入次序，从最新一条往前找类型相同、新时刻减去条目时刻落在 0 到 24 小时（含两端）、规范化正文相邻字符对的 Jaccard 不小于 0.6 的第一条；找到就把它的 `merge_count` 加一、`time` 改为本次观察时刻，找不到就新建。两个时刻无法相减时按窗口外处理；同一次保存里先新建的条目也参加后面记忆的判定。

恢复与重放严格读回条目文件：按 UTF-8 解码，以 `"\n"` 切行，最后一段为空时丢掉（文件为空或以换行结尾），不按 Unicode 的其他行分隔符切行；每行 `json.loads`，再按下表次序核对，第一条不成立的写英文错误日志并以同文 `ValueError` 拒绝（`{n}` 是从 1 起的行号）：

| 条件 | 错误文字 |
| --- | --- |
| 该行去掉空白后为空 | `Memory episode line {n} is blank` |
| 不是对象，或键集合不是上表十个键 | `Memory episode line {n} has an invalid schema` |
| `id` 不是本行的连续编号 | `Memory episode line {n} has a non-contiguous identity` |
| `agent_id` 不是整数，或不是本人 | `Memory episode line {n} has inconsistent identity` |
| `merge_count` 不是整数，或小于 1 | `Memory episode line {n} has invalid counters` |
| `type` 不是主观记忆类型 | `Memory episode line {n} has an invalid type` |
| `epistemic_status` 不是 `subjective` | `Memory episode line {n} has an invalid epistemic status` |
| `source` 不是 `activity_conclusion` | `Memory episode line {n} has an invalid source` |
| `importance` 是布尔、不是数，或不在 0 到 1 之间 | `Memory episode line {n} has invalid importance` |
| `time` 或 `text` 不是非空字符串 | `Memory episode line {n} has empty text fields` |
| `keywords` 不是列表，或有一项不是字符串 | `Memory episode line {n} has invalid string lists` |

不能按 UTF-8 解码与不是 JSON 的行照原异常拒绝。读回不修复、不补默认值、不跳过任何一行。
