# WorldMock 产品设计说明书 — 人物

## 人物身份与画像

环境支持一名或多名数字人并发运行，每位人物各自来自严格 `personas/*.toml`（`PersonaConfig` v7，按文件名升序读取，全局 `agent_id` 与去空白后 `name` 唯一）。人物文件沿横轴严格解耦**跨时间不变的三维静态本体**（`[physiology]` 生理、`[psychology]` 心理、`[sociology]` 社会）与**仅在 `t = start_time` 生效一次的模拟起点快照**（`[initial_state]`），全量字段见[配置](08-configuration.md#configuration-人物声明)「人物声明」。
新建运行不为人物发任何模型请求，也没有缺省值、取整、共识或互相迁就的步骤；不设静态钟点锚点，统一静态 `Role` 仅由 `configuration/persona/role.py` 确定性编译。
各人物声明文件的原字节摘要映射 `persona_sha256s` 是人物输入身份。

```mermaid
flowchart LR
    subgraph Ontology["personas/*.toml（PersonaConfig v7）"]
        PHY["生理本体 physiology"]
        PSY["心理本体 psychology"]
        SOC["社会本体 sociology"]
        INIT["起点快照 initial_state"]
    end

    Role["统一静态 Role（role.py 编译，<= 4000 汉字）"]
    Hyper["宿主超参：Body / Sleep / Palate / Ledger（绝不裸写进提示）"]
    Ctx["演进上下文：记忆层.既往事实 与 零点计划目标"]
    Env["动态环境：排班 duty/tomorrow、person 白名单与班次分析"]

    PHY -->|"age · constitution · sleep_style"| Role
    PHY -->|"质量/睡眠/餐窗超参"| Hyper
    PSY -->|"traits · adaptations · preferences · palate_style · impulse_style"| Role
    PSY -->|"drives 动力学、口味与冲动档位"| Hyper
    SOC -->|"身份/居住/出行/社交/关系"| Role
    SOC -->|"home_location · work_schedule · person"| Env
    INIT -->|"起点物理与资金水位"| Hyper
    INIT -->|"prior_facts 与可选 current_goals"| Ctx
    Role -->|"四阶段逐字节共享"| Stages["生活决策 · 零点计划 · 日回顾 · 个人助手子会话"]
    Role -->|"format_role_markdown"| MemMD["工作区 MEMORY.md 身份段"]
```

唯一静态角色编译、汉字预算校验、`MEMORY.md` 身份段排版与已知人物提取统一归属 [role.py](../../src/worldmock/configuration/persona/role.py)（绝不向上导入 `worldmock.agents`）：

| 用途 | 读什么 |
| --- | --- |
| `生活决策`（`action`）的 `人设层` | `compile_persona_role(persona)` 编译的统一静态 `Role`（经 `PersonInputs.persona_role` 传入，通过 `PERSONA_LAYER_SCHEMA` 与黑名单校验） |
| `零点计划`（`plan_day`）的 `人设层` 与起点上下文 | 与 `生活决策` **逐字节相同**的 `人设层`，加 `[initial_state].prior_facts`（`"既往事实"`）、可选 `[initial_state].current_goals`（`"当前阶段目标"`）与 `[sociology.work_schedule]` 生成的 `"上班安排"` |
| `日回顾`（`digest` · `day`）的 `人设层` | 与 `生活决策` **逐字节相同**的 `人设层`（位于日回顾输入对象首键） |
| `个人助手子会话`（`assistant`）的 `persona` | `AssistantTaskSpec.persona_role`，与 `生活决策` **逐字节相同**的统一静态 `Role` 字典 |
| `月回顾` / `年回顾` 与 `搜索子会话` | 维持零人设注入，严格隔离静态人设 |
| 工作区 `MEMORY.md` 身份段 | `"\n".join(format_role_markdown(role))`（经 `PersonInputs.role_markdown` 传入，由同一 `Role` 确定性派生） |
| 身体与口味表引擎 | `[physiology]` 质量、睡眠与 `"HH:MM"` 餐窗超参、`[psychology.drives]` 社交增长与口味档位、`[initial_state]` 起点物理与资金水位；仅驱动底层结算，绝不裸写进静态 `Role`（其中 `chronotype_midsleep` 与 `sleep_need_hours` 同时确定性编译为 `physiology.sleep_style` 定性作息句，不暴露原数值与字段名） |
| 环境排班与班次分析 | `[sociology.work_schedule]` 与 `[sociology].home_location`；不再维护已退役的静态下班或到家偏离窗口 |

每位人物在每次运行开始时（新建、普通恢复、反事实）由冻结的 `personas/*.toml` 经 `compile_persona_role(persona)` 与 `format_role_markdown(role)` 确定性构造 `persona_role` 与 `role_markdown`，连同姓名与 `ModelRegistry` 解析的模型绑定组成冻结 `PersonInputs`，不写进人物工作区。
静态 `Role` 的 CJK 基本区汉字（`\u4e00` 至 `\u9fff`，由 `role.py::count_hanzi` 统计）总预算上限为 `PERSONA_ROLE_HANZI_BUDGET = 4000` 汉字（统计去除 `"layer"` 键后紧凑 JSON 的汉字数 `role_hanzi_count(role)`），绝不静默截断：
加载 `personas/*.toml` 时经 `require_persona_role_within_budget(persona)` 校验，超限记英文错误日志并抛 `RenderBudgetExceededError`（转为 `PERSONA_INVALID` 拒绝），确保 `worldmock validate` 通过的人设在运行开始时必然满足预算；`[physiology].constitution` 在加载期还受三条钟点禁令正则守卫，严禁把睡眠或作息钟点写进静态文本。
恢复和重放不比对工作区里的身份段：`personas/*.toml` 与父运行的一致由运行清单的 `persona_sha256s` 核对，不一致时以 `IntegrityError("Runtime environment identity mismatch")` 停止。

人际关系的亲密度采用 Granovetter 三档语义枚举，经 `role.py::CLOSENESS_TEXTS` 确定性映射为中文短语：`strong` 写「很亲近」、`moderate` 写「一般」、`weak` 写「疏远」，取代旧 `0..30` 整数换算。

两个口味档位（来自 `[psychology.drives]` 的 `repeat_fatigue` 与 `familiar_attachment`）经 `role.py::REPEAT_FATIGUE_TEXTS` 与 `FAMILIAR_ATTACHMENT_TEXTS` 各写成一句固定的中文定性话，写入统一 `Role` 的 `psychology.palate_style`，并经 `format_role_markdown` 写入 `MEMORY.md` 身份段；档位名与任何数值都不进提示，汉字计入 `4000` 汉字预算。格子对应的数值见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」。

| 档位 | 重样厌倦度 `repeat_fatigue` | 熟店依恋度 `familiar_attachment` |
| :---: | --- | --- |
| `none` | 天天吃也不腻 | 吃多少回都不算常吃的 |
| `low` | 连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好 | 一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成 |
| `medium` | 吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好 | 每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月 |
| `high` | 吃一顿，第二天还腻；连吃两天，后面两天都腻 | 品质好的吃上两回就认准；连吃十天后停下，大约还记五十天 |

冲动敏感度（来自 `[psychology.drives]` 的 `impulse_sensitivity`）经 `role.py::IMPULSE_SENSITIVITY_TEXTS` 写成一句定性中文，写入统一 `Role` 的 `psychology.impulse_style`，并经 `format_role_markdown` 写入 `MEMORY.md` 身份段；档位名与任何数值都不进提示，汉字计入 `4000` 汉字预算。各档动力学参数见[交换引擎](02-exchange-engine.md)「心里惦记与心痒难耐」。

| 档位 | 冲动敏感度定性话术 `psychology.impulse_style` |
| :---: | --- |
| `none` | 买非刚需的东西一贯冷静克制，看再多相关内容也不会心头一热冲动拍板 |
| `low` | 对喜欢的物件或活动会放在心上惦记，但花钱很克制，只有惦记很久又赶上快截止且花费不高时才会破例拿下 |
| `medium` | 对长期喜欢的事物会越看越惦记；遇上大件仍会权衡预算缓一缓，但赶上心仪现场窗口或烦闷时碰到负担得起的心头好会爽快拿下 |
| `high` | 容易被反复刷到的喜爱事物勾起心瘾，越看越心痒；兴头上来或烦闷想解压时，哪怕单价不低也常顺着心意果断拍板 |

两个生理睡眠参数（来自 `[physiology]` 的 `chronotype_midsleep` 与 `sleep_need_hours`）经 `role.py::compile_sleep_style` 确定性编译为一句定性中文作息习惯，写入统一 `Role` 的 `physiology.sleep_style`（闭集 `SLEEP_STYLE_TEXTS` 共 `12` 项），并经 `format_role_markdown` 以 `作息习惯：<sleep_style>。` 写入 `MEMORY.md` 身份段；原始浮点、字段名与任何数字均不进提示，汉字计入 `4000` 汉字预算。自由日睡眠中点先按环面折算 `shifted = midsleep - 24 if midsleep >= 16 else midsleep`，再按两张分档表拼接（以「；」相连）：

| 维度 | 区间 | 定性中文子句 |
| --- | --- | --- |
| 昼夜节律 `shifted` | `< 3.25` | 作息偏早睡早起，入夜较早犯困，清晨醒得早 |
| 昼夜节律 `shifted` | `[3.25, 4.5)` | 作息居中规律，常在午夜前后入睡、早晨起床 |
| 昼夜节律 `shifted` | `[4.5, 6.25)` | 作息偏晚睡晚起，傍晚到前半夜精神清醒，常在凌晨入睡、上午晚些起床 |
| 昼夜节律 `shifted` | `>= 6.25` | 作息明显偏晚，前半夜到凌晨仍清醒，常在深更入睡、临近中午起床 |
| 睡眠需要 `sleep_need_hours` | `<= 7.25` | 日常睡眠时长偏短，睡够即可恢复精力 |
| 睡眠需要 `sleep_need_hours` | `(7.25, 8.25)` | 日常睡眠时长适中，睡够即醒不必多睡 |
| 睡眠需要 `sleep_need_hours` | `>= 8.25` | 日常需要较充足的睡眠时长才能睡饱 |

## 提示与工具

人物在同一本地日内维持连续**日会话**（`DaySessionState`）：当日首次唤醒（`day_session is None`）由宿主基于 `AgentWakeupInput` 构造初始消息序列 `[system, init_user]`，其中 `system` 是整日恒定不变的 `系统层`（固化于 `DaySessionState.system_prompt`），`init_user`（`messages[1]`）是由六层组成的 JSON 数组，次序固定为人设层、记忆层、待办层、工具层、环境层、进度层，即 [prompt_schemas.py](../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `USER_LAYER_NAMES`。
同日后续唤醒以及搜索或个人助手恢复复用已有 `DaySessionState.messages` 前缀，仅在末尾按 `pending_boundary_calls` 顺序追加配对 `role: "tool"` 差量消息，全天除 `messages[1]` 之外**严禁插入第二条 `role: "user"` 消息**，直到底层触发**日内 Compaction** 重建 `messages[1]` 或跨本地午夜执行**跨日重置**（`day_session = None`）。
`USER_LAYER_NAMES` 让整次运行与整日不变的部分在前、随时间推进变化的部分在后：

| 层 | 什么时候变 |
| --- | --- |
| 人设层 | 整次运行不变 |
| 记忆层 | 「可查」与「既往事实」（来自 `initial_state.prior_facts`）整次运行不变；「近三天」只在零点变；「今天」每次唤醒提交（按 `(wakeup_id, local_date)` 归并）后通过跨唤醒 `tool` 差量（`今天_append` / `今天_tail`）交付，日内 Compaction 时重建并与最新权威「今天」及可选「折叠摘要」对齐 |
| 待办层 | 付款完成（下单）、快递到站、送达或领取、暂停与恢复、个人事务变更、改计划及零点换上新计划时通过 `tool` 差量交付 |
| 工具层、环境层 | 随沙盒求值或时间推进经 `tool` 差量 `changes` 增量交付；核心常驻工具层仅保留关键锚点与已加载目标 |
| 进度层 | 随时间推进经 `tool` 差量 `events_append` / `rejected_today_append` 增量交付，在初始用户消息数组内排在最后 |

宿主按层名取层，不按位置；进度层必须是最后一层，不是时以 `RuntimeError("Progress layer must be the last user layer")` 停止。
容量浓缩仅在日内首次唤醒或日内 Compaction 重建 `messages[1]` 后仍超 `0.85 * context_window` 时缩减进度层，人设层、记忆层、待办层、工具层与环境层不浓缩，记忆层的形状见「进度、待办与记忆」的「记忆层的形状与上限」。

地点行只显示 `location_id` 与 `name` 的私有绑定，不显示地点类型；核心常驻工具层展示完整显示名和目标固有可行动作（全局槽位、睡眠、在途与待收尾约束由顶层 `工具层.gate` 统一声明）。
功能 app 不成为人物可选择对象；没有登记内容的内容 app 不是可打开的目标，只出现在 `callable_index.prefer_apps` 里；个人助手 app 不进入 `targets` 或 `prefer_apps`，只在启用个人助手时列于 `callable_index.assistant_apps`。导航、下单与支付 app 的前台区间和通知不进入本人记忆；下单用的 app 写在购买结果的 `channel` 里，搜索结果的详情写在 `details.search` 里，个人助手咨询结果的详情写在 `details.assistant` 里。

主活动循环的原生工具面由冻结目录开关 `has_assistant = bool(catalog.assistant_app_ids)` 在单次运行全生命周期恒定控制（无个人助手应用时保持零侵入隐藏模式 `11` 个工具，已登记个人助手应用时启用 `12` 个工具），全部请求参数、槽位与受理规则分别归[模拟引擎](04-simulation-engine.md)与 [requests.py](../../src/worldmock/state/interaction/requests.py)：

| 受控位置 | `has_assistant = False`（隐藏模式） | `has_assistant = True`（启用模式） |
| --- | --- | --- |
| 主循环原生工具集 | 恒定下发原有 `11` 个工具（排除 `ask_assistant`） | 恒定下发 `12` 个工具（在 `search_world` 后加入 `ask_assistant`） |
| 主循环系统层（`life_system_layer`） | 返回原有 `24` 条规则（含胃口与心念各一条） | 追加个人助手规则 `ASSISTANT_SYSTEM_RULE`（共 `25` 条） |
| `工具层.callable_index` | 输出 `{"goods": [...], "online_goods": [...], "prefer_apps": [...]}`，完全省略 `"assistant_apps"` 键 | 输出 `{"goods": [...], "online_goods": [...], "prefer_apps": [...], "assistant_apps": [{"app": app.name, "session": "未开启对话" \| "已聊 N 轮"}, ...]}` |
| `ModelIdentity` 指纹键集 | `{"action", "search", "content_filter"}` | `{"action", "search", "assistant", "content_filter"}` |

| 工具分组 | 数量 | 成员 |
| --- | --- | --- |
| 边界退出工具（`BOUNDARY_TOOLS`） | 四个（隐藏模式）或五个（启用模式） | `start_main_activity`、`start_side_activity`（仅 `purchase` 与 `interact`）、`search_world`、条件启用的 `ask_assistant`、`continue_activity` |
| 控制与计划工具（`CONTROL_TOOLS`） | 四个 | `report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan` |
| 只读查询工具（`QUERY_TOOLS`） | 三个 | `recall_task_summary`、`search_memory`、`lookup_targets` |

只读查询（`recall_task_summary`、`search_memory` 与零耗时按需目标检索 `lookup_targets`）与零耗时世界控制工具（`report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan`）均在当前人物的 `AgentSandbox` 内存中即时求值，直接把返回结果、业务拒绝引导与观察差量 `layer_changes` 写入 `tool` 消息交还同一内存 `AgentLoop` 进入下一回合，无需跨轮重建。
`search_memory` 是人物唯一的记忆检索工具，见「进度、待办与记忆」的「检索记忆」；`lookup_targets` 是零耗时、零足迹的只读目标目录检索工具（见下文）。
一次回复的工具调用只允许下列合法批次形状，其余组合整批以 `TOOL_CALL_REQUIRED` 在循环内经配对 `role: "tool"` 纠偏：

| 批次形状 | 内容 | 循环行为 |
| --- | --- | --- |
| 只读查询或控制工具 | 一个或多个只读工具（可混用 `recall_task_summary`、`search_memory`、`lookup_targets`），或单个零耗时控制工具 | 沙盒求值后写回配对 `tool` 消息，留在当前 `AgentLoop` 继续推理 |
| `continue_activity` | 恰好一个 `continue_activity` 调用 | 校验无待收尾且存在进行中活动；受理后退出本次唤醒并记录 `pending_boundary_calls`，被拒时写回 `tool` 消息纠偏 |
| `search_world` | 恰好一个 `search_world` 调用 | 沙盒在副槽位分配 `ActivityKind.SEARCH`、保存 `SuspendedLoopState(kind="search")` 与 `pending_boundary_calls` 并挂起退出；被拒时写回 `tool` 消息纠偏 |
| `ask_assistant` | 恰好一个 `ask_assistant` 调用（仅启用模式存在） | 沙盒在副槽位分配 `ActivityKind.ASSISTANT`、维护或新建会话头、保存 `SuspendedLoopState(kind="assistant")` 与 `pending_boundary_calls` 并挂起退出；被拒时写回 `tool` 消息纠偏 |
| 一个持续开始请求 | 恰好一个 `start_main_activity` 或 `start_side_activity` | 沙盒受理后退出本次唤醒并记录 `pending_boundary_calls`；被拒时写回拒绝结果与差量留在循环内纠偏 |
| 开始组 | 恰好两个调用：`start_main_activity` 与 `start_side_activity` 各一个，先后不限 | 沙盒整组核验；全部受理则退出本次唤醒并按序记录两个 `pending_boundary_calls`，任一被拒则留循环纠偏 |

同一个开始工具两次、多个 `search_world`、`ask_assistant` 或 `continue_activity`、`continue_activity` 或 `ask_assistant` 与其他任何工具混发、开始工具与控制/只读/`search_world` 混发都不合法。
两条开始调用各自校验参数和名称，全部问题合并成一次纠偏；全部通过后按回复中的先后依次登记，
`action_id` 为 `{wakeup_id}:action:{序号:04d}`（环境只受理这个形式，见[模拟引擎](04-simulation-engine.md)「原子性与恢复」）。
**全回合恒定工具与恒定思考**：单次运行内所有决策回合（含最后一回合与截断重试回合）一律下发完全相同的 `11` 个或 `12` 个原生工具定义并保持 `profile.thinking` 恒定不变，绝不在末轮或重试时删减工具或关闭思考，以维持网关前缀缓存逐字节命中。
原生 `tool_calls` 是唯一可执行模型输出（已彻底废除 `can_finish_idle` 纯文本空闲退出）。人物请求不提供运行种子、截止时间、凭据、付款 app 或系统参数。

系统层用规则条目写明：各层写什么（人设层写你的生理、心理特质、偏好与社会关系；记忆层写已经过去的事；待办层写暂停活动、个人事务、在途订单和今日计划；工具层顶层 `gate` 宣告当前主副槽位占用、是否睡眠、是否在途及待收尾活动清单，目标行仅反映自身固有条件，未直接列出的同城地点、内容 app 或门店商品可通过 `lookup_targets` 按需检索后按全名调用；环境层写身体感觉、胃口、心念、可用余额、位置、天气、气温和工作安排；进度层只写此刻还没了结的事）；记忆层按饮食、工作、生活三类记已经过去的事，「既往事实」列开跑前已经发生的客观事实，后续实际行动会自然记入「今天」与「近三天」，「今天」按单次唤醒会话（`wakeup_id`）归并，提交后经工具消息差量增量交付或从下一次唤醒起可见，「核验」是环境确认的经过，「自述」是人物当时写下的话，五种前缀分别是收尾或暂停的总结、report_status 的进展、看法、想记住的事和回复正文，每条至多 120 字、写不下的地方以「…」结尾；过了零点每类当天的条目整理成一段回顾，「近三天」的饮食和生活取最近三天、工作取最近三个有工作的日子，回顾像日记，只记要紧的事和当时的感受，可能记错或漏记，是回忆而不是核验事实，「未整理」只说明那天这一类没整理出回顾；日子以零点为界，一件事在哪天结束就记在哪天；更早的事和今天条目的全文经 `search_memory` 按类别、时间和可选关键词去查，按名称回看任务或活动的进展用 `recall_task_summary`，每次唤醒至多查三次记忆；拿不准时可以先看记忆再定，记忆只说明过去发生了什么、人物当时怎么想，不替人物决定，照人设层的特质、偏好和现在的想法选；每次唤醒内控制动作和查询结果直接回传当前对话继续思考，不再需要其他操作且已有进行中活动时调用 `continue_activity` 显式续行退出（或调用开始、`search_world`、`ask_assistant` 边界工具结束唤醒），什么时候时钟停着、醒着时什么事会再唤醒人物；`start_main_activity`、`start_side_activity`（填 `action`、`target`、`detail`、`prefer` 四项：`purchase` 的 `detail` 写 `null`、`prefer` 写意向 app；`interact` 数组里只写一个内容 app 名称，直接点看工具层「有推送」的条目或随便浏览都把 `detail` 写 `null`，有明确目的时只在 `detail` 写宽泛主题或用途方向而不编造看不见的具体标题、字段清单或「此前没看过」「没有即停」「不接近似内容」这类排他指令，`prefer` 写 `null`）、`search_world`、`continue_activity` 与 `lookup_targets` 各自填什么（其中工具层 `callable_index.goods` 汇总当前城市线下门店在售品类、`online_goods` 按下单 app 汇总线上在售品类与例名），`prefer` 照工具层 `prefer_apps` 列出的名称写；启用个人助手时末尾追加 `ASSISTANT_SYSTEM_RULE`，说明想结合个人情况商量安排、复盘开销作息或请参谋挑商品和去处时单独调用 `ask_assistant(app, prompt, new_chat)`（`app` 照 `callable_index.assistant_apps` 写完整名称，追问写 `new_chat = false`、换新话题写 `true`；占副槽位 `1` 到 `4` 分钟，停留与在途都可调用且不阻断出发，答完自动收尾并带回解答与核验过的 `goods_rows`、`place_rows` 恢复同一对话，各应用对话历史跨唤醒与跨零点保留，不会代为下单、出行或改计划）；名称要写完整，`prefer` 只是意向、写得不准不返回候选；在地点做哪件事由人物点名；用内容 app 时看到什么由环境按你的意图与当前处境筛选：写明 `detail` 意图时只做匹配的一条后自动停下，随便浏览或 `detail` 写 `null` 直接点看当前推送时分别按筛选出的短队列顺播或直通播放该推送，直到你结束或播完等你收尾，若指定 `detail` 提示没有匹配该细分方向的内容则可改写 `detail` 为 `null` 随便看看或换别的事；用内容 app 只是看已登记内容，不显示商品、不会下单，也不能查实时账单余额、查在途外卖物流或临时向他人发新私聊问事（可用余额看环境层 `balance`，在途订单看待办层 `orders`，新消息与账单变动看进度层 `events` 和记忆层「今天」），买东西只有购买，想按口味、预算或位置找商品与同城地点用 `search_world`（占副槽位几分钟后以真实报价和同城信息恢复当前对话继续下单或出发）；主槽位与副槽位各自放什么；睡眠怎样写；出发前要先结束什么；活动怎样收尾，搜索与个人助手到期自动结算并腾出副槽位；在地点做的事结束就算做完，只有暂停保留进度；暂停的活动怎样恢复；进度层的结果和「今天」里的核验是核验事实，自己写的总结、正文，记忆层的自述和回顾都只是想法和回忆，不改变世界事实，也不缩小人物此刻能做的事，想法变了就照现在的想法选；解饿只有两种办法，系列哪一集供一餐写在单元行的 `note` 或进行中活动的 `state` 里；日常决定照人设层的特质、偏好与身体感觉，当天特别安排照今日计划，大致钟点只是大概不会自动提醒，工作安排由环境给出且今日计划不能改变班次，今日计划只是自己的打算，环境不判定做没做完，发现计划里的事在工具层和拒绝原因里都找不到做法时用 `revise_day_plan` 删掉或换成能做的事；`available` 为 `true` 的动作在 `gate` 放行时单独提交一定受理，重复与先后环境不另加限制；个人事务只用于要买到或领取的商品，通话、家务之类没有商品的打算不记；正文写了就作为这次唤醒的自述，从下一次唤醒起记在记忆层「今天」里；日会话在同一本地日内跨唤醒保留连续消息前缀并以配对工具消息增量推进，达到触发阈值时执行日内 Compaction、跨越零点时重置为新日会话；原有规则之后、个人助手规则之前新加的两条分别讲胃口与心念：环境层的 `palate` 列最近吃腻的和常吃顺口的，可以是商品、店或在地点做完能解饿的那件事，喝的也算，两张都可以为空；搜索结果行与个人助手的商品卡片上可能带一个胃口短语，收货那一条和做完一顿饭那一行末尾可能接半句；这些和饿、困一样是身体感觉，按人设层 `psychology.palate_style` 里 `repeat_fatigue` 与 `familiar_attachment` 写的两句和最近吃过的东西给出，吃不吃、换不换、怎么评价这家店仍由人物自己定。紧随其后的一条讲心念：环境层的 `craving` 列非饮食商品里心里惦记（`on_mind`）与心痒难耐（`itching`）的清单，商品卡片可能带 `craving` 短语，收货与错过窗口记录也会写进核验；按人设层 `psychology.impulse_style`、长期接触、心情与截止窗口给出；目录商品 `summary` 只是概要卡片，对心痒难耐且可购可承受的心头好可以顺着心意直接拍板，买不买与何时买仍由人物自己定。规则文字只在系统层写一次，逐字原文只在代码里；工具说明只写用途与参数格式。
讲睡眠的条目写明分钟数的范围（`10` 到 `720`）、就在当前地点睡且地点须能睡、工具层 `sleep` 行的 `note` 写当前可睡窗口与往日欠觉提示（写有「至多小憩 45 分钟」时为硬上限，超过 `45` 分钟会被拒绝，可照 `note` 里的钟点或等困意上来后再长睡或先小憩不超过 `45` 分钟；写「现在不欠觉」或往日欠觉时长时表示长睡已开放，其中往日欠觉时长只供参考，睡多久结合 `physiology.sleep_style`、身体困意与当下安排在 `10` 到 `720` 分钟内由人物自己写，不欠觉时按日常需要写常规整夜时长即可、无需额外多填余量）、睡着后到写的时长或睡够自然醒才会再唤醒人物、
提醒推送和送达都不叫醒（睡着时送到的外卖在醒来那刻收到）、过去一天睡得太少时可能再多睡二十分钟到一小时。
人物看不到睡过头的门槛、概率和抽取结果。
讲唤醒怎样结束的条目接着写明时间与再次唤醒：同一次唤醒内的控制动作与查记忆直接回到当前对话继续思考；没有进行中的活动而同刻唤醒时世界时钟停着，
等待外卖或某个钟点的空当里，人物照常选此刻可做的事，例如工具层里能用的内容 app，没有「等待」这种活动。
醒着时会再唤醒人物的事，按[模拟引擎](04-simulation-engine.md)「唤醒、日计划与个人事务」唤醒表里醒着时能命中的行逐一写成人话：
`planned_end` 是手上的事、搜索或个人助手咨询做完了，`delivery_arrival` 是买的东西送到或快递到站能领，`reminder_due` 是提醒到点，`app_push` 是有 app 推送，
`felt_band_change` 是身体感觉变了，`duty_boundary` 是到了上下班时刻或写明的休息时段开始、结束，
`progress_report_due` 与 `reconsideration_interval` 合成一件事做得久时中途隔一阵也唤醒一次；
`no_active_activity` 与 `rejection_feedback` 由同刻再唤醒那一句表达，`session_open` 由讲睡眠的条目表达；这些唤醒不打断正在进行的活动。
唤醒表增删行或改了某行能否叫醒睡着的人时，这段措辞照《模拟引擎》「唤醒、日计划与个人事务」跟着改：测试把唤醒表的每个名称对到系统层里说它的那一句，名称集合与唤醒表不一致就失败。

人设层由 [role.py](../../src/worldmock/configuration/persona/role.py) 的 `compile_persona_role(persona)` 确定性编译，与 `PERSONA_LAYER_SCHEMA` 一一对应（所有嵌套对象 `additionalProperties: False`），键序固定为：`layer`（`"人设层"`）、`name`、`physiology`（`age`、必填可空 `constitution` 与 `sleep_style`）、`psychology`（`traits` 含大五 OCEAN `openness`/`conscientiousness`/`extraversion`/`agreeableness`/`neuroticism`，`adaptations` 含 `values`/`coping`，`preferences` 含 `food`/`content`/`apps`，`palate_style` 含 `repeat_fatigue`/`familiar_attachment` 两句定性中文话，`impulse_style` 为冲动敏感度定性中文话）、`sociology`（`occupation`、`living_arrangement`、必填可空 `mobility`、`social_style`、`relationships`）。`[physiology].constitution` 与 `[sociology].mobility` 未配置时输出 `null`、绝不省略键名。`relationships` 按宣言顺序每人一行，键依次是 `person`、`role`、`closeness`（`"很亲近"`、`"一般"`、`"疏远"` 之一，取自 `CLOSENESS_TEXTS`）、`channels`，声明以外的人不进人设层。人设层不含任何物理/睡眠/餐窗超参原值、钟点锚点或运行中写下的内容，同一次运行里该人物在 `生活决策`、`零点计划`、`日回顾` 与 `个人助手子会话` 四处所见人设层逐字节相同。收尾写下的关系看法与偏好（`conclude_activity` 逐项的 `views`）不进人设层：当天以「看法·对象：」写在那次唤醒的记忆层「今天」条目里，过了零点只出现在回顾里；经 `search_memory` 查到的往日是回顾，只有按日期查到某一类「未整理」的那一天时，退回的原始条目里还有当时的「看法·对象：」；不另存带日期的看法列表。环境照旧从成功的收尾算出观察私有证据 `persona_views`，形状 `{relationships: [{person, view}], preferences: [{subject, preference, noted_on}]}`，同一对象取最后一条；它作为观察分件存储并随导出保留，不进任何提示层。宿主通过 `life_persona.known_persons(role, relationship_names)`（复用 `known_persons_from_role(role)`）把 `[[sociology.relationships]]` 的 `person` 列表与 `persona_views.relationships` 合并为已知人物白名单，收尾的 `relationship` 看法只能写已知人物，写别的名字按 `SUBJECT_NOT_KNOWN` 纠错。

提示指纹 `prompt_sha256s`（运行清单 `model_identity` 的一项，隐藏模式含 `"action"`、`"search"`、`"content_filter"`，启用个人助手时另含 `"assistant"`）分别摘要主唤醒系统层加七层 Schema（`life_prompt_sha256(has_assistant)`）、搜索子会话提示词、按需内容过滤提示词（`content_filter_prompt_sha256()`）与个人助手子会话提示词。

工具层顶层新增必填字段 `gate`（**顶层门禁**），在 `TOOL_LAYER_SCHEMA` 与 `COMPACT_TOOL_LAYER_SCHEMA` 中作为封闭对象存在（`compact_tool_layer` 按 `("layer", "gate", "groups", "callable_index")` 键序返回，`expand_tool_layer` 按 `("layer", "gate", "targets", "callable_index")` 键序返回，无损深拷贝 `gate`）：

| `工具层.gate` 键 | 类型 | 语义 |
| --- | --- | --- |
| `main_slot_busy` | `bool` | 主槽位（`"first"`）是否被进行中或待收尾活动占用 |
| `side_slot_busy` | `bool` | 副槽位（`"second"`）是否被进行中或待收尾活动占用 |
| `sleeping` | `bool` | 人物当前是否处于进行中的 `ActivityKind.SLEEP` 活动 |
| `in_transit` | `bool` | 人物当前是否处于出行在途会话（`present_location(state, agent_id) is None`） |
| `pending_conclusions` | `list[str]` | 当前必须先调用 `conclude_activity` 收尾的活动显示名称列表（按 `open_activities` 排序投影） |

工具层动作行固定八个字段，键序 `action, detail, available, reason, price, duration, quantity, note`，
紧凑渲染省略 `null`。`detail` 在工具层动作行中是对象固定名称：出行行是出行方式名称，购买行和内容 app 行为 `null`（调用 `start_side_activity(interact)` 打开内容 app 时，人物可按当次目的在 `detail` 填简短意图或填 `null` 休闲浏览），
地点上的 interact 行与 sleep 行见下表。
核心常驻工具层的目标收录遵循严格过滤规则（`_target_visible`）：
- **地点（`kind == "location"`）**：仅收入人物当前所在地点（`agent.location_id`）、居住地（`home_location_ids[agent_id]`）与工作地点（`workplace_location_ids[agent_id]`，非 `None` 时）、当前所在城市全部驿站（`parcel_station`）与具备跨城直达出边的城市枢纽、从当前地点存在跨城声明直达边的异地枢纽，以及本周期经 `lookup_targets` 载入 `DaySessionState.loaded_target_keys` 的地点。其余同城与非邻接异地地点不占常驻篇幅；`catalog_bindings` 仍保留全量目录，以便已知或刚检索到的目标按全名直接调用并由 `name_resolution.py` 精确解析（对非邻接异地地点发起 `travel` 时由准入返回 `Travel to <hub display_name> first.`）。人在路上时 `agent.location_id` 仍锚定出发城市。
- **同城与跨城出行方式**：凡从当前地点经 `Graph.shortest_route` 存在有效路径的方式均列出：`walking` 在前（若允许），其余按 `travel_method_id` 升序；`walking` 与 `city_wide: true` 方式支持同城自由街区及跨城连续路网多跳寻路（仅经过允许该方式的声明边），`city_wide: false` 方式只在该两点存在直接声明边且边上 `travel_method_ids` 列出它时才出现（并受路径途经限定边的 `opens` 与累计 `consumes_state` 约束）。所有已列出目的地的允许方式均不截断。
地点目标行的 `state` 先写出当天的营业时段（未写 `opens` 写「全天营业」，否则以「、」连接当日时段或写「今日休息」）；若当前城市中的该地点连有至少一条跨城声明边，则在营业时段后紧接附加门户说明：`；城际可达：<dest1>（<method1>、<method2>）、...`，按目的枢纽 `location_id` 升序排列、每个目的枢纽下的出行方式显示名按 `travel_method_id` 升序以「、」相连。
出行的 `price` 是车费的人读写法（免费写「0 元」），`duration` 是按当刻天气算出的用时（取路径途经全部去重城市当日天气系数的最小值），`quantity` 为 `null`，`note` 是「轻松」或「费力」；余额不够付车费、发车窗口外或缺少票证状态的声明边方式照样列出并标为不可用。
私有绑定的出行行另带 `travel_method_id`，不进入公开工具层；紧凑渲染的分组键仍是目标类别与动作，全部目的地的出行行落在同一组里，还原后与完整工具层逐值相同。
同一个出行方式名称用于工具层的 `detail`、活动名、环境层路上的位置（键 `travel_method`）和到达句「<时刻> <出行方式名称>到了<地点显示名>」；步行写「步行」，其余写数据集起的名称。
**行级 `available` 与 `reason` 解耦**：对于 `START_TOOLS`（`location`、`app`、`product`），工具层跳过 `pending_conclusions` 并改调 `admission.intrinsic_refusal`（跳过全局槽位占用与睡眠互斥检查），使目标行仅反映自身固有条件（营业时段、直达路线与方式、前置状态/票证、内容应用前提、在途对原地动作限制、余额不足）；全局门禁由顶层 `工具层.gate` 统一声明，并在实际调用 `dispatch_world_tool` 时由 `admission.group_refusal` 与 `StartGroups` 严格拒绝。活动目标行（`kind == "activity"`）继续保留单条活动的 `report_status`、`pause_activity`、`conclude_activity` 可用性判断。
所以 `available` 为 `true` 且 `gate` 允许的行单独提交一定受理（开始组仍两项一起核验）；重复做同一件事、几件事谁先谁后，环境都不另加限制，
凡是限制都已经写在顶层 `gate` 与那一行的 `available`、`reason` 里，这是[概述](00-overview.md)「核心原则」里人物自主性的落实，系统层有一句讲它。
人物停留在某个地点时，该地点的目标行下为每个内容单元列一条 interact 行（凭状态而未开放、`repeatable: false` 且已完整做完一轮、或代表集声明了不含当前场馆城市的 `prerequisite.city_ids` 的单元除外；仅不满足 `prerequisite.opens` 时段的单元照常保留并置 `available: false`、附开放时段 `reason`，见下文「在地点做的一件事」表），完整列出，不截断，按单元键升序；
地点标了 `sleepable` 时 sleep 行排在其后（商业住宿地点若声明了 `sleep_consumes_state`，当前不在 `lodging_stays` 有效入住期内且状态不足时，该行标为 `available: false` 并给出购买对应房晚商品的拒绝原因）。人在路上时不列任何地点的 interact 行，其他地点只列出行；没有单元的地点没有 interact 行。

**废除商品轮转窗口与常驻筛选**：已彻底移除每轮 20 项 `product:purchase` 商品滚动窗口；默认核心常驻工具层不主动列出静态 `product` 项，仅保留在 `DaySessionState.loaded_target_keys` 中通过 `lookup_targets` 显式检索过的商品（`("product", object_id)`）与 `callable_index` 汇总计数（检索及预览仍限定当前城市门店在售店铺商品，其中即时电子商品 `instant: true` 的 `note` 显示「运费0元，付款即收货」）。内容 app 仅保留当前具备有效内容或含置顶推送（`pinned_push_content(...) is not None`）的应用，或位于 `loaded_target_keys` 中的应用（`("app", object_id)`）；其余停用或无内容可播的应用不占常驻篇幅。工具层另有 `callable_index`：`goods` 是当前城市有门店售卖的店铺商品品类计数行（线上商品与同城搜索交由 `lookup_targets`、`search_world` 或 `ask_assistant` 检索），`prefer_apps` 是全部下单 app 的完整名称（按 `app_id` 升序，只取决于冻结目录、整次运行不变，没有下单 app 时为空数组）；当 `has_assistant` 为真时，`callable_index` 另含 `assistant_apps`，按 `catalog.assistant_app_ids` 顺序为每个个人助手 app 输出 `{"app": app.name, "session": "未开启对话" | "已聊 N 轮"}`（无会话记录或 `turn_count == 0` 时写 `"未开启对话"`，否则按累计 `turn_count` 写 `"已聊 N 轮"`；`has_assistant` 为假时完全省略 `assistant_apps` 键）。`callable_index` 不截断、不参加目标行分组，容量浓缩不删它。工具层没有搜索与个人助手的动作行，搜索、个人助手咨询与按需目录检索分别通过原生工具 `search_world`、`ask_assistant` 与 `lookup_targets` 提供。

| 动作行 | `detail` | `duration` | `note` |
| --- | --- | --- | --- |
| 地点 interact | 单元名原文 | 此刻开始会做多久。能点名的行位置总是零，所以是这条内容的全长，系列是第一集的全长；剩余时长只出现在不可用的行上（正在做，或被本人暂停的活动占着） | 四种说法按「第几集、接着做、供一餐、供一份零食」的先后以「；」相连，都没有为 `null`。系列写「第 N 集，共 M 集」；没做完写「上次没做完，接着做」，只出现在不可用的行上；独立的一件事 `completion_effects.food` 为 `meal` 写「供一餐」，为 `snack` 写「供一份零食」；系列写「第 K 集供一餐」「第 K 集供一份零食」，K 是这个系列里 `food` 为该档位的全部集号，升序，多集以「、」相连，不随做到第几集而变。没有 `food` 的单元不写这两种说法 |
| sleep | `null` | `null` | 睡前提示 |
| 内容 app 的 interact | `null` | 见下表 | 见下表 |

睡前提示按观察时刻跨日净欠觉 `h = max(0, sleep_deficit_hours - sleep_need_hours)`（小时）与同源长睡开放判定（`long_sleep_allowed`，综合困意、跨日欠觉与生物夜迟滞）生成，剥离常规单日清醒期的基础周转额度，只给半小时一档的时长，不给原值：
`h < 0.25` 且此刻未开放长睡时区分是否在生物夜内——未入生物夜（传入 `onset_clock = biological_night_onset_clock(sleep_need_hours, midsleep_hour)`）写「现在不欠觉；此刻清醒，<HH:MM> 前至多小憩 45 分钟（到 <HH:MM> 或困意升至有点乏后可长睡）」，已入生物夜因刚睡醒无睡意（`onset_clock is None`，即 `sleepiness < 0.15`）写「现在不欠觉；刚睡过此刻毫无睡意，至多小憩 45 分钟（稍作活动恢复睡意后可长睡）」；`h < 0.25` 且已开放长睡写「现在不欠觉」；
`h > 12` 写「除日常睡眠外，往日欠的觉超过 12 小时」；其余取 `floor(h × 2 + 0.5)` 个半小时，一个写「除日常睡眠外，多睡约半小时可补齐往日欠的觉」，多个写「除日常睡眠外，多睡约 X 小时可补齐往日欠的觉」。提示只取决于身体与本地时刻，这一行此刻不可用时照样显示。

| 在地点做的一件事 | 工具层该单元的行 | 另外出现在 |
| --- | --- | --- |
| 没做过、做完过，或上次被人物结束 | 可用，`duration` 为全长 | 无 |
| 正在做 | 当前地点的每条 interact 行都不可用，原因是主槽位被占 | 工具层的活动目标行，带 report_status、pause_activity、conclude_activity；系列在这一行的 `state` 里写正在做第几集、哪几集供一餐，见下文活动目标行的 `state` |
| 刚结束待收尾 | 每条 interact 行都不可用，原因是先收尾 | 工具层的活动目标行，带 conclude_activity |
| 被本人暂停的活动占着 | 该单元的行不可用，原因点名那项暂停的活动；其他单元的行不受影响 | 待办层 `paused_activities`，带 report_status（恢复）与 conclude_activity |
| 凭状态而未开放，或一次性单元（`repeatable: false`）已做完一轮 | 不列出 | 无 |

凭状态、未开放的单元照写名称仍由受理拒绝，它不进名称候选，规则见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。
完成效果不改变列出：行的字段与时长和其他单元相同，`note` 只为 `food` 多出上表那两种说法；完成效果的两项缓解和完成效果的证据不进任何提示层，完成效果体现在饥饿、放松与社交体感上；做完供餐的事时定下的胃口结论只以〈胃口段〉的半句写进今天条目的结束行，吃过的这一顿经口味表进环境层的 `palate`（见「今天条目」「环境层」）。凭食材包状态（`reset_on_goods` 非空的食品状态）的内容，在开始结果与终结结果的内容摘要、今天条目的核验行和零点计划输入的结束句里写出这项活动存下的所用的食材包和收到日期，这个状态从没被商品重置过时写家里原有的食材；
`consumes_state`、状态的数值和 `consume_on_start` 事件本身仍不进任何提示层，写法见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。

活动目标行的 `state` 是这项活动的客观进度。用内容 app 的活动写「已用<时长>，放到第 K 条」，例如「已用约 25 分钟，放到第 14 条」：
时长是不含暂停的已用时间；K 是这项活动里放完的条数加上正放着的那一条，所以第一条还没放完时是 1，
放完一条后没有能接的内容、停下待收尾的活动（状态 `completed`）不再加。
其余活动写「已做<时长>」，进行中或暂停中再接「，还剩<时长>」，还剩的是计划时长减去已做时长，系列只算到正在做的这一集结束；睡过头的睡眠再接多睡了多久。
在地点做的系列进行中时，`state` 前面另写正在做的这一集：先写「第 N 集，共 M 集」，系列有集声明了 `food` 时接上与单元行 `note` 同一写法的
「第 K 集供一餐」「第 K 集供一份零食」，各段以「；」相连，再以「；」接客观进度，例如「第 2 集，共 3 集；第 2 集供一餐；已做约 35 分钟，还剩约 20 分钟」。
凭状态的系列做着时自己的单元行不列出，人物从这里读到正在做第几集、哪一集供一餐。
待办层暂停活动的 `progress` 和回看任务里的客观进度用同一个进度写法，不带系列这一段。

活动目标行里每个控制工具各带 `available` 与 `reason`，和受理用同一套判定，说明与拒绝原因一字不差。
用内容 app 的活动进行中时，暂停不看还剩多久，哪一次决策都可以暂停。在地点做的事离计划结束（系列是正在做的这一集）不足 180 秒时，它的 pause_activity 一行为不可用，
conclude_activity 一行不受影响；做完这一集还会接下一集时 `reason` 是
`<活动名> cannot be paused while its current episode ends in under three minutes; it then continues with the next episode.`，
否则是 `The activity <活动名> ends in under three minutes and cannot be paused.`。
恰好还剩 180 秒仍可暂停，整段不足 180 秒的在地点做的事从开始就不可暂停，规则与其余字段见[模拟引擎](04-simulation-engine.md)「动作、名称与并行」。
进行中的跨城出行（起点与终点所属 `city_id` 不同）在到达之前禁止提前结束，活动目标行里的 `conclude_activity` 标为不可用，原因与提交后 `ACTIVITY_PAUSE_UNAVAILABLE` 的拒绝一字不差。
人物从这一行知道这条限制，系统层不为它新增句子。

登记了内容的内容 app 全部列出；没有登记内容的不列，名称只出现在 `prefer_apps` 里。app 的内容与系列各集可以带前提与 `repeatable`，这一行的可用性、时长、推送说明、拒绝原因与目标 `state` 都按**未耗尽单元的待播代表集 `target_episode`** 判定（`repeatable: false` 且全集已完成一轮的单元先移出候选），合格单元与前提的判定见[模拟引擎](04-simulation-engine.md)。

| 内容 app 的情形 | `available` 与 `reason` | `duration` | `note` | 目标的 `state` |
| --- | --- | --- | --- | --- |
| 至少一条未耗尽单元的 `target_episode` 合格 | 按其余受理条件 | 仅当命中 `pinned_push_content`（`opening_duration` 的 `known_first = True`）时写「先放的一条<这条的余量>」，例如「先放的一条约 12 分钟」；其余一律按 `eligible_contents` 返回的全部合格内容全长（含合格单元各分集）的最小值到最大值写，最小与最大相等写「每条<时长>」，例如「每条约 2 分钟」，不等写「每条<最小>–<最大>」，例如「每条约 5 分钟–约 40 分钟」 | 此刻打开且 `detail` 为 `null` 会钉住某条推送时写「有推送：《标题》」，否则 `null` | `null` |
| 仍有未耗尽单元，但 `target_episode` 都不合格 | `false`；没有更早不成立的条件时，`reason` 按各未耗尽单元的 `target_episode` 写明要去的匹配 `city_ids` 与 `location_kinds` 的地点显示名（当前停留城市已知时优先本城）和时段，今天没有时段时写之后七天里下次开放的那天，七天里都不开放也写明，与提交后的 `CONTENT_PREREQUISITE_UNMET` 拒绝一字不差 | `null` | `null` | 有 `target_episode` 写了 `opens` 时，是这些 `target_episode` 按 `content_id` 升序各自的时间短语（与拒绝分句里的时间部分同一个函数），去重后以 `; or ` 相连，例如 `not available today (next available Mon 10-19 08:00–10:00, 17:00–20:00)`；没有写 `opens` 时 `null` |
| 所有单元均已耗尽（均为 `repeatable: false` 且已完整读完一轮） | `false`；没有更早不成立的条件时，`reason` 为 `All content in <app 名称> has already been finished.`（拒绝码 `CONTENT_PREREQUISITE_UNMET`） | `null` | `null` | `无未读内容` |

`duration` 仅在命中 `pinned_push_content` 时给出已知首条余量，其余未钉住打开由按需内容过滤确定，因此一律展示全部合格内容全长（合格单元全部分集）的每条时长范围（不再误报某条未完成内容必先放）；时间短语与钉住判定见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。
目标的 `state` 不看槽位与待收尾约束：副槽位被占、要先收尾时 `reason` 写的是那一条，`state` 照样写出开放时段或「无未读内容」。
「有推送」只在此刻打开会钉住那条推送时显示：推送指向的内容已不合格，或推送已经释放，都不显示。
系统层不为前提新增句子，`available` 为 `false` 的动作仍可提交，会按 `reason` 拒绝。

在日会话连续上下文中，唤醒**内部**只读查询（`recall_task_summary`、`search_memory`、`lookup_targets`）直接写回紧凑 JSON 工具消息；唤醒内部控制动作或业务拒绝经沙盒求值后，把 `{"ok": true, "result": ..., "changes": ...}`（可选附 `"events": []`）写入该调用的 `tool` 消息继续下一回合。
在**跨唤醒边界**（`mode == "regular"` 且 `day_session` 非 `None`）以及**搜索或个人助手恢复边界**（`mode in ("resume_search", "resume_assistant")`）时，`BarrierMerger` 基于 `day_session.last_observed_layers` 与当前观察计算 `boundary_delta_payload` 或 `resume_result_payload`，由 `_WakeupRunner._boundary_tool_messages` 按 `day_session.pending_boundary_calls` 顺序追加配对 `role: "tool"` 消息（若上次以 `start_main_activity` + `start_side_activity` 成组退出、`len(pending_boundary_calls) == 2`：成功提交时前一条携带 `{"ok": true, "result": {"status": "settled", "observed_at": observed_at}}`、末条携带完整差量载荷；若 `delta.get("ok") is False`，例如成组开始中的内容 app 因 `ContentFilterEmptyError` 被拒绝，则前一条携带 `{"ok": false, "result": delta["result"]}`、末条携带完整 `delta`，绝不对已原子拒绝的成组开始伪报 `ok: true`）：
- **跨唤醒与挂起恢复载荷形状**：`{"ok": true | false, "result": ..., "boundary": {"observed_at": ..., "wake_reasons": [...], "events": [...]}, "changes": {...}}`（`resume_search` 另附 `"search": search_details(...)`，`resume_assistant` 另附 `"assistant": assistant_details(...)`）；其中所有面向主循环模型的 `tool` 载荷一律经 `render_tool_content`（传入带观察黑名单校验的 `render_layer_json`）渲染，严禁出现 `activity_id` 或 [narration.py](../../src/worldmock/agents/prompt/narration.py) `FORBIDDEN_OBSERVATION_KEYS` 中的任何键（`SearchSessionRunner` 与 `AssistantSessionRunner` 的工具返回使用无观察黑名单的紧凑 JSON 序列化以传递 `goods_id` 与 `location_id`，而 `AssistantSessionRunner` 首条用户消息仍经 `render_layer_json` 脱敏校验）。
- **`ObservationBuilder.layer_changes(before, after)` 精细子键级差量**：内部观察键 `("environment_layer", "memory_layer", "todo_layer", "progress_layer", "tool_layer")` 映射为公开层键 `("环境层", "记忆层", "待办层", "进度层", "工具层")`，全等层完全省略：
  - `环境层`：逐键比对 `("observed_at", "body", "palate", "craving", "balance", "location", "weather", "temperature_c", "duty", "tomorrow")`，`body` 仅含发生分级变化的体感子键（`appetite`、`sleepiness`、`relaxation`、`social`），`palate`、`craving` 与 `balance` 变了整份输出；
  - `记忆层`：逐键比对 `可查`、`既往事实`、`近三天`（三者日内恒定不产生冗余差量）与 `今天`（严格前缀追加输出 `今天_append`，同日搜索或个人助手恢复尾部覆写且公共前缀 `k > 0` 输出 `今天_tail: {"from_index": k, "entries": ...}`，其余输出 `今天`）；
  - `待办层`：逐键比对 `("paused_activities", "errands", "orders", "day_plan")`；
  - `进度层`：逐键比对 `("session_started_at", "events", "rejected_today")`，`events` 与 `rejected_today` 满足严格前缀追加时分别输出 `events_append` 与 `rejected_today_append`；
  - `工具层`：单独比对 `gate` 与 `callable_index`，对 `targets` 按 `(kind, name)` 唯一标识计算 `group_deltas = {"added": [...], "updated": [...], "removed": [{"kind": ..., "name": ...}]}` 并显式调用 `tool_groups.compact` 压缩 `added` 与 `updated`、省去空列表键。
若 `search_world` 或 `ask_assistant` 跨越本地零点在 `D+1` 完成恢复（此时 `day_session` 已被重置为 `None`），则以当日纯净 `[system, init_user]` 启动新日会话（`进度层` 已直接包含本次完成的搜索或个人助手结果），不追加孤立的 `role: "tool"` 消息。在唤醒最后回合挂起并同日恢复时，授予至少一次非挂起的恢复机会。

<a name="agent-环境层-duty"></a>
### 环境层

环境层的键依次是 `layer`、`observed_at`、`body`、`palate`、`craving`、`balance`、`location`、`weather`、`temperature_c`、`duty`、`tomorrow`。环境层的身体感觉使用[交换引擎](02-exchange-engine.md)的饥饿、困倦、放松需要与社交需要四项体感；可用余额 `balance` 直接由 `money_phrase(state.accounts[agent.balance_account_id])` 渲染为可读中文元字符串（如 `"0 元"`、`"84.5 元"`，不暴露内部以分计数的 `balance_fen` 或账户身份 `account_id`），紧排在 `palate` 之后并随支付、扣费或入账经 `环境层.balance` 差量实时更新。
环境天气与当前摄氏气温 `temperature_c`（整数摄氏度，由[交换引擎](02-exchange-engine.md)的跨零点分段半余弦插值并按 `floor(T_c(t) + 0.5)` 取整得出）直接来自人物当前停留或锚定地点（`agent.location_id`）所属城市（`city_id`）在 `Catalog` 里的当日气象事实（在跨城路上时 `location_id` 仍锚定出发城市，到达目的枢纽提交后切换为目的城市天气与气温）；模型只能据此叙述，不能写入天气或气温；不使用关键词过滤或第二个模型判定天气真伪。

胃口写在 `palate` 里，排在 `body` 之后，总是出现，不看饿不饿。它是闭合对象，键依次是 `fatigued`（最近吃腻的）与 `familiar`（常吃顺口的），各是至多 3 个名称的数组，可以为空。两张清单来自观察时刻对本人口味表的只读换算（[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」）：`fatigued` 列腻的行，按厌倦存量从大到小；`familiar` 只列不腻而顺口的行，按习惯存量从大到小；存量相同时按名称的码点序，再按行的种类（商品、内容、商铺）与身份。商品、供餐的事与商铺都可以上榜：商品行写商品名（含食材包），供餐的事那一行写这条内容的标题，商铺行写地点显示名（分店带全角括号）；不同的行同名时照列。观察只换算、不写口味表，所以看多少次结果都一样。胃口不是四项体感之一：它不进 `felt_bands_at_last_decision`，清单变了不叫醒人物，只随下一次观察或差量带给他。人物只看到名称，存量、半衰期与档位都不出现。

心念写在 `craving` 里，紧排在 `palate` 之后，总是出现。它是闭合对象，键依次是 `on_mind`（心里惦记）与 `itching`（心痒难耐），各是至多 `3` 个商品名称的数组，可以为空。两张清单来自观察时刻对本人执念表的只读换算（[交换引擎](02-exchange-engine.md)「心里惦记与心痒难耐」），共享同一 `CallbackState.gain_on_goods` 凭证状态的替代票券只保留净冲动强度最高的一项代表，再按净冲动降序、名称码点升序与商品身份升序截取。观察只换算、不写执念表，不新增唤醒原因，也不暴露任何存量或分值。

工作安排写在 `duty` 与 `tomorrow` 两个键里。本地日期按世界时钟和运行时区算，哪天上不上班、班次怎样只由该人物 `personas/*.toml` 的 `[sociology.work_schedule]`
（`workplace`、`weekly` 与 `exceptions`）按[配置](08-configuration.md)「人物声明」的班次规则求出，不看运行日历，也不看人物在不在场。
`duty` 是观察时刻所在本地日的上班安排，没有写 `work_schedule` 时为 `null`；否则是闭合对象，键依次如下：

| 键 | 取值 |
| --- | --- |
| `day` | 「工作日」或「休息日」 |
| `hours` | 工作日是班次起止「HH:MM–HH:MM」；休息日为 `null` |
| `place` | 工作日是 `workplace` 写的地点显示名；休息日为 `null` |
| `breaks` | 工作日是各休息时段「HH:MM–HH:MM」，按声明次序；休息日为空数组 |
| `note` | 例外改了这一天上不上班时的一句说明，见下文；其余为 `null` |
| `status` | 工作日是「未到上班时间」「当班中」「休息时段」「已下班」之一，只由时钟与班次决定；休息日为 `null` |

`note` 只在当天写在 `exceptions` 里、并且例外定下的上班或休息与 `weekly` 对这个星期几的声明不同时才有，写法有两种：
`weekly` 这天有班次而例外是空数组时写「平常<星期几>上班，今天按工作安排休息」，`weekly` 这天没有班次而例外是一个班次时写「平常<星期几>休息，今天按工作安排上班」；
<星期几> 是「星期一」到「星期日」，例如「平常星期一上班，今天按工作安排休息」。其余情形一律为 `null`：当天没有例外；
例外与 `weekly` 同为上班或同为休息，即使时段或休息时段不同，当天的时段已经写在 `hours` 与 `breaks` 里。整份安排只有一个工作地点，例外不改变 `place`。
零点计划输入的「上班安排」是计划日期那一天的同一份字典，只是不带 `status`，见下文「零点计划」。

`tomorrow` 总是出现，排在 `duty` 之后，是环境层的最后一个键；它是闭合对象，键依次是 `date`、`weekday`、`day`：`date` 是观察时刻所在本地日的下一天，写成 `YYYY-MM-DD`；
`weekday` 是那一天的「星期一」到「星期日」；`day` 是按同一规则求出的那一天的「工作日」或「休息日」，没有写 `work_schedule` 时为 `null`。
明天只写这三项，不写时段和说明。同一次唤醒内的零耗时控制回合中 `duty` 与 `tomorrow` 不变（只有跨时间的挂起恢复才按实时更新）。

<a name="agent-零点计划"></a>
### 零点计划

零点计划是运行时在零点为缺当日计划的每位人物分别做的一次独立模型调用，不经人物，不是决策唤醒：零点推进之后先做日、月、年回顾（见「进度、待办与记忆」的
[日、月、年回顾](#agent-日月年回顾)），再做零点计划，最后判定这一秒的唤醒与下一次唤醒时间；运行宿主每次提交共同检查点之后（新建运行的初始检查点、反事实分支的干预检查点与每一步的检查点），
以及普通恢复启动时、首次唤醒之前，也先补回顾、再做计划，触发点见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」。
请求的系统消息是固定的中文模板，用户消息是下表输入的 JSON（`prepare_plan_day` 取消 `sort_keys=True`，`_PLAN_KEY_ORDER` 严格保留静态不变键 `"人设层"`、`"既往事实"`、可选 `"当前阶段目标"`、`"上班安排"`、`"计划日期"` 在前而动态变动键在后的字典构造顺序以匹配前缀缓存）；通过 `ModelRegistry.resolve("plan_day", agent_id)` 取得该人物的绑定模型档案，只带一个严格工具 `submit_day_plan` 且必须调用，思考开关与 `effective_max_tokens` 按该模型档案设置，底层不重试。
输出不合格时附回英文原因重试，次数是该模型档案的 `day_plan_validation_max_retries`，用完是运行故障。

| 输入 | 内容 |
| --- | --- |
| 人设层 | 与 `生活决策` **逐字节相同**的统一静态 `Role`（来自 `compile_persona_role(persona)`） |
| 既往事实 | `list(persona.initial_state.prior_facts)`，模拟起点前已经发生的客观过去式事实 |
| 当前阶段目标（可选） | `persona.initial_state.current_goals` 非空时写入，为空时省略该键 |
| 上班安排 | 计划日期那一天的上班安排（来自 `[sociology.work_schedule]`），与环境层 `duty` 同一份字典、带 `note`、不带 `status`；没有写 `work_schedule` 时为 `null` |
| 计划日期 | 生成时刻所在的本地日期 |
| 生成时刻 | 「M月D日 HH:MM（星期几）」，星期几与 `tomorrow` 同一张名称表 |
| 当前可用余额 | `money_phrase(state.accounts[agent.balance_account_id])`，与环境层 `balance` 同源的可读元字符串（置于动态尾段 `生成时刻` 之后），避免低余额日编排不可负担的采购目标 |
| 回顾时段 | 零点时是前一天 00:00 起到这次零点为止，不含这次零点那一秒；运行开始或恢复时是当天 00:00 起到生成时刻为止，不含生成时刻那一秒；时刻落在哪个本地日见[模拟引擎](04-simulation-engine.md#simulation-engine-归日)「归日」 |
| 动作结果 | 回顾时段里本人已结算的公开动作结果、送达和结束的活动，写成 settled 句的完整写法（今天条目的核验另用短句，见「今天条目」） |
| 收尾记录 | 回顾时段里已受理的 conclude_activity 逐项写下的收尾说明与想记住的，标明是自己记下、未经核验的 |
| 个人事务 | 待办层里的个人事务，与待办层同一行、同一顺序 |
| 在途订单 | 本人的在途订单（已付款、还没收到，含已到驿站等本人领取的，见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」），与待办层 `orders` 同一个函数选出：每条记录写商品、数量、预计送达与送到哪里，按预计送达的先后 |
| 上一天的目标 | 回顾时段结束于这次零点时，前一天计划最后一份快照里各条目标的意图与原文 |
| 已核验经历 | 回顾时段里已核验经历的句子，按时间先后，写法见「进度、待办与记忆」；请求达到上下文窗口的 85% 时从最早的一句起裁掉 |

零点计划只读这些，不读身体数值，也不列出目录里的地点、单元、app 与商品（目录只用来把身份写成名称）；计划里的事做不到时，由人物决策时照系统层的规则改计划。
模板写明的事项：依据上表的人物的真实档案与背景、当天工作安排、当前可用余额和经历写今天的目标清单，记录里没有的事不编造；只调用一次 `submit_day_plan`，交齐零到八条按优先级排列、意图不重复的目标；
目标只写今天特别要做的事，每条不超过三百字，平常的作息习惯不列；`remind_time` 是晚于生成时刻、早于次日零点的本地钟点或 `null`，提醒只在醒着时到点请人物决策，
`around_time` 只是大概钟点，不触发提醒，正文尽量用上午、午饭后这类说法或先后关系说时段；个人事务已在待办里，不抄成目标，计划不替人物新建、办结或取消个人事务，目标办没办成也不由它判定；
这一天上不上班只看上班安排的 `day`，与星期几无关：休息日不安排通勤与打卡，工作日按 `hours` 与 `place` 上班；
班次是固定的世界事实，目标不能改变班次，当班时间里不安排离开工作地点，只有写明的休息时段可以。
模板的逐字原文只在代码里，与系统层一样。

## 进度、待办与记忆

进度层写此刻还没了结的事：占槽位的本人活动（进行中或待收尾）、上次唤醒之后新到的结果与消息、这段停留或路程里做完的搜索与个人助手咨询及其结构化结果，
以及今天被拒绝的请求。内容短语统一使用实际已消费与总时长，跨容器恢复读取共享进度。
被拒的请求汇总在 `rejected_today`，每行是 `written`、`why`、`times`、`last`、`accepted_as`；`why` 逐字取那次拒绝的原因，至多 60 字。
待办层写跨唤醒保留的事：暂停的活动、人物记下的个人事务、在途订单和今日计划；商品事务只按真实收到的数量累计。已经了结的事实、
自己写下的总结与回复正文都在记忆层「今天」里。

环境对一条开始请求先后写两条结果：受理时写第一条；活动终结时（自然做完、被人物结束、运行截止时截断，或失败）写第二条，`action_id` 仍是开始它的那条动作。
进度层对一条请求只显示最新的一条，所以活动做完之后人物读到的是第二条；凡是要让人物在活动做完后知道的事，都写在第二条里。
地点系列换集和内容 app 沿 `approved_queue` 顺播都不写中间结果；暂停不产生第二条结果；控制请求和被拒的请求只有一条结果。名称被规整后受理的 `resolved` 和受理时的 `notes` 只写在第一条上。

| 活动 | 第一条结果的明细 | 第二条结果的明细 |
| --- | --- | --- |
| 用内容 app、在地点做事 | `planned`、`content`（开始的那一条内容） | `contents`，行多于三行时另有 `contents_omitted` |
| 购买 | `planned`、`purchases`（报价，行里有 `channel`） | `purchases`（已付或取消，行里有 `channel`） |
| 搜索 | `planned` | `search` |
| 个人助手 | `planned` | `assistant` |
| 出行 | `planned` | `arrival` |
| 睡眠 | `planned` | 空 |

进度层每条记录的结果明细 `result.details` 是闭合对象，键恰为 `purchases`、`planned`、`content`、`contents`、`contents_omitted`、`search`、`assistant`、`arrival`、`recall`、`reason`、`next_step`、`fix`、`items`、`outcome`、`resolved`、`notes`、`errands`，全部可选，没列出的键一律不合格。
购买的每行含 `product`、`quantity`、`channel`、`destination`、`expected_at`，以及 `price` 或 `paid` 之一。到店与外卖同时显示实际商铺的名称 `store` 和评分 `rating`（快递与即时电子商品不带 `store` 与 `rating`）；在途只显示下单预计时刻。
`contents` 至多列三行，多出的行数写在 `contents_omitted`「还有 N 条没列」里。
`content`、`contents` 的形状，`contents` 取哪几行、`contents_omitted` 何时写，见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」；`channel` 见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」。

搜索的第二条结果 `details.search` 区分做完与未完成两种形态；进度层里带第二条结果的搜索只有做完的（进行中的搜索带的是第一条结果，不写 `search`），人物读到的是做完态 `search_details(snapshot, inputs)` 的形状，键依次为 `app`、`scope`、`goods_rows`、`place_rows`、`summary` 和可选的 `omitted`：

| 键 | 取值 |
| --- | --- |
| `app` | `prefer` 命中并锁定的下单 app 完整名称，或未锁定 `prefer` 时经 `app_use` 归属的下单 app 完整名称；无归属时为 `null` |
| `scope` | 「只列经这个 app 能买的」或「列出全部途径」；未锁定下单 app 时为「列出全部途径」 |
| `goods_rows` | 经 `Fact Guard` 二次白名单核验并按搜索结束时刻实时世界状态生成的商品报价行（至多 20 项），有胃口短语的行多一个 `palate` 键 |
| `place_rows` | 经 `Fact Guard` 核验并按搜索结束时刻生成的同城及直达异地枢纽地点行（含 `name`、`kind`、`open_now`、`today_hours`、`rating`、`units`、`travel_options`） |
| `summary` | 搜索子会话提交的自然语言检索说明（不含自创价格、评分或时长） |
| `omitted` | 「还有 N 件没列」，N 是正整数；未超出列表上限时省略这个键 |

`goods_rows` 的字段如下。

| 键 | 取值 |
| --- | --- |
| `product` | 商品的完整名称，可以照抄进购买的 `target` |
| `summary` | 可选；目录商品声明 `summary` 时原样透传（1 至 200 字），未声明时省略该键 |
| `palate` | 胃口短语，按机器行的胃口结论写：`fatigued`「刚吃过有点腻」，`store_fatigued`「这家店最近吃得多」，`familiar`「常吃顺口」，`untried`「尚未尝过」；这一行是饮料时把「吃」换成「喝」（「刚喝过有点腻」「这家店最近喝得多」「常喝顺口」，「尚未尝过」不变）；结论为 null 时不写这个键，所以只有食品、零食、饮料与食材包的行可能有它。结论怎样定见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」；个人助手的商品卡片是同一个字段 |
| `craving` | 执念短语，与 `palate` 互斥：非饮食非食材包商品在完结时刻达到惦记线或心痒线时写「心里惦记」或「心痒难耐」，未达线时不写这个键；个人助手的商品卡片是同一个字段 |
| `route` | 「到店」「外卖」「快递」「即时到账」，没有途径的行可以为 `null`（由 `state/world/kinds.py` 的 `ROUTE_NAMES` 统一定义，供 `prompt_schemas.py` `_SEARCH_ROW` 与 `search_projection.py` 共用）；「到店」与购买结果 `channel` 里的「到店」是同一个词 |
| `store` | 地点的显示名，分店带全角括号；没有店的行（快递与即时电子商品）为 `null` |
| `rating` | 有实际卖出商铺时，显示该分店的评分 |
| `apps` | app 的完整名称组成的数组，次序同机器形式的 `app_ids` |
| `price` | 金额短语，例如「22 元」 |
| `delivery_fee` | 金额短语，例如「5 元」「0 元」，或 `null` |
| `expected_at` | 带时区的 ISO 8601 时刻，与购买明细的 `expected_at` 同一写法，快递行是到驿站的时刻；或 `null` |
| `now` | 「可以下单」或「不可下单」 |
| `reason` | 「不可下单」时是下面固定文字之一，「可以下单」时为 `null` |

原地停留时不可下单的原因包括售卖窗口原因（「`M月D日 HH:MM 开售`」「`已截止售卖`」）与下面六句之一，花括号处填显示名：「这家店此刻已打烊」「你所在的{地点显示名}就卖这件商品，此刻购买只在所在地点到店完成，不从这家店送」「这家店没有上任何 app，要到店里买」「此刻没有营业的店卖这件商品」「上了这个 app、卖这件商品的店此刻都没有营业」「这个 app 里没有」；出行在途经个人助手检索目的地城市实体门店商品时，另有两句在途原因：「当前在途，抵达目的地后可到店或外卖下单」「当前在途需抵达后下单，且目的地门店此刻未营业」。`search_world` 与 `LLM Search Session` 筛选店铺商品行时只列人物当前所在城市（`store.city_id == current_city`）的门店；`instant: true` 的线上商品显示「即时到账」行（`prompt_schemas.py` `_SEARCH_ROW` 的 `route` 枚举含 `"即时到账"`），`store` 为 `null`、运费写「0 元」。
未完成的搜索形态（被 `conclude_activity` 提前取消或运行截止被截断）恰两个键：`app`，和 `state`「没有查完」，只在事件与导出里出现。进行中的第一条结果不写 `search`。
搜索子会话怎样筛选候选与计算实时投影见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」，机器形式见[状态与序列化](09-io-formats.md)「世界、人物与活动」。
结果作为带入记录留到这段停留结束；人物出发后这条记录离开进度层，记忆层「今天」仅保留搜索摘要一行，完整确定性结果进条目全文的「当时查到」，当天可用 `search_memory` 查「今天」。

个人助手的第二条结果 `details.assistant`（由 `observation/layers/assistant_projection.py` 的 `assistant_details` 构造）同样区分做完与未完成两种形态：
- **做完态（`_ASSISTANT_ANSWERED`）**：封闭对象，键依次为 `app`（个人助手应用完整显示名）、`thread_turn`（当前会话轮次号，`>= 1`）、`new_chat`（布尔值，是否开启新会话）、`reply`（个人助手自然语言解答正文）、`goods_rows`（经 `Fact Guard` 核验并按完成当刻实时世界状态投影的商品报价卡片列表，至多 10 项，字段同 `_SEARCH_ROW`）与 `place_rows`（经 `Fact Guard` 核验并按完成当刻投影的地点卡片列表，至多 10 项，字段同 `_PLACE_ROW`）；纯对话咨询不涉及具体商品或地点推荐时两个卡片列表均为空数组 `[]`。
- **未完成态**：恰含 `app` 与 `state`「没有答完」两个键，只在提前取消或运行截止截断的事件与导出里出现；进行中的第一条结果不写 `assistant`。
做完的个人助手记录保留在本段停留或本段路程的进度层带入记录中，切换会话（出发开启路上会话或到达开启新停留会话）后移出进度层；记忆层「今天」保留短句摘要，完整提问、回复与核验卡片写入条目全文的「当时咨询」。

### 进度层的下界与带入的记录

第 k 次唤醒的观察里，已发布界 `P_k = max(C_{k-1}, B_D)`：`C_{k-1}` 是上一次唤醒提交的末事件序号（「今天条目」小节），没有上一次唤醒时取 0；
`B_D` 是今天的零点界，即今天本地 00:00 之前最后一个事件的序号（[模拟引擎](04-simulation-engine.md#simulation-engine-归日)「归日」）。
序号不超过 `P_k` 的事件，要么已经写进「今天」的某一条，要么属于前一天。记忆层在同一次观察里求出 `P_k` 交给进度层，进度层不自己求 `C_{k-1}`。

上一次唤醒由 `progress_layer._previous_decision` 从「今天条目」定义好的 `wakeup_commits`（本人的世界请求按 `(wakeup_id, local_date)` 归并并按组内最小事件序号排序）读取。它的时刻是这次唤醒第一条世界请求的发生时刻，
它的观察是这次唤醒的观察里序号最大的一条。存在上一次唤醒提交而读不到它的观察是完整性故障：写英文错误日志后以 `IntegrityError` 停止。
没有上一次唤醒时观察序号取 0，计划提醒不设时刻下界。

进度层的 `events` 只由下表四种记录组成，每种只按自己那一行取舍；其余环境事件种类不进进度层：

| 记录 | `type` | 出现条件 |
| --- | --- | --- |
| 记忆事实：送达与到站、收货品质或圆梦执念、错过售卖窗口、个人事务办成 | `delivery`（来自 `delivery_arrival`）、`receipt`（来自带品质或带非空 `craving` 结论的 `goods_received`）、`craving_expired`（来自 `craving_expired`）、`errand_completed` | 来源事件人物可见，序号大于 `P_k` |
| 非记忆世界记录：app 推送、回调提醒、余额减少、个人事务提醒 | `app_push`（只取真推送了的）、`callback_reminder`、`balance_decreased`、`errand_reminder`（来自 `errand_reminded`） | 来源事件人物可见，序号大于上一次唤醒的观察序号与 `B_D` 中较大的一个 |
| 派生的计划提醒 | `plan_reminder` | 今日计划里已经提醒过、提醒时刻晚于上一次唤醒的时刻（没有上一次唤醒时不设下界）且不晚于此刻的目标，各一条 |
| 开始请求的记录 | `tool_call` | `tool` 属于 `[*START_TOOLS, "search_world", "ask_assistant"]`，只取下文的带入记录 |

非记忆世界记录以上一次唤醒的观察为界，所以上一次唤醒提交里产生的提醒与余额减少不会丢，出现在下一次唤醒里；序号不晚于那次观察的，上一次唤醒已经看到过。
计划提醒以时刻为界：在同一刻重算观察（如搜索或个人助手完成后恢复唤醒）时不再重复看到上一次观察已经看到的提醒；同一次唤醒内部通过 `AgentSandbox` 本地消息直接推进各零耗时回合，不重新从库里构造完整观察。

带入的记录不看任何下界，活动跨过零点、跨过一段停留或一段路都照样在。带入记录分为三类：

| 带入类别 | 包含范围与条件 | 说明 |
| --- | --- | --- |
| 占槽位的本人活动 | 进行中或待收尾的活动各一条，不分种类 | 睡眠、出行、购买、搜索、个人助手、在地点做事与用内容 app 都算 |
| 本段停留内做完的本人搜索 | `ActivityKind.SEARCH` 且状态为 `completed`、结束不早于本段停留开始、终态结果的序号大于本段的 `session_lower`（来自 [session_bounds.py](../../src/worldmock/recording_engine/projections/activities/session_bounds.py)） | 人物出发前必先结束进行中搜索，出发后该记录离开进度层；提前取消或被截断的搜索不在其中 |
| 本段停留或路程内做完的本人个人助手咨询 | `ActivityKind.ASSISTANT` 且状态为 `completed`、终态结果的序号大于当前停留或当前路程的 `session_lower`（来自 [session_bounds.py](../../src/worldmock/recording_engine/projections/activities/session_bounds.py)） | 切换会话（出发进入路上会话或到达进入新停留会话）后离开进度层；提前取消或被截断的个人助手活动不在其中 |

记录是开始请求的原文与它最新的一条结果：请求按活动的 `origin_request_event_id`、第一条结果按活动的 `accepted_event_id` 按事件身份读出；
活动已结束时结果是终态结果，即开始动作在第一条结果之后的那条 `action_result`，它与活动终结在同一次提交里、发生时刻就是结束时刻，所以从结束那一秒读起。
已结束的活动读不到终态结果是完整性故障：写英文错误日志 `Ended activity <activity_id> has no terminal result`，
以 `IntegrityError("Ended activity has no terminal result")` 停止。记录的键依次为 `occurred_at`（请求时刻）、`type`（`tool_call`）、`tool`、`arguments`、`result`，
`result` 与 `AgentSandbox` 回传动作结果使用的是同一个公开投影（凭食材包状态的开始结果与完成结果带食材包句），记录不带 `self_note`。
暂停着的活动不占槽位，不带入，从暂停那一刻起离开进度层、只列在待办层；恢复后重新占槽位，重新带入。

一段停留或一段路各有一个由 [session_bounds.py](../../src/worldmock/recording_engine/projections/activities/session_bounds.py) 提取的事件序号下界 `session_lower`：出发那次提交整体归出发前的停留，到达那次推进整体归路上那一段，用来判定本段停留里做完的搜索以及本段停留或路程里做完的个人助手咨询。

到店拿到和外卖送到时，每份商品产生一条 `receipt`，带发生时刻、商铺名称 `store`、商品名称 `product` 和这一份的 `quality`；这一份有胃口结论时另带 `palate`，有非空执念结论时另带 `craving`（`on_mind` 写「惦记多日，总算到手了」，`itching` 写「心心念念好久，总算拿下了」），两项互斥，没有结论时不写对应键。即时电子票与驿站快递没有 `quality`，但当其 `goods_received` 带非空 `craving` 结论时，同样生成一条无品质 `receipt` 记录（含 `product` 与 `craving`，渲染为「收到〈商品名〉：〈执念半句〉」）；没有结论的普通无品质商品不生成 `receipt`。错过 `sale_window.ends` 产生一条 `craving_expired` 记录（`product` 与 `message`「错过了〈商品名〉的购买窗口，心里有些遗憾」）。同款多份分别列出。外卖的 `delivery` 消息只在一趟配送的首条记录说明天气多用多久、比下单预计晚多久。快递仍显示到站或取件。

控制请求（`report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan`）、被拒的请求与已经收尾的活动的开始请求不在进度层：
它们的请求与结果都在上一次或更早的唤醒提交里，序号不超过 `P_k`，事实与自述在「今天」的条目里。进度层的记录都不带 `self_note`，
回复正文只在「今天」的「正文：」里。被拒的原因只在 `rejected_today`（按 `tuple(event.caused_by)` 去重同一批次请求），它的取法、形状与上限不变，零点界与 `B_D` 是同一个函数求出的。

排列：按发生时刻（开始请求的记录取请求时刻，所以带入的记录排在前面），同一时刻推导记录在前，再按目标次序与最小来源序号。
层的键依次为 `layer`、`session_started_at`、`events`、`rejected_today`；`session_started_at` 是这段停留或路程的开始时刻。

进度层 `events` 的来源事件与「今天」各条目的来源事件按序号原则上不相交，仅在以下记录上存在重叠：

| 重叠来源 | 重叠范围 | 说明 |
| --- | --- | --- |
| 占槽位活动的带入记录 | 与条目里关于这项活动的开始行及已结束但未收尾的结束行 | 开始行只共用名称与开始时刻；购买在待收尾期间另有购买行，与带入记录终态结果出自同一事实 |
| 做完的搜索或个人助手咨询的带入记录 | 与条目里的搜索摘要行或个人助手咨询摘要行 | 结构化完整答案与核验卡片只在带入记录及条目全文的「当时查到」或「当时咨询」里 |

由此，进度层里序号不超过 `P_k` 的来源事件，只能是带入记录的来源，或上一次唤醒提交里产生的非记忆世界记录（序号落在上一次唤醒的观察序号与
`C_{k-1}` 之间）；非记忆世界记录不产生任何条目的行或项，所以两层仍按来源不相交。`rejected_today` 是当日拒绝的汇总，不在这一条之内。

### 待办层

待办层的键依次为 `layer`、`paused_activities`、`errands`、`orders`、`day_plan`。`orders` 列本人的在途订单：已付款、状态为 `pending`、`arrived` 或
`ready_for_pickup` 的商品履约记录（定义见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」），与零点计划的「在途订单」由同一个函数选出，
按预计到达与订单身份升序。同商品、同购买时刻、同状态、同目的地、同预计到达的记录合成一行，份数是条数（一份商品一条记录）；
每行写订单标签、状态、送到的地点与预计到达。至多列 6 行：多出时只列前 6 行，末尾再加一行合成行「另有 N 笔在途」，N 是没列出的行数；
恰好 6 行时没有合成行。订单在付款完成那一刻进入 `orders`（外卖、快递），外卖收货、快递被领取时离开；外卖睡中送达时 `status` 由 `pending` 变成 `arrived`（醒来收货即离开），快递到站时同一行的 `status`
由 `pending` 变成 `ready_for_pickup`。未付款的报价不在其中，它由进度层带入的购买记录表达。
行的机器形状见[状态与序列化](09-io-formats.md)「提示层的机器形状」。

### 记忆层的形状与上限

记忆层顶层按顺序包含五个必填键：`layer`（常量「记忆层」）、`可查`、`既往事实`、`近三天`、`今天`，在日内 Compaction 重建 `messages[1]` 时还可在末尾附带可选字段 `折叠摘要`。键序就是构建顺序，记忆层只由
[layout.py](../../src/worldmock/simulation_engine/observation/memory/layout.py) 的 `assemble_layer(earliest, prior_facts, recent, today)` 构建，渲染时不排序；
机器形状见[状态与序列化](09-io-formats.md)「提示层的机器形状」。「近三天」见下文「近三天」，「今天」的条目见下文「今天条目」。

「可查」是 `{"最早日期": "YYYY-MM-DD"}`，最早日期是运行开始时刻 `start_time` 的场景本地日期。它整次运行不变：同一天里、跨过零点、
恢复与重放分支里都相同，因为分支从同一环境加载运行配置并核对配置摘要。
「既往事实」是 `list(persona.initial_state.prior_facts)`（严格限 `t < start_time` 已经发生的客观过去式事实，未配置时为空列表 `[]`），紧随「可查」之后整次运行不变，随运行中真实行动记入「今天」与「近三天」自然闭环销账。

「今天」是当天已发布条目按唤醒提交次序的递推：当天第一次唤醒看到空列表；第 k 次唤醒看到第 `k-1` 次唤醒看到的列表，
末尾接上第 `k-1` 次唤醒提交产生的条目（若某次搜索恢复与挂起落在同一本地日，则按 `(wakeup_id, local_date)` 归并更新同一条条目）。「今天」只在提交阶段追加或同日归并。递推只读当天已发布的条目和这次观察的「可查」「既往事实」与「近三天」，是它们的纯函数；
进程内缓存只是加速，换了存储对象（恢复、重放分支）、观察的本地日期变了、「可查」「既往事实」与「近三天」的渲染文本变了或已发布的条目比缓存记住的少时，
从当天第一条重新递推。所以恢复和重放从当天第一次唤醒起按同样的次序重算，得到的「今天」与原运行在同一次唤醒看到的逐字节相同。
观察里的「今天」各项是递推状态的深拷贝；零点收尾条目不是任何唤醒的条目，从不进「今天」。
在单次唤醒的 `AgentLoop` 内部发生零耗时控制动作时，`AgentSandbox` 通过 `layer_changes` 中的 `记忆层`（含 `今天_append` / `今天_tail`）增量回传当轮视角；只有当该分支通过 `BarrierMerger.commit_barrier` 原子落盘后，对应提交才成为已发布条目进入后续唤醒。

已彻底废除旧版 `14,000`/`12,000` 字记忆硬回填机制（删除 `MEMORY_BACKSTOP_CHARS`、`MEMORY_LAYER_CHARS`、`require_budget`、`_backstop`、`_blank`、`_merge_hours` 及 `记忆层.今天` 中的按小时合成计数行）：单日长序列记忆与上下文预算改由**日内 Compaction**（`compact_trigger_tokens` 水位触发）与**跨日重置**（跨午夜零点置空 `day_session`）管理，不再于 `layout.py` 强制截断或改写已提交「今天」条目。各部分生成上限保持独立约束：「可查」恒为 21 字，「近三天」每格回顾至多 1000 字、每类至多三格，「今天」每条核验加自述至多 120 字。

当**日内 Compaction** 执行并重建 `messages[1]` 时，记忆层保持静态 `"可查"`、`"既往事实"` 与 `"近三天"` 原位不变（`prompt_capacity.py::_rebuild_user_layers` 深拷贝保留 `"既往事实"` 紧随 `"可查"` 之后、`"近三天"` 之前），更新 `"今天"` 为当日最新权威条目，并依据 `AgentWakeupInput.settled_day_events` 与被折叠的 `记忆层.今天` 条目确定性生成可选结构化 `"折叠摘要"`（写入 `MEMORY_LAYER_SCHEMA` 可选字段 `"折叠摘要"`）：
- `folded_through_seq: int`：本次已折叠覆盖的最大已提交 `event_seq`；
- `folded_until_clock: str`：已折叠区间最晚事件本地时刻（`HH:MM`）；
- `completed_activities: list[str]`：当日已结束主/副活动摘要列表（按发生时刻升序）；
- `places_visited: list[str]`：当日已抵达地点显示名去重列表（按访问先后）；
- `purchases: list[str]`：当日已完成购买商品与渠道摘要列表；
- `body_and_balance_notes: list[str]`：当日关键消费、收货与体感状态变化摘要（附带环境层当前 `当前可用余额：<balance>`）；
- `open_commitments: list[str]`：当前尚未了结的目标、待办与在途订单摘要。

记忆层不参与容量浓缩，容量浓缩从不替它削减字数。记忆层以观察键 `memory_layer` 整层存为一个观察分件，相同内容只存一次，
见[记录引擎](05-recording-engine.md)「事件与来源」；它随每次唤醒变化，所以几乎每次唤醒的观察都登记一个新的分件。

### 今天条目

一次唤醒提交对应一组按 `wakeup_id` 标识且落在同一本地日 `local_date` 内的世界请求提交记录（`WakeupCommit(wakeup_id, occurred_at, commit)`，组按最小事件序号排序）；任何经 `BarrierMerger` 原子落盘的唤醒提交一般产生或归并进一条所属日期的今天条目（`TodayEntry | None`），包括只提交了 `report_status`、`revise_day_plan` 或被拒请求的唤醒；只读工具（`recall_task_summary`、`search_memory`、`lookup_targets`）与尚未提交的世界分支（或被跨人物冲突整分支回滚的唤醒）不形成今天条目。此外，**静默 `continue_activity` 过滤**：当一次唤醒提交窗口内全部已受理请求仅为 `continue_activity`（无 `START_TOOLS`、`SEARCH_TOOL`、`ASSISTANT_TOOL`、`CONTROL_TOOLS`、被拒请求及 `revise_day_plan`）、窗口内 `_settled_drafts(scope)` 为空，且 `reason is None` 与 `self_note is None` 时，`build_entry` 返回 `None`（并缓存 `entries[(wakeup_id, day)] = None`），`_wakeup_entries` 跳过 `None` 并照常推进窗口下界 `lower` 与 `PublishedToday.published`；若 `continue_activity` 携带非空 `reason`（无其他核验或 `self_note`），则在 `SELF_RANKS["continue"] = 2` 产出一项「续行：」自述（按 `result.data["data"]["activity_ids"][0]` 推导主活动类别并纳入 `involved` 集合），混有已结算事实时正常归并写入。
具体归并遵循两项时间边界规则：

| 场景 | 归并规则 | 条目范围与窗口 |
| --- | --- | --- |
| 常规单次唤醒或同日搜索/个人助手恢复 | 同一 `wakeup_id` 在同一本地日 `D` 内的控制请求、搜索或个人助手挂起前段提交 `C_suspend` 与完成后的恢复提交 `C_resume` 按 `(wakeup_id, local_date)` 归并 | 时刻沿用首次 `action_requested` 时刻，提交上界 `commit` 延伸至 `C_resume`，按序聚合全部已结算事实、受理行、被拒行、`self_note`、`当时查到` 与 `当时咨询` |
| 跨午夜搜索/个人助手恢复 | 前段挂起提交发生在本地日 `D`（如 `23:57`），搜索或个人助手完成并恢复唤醒发生在次日 `D+1`（如 `00:02`） | 按 `(wakeup_id, local_date)` 自然拆为两日条目：日 `D` 仅留日 `D` 窗内的控制动作与发起 `search_world` 或 `ask_assistant` 并在 `24:00` 接零点收尾条目；日 `D+1` 条目承载回答与恢复后决策事实 |

一次取数只算提交界不超过截止序号的唤醒记录：构建观察时截止序号是存储里最后一个事件的序号，只读检索时是冻结观察的事件序号。
条目只读已提交事件与冻结输入，不读世界状态，代码在 [entries.py](../../src/worldmock/simulation_engine/observation/memory/entries.py)。

模型看到的条目恰为 `{"时刻":"HH:MM","类别":"饮食","核验":[…],"自述":[…]}`：键依次是时刻、类别、核验、自述，核验或自述为空列表时这个键省略，
每条至少有其一。「时刻」是这次唤醒（同一 `wakeup_id` 同日归并后）第一条世界请求发生时刻的场景本地 `HH:MM`。主请求是开始组里的
`start_main_activity` 那一条，否则是这次唤醒提交的第一条世界请求；主类别是主请求的类别。条目的「类别」串以主类别打头，其余是全部核验行（按行序）、
再全部自述项（按项序，含不渲染的 `routine` 记忆）的类别，按首次出现的次序以「、」相连；类别的取法见下文「记忆的类别」。

记号与界：
- 第 j 次唤醒提交的提交末序号 `C_j` 是这次提交窗口对应的 `WakeupCommit.commit`（即该次提交批的末事件序号）；同日两段式搜索恢复归并后 `C_j` 延伸至 `C_resume`。`C_j` 一经确定不再在已逝时刻上回退。
- D 日的零点界 `B_D` 是 D 日本地零点之前最后一个事件的序号，只经[模拟引擎](04-simulation-engine.md#simulation-engine-归日)「归日」的 `day_bound` 求出；
  一次提交不跨零点，所以零点界不分开一次提交。
- 第 k 条今天条目的事件窗口是序号落在 `(max(C_{k-1}, B_D), C_k]` 的本人事件（`C_0 = 0`）：它包括上一次提交之后时钟推进里结算的自然结束、送达、搜索结算和付款，
  也包括本条归并周期内本人的请求与提交。
- 一次观察的已发布界 `P = max(C_last, B_today)`：`C_last` 是这次观察之前最后一次唤醒提交的 `C`（没有时为 0）。序号不超过 `P` 的事件要么已经写进今天的某条条目，
  要么属于前一天；`P` 由「今天」的取数函数一并给出，进度层怎样用它见「进度层的下界与带入的记录」。
- D 日的零点收尾条目的窗口是 `(max(C_last(D), B_D), B_{D+1}]`，`C_last(D)` 是 D 日最后一次唤醒提交的 `C`（没有提交时取 `B_D`）。于是每个序号大于 `B_D`、
  不超过 `B_{D+1}` 的事实恰好落进 D 日的一条条目：某次唤醒条目，或零点收尾条目。

已结算事实：只读窗口里本人的事件，按下表产生核验行；模型证据、观察、`app_push`、`callback_reminder`、`balance_decreased`、`errand_reminded`、
`errand_progressed`、快递取件的 `goods_received`、`callback_effect`、可见性为 system 的环境事件等都不产生已结算事实的行。

| 类 | 来源 | 产生 |
| --- | --- | --- |
| 活动结束 | 本人活动的结束事件（带终态快照的最早事件）落在窗口里 | 搜索活动以 `completed` 结束时由 `_search_line` 生成一行搜索行；个人助手活动以 `completed` 结束时由 `_assistant_line` 生成一行个人助手行；购买活动在同一窗口里有它那条开始请求的购买行时不产生行；其余一行结束行 |
| 购买 | `action_result` 的 `status` 是 `completed`，它属于本人一条开始请求（工具在 `START_TOOLS`），这条结果里这条动作自己下的订单（`placed_orders`，不含它在驿站领取后的快照）至少有一张已付款 | 每个这样的结果一行购买行，只写已付款的订单 |
| 收货品质与执念 | 带 `quality` 或带非空 `craving` 结论的本人 `goods_received` | 每一份按来源事件各写一行（无品质带执念结论写「收到〈商品名〉：〈执念半句〉」） |
| 错过售卖窗口 | 人物可见的 `craving_expired` 环境事件 | 一行「错过了〈商品名〉的购买窗口，心里有些遗憾」 |
| 送达 | 人物可见的 `delivery_arrival` 环境事件 | 本人订单里已送达（`delivered` 或睡中暂存的 `arrived`）的写一行送达行，到驿站待取（`ready_for_pickup`）的写一行待取行，送达行在前；别的状态是完整性故障 `Delivery arrival order status is not delivered, arrived, or ready_for_pickup` |
| 办成 | 人物可见的 `errand_completed` 环境事件 | 一行办成行 |

活动的事实取本人 `action_result` 携带的活动快照（去掉标题字段后按活动状态读出），用序号不超过窗口上界的最后一份；活动终结时环境一定给原请求写一条带完整快照的结果，
它与结束事件在同一次提交，所以读到的是终态快照，读不到终态是完整性故障 `Ended activity has no terminal snapshot`。条目涉及的活动在窗口上界以内没有快照是
`Activity has no snapshot within the entry window`，活动的开始请求没有结果是 `Activity has no start result`。

本次唤醒自己的行：记这次唤醒（归并后）落入窗口 `D` 的世界请求按登记次序为 `R_1…R_n`，各自的第一条结果为 `F_i`。`F_i` 是 `accepted`、`in_progress` 或 `completed` 时受理，`rejected` 时被拒；中止或冲突回滚的沙盒分支从不提交到事件存储：
- 受理时：持续开始请求、`search_world` 与 `ask_assistant` 写一行开始行，活动身份取 `F_i` 的 `activity_id`，为空是 `Accepted start has no started activity`；`pause_activity` 每项一行暂停行加每项的总结；
  `report_status` 每项一项进展，不另写行，恢复暂停的活动也不另写行；`conclude_activity` 每项的总结、记住和看法，不另写行，被结束活动的结束行由活动结束一类产生；
  `revise_day_plan` 一行改计划行。三个控制请求另有个人事务变更行：窗口里由这条请求引起的 `errand_registered`、`errand_updated`、`errand_cancelled`，
  按事件序号每个事件一行。控制请求第 i 项连到结果 `data.data.activity_ids` 的第 i 个活动，项数与身份数不等是 `Control result activities disagree with its items`。
- 被拒时：一行被拒行，原因不写，只在进度层 `rejected_today`。
- 两种情况都有正文：首条写有 `self_note` 的请求或归并段中各次回复携带的 `self_note` 按先后生成正文项。

行序：先是已结算事实，按来源事件序号升序，同一事件的几行里结束行按活动的（开始时刻，活动身份）升序、送达行在待取行之前；然后依次是暂停行（按项的次序）、
开始行、被拒行、个人事务变更行（按事件序号）、改计划行。兜底行只在一行核验也没有、可渲染的自述也一项没有时出现，是唯一的一行（只在受理的 `report_status`
或 `conclude_activity` 各项总结都是空白时，经校验的请求不会走到这里）。零点收尾条目是已结算事实，后接跨过零点行（按活动的（开始时刻，活动身份）升序）。

短名与标注：一项活动的短名是它冻结的 `name`（开始时由引擎命名，结束后不改名）去掉第一个「（M月D日 HH:MM 起）」后缀，再去掉开头的一个「进行」，
例如「进行处理消息与收尾（10月12日 08:34 起）」→「处理消息与收尾」；不读观察里带「（第二次）」的可见名称；冻结名称为空是 `Activity has no frozen name`。
条目里点名的活动是结束行、暂停行、开始行、跨过零点行、兜底行和总结、进展各项所指的活动（搜索完成行、个人助手完成行与购买行不点名活动）。一项点名活动的标注是它的短名；
同一条目里另有一项点名活动的短名与它相同时，两项都用冻结的 `name` 原样作标注。标注在条目内固定，条目的各行和各项都用它。

时刻与数字的紧凑写法只在 [readable.py](../../src/worldmock/foundation/time/readable.py) 定义：条目里的时刻相对条目的日期写，与它同一本地日期写「HH:MM」，
前一天写「昨HH:MM」，其余日期（更早，或预计送达在它之后）写「M月D日HH:MM」，月、日不补零、中间没有空格，所以一条条目的文字整天不变；
金额写成至多两位小数、去掉末尾零的元数，紧接「元」（「18.3元」「17元」）；份数同样紧接「份」（「1份」「0.5份」）；句首加时刻时写时刻、一个空格，再接句子。

核验短句的写法逐字固定（〈起〉〈止〉是活动快照的开始与结束时刻按上面的写法）：

| 行 | 写法 | 例 |
| --- | --- | --- |
| 结束行 | 〈标注〉+ 空格 + 〈起〉–〈止〉+〈暂停段〉+〈终局段〉+〈标题段〉+〈食材段〉+〈胃口段〉 | 「处理消息与收尾 08:34–08:54」「睡觉 昨22:08–07:48」「处理消息与收尾 11:54–12:13，提前结束」 |
| 〈暂停段〉 | 这项活动已恢复的各段暂停写「（暂停 a–b、c–d）」，「暂停」后一个空格，各段用「、」分开；没有时为空 | 「…（暂停 09:10–09:20）」 |
| 〈终局段〉 | 按终局说法：「到达」「按计划结束」「结束使用」为空；「提前结束」写「，提前结束」；「失败」写「，失败」；睡过头写「，多睡N分钟」，N 是多睡的秒数整除 60 | 「睡觉 昨23:00–07:42，多睡12分钟」 |
| 出行到达 | 出行活动已完成时，结束行的〈标注〉里第一个「前往」改成「到」 | 「驾车到练秋湖研发中心 08:03–08:33」 |
| 购买行 | 〈时刻前缀〉+「买」+〈商品段〉+「，」+〈共〉+〈金额〉+〈送达段〉 | 「买美式咖啡1份，18.3元，预计08:50送到练秋湖研发中心」「买公仔点心面（海鲜味）、高钙牛奶 10盒各1份，共21.76元，预计09:10送到练秋湖研发中心」 |
| 〈商品段〉 | 一张订单：「〈商品名〉〈份数〉」；两张以上且份数都是 1：各商品名用「、」相连后接「各1份」；其余：「〈商品名〉〈份数〉」各段用「、」相连。订单按结果里的次序 | 「柠檬茶1份」「牛肉面1份、薯片2份」 |
| 〈共〉〈金额〉 | 两张以上订单时写「共」；金额是各订单总价之和 | 「共21.76元」 |
| 〈送达段〉 | 有外卖或快递订单时：「，预计」+ 这些订单的预计送达按条目时刻写法写出后去重、按时刻升序以「、」相连 +「送到」+ 它们的目的地按订单次序首次出现去重以「、」相连；目的地是住处写「家」，否则写地点的显示名。全部到店或即时到账时为空 | 「，预计08:25送到家」 |
| 〈时刻前缀〉 | 第一张订单的付款时刻写出后与条目「时刻」不同时，写那个时刻加一个空格；相同时为空 | 「08:36 买…」 |
| 收货品质行 | 〈时刻前缀〉+ 实际卖出商铺、商品和这份的品质 +〈胃口段〉 | 「掌柜的店 · 信阳山笋炒腊肉：这份品质中」「程家小吃城 · 牛肉汤（中）微辣+烧饼2个套餐：这份品质好，连着吃有些腻了」 |
| 〈胃口段〉 | 胃口结论为 `fatigued` 写「，连着吃有些腻了」，`store_fatigued` 写「，这家店连着吃有些腻了」，`familiar` 写「，还是吃惯的老味道」，没有结论为空；这一份是饮料时把「吃」换成「喝」 | 「…：这份品质好，还是吃惯的老味道」「…：这份品质中，连着喝有些腻了」 |
| 送达行 | 〈时刻前缀〉+「送达」+ 本人已送达订单的商品名按事件里的次序去重以「、」相连；有延误时按该趟到达事实说明一次 | 「送达美式咖啡」「送达公仔点心面（海鲜味）、高钙牛奶 10盒」 |
| 待取行 | 〈时刻前缀〉+ 本人待取订单的商品名（同上）+「已到取货点待取」 | 「平台笔记本已到取货点待取」 |
| 送达、待取的〈时刻前缀〉 | 事件的发生时刻写出后与条目「时刻」不同时写它加一个空格 | 「08:50 送达美式咖啡」 |
| 办成行 | 「办成「〈事务名〉」」 | 「办成「备好饮料」」 |
| 搜索行（`_search_line`） | 「搜索〈query 或 app〉：查到 N 项商品、M 个地点」 | 「搜索美团外卖：查到 12 项商品、0 个地点」 |
| 个人助手行（`_assistant_line`） | 〈时刻前缀〉+「咨询〈app 名〉〈问题摘要〉：已获答」（`prompt_summary` 折叠连续空白、替换半角 `\|` 为全角 `｜`，超 24 码点截断加 `…`；完成时刻写出后与条目「时刻」不同时加时刻前缀） | 「咨询Claude今天晚饭吃什么清淡点：已获答」 |
| 暂停行 | 「暂停〈标注〉」 | 「暂停微信读书」 |
| 开始行 | 「开始」+ 各条开始请求开始的活动的标注，`start_main_activity` 那条在前，以「、」相连 | 「开始微信」「开始处理消息与收尾、购买美式咖啡」「开始搜索美式咖啡」「开始咨询Claude」 |
| 被拒行 | 「被拒：」+ 各条请求的〈动作对象〉，`start_main_activity` 那条在前，以「、」相连 | 「被拒：搜索盖浇饭」「被拒：咨询ChatGPT」 |
| 〈动作对象〉 | 主工具出行：「前往」+ 目的地；主工具做事：「开始」+ 单元名；主工具睡觉：「睡觉」；副工具购买：「购买」+ 各项名称以「、」相连；`search_world`：「搜索」+ 检索意图 `query`；`ask_assistant`：「咨询」+ 所写 `app` 原文；副工具用 app：「开始」+ app 名；`report_status`：「播报」+ 各项所写活动名的短名以「、」相连；`pause_activity`：「暂停」+ 同上；`conclude_activity`：「收尾」+ 同上；`revise_day_plan`：「改今日计划」。所写名称照请求原文，短名的去法作用在原文上 | 「被拒：前往公司」「被拒：开始测试休息、购买牛肉面」「被拒：改今日计划」 |
| 个人事务变更行 | 新增写「新增个人事务「〈事务名〉」」，更新写「更新个人事务「〈事务名〉」」，取消写「取消个人事务「〈事务名〉」」 | 「新增个人事务「备好饮料」」 |
| 改计划行 | 「改了今日计划」 | — |
| 跨过零点行 | 〈起〉+ 空格 +「开始」+〈标注〉+「，跨过零点」，只在零点收尾条目里 | 「23:30 开始睡觉，跨过零点」「20:15 开始微信读书，跨过零点」 |
| 兜底行 | `report_status`：「播报」+ 各项活动的标注以「、」相连；`conclude_activity`：「收尾」+ 同上 | 「播报微信」「收尾早上洗漱」 |

只有用内容 app 与在地点做事的结束行有标题段，标题取活动快照里放完或做完的各条内容在冻结目录里的标题，按先后，不去重：

| 活动 | 短句的标题段 | 完整行的标题段 |
| --- | --- | --- |
| 在地点做的事 | 标题恰好一个且等于这项活动的短名时去掉；剩下的标题不多于 3 条时逐条写「《标题》」，多于 3 条时写前 3 条后接「等N条」，N 是剩下的标题总数；没有标题时为空 | 剩下的标题全部逐条写「《标题》」，不截 |
| 用内容 app | 有放完的标题时写第一个「《标题》」，多于一条时后接「等N条」，N 是放完的条数；没有时为空，没放完的那条不写 | 放完的标题全部逐条写，这项活动确有推进而没放完的内容再接「（《标题》未完）」 |

标题段不为空时在它前面加「，」接在〈终局段〉之后，例如「抖音 12:28–12:58，《豆角焖面｜面条铺在菜上焖熟》等15条」。
〈食材段〉只在这项活动存着所用的食材包（活动的 `kit` 不为空）时出现，写「，」加所用食材包的短式，短式与另两种写法只在[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」的
三种写法表里定义，例如「做饭 11:30–12:40，《备菜做饭》《吃饭》《洗碗收拾厨房》，用10月10日收到的板栗烧鸡配清炒娃娃菜一人份食材包」；条目的完整行与去标题行也用短式。
每行有三种文字：短句进渲染形状，完整行进全文，去标题行给核验兜底用。结束行的完整行把短句的标题段换成完整行的标题段，去标题行没有标题段（连同它前面的「，」）；
其余各行三种文字相同。

〈胃口段〉在收货品质行里读这一份 `goods_received` 的 `palate`；在结束行里读这项活动每次做完供餐的事那条 `activity_progress` 完成效果证据里的 `palate`，按做完的先后，相同的半句只写一次，接在〈食材段〉之后，例如「做饭 18:00–19:00，用1月5日收到的红烧肉食材包，连着吃有些腻了」。条目的短句、完整行与去标题行都带它；跨过零点结束的活动，半句跟着结束行记在结束那天。半句只读事件上的结论，不读口味表此刻的存量，所以条目一经落盘不再改变。快递取件与即时电子履约的收货没有收货品质行，它们的胃口结论只记在事件上，吃过的这一份照样进口味表、经环境层的清单让人物感到。

核验本身超过 120 字时的兜底，记各行短句为 `L_1…L_m`：各行之和不超过 120 字时照写；否则换成各行的去标题行，和不超过 120 字时照写；
否则记尾行 `T(N)` 为「另N项…」，取最大的 `1 ≤ p < m`，使前 p 行去标题行之和加 `T(m-p)` 的长度不超过 120，写这 p 行再接 `T(m-p)`；
没有这样的 p 时，`m = 1` 写第一行去标题行的前 119 字再接「…」，`m > 1` 写第一行去标题行的前 `(120 - len(T(m-1)) - 1)` 字再接「…」，后接 `T(m-1)`。全文总是写全部完整行。

自述项按下表产生，文字照请求原文，不去首尾空白：

| 种类 | 来源 | 写法 |
| --- | --- | --- |
| 总结 | 受理的 `pause_activity`、`conclude_activity` 每项的 `summary` | 「〈标注〉：」+ summary |
| 进展 | 受理的 `report_status` 每项的 `summary` | 「进展·〈标注〉：」+ summary |
| 看法 | 受理的 `conclude_activity` 每项的 `views` | 「看法·」+ 对象 +「：」+ 看法 |
| 记住 | 同一项里 `type` 不是 `routine` 的普通记忆 | 「记住：」+ 记忆 |
| routine | 同一项里 `type` 是 `routine` 的普通记忆 | 「记住：」+ 记忆，只进全文，从不渲染 |
| 续行 | 受理的 `continue_activity` 携带非空 `reason` | 「续行：」+ reason |
| 正文 | 回复中附带的 `self_note` | 「正文：」+ self_note |

`strip()` 之后为空的总结、记忆或看法不产生项；普通记忆与同一项的总结逐字相同时不产生项，渲染和全文里都没有。
自述项分四档：总结和进展、看法、记住（`routine` 在全文里也在这一档）、正文；同一档里按请求里的先后，先按项的次序，项内按记忆或看法的次序。渲染只取非 `routine` 的项。

120 字以内的取舍（规则 B）：每条只数「核验」「自述」各字符串的 `len` 之和，键名、引号、「时刻」「类别」不算。七个常量是上限 120 字、首轮每项 40 字、
整项给的上限 50 字、最少截给 8 字、标点回退至多 10 字、回补至多 3 遍、可截的标点「，。；！？、」。记核验已占 k 字、可渲染的自述项为 `s_1…s_n`，每项给定长度 `g_i` 初值为 0（0 表示省略），按以下六步执行：

| 步骤 | 规则 |
| --- | --- |
| 截断 | 把 s 截成给定长度 g（`2 ≤ g < len(s)`）时取前 `g - 1` 字，其中最后一个可截标点在后一半、且舍去的字（含标点）不超过 10 个时退到它之前，再接「…」；`g ≥ len(s)` 时整项照写 |
| 首轮分配 | 余量 `R = 120 - k`，按次序看每一项，h 是这一项不超过 50 字时的全长、否则 40；`h ≤ R` 时给 h 并从 R 减去；`h > R` 时 `R ≥ 8` 则给 R、R 归零，否则这一项省略；无论哪种情况，这一项之后的项都省略 |
| 次轮补足 | 按次序给每个截过的项加 `min(R, 还缺的字数)`，R 相应减少 |
| 显示组装 | 按次序写出给了长度的项；有项省略而显示列表为空或最后一项不以「…」结尾时，末尾补一项「…」 |
| 标点回补 | 至多 3 遍，余量是 `120 - k` 减去显示列表之和，余量小于 2 或没有截过的项时停止，否则次序最前的截过的项给 `min(全长, 截断后长度 + 余量)` |
| 收口校验 | 显示列表使合计超过 120 字时反复缩短次序最后的给了长度的项（缩到小于 2 时省略）；只剩补上的「…」时去掉它，自述为空。核验从不为补「…」缩短 |

各类唤醒条目的组成（「已结算事实」指窗口里的已结算事实行，「正文」指带有 `self_note` 时的一项正文）：

| 唤醒提交情形 | 核验 | 自述 |
| --- | --- | --- |
| 收尾 | 已结算事实（含被结束活动的结束行）、个人事务变更行 | 各项总结、看法、记住，正文 |
| 只交 `report_status` | 个人事务变更行 | 各项「进展·〈标注〉：」，正文 |
| `report_status`，窗口里另有结算 | 已结算事实、个人事务变更行 | 进展，正文 |
| 只开始一项 | 「开始〈标注〉」 | — |
| 开始组 | 「开始A、B」 | — |
| 开始并带正文 | 开始行 | 「正文：…」 |
| 开始时窗口里有结算 | 已结算事实、开始行 | 正文 |
| 开始购买 | 「开始购买〈商品〉」 | 正文 |
| 发起搜索或个人助手咨询并在同日恢复完成 | 开始行（或合并后的搜索/个人助手完成行与后续开始行） | 正文与后续自述 |
| 只有被拒请求 | 已结算事实、「被拒：…」 | 正文 |
| 暂停 | 已结算事实、各项「暂停〈标注〉」、个人事务变更行 | 各项总结，正文 |
| 只交 `continue_activity`（无 `reason` 与 `self_note` 且无结算） | 不产出 `TodayEntry`（`None`），照常推进下界 | — |
| 交 `continue_activity`（带 `reason`） | 已结算事实（有时） | 「续行：…」与正文（有时） |
| 改计划 | 已结算事实、「改了今日计划」 | 正文 |

全文：条目全文不渲染，供日回顾输入、检索「今天」和「未整理」时的退路使用，恰为 `{"时刻","类别","核验","当时查到","当时咨询","自述"}`，键依次如此，空列表的键省略；
核验是全部行的完整行（不经核验兜底），自述是全部项（含 `routine` 记忆、看法和正文，不经规则 B），`当时查到` 是窗口内已完结搜索的 `Fact Guard` 确定性报价与地点区间行按序相连（例如「〈时刻〉 在〈app 或全部途径〉搜〈query〉」及各商品报价与地点营业摘要），`当时咨询` 是窗口内已完结个人助手咨询的问答与核验卡片行按序相连（每轮依次为 `f"{clock} 问{app_name}：{excerpt_60}"`、`f"答：{reply_excerpt_120}"` 及非空商品与地点核验卡片行），两者只进全文与进度层，从不进渲染形状。
一条条目的某一类部分只留类别等于这一类的行和项、所留搜索行的「当时查到」以及所留个人助手行的「当时咨询」，「类别」写这一类，这一类没有行和项时这一部分不存在；日回顾输入与按类别检索「今天」用同一切法。

零点收尾条目：D 日的零点收尾条目的行是它窗口里的已结算事实，再加零点时仍在进行的每项本人活动一行跨过零点行。仍在进行指零点前已开始、结束事件不存在或在 `B_{D+1}` 之后、
零点时没有暂停着（序号不超过 `B_{D+1}` 的暂停与恢复事件不存在，或最后一条是恢复）；零点前已结束、只等收尾的活动不算，暂停着的活动也不算。行里的〈起〉与〈标注〉取序号不超过 `B_{D+1}` 的最后一份快照。
没有任何行时 D 日没有零点收尾条目。它只有全文形状，「时刻」是「24:00」，没有自述，不经核验兜底和规则 B；它不是任何唤醒提交的条目，从不进「今天」，也从不进提示，
只进 D 日的日回顾输入和按日期检索「未整理」时的退路，排在 D 日各唤醒条目之后。例如 23:30 睡下以后、零点之前送达的外卖写「23:50 送达〈商品〉」（时刻前缀因与「24:00」不同而总在），
零点之后送达的记进 D+1 日第一次唤醒提交的条目；跨夜睡眠「睡觉 昨23:30–07:30」记在醒来那天收尾它的那次唤醒提交的条目里。
求 D 日的零点收尾条目和某一往日的全部条目时，调用方给出此刻，此刻早于 `D+1` 日本地零点是完整性故障 `Day entries requested before the day ended`；
前提按时钟判断，不按存储里最后一个事件。

发布、只追加与缓存：一次观察的「今天」条目是日期等于观察日期、`C` 不超过截止序号的各条非空记录，按唤醒次序；一次提交落盘后，对应条目的更新就从下一次唤醒起可见，
在单次唤醒内部还可通过沙盒返回的 `layer_changes` 中 `记忆层` 的 `今天_append` / `今天_tail` 增量看到即时更新；而当次唤醒提交前的原始观察里不含本条。条目的文字只依赖序号不超过 `C_k` 的事件和冻结目录，所以一经落盘且不再同日合并便不再改变。本人事件的增量缓存另存各动作的第一条结果、各次唤醒提交的 `C`、已建条目、各日零点界与零点收尾条目、
各活动的快照与做完供餐的事的胃口结论，只是加速，去掉缓存全量重算的结果逐字节相同。某一往日的全部条目是那天各次唤醒条目按先后次序，最后接那天的零点收尾条目（有时）。

回看名称与回看去重：观察的活动绑定 `note_labels` 来自「今天」：这次观察渲染出的「今天」里每一项自述只要有一个字符串以「〈标注〉：」或「进展·〈标注〉：」开头，
就把这个标注记到当天用它写过的活动名下，同名的不同活动都在内；`note_labels` 是标注到这些活动此刻可见名称的映射，标注等于可见名称的不记。
回看一项活动时，它最新的自述以整项照写的总结或进展（「L：」或「进展·L：」接自述原文，L 依次取短名与冻结名称）留在冻结观察的「今天」里时，回看结果只写这个标注与「已在记忆层」，
再接自述历史，不写地点、阶段和客观进度；被截断的项以「…」结尾，与自述不会逐字相等，所以只有整项照写的总结或进展才算「已在记忆层」。

记忆层只投影本人已提交的实际活动、真实收货和明确自述。导航、下单与支付 app 的前台区间，支付通知与订单通知，
地点停留记录，回调点事实与系统账本不是人物消费记忆，也不进进度层和其余提示层；人物从购买结果的 `channel` 知道下单的 app，今天条目与零点计划的购买句不写渠道。
检索记忆（`search_memory`）与回看任务只读：不推进时间、不写事件，只读本次唤醒冻结观察所在序号及以前的事件；实时检索世界商品与地点须经原生工具 `search_world`，见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。
零点计划输入里「已核验经历」的内容经历句，先写起止时刻，再写这项活动的写法，例如「9月28日 19:52–9月28日 19:53 使用哔哩哔哩《散步装备准备》」；写法取[记录引擎](05-recording-engine.md)「显示写法与检查工具」的表。到店和外卖的收货句包含实际商铺、商品与这份的品质，快递取件沿用收到商品及份数的写法。
人物搜索商品或下单时，可依据商铺评分、行上的胃口短语、口味和价格形成期待。收货后的进度、今天条目的「核验」、步尾已核验经历与日回顾沿用同一份收货事实；胃口半句只写在进度层的收货记录与今天条目的收货品质行里（日回顾的输入因此带它），已核验经历与零点计划输入里的收货句不带。人物收尾时若写看法，结合这份品质、自己的口味与价格，可以形成不同感受或购买打算。
主观快照必须对应当前可见身体、目标、个人事务或环境证据，真实经历必须引用本人合法源事件。

删除自然语言目标自动进展、自动完成字段与奖励；计划仍由人物明确修改和提醒控制。

<a name="agent-记忆的类别"></a>
### 记忆的类别

人物的记忆按饮食、工作、生活三类整理，次序固定；这个次序也是「近三天」的键序、回顾输入与输出的类别次序和检索按类别分组的次序。
闭集只在 `worldmock.state.model.memory` 的 `MEMORY_CATEGORIES` 定义一处。类别由代码从冻结目录、人物声明和已提交事件推导
（`simulation_engine/observation/memory/categories.py`），不由模型标注，不读世界状态，同样的输入得到同样的类别。
条目、行与项的类别是派生值，不存进人物与活动的状态，也不写进任何事件正文（回顾事件按类别键存放各类回顾，见「日、月、年回顾」）；
零点计划目标的 `intent_kind` 与活动的 `plan_goal_intent_kind` 都不用。

推导只读这些冻结输入：

| 输入 | 定义 |
| --- | --- |
| 食品状态 | 定义只在[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」，这里不另写 |
| 食品商品 | 类别是 `meal`、`snack`、`drink` 的商品，以及某个食品状态的 `reset_on_goods` 里的商品；食材包因此是食品商品，洗衣液不是 |
| 单元 | 与在地点做事列出的单元同一口径：不属于系列的地点内容自成一个单元，系列是它的全部各集 |
| 食品单元 | 其中某一集写了 `completion_effects.food`，或单元凭的状态是食品状态；整套做饭（包括只洗碗、不补能的那一集）是同一个食品单元 |
| 班次地点类型 | 工作安排里班次地点的地点类型；没有工作安排时没有 |

一项活动的类别按活动快照里开始那一刻的时刻、地点和开始内容判定，逐条看下表，第一条命中即为结果；每条只对写明的活动种类适用。
日期是开始时刻的本地日期，那天有班次即工作日，与环境层 `duty` 和零点计划「上班安排」同一判定；地点取开始时的地点，出行另看目的地。
interact 活动的开始内容是放完的第一条，没放完任何一条时是活动正在放的那一条；顺播或系列换集换了内容，类别不变。
购买的商品取这项活动开始结果里它自己下的订单的商品。只用开始时就定下、此后不变的字段，所以同一项活动的任何一份快照得到同一类别。

| 规则 | 适用 | 命中条件 | 结果 |
| --- | --- | --- | --- |
| 0 | 用内容 app、个人助手、在地点做事 | 开始内容写了 `memory_category`；用内容 app 时开始内容没写而 app 行写了；个人助手的 app 行写了 `memory_category` | 写的值 |
| 1 | 睡眠 | 恒命中，包括在班次地点午睡 | 生活 |
| 2 | 购买 | 恒命中 | 任一件商品是食品商品为饮食，否则生活 |
| 2 | 搜索 | 恒命中（`search_category`） | 命中的商品或地点关联饮食类内容/食品商品、或检索词命中食品关键词时为饮食，涉及工作日班次/工作地时为工作，否则生活 |
| 2 | 个人助手 | 未写 `app.memory_category` 覆盖时恒命中（`assistant_category`） | 核验卡片中的商品或地点关联饮食类内容/食品商品、或提问文本命中食品关键词时为饮食，涉及工作日班次/工作地时为工作，否则生活 |
| 3 | 在地点做事 | 开始内容属于食品单元 | 饮食 |
| 4 | 出行 | 工作日，在住处与班次地点之间（任一方向） | 工作 |
| 5 | 在地点做事 | 工作日，并且在班次地点开始（不论几点），或者不在住处、开始时刻当班中（不含未到上班时间、写明的休息时段和已下班） | 工作 |
| 6 | 用内容 app | 恒命中 | 开始内容的前提 `location_kinds` 含班次地点类型时为工作，否则为生活 |
| 7 | 其余 | 恒命中 | 生活 |

规则 0 对内容 app 先看内容行、再看 app 行，对个人助手直接看该个人助手 app 行，对地点内容只看内容行；睡眠、出行没有内容行，购买与搜索所在或下单的 app 行也不参与。
规则 3 先于规则 5；规则 5 先看地点再看时钟，上班前在班次地点做的事按地点归工作，在家做的事不经规则 5 归工作。

| 情形 | 结果 |
| --- | --- |
| 包 0001 的吃午饭（在研发中心、没有食品信号，饭在收货时补能） | 没有覆盖时规则 5 为工作；包 0001 给它写「饮食」覆盖，规则 0 为饮食 |
| 在班次地点午睡 | 规则 1，生活 |
| 休息时段或在岗时段在工位刷 app | 规则 6，生活（规则 6 不看时段） |
| 钉钉「上班打卡」「下班打卡」（前提要求研发中心） | 规则 6，工作 |
| 食材包、咖啡 | 规则 2，饮食 |
| 做菜视频、电话（app 内容） | 规则 6，生活 |
| 整套做饭（含洗碗那一集）、同事聚餐 | 规则 3，饮食 |
| 工作日从家去公司、从公司回家 | 规则 4，工作 |
| 休息日去公司；工作日从公司去午饭店 | 规则 7，生活 |
| 销售在岗时段在客户处做的事 | 规则 5，工作 |
| 在岗时段在家做的事 | 不经规则 5：食品单元里的事规则 3 为饮食，其余规则 7 为生活（除非写了覆盖） |
| 在班次地点、在岗时段做食品单元里的事 | 规则 3 先于规则 5，饮食 |
| 23:30 开始、跨过零点的活动 | 按开始那一刻判定，跨零点不改类别 |
| 没有工作安排的人物 | 规则 4、5 不可能命中，规则 6 只给出生活；只有规则 0 能给出工作 |

商品、搜索、个人助手与个人事务：一组商品里任一件是食品商品即饮食，否则生活，一次购买、送达或收货里既有食品又有非食品时归饮食；
搜索与个人助手（在未写 `app.memory_category` 覆盖时）分别由 `search_category` 与 `assistant_category` 按核验商品、地点关联类目或检索/提问关键词归纳类别；个人事务的办成、新增、更新与取消按事务的商品判定。

被拒的请求没有开始活动，按能对上的目录行判定。「对上」一律按名称经 `channel_key` 相等比较（去掉全部空白、不分大小写）；
被拒的出行与在地点做事按请求的时刻取日期与班次。

| 被拒的请求 | 类别 |
| --- | --- |
| `revise_day_plan`、`report_status`、`pause_activity`、`conclude_activity` | 生活（控制请求的目标是活动名，不是目录行） |
| 睡觉 | 生活（规则 1） |
| 出行 | 目的地的显示名对上时，出发地取这次唤醒唯一一条观察里的位置，按规则 4 判定；对不上或不命中为生活 |
| 在地点做事 | 地点的显示名与单元名都对上时，以单元第一条内容、这个地点和请求的时刻依次按规则 0、3、5 判定；对不上或都不命中为生活 |
| 用内容 app | app 名对上时取 app 行的类别：写了覆盖取覆盖，否则这个 app 有一条内容的前提要求班次地点类型即工作，否则生活；对不上为生活 |
| 个人助手（`ask_assistant`） | `app` 对上个人助手 app 且该 app 行写了 `memory_category` 覆盖时取覆盖，否则对提问 `prompt` 按与购买、搜索相同的食品字词或食品商品名判定饮食，不命中为生活 |
| 购买、搜索 | 对商品目标或搜索关键词逐个判定，任一个为饮食即饮食：对上商品类别名的，看那个类别是不是 `meal`、`snack`、`drink`；对上商品名的，看它是不是食品商品；都对不上时，文本含下面的十二个字词之一，或含某件食品商品的名称，即为饮食，否则生活 |

十二个字词是三个食品类别的中文名加九个字词：食品、零食、饮料、饭、菜、面、餐、食、饮、咖啡、奶、茶。

今天条目的每一行、每一项各有自己的类别，按类别切分条目（回顾的输入、按类别检索「今天」）只用这些逐行逐项的类别：

| 核验行 | 类别 |
| --- | --- |
| 活动结束句：按计划结束、其他终局、起止跨日、暂停区间、出行到达、系列与 app 标题、做饭用的食材包、做完供餐的事的胃口半句 | 那项活动的类别 |
| 购买行（一次购买一行） | 这一行所写已付款各订单的商品，不是购买活动全部订单的商品 |
| 送达行；待取行；收货品质行 | 这一行涉及的商品 |
| 搜索行及全文里「当时查到」的各行 | 那项搜索活动的类别（`search_category`） |
| 个人助手行及全文里「当时咨询」的各行 | 那项个人助手活动的类别 |
| 办成、新增、更新、取消个人事务 | 事务的商品 |
| 暂停〈短名〉 | 被暂停活动的类别 |
| 开始〈短名〉，开始组的一行 | 这一行第一项活动的类别；开始组取主槽位（`start_main_activity`）那一项 |
| 被拒：〈动作〉〈对象〉 | 这一行所写第一个被拒请求的类别 |
| 改了今日计划 | 生活 |
| HH:MM 开始〈短名〉，跨过零点（只在零点收尾条目里） | 那项活动的类别 |
| 播报〈短名〉、收尾〈短名〉（核验兜底） | 这次请求第一项所点名活动的类别 |

| 自述项 | 类别 |
| --- | --- |
| 「〈短名〉：」收尾或暂停的总结 | 这个控制项所点名活动的类别（受理结果里与这一项同位的活动身份） |
| 「进展·〈标注〉：」 | 同上 |
| 「看法·〈对象或人〉：」，包括关系方面的看法 | 同一控制项所点名活动的类别，不另设「关系」 |
| 「记住：」与只进全文的 `routine` 记忆 | 同一控制项所点名活动的类别 |
| 「正文：」 | 本次唤醒主请求的类别 |

被拒的控制请求只有被拒行与正文，均归为生活。一行或一项点名的活动读不到快照，或请求的类别要取的活动没有读到，都是完整性故障。

主请求：开始组里是 `start_main_activity` 那一条，否则是这次唤醒提交的第一条世界请求。一条请求的类别：开始了活动的取那项活动的类别，
受理的控制请求取第一项所点名活动的类别，被拒时按上面被拒请求的规则，改计划为生活。
条目的「类别」串以主请求的类别打头，其余是这一条全文里全部核验行（按行序）、再全部自述项（按项序）的类别，按首次出现的次序以「、」相连，
例如「工作、饮食」。串在全文上算一次：规则 B 整项省略的项、不渲染的 `routine` 记忆也计入，渲染的条目与全文用同一串，所以同一条目的串当天不变。
零点收尾条目没有主请求，串只由它各行的类别按首次出现的次序组成。

工作类的启用：人物没有工作安排、目录也没有任何内容行或 app 行写「工作」覆盖时，工作类不启用，只有饮食、生活两类；
这时任何行和项都不归工作，「近三天」没有「工作」键，也不生成工作类的回顾。

目录覆盖字段 `memory_category` 的取值、写法与校验见[资源引擎](03-resource-engine.md#resource-engine-环境目录文件)「环境目录文件」。

<a name="agent-近三天"></a>
### 近三天

记忆层的「近三天」按类别放每类最近三天的日回顾，记今天（这次观察的本地日期）为 T：
饮食和生活取日历上的前三天 T−3、T−2、T−1，不论那几天有没有记录；工作取日期早于 T 的「有工作记录的日子」里最晚的三个，不足三个时有几个取几个，
不设回看上限，长假之后仍能看到假前最后三个工作日（例如 9 月 28 日到 10 月 28 日的运行里，10 月 8 日的工作格是 9 月 28、29、30 日，饮食和生活格是 10 月 5、6、7 日）。
「有工作记录的日子」是那天日回顾的工作类有回顾或未整理的日子；那天工作类没有任何条目时这一类不写回顾、也不算未整理，因此等价于那天至少有一条工作类的行或项。
「近三天」只读已登记的日回顾。

一天一类有三种情形：有回顾、未整理（回顾的校验重试用尽、没能写出）、没有记录。没有记录的那一格省略，不写任何占位；另两种情形各一种格子：

| 情形 | 饮食格、生活格 | 工作格 |
| --- | --- | --- |
| 有回顾 | `{"日期":"2026-10-09","星期":"星期五","回顾":"……"}` | `{"日期":"2026-10-09","星期":"星期五","安排":"工作日","回顾":"……"}` |
| 未整理 | `{"日期":"2026-10-09","星期":"星期五","回顾":null,"未整理":true}` | `{"日期":"2026-10-09","星期":"星期五","安排":"工作日","回顾":null,"未整理":true}` |

省略与未整理是两回事：省略表示那天这一类没有事，未整理表示有事但回顾没整理出来。键序即上表的书写次序：日期、星期、（安排、）回顾、（未整理）；
「日期」是 YYYY-MM-DD，「星期」是那天的中文星期名，与零点计划和环境层同一张名称表；工作格的「安排」是那天按工作安排当班时写「工作日」、否则写「休息日」，
人物没有工作安排（只因覆盖启用了工作类）时写「休息日」，与环境层 `duty` 的 `day` 同一判定。回顾正文原样放入，不裁剪（至多 1000 字由生成时的校验保证）。

整块是一个对象：键是启用的类别，按饮食、工作、生活的次序，值是这一类按日期从早到晚的格子列表，没有格子时是空列表；工作类不启用时没有「工作」键。
「近三天」只依赖 T 和日期早于 T 的日回顾，前一天的日回顾在新一天第一次决策之前就已登记，所以同一天里每次观察的「近三天」逐字节相同，只在零点变化；
「今天」的递推依赖这一点。每次运行和每个分支在头三天只有部分格子：运行开始那天三类都是空列表。分支继承检查点之前的回顾，检查点之后经过的零点在分支里重新生成，
所以分支的「近三天」与原运行在同一时刻相同，只要那几天的回顾相同。机器形状见[状态与序列化](09-io-formats.md)「提示层的机器形状」。

<a name="agent-日月年回顾"></a>
### 日、月、年回顾

回顾是运行时在零点为每个人物做的独立模型调用，不经人物，不是决策唤醒，不读写人物工作区与记忆存储，不写观察、决策开始或记忆更新。
三级各自成期：日回顾的期是一个本地日，月回顾是一个日历月，年回顾是一个日历年。零点边界（不是运行终点）的推进提交之后依次做
日回顾、月回顾、年回顾、零点计划，最后判定这一秒的唤醒；月初零点的月回顾读的是刚登记的上个月最后一天的日回顾，年初零点的年回顾读的是
刚登记的十二月月回顾。运行宿主每次提交共同检查点之后（新建运行的初始检查点、反事实分支的干预检查点与每一步的检查点），以及普通恢复启动时、首次唤醒之前，按同一次序补做（触发点见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」）；运行到终点时都不做，所以运行的最后一天
没有日回顾，终点恰在零点时那个零点不生成任何一级回顾。屏障唤醒执行中从不做回顾。

**哪些期次要生成。** 一期有没有回顾只看有没有它的登记事件，不新增世界字段。记今天为 T、本运行库第一条事件的本地日期为 F：
日回顾的候选是日历上的 T−1、T−2、T−3，与从 T−1 往前看到 F 为止最先遇到的三个工作类有输入的日子，两组取并集、剔除早于 F 的日子、
按日期先后处理，这就是「近三天」的日期规则；正常运行里零点只找到 T−1 一天，恢复时补齐此前缺回顾、仍在近三天里的日子。
月回顾的候选是上一个日历月，年回顾是上一个日历年，每次都看这一个候选。已登记的期次跳过；三类都没有输入的期次不调用模型、不写事件，
只在进程内记下「不需要」：日回顾是那天没有任何条目，月回顾是那个月没有一条日回顾带回顾或未整理的类，年回顾同理看月回顾。
已结束的日子、月份与年份不会再变，进程内的这些判定从不失效；同一进程里没有新登记、没有跨过零点时，再做一次不重新构建任何条目。

**输入。** 用户消息是下表输入的紧凑 JSON（`prepare_digest_request` 与 `_day_inputs`/`_summary_inputs` 不使用 `sort_keys=True`，严格保留 `"人设层"` 等静态字段前置、按日/按期变动的原始条目与统计置后的字典构造顺序），三个类别键用中文名，工具参数与事件用英文键 `food`、`work`、`life`。
一次调用的输入行在三类之间连续编号，先饮食、再工作、后生活，类内按时间先后：日回顾为 n1、n2…，月回顾为 d1…，年回顾为 m1…；
编号只在这一次调用里有效。

| 级 | 输入 |
| --- | --- |
| 日回顾 | 「人设层」：环境一侧调用 `compile_persona_role(scope.layer.persona)` 从该人物对应的 `personas/*.toml` 编译，置于日回顾输入对象首键，与 `生活决策`、`零点计划`、`个人助手子会话` 逐字节相同；三类各一个列表：那天的全部条目（各次唤醒条目按先后，最后是「时刻」为 `24:00` 的零点收尾条目）里类别串含这一类的，各取这一类的部分（按「今天条目」的切法，只留这一类的核验行、当时查到、当时咨询和自述项），一条一行；一行的键依次是编号、时刻、核验、当时查到、当时咨询、自述，空列表的键省略，内容是条目全文，不截断。一条条目类别串含两类时在两类各出一行。不给前几天的回顾，也不给日期 |
| 月回顾 | 三类各 `{"日回顾":[…],"次数统计":[…]}`：那个月每一条已登记的日回顾按日期先后，这一类有回顾时写 `{编号, 日期, 回顾}`，未整理时写 `{编号, 日期, "未整理": true}`，这一天这一类没有输入时不出行；不给 `人设层` 与月份 |
| 年回顾 | 三类各 `{"月回顾":[…],"次数统计":[…]}`：那一年每一条已登记的月回顾按月份先后，写 `{编号, 月份, 回顾}` 或 `{编号, 月份, "未整理": true}`；不给 `人设层` 与年份 |

没有输入的类写空列表（月、年回顾写两项都为空的对象）。「未整理」的行也是输入。工作类不启用时（见「记忆的类别」）没有行或项归工作，
三级的「工作」都没有行，模型必须给 `work` 写 null，事件的工作类恒为 null、从不进 `fallback`。
次数统计只给月回顾与年回顾，由代码从区间内（月的每一天或年的每一天，按[模拟引擎](04-simulation-engine.md#simulation-engine-归日)「归日」）的事件算出：
饮食类是收到的 `meal`、`snack`、`drink` 商品各计一次，以及结束了的活动里存着的所用的食材包是收到的商品时，按那件商品各计一次（食材包按做饭计，收货不另计）；
工作类、生活类是结束了的、终态为完成或人物收尾、判给这一类的本人活动按短名各计一次（失败的与运行截止截断的不计）。一行写成
「〈名称〉 N 次」，名称与数字、数字与「次」之间各一个半角空格，按次数从多到少、次数相同按首次计入的事件先后；行为空的类写空列表。
统计行只让模型知道哪些事常有，正文不照抄它，校验也不看它。

**请求。** 系统消息是这一级的中文固定模板，逐字原文只在代码里（与系统层一样；其中 `DigestInputs` 携带 `has_assistant = bool(catalog.assistant_app_ids)`：隐藏模式保持原日回顾模板逐字不变，启用模式在日回顾模板中说明 `「当时咨询」` 是向个人助手咨询及获答的记录，未出现在核验里的建议不作已执行事实）：它要人物用第一人称把这一期写成日记式的回忆，每类一段
（日回顾连标点在内不超过 1000 字，月回顾不超过 800 字、年回顾不超过 2000 字，标点也算），像人回想时那样
只记要紧的事和当时的感受，不记流水账。日回顾的经过以核验为准，吃了什么、做了什么、去了哪里、和谁打了交道写出名字；时间只说早上、中午、
下午、晚上，不写钟点，「八点十一」「九点一刻」这样的说法也不写；价钱、数量和花了多久只在对人物要紧时顺口带一句，不逐项列出；感受和看法以自述为准，不替人物编没写过的感受；核验里收货那一行或做完一顿饭那一行末尾写着腻了、吃（喝）惯了的半句，以及核验里收货圆梦或错过售卖窗口遗憾的句子，都是人物当时的真实感受，照实写进日记，这不算拿别的日子作比较；字数紧时先省经过的细节、留下感受和看法，也不拿别的日子作比较。月回顾写这类事的规律、习惯和变化，以及对
具体的东西、地方、人和做法的看法与打算后来有没有变；年回顾写这一年固定下来的习惯、口味和做法，哪些看法大约什么时候变了，到年底还成立的
看法和打算。月回顾的时间说月初、月中、月底、某个周末，年回顾说年初、春天、几月份、年底；次数说几乎每天、常常、偶尔这样的说法；
月回顾不照抄日期和统计行，年回顾不照抄统计行。三级都只凭输入写，不补造输入里没有的经过、看法或别人说的话，不写编号或其他内部标识；
在 `refs` 里写所依据的编号，至少一个；某一类没有输入时写 `null`。
请求只带一个严格工具 `submit_memory_digest` 且必须调用，参数是 `food`、`work`、`life` 三个键，各为 `{text, refs}` 或 `null`；
通过 `ModelRegistry.resolve("digest", agent_id)` 读取该人物对应阶段模型档，按档案的 `thinking` 开关与 `effective_max_tokens` 设置 `extra_body` 与 `max_tokens`，底层不重试。整次请求连同输出预留超过上下文窗口的 85% 是运行故障，输入不裁剪。

**校验。** 一次尝试先查整个响应：恰一个 choice、没有在输出上限处截断、恰一个 `submit_memory_digest` 调用、参数符合 Schema；第一处不合
就是这次尝试的错误，这次不接受任何类。之后按饮食、工作、生活逐类查：没有输入的类必须是 `null`；此前的尝试已接受的类跳过；其余类为 `null`
时要求重写，否则只跑下表四道守卫（只查格式与字数），一条问题都没有才接受这一段。

| 守卫 | 规则 |
| --- | --- |
| 正文非空 | 去掉首尾空白后非空 |
| 正文长度 | 字数（`len`，标点也算）不超过这一级的上限：日回顾 1000、月回顾 800、年回顾 2000 |
| 依据非空 | `refs` 非空 |
| 依据归属 | 每个编号都是这一类某一行的编号；不合的编号按 `refs` 的次序各报一次，同一编号只报一次 |

正文写了什么不查：只要在字数以内，写了几点几分、价钱、日期或次数，写了输入里没有的名称或十六进制串，乃至通篇没有中文，都照样接受。
回顾写得准不准由试点工具对着事件衡量（见[行为分析工具](07-evaluation.md#evaluation-分层记忆试点指标)「分层记忆试点指标」），不在运行时拦。

一次尝试的全部问题按类别、再按上表次序用 `"; "` 接成英文错误，写进这次响应的证据，并附回下一次请求；正文长度的问题写明连标点的字数、
这一级的上限和至少要删去的字数。附回时在原始请求的消息之后接一条
纠正消息（前次响应、错误与固定指令），每次重试都基于原始请求。尝试次数是[配置](08-configuration.md)「模型配置与凭据」中对应模型档的
`reflection_validation_max_retries` 加一；一类通过就记下，之后的尝试只对仍未通过的类报错。用尽时运行继续：有输入而从未通过的类记为
`null` 并列入 `fallback`（「近三天」与检索据此写「未整理」），已通过的类照常登记，同时写一条错误日志。每次请求与响应都留模型证据
（`purpose` 为 `memory_digest`），每次调用写一条运维记录 `MEMORY_DIGEST_CALL`。传输、鉴权或配置失败时先提交已有的请求、响应与失败证据，
再以运行故障停下，这一期不登记。

**结果。** 一期通过或用尽后登记一条 `memory_digest_generated`，与这一期的模型证据同一次提交，世界除版本外不变；字段与校验见
[记录引擎](05-recording-engine.md)「事件与来源」。恢复、重放与导出只读事件，已登记的回顾从不重新生成；分支继承检查点及以前的回顾，
检查点之后经过的零点在分支里重新生成。

回顾是整理出来的回忆，不是核验事实：环境从不读回顾来结算、核验或限制任何请求，读回顾的只有记忆层的「近三天」、检索、下一级回顾的
输入与分析工具。运行时不核对正文与输入是否相符：记错的经过、搭配错的名称、输入里没有的名称或数字都会照样留在正文里。


### 检索记忆

`search_memory` 是人物唯一的记忆工具，参数模型是 `SearchMemoryRequest`（[state/interaction/requests.py](../../src/worldmock/state/interaction/requests.py)），回答在 [observation/memory/search.py](../../src/worldmock/simulation_engine/observation/memory/search.py)。三个参数都必填：

| 参数 | 取值 |
| --- | --- |
| `category` | 「饮食」「工作」「生活」「全部」之一 |
| `time` | 下表九种写法之一，Schema 只用 `pattern` 校验形状 |
| `keyword` | 字符串或 `null`；不为 `null` 时去掉首尾空白后至多 40 字、按空白拆开至多 4 个词、不能只有空白 |

关键词的三条上限不进 Schema（DeepSeek strict 拒绝 `maxLength`），由本地校验执行，不成立时经现行参数纠错以 `ARGUMENTS_INVALID` 回给模型，路径指到 `keyword`；校验不改写关键词。

记今天为冻结观察时刻的本地日期，此刻为它的本地 `HH:MM`。时间只认 ASCII 数字的完整写法，检查次序是：写法与日历、钟点成立，不晚于今天或此刻，区间不反向，区间不超过 31 天；报第一条不成立的。

| `time` | 含义 | 成立条件 |
| --- | --- | --- |
| `今天` | 今天 00:00 到此刻 | 恒成立 |
| `今天 HH:MM` | 今天这一分钟 | 钟点成立且不晚于此刻 |
| `今天 A~B` | 今天 A 到 `min(B, 此刻)` | A、B 都成立，A 不晚于此刻，A 不晚于 B |
| `全部` | 全部日子 | 恒成立，必须带关键词 |
| `YYYY-MM-DD`（今天） | 与「今天」相同 | 日期成立 |
| `YYYY-MM-DD`（往日） | 那一天 | 日期成立 |
| `YYYY-MM-DD~YYYY-MM-DD` | 首日到末日，两端都含 | 两个日期都成立，首日不晚于今天，首日不晚于末日，`(末日 - 首日).days + 1 ≤ 31` |
| `YYYY-MM` | 该月 1 日到月末 | 月份 01–12，年份 1–9999，该月 1 日不晚于今天 |
| `YYYY` | 该年 1 月 1 日到 12 月 31 日 | 年份 1–9999，1 月 1 日不晚于今天 |

区间、月与年的末日可以晚于今天。它们包含今天时，往日部分只到昨天，今天既不算「未整理」也不进 `未列出`；首日就是今天的区间没有往日部分，结果为空。

**取什么。** 今天条目是截止序号（冻结观察的 `event_seq`）及以前已发布的条目，本次唤醒自己的条目还没发布；取它们的全文（「今天条目」的全文形状，含「当时查到」「当时咨询」与 `routine` 记忆），按时刻段筛选。指定类别时只取类别串含这一类的条目，并按「今天条目」的切法只留这一类的行和项，「类别」写这一类；类别为「全部」时取完整全文。回顾取截止序号及以前的回顾事件（「日、月、年回顾」）：某类有正文是这一期这一类的回顾，在 `fallback` 里是「未整理」，均未出现时这一期这一类没有记录；没有事件的期次等同于没有任何回顾。

| `time` | 不带关键词 | 带关键词 |
| --- | --- | --- |
| 今天的三种写法与今天的日期 | 时刻段内的今天条目 | 其中匹配的今天条目 |
| 往日的 `YYYY-MM-DD` | 各类：有日回顾给 `{日期, 类别, 回顾}`；「未整理」给那天这一类的全部原始条目（含零点收尾条目，按这一类切分）；没有记录不给 | 匹配的日回顾；「未整理」的类只给匹配的原始条目，一条都不匹配就不给 |
| 日期区间 | 往日部分每天每类的日单元 | 往日部分里匹配的日回顾；「未整理」的日子只进 `未列出` |
| `YYYY-MM` | 该月各类的月单元 | 该月往日部分里匹配的日回顾与月回顾；「未整理」的日子只进 `未列出` |
| `YYYY` | 该年各类的年单元 | 该年往日部分里匹配的日、月、年回顾；「未整理」的日子只进 `未列出` |
| `全部` | `MEMORY_KEYWORD_REQUIRED` | 全部今天条目里匹配的，加全部日、月、年回顾里匹配的；「未整理」的日子只进 `未列出` |

日单元：有日回顾给整项，「未整理」只进 `未列出`，没有记录不给。月单元：该月有月回顾事件时，这一类有正文给 `{月份, 类别, 回顾}`，「未整理」换成该月往日部分这一类的日单元，没有记录不给；该月没有月回顾事件（当月或这一期没有压过）时给该月往日部分这一类的日单元。年单元同理：有年回顾事件时给 `{年份, 类别, 回顾}` 或换成各月这一类的月单元，没有年回顾事件时给各月的月单元。月回顾或年回顾「未整理」只换成下一级，自身不进 `未列出`。整类都没有记录（例如没有工作安排的人物的工作类）就自然不出现。
单日、区间、月或年这一期的末日早于「可查」的最早日期时，不取任何单元，直接返回空结果、空的 `未列出` 并另带 `最早日期`；末日不早于最早日期的照常取，最早日期之前的日子自然没有内容。

**关键词匹配。** 关键词按空白拆词（含全角空格），每个词经 `casefold` 后都是单元文字经 `casefold` 后的子串才算匹配。回顾的文字是正文；条目的文字是（切分后）核验、当时查到、当时咨询、自述各字符串以换行相接，词不跨字符串拼接，键名、时刻、类别与日期不参与匹配；指定类别时先切分、后匹配。

**上限与次序。** 一次结果里放进去的回顾正文与条目字符串的字数之和不超过 6,400（`MEMORY_SEARCH_RESULT_CHARS`）；键名、时刻、类别、日期、月份、年份不计，项数不设上限。次序从新到旧：今天条目在全部往日之前，最晚发布的在前；往日按这一期的末日从新到旧（日回顾是那天，月回顾是月末，年回顾是 12 月 31 日），末日相同时日回顾、月回顾、年回顾依次，再按类别次序；「未整理」的日子按它那天的日回顾排位。按日期查时整项（各类的日回顾）排在「未整理」的原始条目之前，原始条目按时刻从晚到早（零点收尾条目 `24:00` 最先），时刻相同的按条目次序倒排。按这个次序逐个装填，遇到第一个放不下的就停：此后的整项都进 `未列出`，按日期查的原始条目从放不下的那一条起逐条进 `未列出`；不跳过它去放更旧更小的项。

| 未列出的项 | 标签 | 原因 |
| --- | --- | --- |
| 今天条目 | `今天 HH:MM` | 上限 |
| 日回顾、月回顾、年回顾 | `YYYY-MM-DD 类别`、`YYYY-MM 类别`、`YYYY 类别` | 上限 |
| 区间、月、年与全部里「未整理」的一天 | `YYYY-MM-DD 类别（未整理，按日期单独查）` | 未整理 |
| 按日期查放不下的原始条目 | `YYYY-MM-DD HH:MM 类别`（零点收尾条目写 `24:00`） | 按日放不下 |

`未列出` 按装填次序排列，相同的标签只留第一个。`未列出` 非空时另有 `提示`：原因「上限」写「范围太大，换更短的时间、指定类别或加关键词」，「未整理」写「未整理的日子按日期单独查」，「按日放不下」写「加关键词缩小范围」，按这个次序以「；」相接，每句一次；按日期查只会出现最后一句。

**结果形状。** 顶层键依次是 `类别`、`时间`、`关键词`、`结果`、`未列出`；`未列出` 非空时其后有 `提示`，早于最早日期的空结果在 `未列出` 之后有 `最早日期`（值与「可查」相同，这时没有 `提示`）。前三个键原样照抄请求，时刻段截到此刻时 `时间` 仍写原文；`未列出` 恒存在；没有 `result` 键，纯只读紧凑 JSON 直接作为本次 `AgentLoop` 历史的 `tool` 消息写回。`结果` 的组织方式：

| 情形 | `结果` |
| --- | --- |
| 指定类别 | 按装填次序的列表（全部时间时今天条目在前、往日在后） |
| 类别「全部」、时间是今天 | 今天条目的列表，不分组，每条一次 |
| 类别「全部」、时间是单日、区间、月或年 | 按饮食、工作、生活分组的对象，只列有项的类别 |
| 类别「全部」、时间「全部」 | 同上，另在最前面加 `今天`（有匹配的今天条目时） |

没有任何项时列表为 `[]`、分组对象为 `{}`。结果项：今天条目是全文形状；日、月、年回顾分别是 `{日期, 类别, 回顾}`、`{月份, 类别, 回顾}`、`{年份, 类别, 回顾}`，分组里也保留「类别」；「未整理」的一天是 `{日期, 类别, "未整理": true, 条目}`，条目是放入的原始条目（按这一类切分）。`tool` 消息正文是结果的紧凑 JSON。

**错误。** 三个错误码都写成只读查询的五字段 `{error_code, reason, fix, items, unmet}`，`unmet` 恒为空；默认原因与改法在 [guidance.py](../../src/worldmock/simulation_engine/observation/wording/guidance.py) 的 `_DEFAULT_REASONS`、`_DEFAULT_FIXES`，五字段由同一个 `query_rejection` 生成。

| 码 | 何时 | 谁回答 |
| --- | --- | --- |
| `MEMORY_TIME_INVALID` | 上表任一成立条件不成立；原因写明是哪一条，明细指向 `time` | 沙盒 / 引擎 |
| `MEMORY_KEYWORD_REQUIRED` | 时间「全部」而关键词为 `null`；明细指向 `keyword` | 沙盒 / 引擎 |
| `MEMORY_SEARCH_LIMIT` | 本次唤醒已派发三次检索；改法是「本次决策已查过三次记忆，请依据现有信息决定」 | `LifeAgent` / 沙盒，不送引擎 |

每次唤醒至多派发三次检索（`MEMORY_SEARCHES_PER_DECISION`），计数在每次常规唤醒开始时清零（搜索或个人助手挂起恢复后继续保留在 `SuspendedLoopState.memory_search_count`）：通过宿主参数校验、到达派发的调用各算一次，被拒绝的也算；参数错误没有派发，不算；同一次回复里的多个检索按先后派发，第 4 个及以后各得一条 `MEMORY_SEARCH_LIMIT`。这个计数是协议护栏，不是回合上界，工具 Schema 不随次数变化。回答带 `error_code` 时宿主把明细路径改写到实际调用位置。

**只读。** 检索由 `AgentSandbox` 调度至只读引擎接口 `LifeEngine.search_memory`（以及任务回看 `LifeEngine.read_task_summary`），只读冻结观察（它的 `event_seq` 是截止序号、`occurred_at` 是此刻）、截止序号及以前的事件与冻结输入，不读世界状态；不写事件、不改世界、不推进时间、不写人物记忆。同一份事件、同一截止序号与同一请求的回答逐字节相同，重新打开运行后也相同。结果里不放事件身份、唤醒身份、回顾的来源与依据身份或其他十六进制串，回顾只给正文；回顾正文是模型写的原文，生成时不查其中有没有十六进制串（见「日、月、年回顾」）。

## 宿主模型协议

生成模型调用由 WorldMock 的 `ModelRegistry`（[configuration/model/model_registry.py](../../src/worldmock/configuration/model)）与模型客户端承载，见[配置](08-configuration.md#configuration-模型客户端)「模型客户端与模型注册表」。实际服务元数据提供总上下文容量与可选输出上限；发送前上下文适配及输出上限均使用配置档 `ModelProfileConfig` 与冻结实际元数据计算的 `effective_max_tokens(profile.max_output_tokens, metadata)`（服务端给出 `max_output_tokens` 时取两者较小值，缺失时取 `profile.max_output_tokens` 且核验不超过总容量），没有静态模型容量表。
普通失败和传输失败只消耗对应的一种预算；计数用尽后传输失败与限流停放重发同一请求，规则见[配置](08-configuration.md)「模型配置与凭据」；身份或参数错误立即失败。
每次模型往来的响应与失败证据在信封 `data` 顶层带 `transport_attempts`：这次调用在结果之前失败的每一次发送，按顺序各一项
`{attempt, error, failed_after_ms, wait_ms}`，依次是发送序号、根因异常链（只有类型名）、距第一次发送的毫秒数、到下一次
发送的等待毫秒数（结束调用的那次为 `null`）。一次就成功时是空数组；请求证据不带它，带了以
`Model request evidence must not carry transport attempts` 拒绝，字段或序号不对以 `Model exchange transport attempts are invalid` 拒绝。
它不进 `response`，所以从已保存响应重建的内容与没有断网时逐字相同。零点计划、日/月/年回顾、搜索子会话、个人助手子会话与按需内容过滤重抽（`content_filter`）的响应与失败证据同样带它。
协议纠错与输出截断纠正均与模型客户端的服务重试分别计数。截断的错误日志只在真实出现截断回合时写。
全部生效模型档、路由表与提示/工具摘要冻结在运行清单的 `model_identity`（[identity.py](../../src/worldmock/state/identity.py)）；每位人物的统一静态 `Role`、`role_markdown` 与名字在每次运行开始时由冻结的 `personas/*.toml` 编译，不在人物工作区里；恢复与重放读同一份清单与对应的 `personas/*.toml`，逐项一致。

人物的一次唤醒按预备、并行回合循环、屏障提交三段进行。并发执行前，主线程通过 `LifeEngine.prepare_barrier` 为每位就绪人物分配不可变 `AgentWakeupInput`：当 `mode == "regular"` 且 `day_session is None`（当日首次唤醒或跨午夜重置后）时生成当日初始六层全量观察并附 `settled_day_events`；当 `mode == "regular"` 且 `day_session` 非 `None` 时复用已有日会话并注入基于 `day_session.last_observed_layers` 计算的 `boundary_delta_payload`；当 `mode in ("resume_search", "resume_assistant")` 时直接注入已保存的 `SuspendedLoopState`、`resume_result_payload` 与基于 `day_session.last_observed_layers` 的观察差量（若搜索或个人助手跨午夜在 `D+1` 完成则 `day_session` 为 `None`，以当日初始观察重启新日会话）。

```mermaid
flowchart TD
    Prepare["prepare_barrier 生成只读 AgentWakeupInput（regular / resume_search / resume_assistant）"] --> Loop["AgentLoop + AgentSandbox：日会话连续前缀推理与确定性 Compaction"]
    Loop --> Outcome{"退出状态"}
    Outcome -->|"suspended（search_world / ask_assistant）"| CommitSuspend["BarrierMerger 原子提交 SuspendedLoopState 与 DaySessionState，不做 save_step"]
    Outcome -->|"completed（开始动作 / continue_activity）"| MergeCheck["BarrierMerger 按 agent_id 升序核验冲突"]
    MergeCheck -->|"无冲突"| Commit["单事务落盘 DaySessionState、Compaction 事件与草稿，随后 save_step 更新 MEMORY.md"]
    MergeCheck -->|"有共享资源冲突"| Rollback["整分支回滚保留唤醒前 day_session 并置 next_decision_at = now，不写 MEMORY.md"]
```

步尾记忆落盘（`save_step`）仅在 `AgentLoop` 正常退出并经 `BarrierMerger.commit_barrier` 核验无跨人物共享资源冲突、且该人物所属草稿完成 SQLite 原子写入之后才执行：先取写入前 `MEMORY.md` 的摘要（文件还不存在时为 `null`），再渲染新视图（「身份」段是 `format_role_markdown(role)` 生成的 `role_markdown` 去掉首尾空白，「已核验经历」是本次唤醒累积的已核验经历），然后写入本唤醒收尾写下的主观条目，最后写 `MEMORY.md`。
有新建或合并的条目、或 `MEMORY.md` 的摘要变了时，在同批次登记一条 `memory_updated`（见[记录引擎](05-recording-engine.md)「事件与来源」）；两个文件的格式、视图上限与合并规则见[状态与序列化](09-io-formats.md)「人物工作区」。一旦因 `search_world` 或 `ask_assistant` 挂起（`status == "suspended"`）、因共享资源冲突整分支回滚或回合循环出错，绝不提前写入 `MEMORY.md` 或写 `memory_updated`。
人物一侧的记忆不调用模型：没有按条数或重要度触发的记忆巩固，也没有睡醒时的就寝反思，主观摘要从不更新，`MEMORY.md` 的「人物自述（未经核验）」一段恒为「暂无人物自述。」。
往日的整理由环境在零点生成的回顾承担（见「进度、待办与记忆」的「日、月、年回顾」）。

<a name="agent-回合协议"></a>
### 回合协议

`LifeAgent`（[life_agent.py](../../src/worldmock/agents/life_agent.py)）是数字人唤醒适配器，通用模型回合引擎实现在 [src/worldmock/agents/protocol](../../src/worldmock/agents/protocol) 下的 `agent_loop.py`。运行宿主为每次唤醒准备只读 `AgentWakeupInput` 与沙盒句柄 `SandboxHandle`（[engine_handle.py](../../src/worldmock/agents/protocol/engine_handle.py)，由模拟引擎的 `AgentSandbox` 实现；`worldmock.agents` 严格禁止反向导入 `runtime` 或 `simulation_engine`）：同一本地日内的跨唤醒对话流与工具加载状态由 `AgentState.day_session`（`DaySessionState`）连续维护，跨模拟时间的搜索与个人助手暂停通过序列化在 `AgentState.suspended_loop` 中的 `SuspendedLoopState`（显式携带 `kind`、`wakeup_id`、`action_id`、`activity_id`、`pending_tool_call_id`、`turn_used`、`memory_search_count` 与沙盒继续执行字段，不再冗余携带 `messages` 与 `base_layers`）无栈恢复。
实例的冻结输入见「人物身份与画像」：通过 `ModelRegistry.resolve("action", agent_id)` 取得行动阶段 `ResolvedModelBinding`，基础回合上限为 `profile.max_react_turns`，请求的 `model` 与 `max_tokens` 取 `profile.requested_model` 与 `effective_max_tokens`，思考开关取 `profile.thinking`，日内 Compaction 触发阈值为 `profile.compact_trigger_tokens`（默认 `80000`，严格小于 `int(context_window * 0.85)`），前缀缓存路由键开关为 `profile.prompt_cache_key`，容量预检用它的 `metadata`；人设层的顶层 `name` 等于对应 `personas/*.toml` 里 `name` 的原字符串，不去空白、不改写。

唤醒初始化与挂起恢复规则：
- **日初首次唤醒（`day_session is None`）**：`_WakeupRunner._init_context` 构造 `[system, init_user]` 初始日会话并按 `messages[1]` 创建对应的 `ProgressBudget(layers, meta)`。
- **同日后续唤醒与 `resume_search` / `resume_assistant`（`day_session is not None`）**：直接沿用 `day_session.messages` 前缀，按 `day_session.pending_boundary_calls` 顺序在末尾追加配对的 `role: "tool"` 差量消息（若为两个开始动作的成组退出，第一条仅带 `{"ok": true, "result": {"status": "settled", "observed_at": observed_at}}`，最后一条带完整 `boundary_delta_payload`）；因 `messages[1]` 为早期基底且与新 `progress_meta` 不对齐，初始 `budget` 必须置为 `None`（严禁以新 `progress_meta` 配合历史 `messages[1]` 或用 `fit_request` 覆盖已缓存前缀）。若 `mode in ("resume_search", "resume_assistant")`，按 `effective_turn_limit = max(max_react_turns, suspended_loop.turn_used + 1)` 授予至少一次非挂起恢复机会。

每次常规唤醒（或恢复延续）期间，所有模型回合均使用同一个确定性 `wakeup_id = f"{run_id}:wake:{current_time}:v{state.version}:a{agent_id}"`。第 t 回合的模型调用身份 `call_id` 为 `{wakeup_id}:model:{t:04d}:attempt:1`：每次调用加一，截断重试与纠错回合也不例外，三份证据的 `attempt` 恒为 1。
某一回合的回复受理了一项持续开始活动或有效开始组、受理了 `continue_activity`（返回 `terminal_exit=True, suspended=False`），或受理了 `search_world`、`ask_assistant` 进入挂起退出时，回合循环在该回合结束；已彻底废除 `can_finish_idle` 纯文本空闲退出，空 `tool_calls` 一律视为协议错误触发纠偏。若直到 `effective_turn_limit` 耗尽仍未结束或挂起，则抛出 `ProtocolError`（`LifeAgent` 外层按运行故障上报并在写回失败前模型草稿后中止）。

每个回合依次执行：

| 序 | 动作 |
| --- | --- |
| 1 | 定工具面：单次运行内所有回合（含最后一回合与截断重试回合）一律下发由 `has_assistant` 恒定决定的 `11` 个或 `12` 个原生工具定义（隐藏模式不含 `ask_assistant`，启用模式含 `ask_assistant`），绝不删减工具 |
| 2 | 组装请求字典，恰为 `model`、`messages`、`tools`、`tool_choice`、`max_tokens`、`extra_body` 六个键，依此次序：`thinking_on = profile.thinking` 跨轮保持恒定（截断重试亦不关闭思考）；当 `thinking_on` 为 `True` 时 `tool_choice` 恒为 `"auto"`，仅当 `thinking_on` 为 `False` 且处于截断重试（`last_truncated` 为 `True`）时 `tool_choice` 为 `"required"`；`extra_body` 含 `"thinking"`（`{"type": "enabled"}` 或 `{"type": "disabled"}`），且当 `profile.prompt_cache_key` 为 `True` 时仅主循环 `action` 请求额外注入 `"prompt_cache_key": f"{run_id}:a{agent_id}:{local_date}"`；请求里没有 `temperature`、`top_p`、`stream` 或重试次数 |
| 3 | **日内阈值 Compaction 与容量预检**：在调用 `fit_request` 之前，若存在压缩钩子（仅主循环 `LifeAgent` 启用）且 `len(history) > 2`，以 `prompt_token_count(request)` 计量当前草拟请求的令牌数；若 `prompt_tokens >= profile.compact_trigger_tokens`，执行确定性结构化 Compaction（算法见下文）并刷新 `self.budget`；随后经 `prompt_capacity.py` `fit_request` 校验 `request_token_count < 0.85 * context_window`（`budget is None` 时从 `request["messages"][1]` 解析层数组输出分段诊断；极端单组仍超限时仅对当前 `messages[1]` 的 `进度层` 浓缩，仍超限则抛出 `RuntimeError("model request capacity exceeded")`）。发出并留证的是预检后的请求 |
| 4 | 将 `model_request` 证据写入沙盒证据草稿列表后经模型客户端发送；客户端收到的与请求证据完全一致 |
| 5 | 发送失败时将失败证据写入沙盒证据草稿列表：`error` 是 `MODEL_SERVICE_FAILED: The model service failed before a response was available.`，`response` 只带 `protocol_feedback` 与 `transport_attempts`，再把原异常上抛，原异常的 `repr` 不进证据；主线程在中止前调用 `LifeEngine.record_failed_evidence` 补写尚未落盘的模型草稿。发送被取消时不写失败证据 |
| 6 | 发送成功时先解析、校验回复，再写 `model_response` 证据进沙盒证据草稿列表；带协议纠错时证据的 `response` 末尾追加 `protocol_feedback`，`error` 是纠错文字 |
| 7 | 回复通过校验时，历史接上一条 `assistant` 消息，按回复中的先后执行每个调用：只读工具（`recall_task_summary`、`search_memory`、`lookup_targets`）写回紧凑 JSON `tool` 消息；控制工具与被拒世界请求由 `AgentSandbox` 算出 `{"ok": true, "result": ..., "changes": ...}` 写回 `tool` 消息；受理持续开始动作、开始组或 `continue_activity` 时保留末尾 `assistant`（含 `boundary tool_calls`）并写入 `pending_boundary_calls`，通过 `sandbox.finish_wakeup` 封装 `DaySessionState` 与 `compaction_records` 后返回 `terminal_exit=True` 正常结束；受理 `search_world` 或 `ask_assistant` 则保存 `SuspendedLoopState` 与 `DaySessionState`（含 `pending_boundary_calls`）挂起退出 |
| 8 | 回复带协议纠错时，严禁向 `history` 插入第二条 `role: "user"` 消息，按下文无 `user` 纠偏规则处理并继续下一回合 |

**日内确定性 Compaction 算法（`prompt_capacity.py` 与 `life_agent.py`）**：
- **交互组划分与尾部保留**：将 `history[2:]` 解析为若干完整 `(assistant, *tool_messages)` 交互组 `G_0, G_1, ..., G_{m-1}`，绝不从组中间截断；自末尾 `G_{m-1}` 向前倒序纳入保留尾部 `tail_groups`，循环条件为 `len(tail_groups) < 6` 且加入下一组后总令牌数 `<= 16000`（若最末一组 `G_{m-1}` 自身超过 `16000` tokens，仍至少保留 `G_{m-1}` 以维持当前推理链与 `tool_call_id` 合法性）。
- **无可折叠组跳过**：若可折叠前序组 `G_0 .. G_{k-1}` 为空（`k == 0`），跳过 Compaction 并直接交由 `fit_request` 校验 `0.85 * context_window`。
- **原位保真重建与落盘**：保持 `messages[0]`（`day_session.system_prompt`）逐字节不变；调用 `self.sandbox.compact_snapshot()` 清空 `loaded_target_keys = ()`、刷新最新权威 `待办层`、`环境层`、`工具层` 与 `_delivered_layers`；保持静态 `人设层`、`记忆层.可查`、`记忆层.既往事实`（原位深拷贝紧随 `可查` 之后、`近三天` 之前）与 `记忆层.近三天` 不变，更新 `记忆层.今天` 为当日最新权威条目并依据 `AgentWakeupInput.settled_day_events` 与被折叠条目确定性生成 `"折叠摘要"`；依 `USER_LAYER_NAMES` 重建 `messages[1]` 并拼接 `*tail_messages` 构成 `[system, rebuilt_user, *tail_messages]`，同时返回新的 `ProgressBudget(rebuilt_layers, rebuilt_meta)` 刷新 `self.budget`；更新 `compaction_count += 1`、`compacted_through_seq = folded_through_seq`，并向 `SandboxOutcome.compaction_records` 写入一条记录（提交时落盘 `day_session_compacted` 环境事件与 `DAY_SESSION_COMPACTED` 运维日志）。

**消息形态与无 `user` 纠偏连续性**：
- `assistant` 消息的键依次是 `role`（`"assistant"`）、`content`（回复原值，`null` 或空串不改写）、`tool_calls`、`reasoning_content`（回复携带非 null 推理字段时原样保留，含空字符串 `""`，放在最后）；每个工具调用的键依次是 `id`、`type`（`"function"`）、`function`（`name` 与 `arguments`，`arguments` 缺省为 `"{}"`）。`tool` 消息的键依次是 `role`、`tool_call_id`、`content`（经 `render_tool_content` 渲染；`LifeAgent` 传入带黑名单检查的 `render_layer_json`）。
- 当模型回复包含结构完整且 `id` 互异的 `tool_calls`（`_pairable_calls(calls)` 为 `True` 且非 `truncated(raw)`）但发生参数校验、批次形状、看法主体或业务规则拒绝时，**无论 `thinking` 开启与否**，一律追加 `_response_assistant_message(raw)` 与配对的 `role: "tool"` 纠偏消息（将 `{**feedback.report.payload(), "instruction": FEEDBACK_INSTRUCTION}` 经 `render_tool_content` 渲染），并将局部状态 `last_truncated` 置为 `False`。
- 当模型回复为纯文本无工具调用、`choices` 为空或输出截断（`finish_reason == "length"` 且无 `tool_calls`）时，**严禁向 `history` 追加或替换 `role: "user"` 消息**。`AgentLoop` 将该次异常记入 `model_response` 证据与 `protocol_feedback` 后保持 `history` 停留在上一个合法边界不变（完整保留前缀缓存），通过局部状态 `last_truncated = truncated(raw)` 标记下一回合的 `retry` 状态（非截断异常置 `False`）并继续重发至多至 `effective_turn_limit`；耗尽仍未产生合法调用时抛出 `ProtocolError`。交给引擎或模型客户端的请求字典、消息列表与其中每条消息，交出之后都不再被原地改动。

人物一侧的三个失败阶段码指向实际调用位置，不声称失败的调用已经执行：工具服务失败是 `TOOL_SERVICE_FAILED`，明细路径 `["tool_calls", 调用位置]`，同一回复里先执行的调用已在沙盒中记录；模型证据写入失败是 `EVIDENCE_WRITE_FAILED`；模型服务失败是 `MODEL_SERVICE_FAILED`，明细路径 `["tool_calls"]`。前两种以 `RuntimeError` 抛出，模型服务失败写完失败草稿后原样上抛。

<a name="agent-llm-search-session"></a>
### LLM Search Session 与 `Fact Guard`

`LLM Search Session` 是在 `ActivityKind.SEARCH` 到达 `planned_end_at` 时由 `RunHost` 通过 `SearchSessionRunner`（位于 `src/worldmock/agents/search/`）并发执行的独立轻量级子会话，通过共享的通用 `AgentLoop` 引擎与 `ModelRegistry.resolve("search", agent_id)` 绑定的搜索模型档运行（思考开关按绑定档案 `profile.thinking` 控制、全回合恒定 4 个搜索工具、不启用日内 Compaction 钩子、不注入 `prompt_cache_key`，并使用无观察黑名单的紧凑 JSON `render_tool_content` 以允许子会话使用 `goods_id` 与 `location_id`）。

```mermaid
sequenceDiagram
    participant Host as "RunHost"
    participant Engine as "LifeEngine"
    participant Runner as "SearchSessionRunner"
    participant View as "SearchCatalogView"
    Host->>Engine: due_searches() 读取当前到期 SearchTaskSpec 与绑定只读视图
    Host->>Runner: asyncio.gather 并发运行独立子会话
    loop 最多 task.turn_budget 回合（自适应 6..32，4 个工具全程恒定）
        Runner->>View: search_goods / inspect_goods_offers / search_places
        View-->>Runner: 当前城市（地点含直达异地枢纽）且受 scoped_app_id 约束的目录检索与实时报价（回执末尾附 remaining_turns，剩 1 轮时标 wrap_up_required: true）
    end
    Runner->>View: submit_search_results(goods_ids, place_ids, summary)
    View-->>Runner: Fact Guard ID 白名单校验通过并交回 SearchSessionOutcome
    Host->>Engine: complete_searches(outcomes) 执行 Fact Guard 投影并提交事件
```

子会话与数字人主循环严格隔离开以下四个契约边界：

| 契约维度 | 精确约束 |
| --- | --- |
| 最小隔离上下文 | 仅注入 `SearchTaskSpec` 携带的 `query`、`prefer`、`scoped_app_id`、当前停留地点与所属城市 `city_id`、当地时刻、当前城市天气标签、当前整数摄氏气温 `temperature_c`、可用应用与目录品类计数；数字人 `personas/*.toml` 人设、个人记忆、`MEMORY.md` 与资金余额绝不进入搜索子会话；口味表、执念表与对应短语同样不进入：`search_goods`、`inspect_goods_offers` 回执里的行不带 `palate` 与 `craving`，两项短语只在 `complete_searches` 交还人物时附加；搜索 `summary` 只陈述客观目录事实，禁止替人物给出劝买、劝退或「建议暂不付款」类付款建议 |
| 严格工具集 | 全部定义于 [search_requests.py](../../src/worldmock/state/interaction/search_requests.py) 并遵循 `deepseek_strict_schema`（无默认值、无 JSON Schema 关键字 `minLength`/`maxLength`/`minItems`/`maxItems`/`oneOf`，且禁止未写 `^...$` 全串锚定的 `pattern`；非空白文本与标识参数统一使用 `NonBlankWireStr`，线上仅输出纯 `string` 并在本地执行严格非空白校验）：`search_goods`（限定当前城市门店及全图线上商品，含 `instant: true` 即时到账商品，`category` 同时接受内部品类键与中文品类展示名）、`inspect_goods_offers`、`search_places`（限定当前城市地点、从当前地点直达的异地枢纽及经连续路网多跳可达的异地地点，附带受 `city_wide`/`MapEdge` 约束的出行选项）与 `submit_search_results` |
| 交卷与 `Fact Guard` | 子会话严禁输出商品价格、运费、商铺评分、配送时长或可下单状态；仅通过 `submit_search_results` 提交至多 20 个合法 `goods_id` 与 10 个地点 `location_id`（`place_ids` 元素）及自然语言 `summary`；允许双列表均为空的零命中提交，此时 `summary` 必须明确说明未找到原因；提交时由 `SearchCatalogView.validate_submission` 校验（门店商品限当前城市、地点限当前城市及直达异地枢纽、且受 `scoped_app_id` 约束），交回后由 `LifeEngine.complete_searches` 执行二次 `Fact Guard` 白名单核对与实时报价/营业投影（线上 `instant: true` 商品按 `prompt_schemas.py` `_SEARCH_ROW` 输出 `"即时到账"` 途径、`store=null` 与 `delivery_fee="0 元"`） |
| 回合预算与证据归属 | `SearchTaskSpec.turn_budget` 由 `search_turn_budget(G_scope, L_scope)` 在 `[6, 32]` 确定性派生（不再读取搜索模型档 `max_react_turns`）；`_search_turn_tools` 全回合恒定下发 4 个工具定义，`_execute_search_calls` 在每轮只读查询回执末尾附带 `remaining_turns`（剩 `1` 轮时标 `wrap_up_required: true`）；耗尽仍未交卷则抛出 `ProtocolError("Search session turn budget exhausted")` 并由 `record_failed_evidence` 将 `occurred_at == 0` 的草稿对齐当前 `state.current_time` 落盘；每次模型请求与响应草稿均在信封标明 `EventDraft.activity_id = search_activity_id` 且 `data.purpose = "search_session"` |

<a name="agent-assistant-session"></a>
### 个人助手子会话（`AssistantSessionRunner`）与混合式 `Fact Guard`

个人助手子会话是在 `ActivityKind.ASSISTANT` 到达 `planned_end_at` 时由 `RunHost` 通过 `AssistantSessionRunner`（位于 `src/worldmock/agents/assistant/`）并发执行的独立多轮参谋子会话。它与 `SearchSessionRunner` 共用通用 `AgentLoop` 及 `SubSessionEvidenceCollector`（位于 `src/worldmock/agents/protocol/agent_loop.py`），通过 `ModelRegistry.resolve_assistant(app_id, agent_id)` 路由至专属模型档案运行（`call_kind = "assistant"`、`call_id = "{action_id}:assistant:{turn:04d}:attempt:1"`、`max_turns = task.turn_budget`、思考开关按所绑定档案 `thinking` 布尔开关控制、`prompt_cache_key = None`、`purpose = "assistant_session"`、`activity_id = task.activity_id`），并经抽象只读协议 `AssistantContextHandle`（位于 `src/worldmock/agents/protocol/engine_handle.py`）与模拟引擎 `AssistantContextView` 交互。

```mermaid
flowchart LR
    Init["assistant_user_message 轻量当前处境快照 (~1.5k 至 2.5k 字)"] --> Loop["AssistantSessionRunner (AgentLoop)"]
    Loop --> Batch{"单轮输出批次检查"}
    Batch -->|"混批或空工具"| ErrBatch["返回 TOOL_CALL_REQUIRED 协议反馈"]
    ErrBatch --> Loop
    Batch -->|"只读工具组 (query_memories / query_footprints / 目录三工具)"| ReadView["AssistantContextHandle 只读执行并返回脱敏 JSON"]
    ReadView --> Loop
    Batch -->|"单条 submit_assistant_reply"| GuardIn["循环内 Fact Guard：校验非空白、无十六进制内部串与 ID 白名单"]
    GuardIn -->|"含未知或越界 goods_id / place_id"| ErrFact["返回 ASSISTANT_FACT_INVALID 工具错误供剩余回合修正"]
    ErrFact --> Loop
    GuardIn -->|"合法通过（纯问答允许空引用列表）"| Outcome["产出 AssistantSessionOutcome 交 complete_assistants 投影权威卡片"]
```

子会话首条 `user` 消息由 `assistant_user_message(task: AssistantTaskSpec)`（位于 `src/worldmock/agents/assistant/assistant_prompt.py`）组装单对象 JSON 并经 `render_layer_json` 序列化（强制执行 `FORBIDDEN_OBSERVATION_KEYS` 黑名单校验，严禁出现 `app_id`、`goods_id`、`location_id`、`activities`、`balance_fen`、`persona_views` 等内部键）：

| 顶层键名 | 类型 | 内容与脱敏规则 |
| --- | --- | --- |
| `app_name` | `str` | 当前打开的个人助手应用显示名（如 `"ChatGPT"`、`"Claude"`） |
| `thread_turn` | `int` | 当前会话轮次号（`>= 1`） |
| `new_chat` | `bool` | 本次提问是否开启全新会话 |
| `turn_budget` | `int` | 子会话最大模型回合数（取所路由模型档 `max_react_turns`） |
| `prior_turns` | `list[dict]` | `new_chat = False` 时按序携带滑窗内各轮 `{"turn", "asked_at", "prompt", "reply", "referenced_goods", "referenced_places"}`（商品与地点均转为显示名，不含内部 ID）；首轮或 `new_chat = True` 为 `[]` |
| `persona` | `dict` | `copy.deepcopy(task.persona_role)`，即与 `生活决策` 逐字节相同的统一静态 `Role` 字典，原样通过 `render_layer_json` 脱敏黑名单校验 |
| `environment` | `dict` | 含 `observed_at`、`local_date`、`weather`、`temperature_c`（整数摄氏度，在途锚定目的城）、`position`（停留 `{"mode": "stay", "place": display_name}` 或在途 `{"mode": "transit", "origin", "destination", "method", "eta", "remaining"}`）、`duty`、`tomorrow`、`body`（四项体感分级文字，严禁数值）、`palate`（当前胃口两张清单）、`craving`（当前心念两张清单）与 `balance`（`money_phrase` 可读元字符串）；助手提示词同时明示商品目录 `summary` 只是概要卡片，不因未展开合同细则而机械劝退人物心仪且可承受的消费，同时仍严守防幻觉底线绝不编造未登记条款 |
| `todo` | `dict` | 含 `ongoing_activities`、`paused_activities`、`day_plan`、`errands` 与剥离 `order_id` 的 `in_transit_orders` |
| `open_apps` | `list[str]` | 目录全部可下单应用显示名列表 |
| `category_overview` | `dict[str, int]` | 各商品品类中文名到商品总数的映射 |
| `prompt` | `str` | 数字人本次发来的提问或追问原文 |

子会话全回合恒定挂载 `ASSISTANT_SESSION_MODELS` 六个严格工具（定义于 `src/worldmock/state/interaction/assistant_requests.py`，全部必填无默认值，符合 `deepseek_strict_schema`，非空白文本与标识字段使用 `NonBlankWireStr` 不下发裸正则，仅固定格式字段保留 `^...$` 全串锚定 `pattern`，并计算 `assistant_prompt_sha256()` 与 `assistant_tool_schema_sha256()`）：

| 工具名 | 请求模型 | 参数与职责边界 |
| --- | --- | --- |
| `query_memories` | `QueryMemoriesRequest` | `category`（饮食/工作/生活/全部）、`time`（`MEMORY_TIME_PATTERN`）、`keyword`（`<= 40` 字、`<= 4` 词或 `null`）、`include_views: bool`；只读检索本人已发布记忆与脱敏 `views`，不受主循环三次上限限制 |
| `query_footprints` | `QueryFootprintsRequest` | `domain`（`purchases` / `stays` / `app_usage` / `activities`）、`start_date`、`end_date`、`keyword`（`1..100` 字或 `null`）、`limit`（`1..50`）、`offset`（`>= 0`）；返回区间汇总 `summary` 与脱敏分页 `items`（投影规则见[模拟引擎](04-simulation-engine.md#simulation-engine-个人助手)） |
| `search_goods` | `SearchGoodsRequest` | 直接单源复用 `state/interaction/search_requests.py`，按 `anchor_location_id` 检索同城或目的地城市门店商品及全图线上商品；候选次序与搜索相同，回执里的行不带 `palate` |
| `inspect_goods_offers` | `InspectGoodsOffersRequest` | 直接单源复用 `search_requests.py`（`1..20` 个去重 `goods_id`），试算实时单价、运费、营业状态与在途 `buyable_in_transit` |
| `search_places` | `SearchPlacesRequest` | 直接单源复用 `search_requests.py`，按 `anchor_location_id` 检索同城及直达异地枢纽的营业时段、可用单元与实时出行方案 |
| `submit_assistant_reply` | `SubmitAssistantReplyRequest` | `reply`（去首尾空白 `1..2000` 字自然语言解答，严禁含八位以上十六进制串 `contains_hex_identity`）、`referenced_goods_ids`（`0..10` 项去重）、`referenced_place_ids`（`0..10` 项去重）；通过循环内 `Fact Guard` 白名单核验后结束子会话 |

单轮模型回复必须全为前五个只读工具的并行调用，或单独一条 `submit_assistant_reply`；混批或无工具调用在循环内返回 `TOOL_CALL_REQUIRED`。若在 `turn_budget` 耗尽前仍未合法交卷，直接抛出 `ProtocolError("Assistant session turn budget exhausted")` 并将已产生的模型请求与响应草稿挂在 `error.evidence_drafts` 供 `RunHost` 补写落盘，绝不合成兜底回答。

<a name="agent-content-filter"></a>
### 按需内容过滤与重抽（`ContentFilterRunner`）

按需内容过滤与重抽运行器位于 `src/worldmock/agents/content_filter/`（`__init__.py`、`filter_prompt.py`、`filter_session.py`），严格遵守 `worldmock.agents` 绝不导入 `runtime` 或 `simulation_engine` 的边界，仅消费 `state/decisions/content_filter.py` 定义的 `ContentFilterTaskSpec` 并返回 `ContentFilterOutcome`。它以恒定 `O(1)` 短上下文（单批约 `1.5k` tokens）与无状态隔离会话运行，绝不污染主 `日会话` 消息流与前缀缓存。

```mermaid
flowchart TD
    Task["ContentFilterTaskSpec（1 至 4 批互不相交候选，每批至多 12 条）"] --> BatchLoop["外层批次遍历 batch_index = 0..len(candidate_batches)-1"]
    BatchLoop --> Call["构造六键请求（不写 prompt_cache_key）并调用 submit_content_filter"]
    Call --> Check["四道关口核验：工具提取 · Schema · Fact Guard 闭集 · 通道模式一致"]
    Check -->|"不合法且未耗尽 content_filter_validation_max_retries"| Retry["附英文纠错反馈重试当前批"]
    Retry --> Call
    Check -->|"不合法且重试耗尽"| FailClosed["挂已收集 evidence_drafts 并抛 ProtocolError（零静默回退）"]
    Check -->|"合法且 mode == empty"| HasNext{"存在下一批?"}
    HasNext -->|"是"| BatchLoop
    HasNext -->|"否"| EmptyOut["返回 mode = empty 与全批次证据草稿"]
    Check -->|"合法且 mode 为 push / single / browse"| OkOut["立即返回 ContentFilterOutcome 交主线程二次 Fact Guard 核验"]
```

核心契约边界如下：

| 契约维度 | 精确约束 |
| --- | --- |
| 模型路由与六键请求 | 通过 `ModelRegistry.resolve("content_filter", task.agent_id)` 解析绑定档案；请求恰为 `model`、`messages`、`tools`、`tool_choice`、`max_tokens`、`extra_body` 六键（`tool_choice = "auto" if binding.profile.thinking else "required"`，`extra_body = {"thinking": {"type": "enabled" \| "disabled"}}`，绝不写 `prompt_cache_key`） |
| 唯一严格工具与双指纹 | 仅挂载 `submit_content_filter`（模型 `SubmitContentFilterRequest(ToolRequestModel)`，字段 `selected_ids`、`mode`、`reason` 全部必填无默认值，非空白字符串与标识列表使用 `NonBlankWireStr` 线上仅输出纯 `string`、零裸 `pattern`，中文用途描述）；`content_filter_prompt_sha256()` 与 `content_filter_tool_schema_sha256()` 恒定纳入运行清单 `ModelIdentity` |
| 单批用户载荷 | `filter_user_payload(task, batch_index)` 固定输出 `channel`、`app_name`、`local_date`、`local_clock`、`location_name`、`in_transit`、`intent`、`self_note`、`persona_brief`、`prior_facts`、`recent_memory`、`world_context`、`batch_index`、`total_batches` 与 `candidates`（单批至多 `CONTENT_FILTER_BATCH_SIZE = 12` 条）；其中 `world_context` 来自 `config.toml` 可选配置，数字人主循环永远不可见 |
| 四道核验关口与通道约束 | 依次核验工具参数提取 -> `SubmitContentFilterRequest` 严格校验（`selected_ids` 去重、`empty` 必为空、`push`/`single` 恰 `1` 条、`browse` 为 `1..5` 条） -> **`Fact Guard` 闭集核验**（全部 `selected_ids` 必须属于当批 `{c.content_id for c in batch}`） -> **通道模式一致**（`app_push` 只许 `push \| empty`；`interact` 只许 `single \| browse \| empty`，且 `task.intent is not None` 时严禁 `browse`、仅许 `single \| empty`） |
| 协议重试与批次 Reroll | 内层协议或 Fact Guard 失败时最多重试 `binding.profile.content_filter_validation_max_retries` 次（默认 `3`，范围 `0..5`），耗尽先写英文错误日志并挂已收集 `evidence_drafts` 抛 `ProtocolError("Content filter output validation retries exhausted")`；外层当批次合法返回 `mode == "empty"` 时自动切换下一互不相交批次（至多 `1 + CONTENT_FILTER_MAX_REROLLS = 4` 批），全部耗尽后交回 `mode == "empty"` 由主线程分别执行 `app_push` 静默不推或 `interact` `ContentFilterEmptyError` 业务拒绝 |
| 过滤权责与方向匹配边界 | `CONTENT_FILTER_SYSTEM_PROMPT` 明确 `recent_memory` 仅用于核验客观因果前置（如症状、检索、下单、约定）与一次性动作防重，严禁引用人物早先的主观自述或收尾打算（如「先停音乐」「准备休息」）替人物否决当前主动发起的 `interact`（尤其是 `intent = null` 的休闲浏览）；在 `interact` 通道下，由于人物看不见目录具体标题清单，非空 `intent` 属方向性主题或功能意向，只要当批候选在核心主题或用途上契合、满足时间与客观前置且未触发明确排除条件，即应选出最贴近的 `1` 条返回 `mode = "single"` 而非因载体或颗粒度差半步整批判空 |
| 确定性 `call_id` 与证据草稿 | `interact` 使用 `f"{task.action_id}:content-filter:b{batch_index}:attempt:{attempt}"`，`app_push` 使用 `f"{task.scheduled_id}:content-filter:b{batch_index}:attempt:{attempt}"`；草稿 `occurred_at` 强制占位 `0`（绝不填未来 `task.occurred_at`），正常提交由主线程覆写为当刻 `current_time`，异常中止由 `record_failed_evidence` 对齐至已提交 `state.current_time`（支持 `app_push` 通道 `wakeup_id = None`、`action_id = None`） |
