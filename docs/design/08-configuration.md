<a name="configuration"></a>
# WorldMock 产品设计说明书 — 配置

<a name="configuration-职责与边界"></a>
## 职责与边界

一份环境包描述一个世界、至少一名数字人与一次运行。`personas/*.toml` 目录承担全员人物声明来源，
`config.toml` 是唯一运行配置来源。目录格式归[资源引擎](03-resource-engine.md)，
运行行为归[模拟引擎](04-simulation-engine.md)，输入身份与恢复归[I/O 格式](09-io-formats.md)。

```mermaid
flowchart LR
    Personas["personas/*.toml"] --> Load["严格纯加载"]
    Config["config.toml"] --> Load
    Catalog["catalog/"] --> Load
    Load --> Metadata["实际服务元数据核验"]
    Metadata --> World["内存地图与多人初始状态"]
    World --> Run["构造全员人物卡片并创建运行"]
```

环境包根目录下允许的条目为严格闭集 `{"catalog", "personas", "config.toml"}`：根目录下存在旧式 `persona.toml` 或未知文件、或 `personas/` 下包含非 `.toml` 文件及子目录时均以 `ENVIRONMENT_STALE_FILE` 拒绝；出现符号链接时以 `ENVIRONMENT_IDENTITY_MISMATCH` 拒绝。
`personas/*.toml` 的 `schema_version` 为严格整数 `4`，`config.toml` 的 `schema_version` 为严格整数 `5`；
写其他值的文件直接拒绝，没有读取旧格式的分支。所有声明文件都须采用 UTF-8 无 BOM、只用 LF。
文件、编码、解析、类型、未知字段、范围与卡片文本超长的失败在创建世界和运行资产前拒绝。
输入按原字节冻结 SHA-256（全员人物各自登记于 `persona_sha256s`），不规范化后计算。纯加载不请求生成模型、不创建资产。
所有输入失败以英文记录，人物输入使用 `PERSONA_INVALID`，运行配置使用 `RUN_CONFIG_INVALID`。
地点引用使用资源引擎规定的登记码。

<a name="configuration-人物声明"></a>
## 人物声明

`personas/` 目录按 ASCII 文件名升序存放 `*.toml` 人物文件（至少一个文件，缺目录或无 `.toml` 文件均以 `PERSONA_INVALID` 拒绝）。每个 `.toml` 是一张由数据集作者直接填写的表：除了人物的初值和工作安排，它还带着完整的人物卡片。
引擎不从 `background_story` 推出任何字段，没有缺省值；标「必填」的键缺一个就拒绝加载。全员的 `agent_id` 以及去除首尾空白后的 `name.strip()` 必须全局唯一，出现重复则在重复声明所在文件报 `PERSONA_INVALID`。

| 字段 | 必填 | 规则 |
| --- | --- | --- |
| `schema_version` | 必填 | 严格整数 `4` |
| `agent_id`、`name` | 必填 | 全局唯一正严格整数身份与去除首尾空白后全局唯一的非空白姓名 |
| `background_story` | 必填 | 非空文字；零点计划原样读它，引擎不从中抽取任何字段，不限最短长度 |
| `health_habits`、`social_style` | 可省略 | 生活习惯与社交风格散文，零点计划原样读 |
| `home_location`、`initial_location` | 必填 | 目录中实际地点的完整显示名；住处必须标为住宿地点，起点可与住处不同 |
| `initial_balance_fen` | 必填 | 非负严格整数分 |
| `initial_relaxation_need`、`initial_social_need` | 必填 | 有限数，范围 `[0,1]` |
| `social_need_growth_per_hour` | 必填 | 有限数，范围 `[0.02,0.10]`；清醒时社交需要每小时的自然增长 |
| `chronotype_midsleep` | 必填 | 有限数，`0 ≤ 值 < 24`；自由日的睡眠中点，困意的昼夜阈值用它 |
| `sleep_need_hours` | 必填 | 有限数，`7 ≤ 值 ≤ 9`；每天需要睡多久，欠觉公式用它 |
| `wake_window`、`leave_home_window`、`lunch_window`、`dinner_window`、`bedtime_window` | 必填 | 时段，见下文；起床、出门、午饭、晚饭、开始就寝 |
| `leave_work_window`、`arrive_home_window` | 可省略 | 时段；不写表示没有固定的下班或到家时刻，与 `work_schedule` 写没写无关 |
| `coping` | 必填 | 压力时做什么，1 到 60 个字符 |
| `identity` | 必填 | 表：`age` 严格整数，不设范围；`occupation` 1 到 20 个字符，`living_arrangement` 1 到 30 个字符 |
| `situation` | 必填 | 表：`busy_this_week`、`cares_about` 各 1 到 60 个字符 |
| `relationships` | 必填 | 数组，0 到 4 项；每项 `name_or_appellation`、`role` 各 1 到 12 个字符，`intimacy` 严格整数 0 到 30，`channels` 是 1 到 3 项非空白文字 |
| `habits` | 必填 | 数组，0 到 5 项；每项 `trigger` 1 到 30 个字符，`response` 1 到 40 个字符，`time_window` 是时段 |
| `tastes` | 必填 | 表：`content_genres` 至多 6 项，`food_preferences` 至多 6 项，`media` 至多 4 项，每项是非空白文字；`repeat_fatigue`（重样厌倦度）与 `familiar_attachment`（熟店依恋度）必填，各取 `none`、`low`、`medium`、`high` 之一，没有缺省值。每一档对人物写成哪句话见[人物](06-agent.md)「人物身份与画像」，每一档的数值见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」 |
| `body` | 必填 | `mass_kg`、`initial_energy_kcal`、`initial_sleep_debt_hours`；有限合法初值，能量不超过系统上限 |
| `work_schedule` | 可省略 | `workplace` 为完整地点显示名，`weekly` 为班次，`exceptions` 为日期覆盖 |

时段写成两个数的数组 `[起点, 终点]`，单位是自午夜起的小时，18.25 就是 18:15；不要求落在任何格点上，也不要求是整分钟。
每个时段只检查一条：恰好两个有限数，起点小于终点。越过午夜的时刻可以写成大于 24 的小时数，
人物看到的是钟面时刻（24.5 显示为 0 点半）。时段之间不做任何先后或重叠检查，也没有 24 小时或 30 小时的上界和跨度上限：
`bedtime_window = [5.0, 7.0]`、早于或压着晚饭的就寝、`leave_work_window = [25.0, 25.5]` 都能加载，并照写的样子显示给人物。
`channels` 写平时怎样联系这个人，例如「电话」「微信」「见面」；用词由数据集决定，引擎不设闭集，每项只要求是非空白文字，
重复的词也原样保留。关系在卡片文本里写成「渠道、渠道联系」，所以至少写一项；至多三项是提示容量依赖的条数上限。
数组可以为空的只有 `relationships`、`habits` 和 `tastes` 的三个数组，空数组也必须写出来。

保留的检查只有表的格式和计算要用的：类型、必填、数值范围（睡眠中点、睡眠需要、社交需要增长是公式的定义域，
亲密度是分档的定义域）、两个口味档位的四档取值、提示容量依赖的条数与字数上限和卡片文本的 600 汉字上限，以及时段的那一条。
年龄不进任何计算，只照写进人设层和卡片文本，所以只要求是严格整数，写多大由数据集负责。
条数与字数上限各管一个字段，合起来仍可能超过 600 汉字，口味数组里的词也没有单独的字数上限；
所以加载时用整张表构造一次卡片文本并数汉字，超过 600 就拒绝。这一步是纯计算，不调用模型，
文本怎样组成见[人物](06-agent.md)「人物身份与画像」。饭点加成按钟面读时段，对任何合格的时段都有定义，
所以不为它另加范围检查，见[交换引擎](02-exchange-engine.md)「身体共同结算」。

未知字段、类型不符、缺少必填字段、取值越界和卡片文本超长在加载时以 `PERSONA_INVALID` 拒绝，`path` 指向对应文件 `personas/<filename>.toml`，
`reason` 先写出错字段的点分路径，没有改法字段。路径只由字段名、表的键和数组下标组成，
例如 `work_schedule.exceptions.2026-01-05`：

| 情形 | `reason` |
| --- | --- |
| 缺少必填字段 | `<字段> is required`，例如 `identity.age is required` |
| 未知字段 | `<字段> is not a persona field` |
| 时段不合格 | `<字段>: must be two finite hours with start < end`，习惯的时段写成 `habits.0.time_window` |
| 其余类型或取值错误 | `<字段>: <英文说明>`；`schema_version = 3` 得到 `schema_version: Input should be 4`，`tastes.repeat_fatigue = "mid"` 得到 `tastes.repeat_fatigue: Input should be 'none', 'low', 'medium' or 'high'` |
| 初始能量超过系统上限 | `initial energy exceeds maximum energy` |
| 卡片文本超过 600 汉字 | `persona card render exceeds budget: <汉字数> hanzi > 600 (input-side problem, not truncated)`，不带字段路径 |

一次只报告第一处，卡片文本的长度在各字段都合格之后才数。文件本身读不出来（缺失、不是 UTF-8 无 BOM 与 LF、不是合法 TOML）时用文件级的原因，不带字段路径；
顶层出现已删除的旧模板字段时原因是 `legacy template fields are deleted, merge them into the card: [...]`。
卡片怎样由这些字段构造和怎样显示归[人物](06-agent.md)「人物身份与画像」。

人物不声明联系人、邮件、账单、工资、工作内容指派、车辆归属、专用燃油初值或种子。
删除 `entertainment_need` 与 `mood_valence` 的两套心理初值；身体结算与体感规则归交换引擎。
旧模板字段在人物解析入口明确拒绝，不接受纯文本或任意映射画像输入。

工作班次沿用日内分钟 `starts`、`ends`、`breaks`，半开且不跨日，休息时段在班次内、升序、不重叠。
`weekly` 使用星期键 `"0"` 至 `"6"`，未声明的日子不当班；`exceptions` 使用规范 ISO 日期，
声明一个班次覆盖当天，空数组表示休息。TOML 不使用 null，也不增加独立休息日配置。
哪天上班只看 `weekly` 与 `exceptions`，不读运行配置的 `calendar`，也不从内容推断人物是否在岗。
`exceptions` 改了某天上不上班时，人物那天的上班安排带一句说明；条件与写法见[人物](06-agent.md#agent-环境层-duty)。

<a name="configuration-运行配置"></a>
## 运行配置

| 字段 | 规则 |
| --- | --- |
| `schema_version` | 必填，严格整数 `5`；写其他值（含旧版 `4`）以 `RUN_CONFIG_INVALID` 拒绝，原因是 `schema_version: Input should be 5`，没有写时原因是 `schema_version is required` |
| `seed` | 唯一严格整数种子，不限整数范围；所有随机流由它派生 |
| `timezone` | 有效 IANA 时区 |
| `start_time`、`stop_time` | TOML 原生带偏移日期时间；按自身偏移整点，偏移与时区一致，停止晚于开始 |
| `activity_feedback_seconds` | 现行身体与活动结算间隔 |
| `reconsideration_interval_seconds` | 唯一常规重估间隔，不再区分空闲与承诺 |
| `progress_report_interval_seconds` | 活动进展播报间隔 |
| `calendar` | 现行特殊日期声明；不保留场景副本 |
| `models` | 具名模型档非空字典 `[models.<profile_id>]`，见下节 |
| `model_routing` | 多维阶段与应用路由器 `[model_routing]`（含可选 `assistant` 与 `[model_routing.assistant_apps]`）及人物级覆盖表 `[model_routing.agent_overrides."<agent_id>"]`，见下节 |

彻底删除场景、环境钉、第二份目录路径、评估种子、`max_same_moment_decisions`、单一顶层 `model` 表，以及退役的商品轮转三项配置键（`candidate_presentation_limit`、`rotation_quota_ratio`、`rotation_stale_seconds`；`config.toml` 中出现上述字段直接以 `RUN_CONFIG_INVALID` 拒绝）。

<a name="configuration-模型配置"></a>
## 模型配置与凭据

模型身份、思考开关、输出预留、重试预算与回合预算按具名模型档集中定义在 `[models.<profile_id>]`（`ModelProfileConfig`），并通过 `[model_routing]`（`ModelRoutingConfig`）按四个常驻必填阶段（`MODEL_STAGES = ("action", "search", "plan_day", "digest")`）、可选个人助手阶段及应用映射（`assistant`、`[model_routing.assistant_apps]`）与可选人物级覆盖表 `[model_routing.agent_overrides."<agent_id>"]`（`ModelStageOverride`，覆盖集合 `OVERRIDE_MODEL_STAGES = ("action", "search", "assistant", "plan_day", "digest")`）完成绑定。

```mermaid
flowchart TD
    Start["加载 catalog 与 config.toml (schema_version = 5)"] --> HasApps{"catalog.assistant_app_ids 非空?"}
    HasApps -->|"为空（隐藏模式）"| CheckOmit{"has_assistant_routing(model_routing) 为假?"}
    CheckOmit -->|"否（残留 assistant / assistant_apps / agent_overrides.*.assistant）"| ErrDangling["报 RUN_CONFIG_INVALID：无个人助手环境禁止残留助手路由"]
    CheckOmit -->|"是"| ValidHidden["准入通过：仅冻结 {action, search}"]
    HasApps -->|"非空（启用模式）"| CheckKeys{"assistant_apps 键集包含于 assistant_app_ids?"}
    CheckKeys -->|"否（含未知或非个人助手 app_id）"| ErrKey["报 RUN_CONFIG_INVALID：指明未知个人助手 app_id"]
    CheckKeys -->|"是"| CheckPairs{"每位人物与每个个人助手 app_id 三级解析均命中 [models.*]?"}
    CheckPairs -->|"否"| ErrMissing["报 RUN_CONFIG_INVALID：存在无法解析模型档的个人助手绑定"]
    CheckPairs -->|"是"| ValidEnabled["准入通过：核验全部激活档案并冻结 {action, search, assistant}"]
```

| 模型类与位置 | 字段 | 必填或默认、范围 |
| --- | --- | --- |
| `ModelProfileConfig` | `provider` | 必填，实际协议身份 `openai_compatible` |
| `ModelProfileConfig` | `base_url`、`requested_model` | 必填，实际服务端点与精确模型身份（`requested_model` 含非空白字符） |
| `ModelProfileConfig` | `api_key_env` | 必填，匹配 `^[A-Za-z_][A-Za-z0-9_]*$` 的进程环境变量名称；缺失或空值失败，不寻找凭据文件 |
| `ModelProfileConfig` | `metadata_url` | 必填，同一模型服务的显式元数据接口 |
| `ModelProfileConfig` | `context_window` | 必填严格整数，至少 `262144`，声明最低上下文要求 |
| `ModelProfileConfig` | `thinking` | 必填严格布尔值，控制请求 `extra_body.thinking` 开关与思考内容校验 |
| `ModelProfileConfig` | `max_output_tokens` | 必填正严格整数，模型档单次请求输出预留上限；实际有效值 `effective_max_tokens(max_output_tokens, metadata)`（服务端返回 `max_output_tokens` 时取两者较小值，未返回时取模型档 `max_output_tokens` 且不得超过服务端总容量） |
| `ModelProfileConfig` | `compact_trigger_tokens` | 默认 `80000`，严格整数 `>= 16384`，日内 Compaction 触发阈值；`validate_compact_trigger` 校验严格满足 `compact_trigger_tokens < int(context_window * 0.85)`，不成立抛出 `ValueError("compact_trigger_tokens must be strictly less than int(context_window * 0.85)")` 并统一映射为 `EnvironmentInputError("config.toml", "RUN_CONFIG_INVALID", reason)` |
| `ModelProfileConfig` | `prompt_cache_key` | 默认 `false`，`strict=True` 下仅接受严格布尔值；为 `true` 时仅主循环 `action` 请求在 `extra_body` 内注入 `"prompt_cache_key": f"{run_id}:a{agent_id}:{local_date}"` |
| `ModelProfileConfig` | `max_retries` | 默认 `0`，严格整数 `0–10`，可重试非传输服务拒绝；限流 429 用尽后停放重发 |
| `ModelProfileConfig` | `transport_max_retries` | 默认 `3`，严格整数 `0–10`，连接、超时（含单次发送整次期限）与服务暂不可用；用尽后停放重发 |
| `ModelProfileConfig` | `max_react_turns` | 默认 `16`，严格整数 `1–64`，单次主活动唤醒或单次个人助手子会话最大模型回合预算（搜索子会话回合预算按当次可达商品与地点规模在 `6–32` 间自适应派生，不读取该字段） |
| `ModelProfileConfig` | `reflection_validation_max_retries` | 默认 `3`，严格整数 `0–5`，日、月、年回顾输出校验重试；用完时没通过的类记为 `null` 并列入 `fallback`，运行继续，不是运行故障 |
| `ModelProfileConfig` | `day_plan_validation_max_retries` | 默认 `3`，严格整数 `0–5`，日计划输出校验重试 |
| `ModelRoutingConfig` | `action`、`search`、`plan_day`、`digest` | 必填非空白字符串，各自指向 `[models.*]` 中的一个模型档键 |
| `ModelRoutingConfig` | `assistant` | `str \| None = None`，个人助手阶段默认模型档键；目录无个人助手 app 时必须省略 |
| `ModelRoutingConfig` | `assistant_apps` | 可选字典 `dict[str, str] = {}`，键为已登记个人助手 `app_id`，值为 `[models.*]` 模型档键；目录无个人助手 app 时必须为空 |
| `ModelRoutingConfig` | `agent_overrides` | 可选字典，键必须为规范正整数字符串（如 `"2"`，满足 `key.isascii() and key.isdigit() and int(key) > 0 and str(int(key)) == key`）且对应存在的 `agent_id` |
| `ModelStageOverride` | `action`、`search`、`assistant`、`plan_day`、`digest` | 各为 `str \| None = None`，至少提供一个非空配置段名称，覆写对应人物在该阶段的模型档；目录无个人助手 app 时 `assistant` 必须省略 |

个人助手模型档案按 `resolve_assistant_profile_id(routing, app_id, agent_id)` 严格依以下三级优先级返回首个非空档案名：
- **人物级覆盖**：`routing.agent_overrides.get(str(agent_id)).assistant`；
- **应用级覆盖**：`routing.assistant_apps.get(app_id)`；
- **阶段默认**：`routing.assistant`。

`load_environment` 与 `validate_environment` 统一调用 `validate_assistant_routing(config, personas, catalog)` 执行双向准入交叉校验：
- 当 `catalog.assistant_app_ids` 为空且 `has_assistant_routing(config.model_routing)` 为真（配置了非空 `assistant`、`assistant_apps` 或任一 `agent_overrides.*.assistant`）时，以 `RUN_CONFIG_INVALID` 拒绝（`model_routing must omit assistant settings when catalog has no assistant apps`），防止残留悬空配置；
- 当 `catalog.assistant_app_ids` 非空时，`set(routing.assistant_apps) - set(catalog.assistant_app_ids)` 非空即报 `RUN_CONFIG_INVALID` 指明未知个人助手 `app_id`；随后对每位已加载人物与每个 `app_id in catalog.assistant_app_ids` 核验 `resolve_assistant_profile_id(routing, app_id, persona.agent_id) is not None`（若 `validate_environment` 中人物文件本身校验失败未产出人物列表，仍对每个 `app_id` 核验 `app_id in routing.assistant_apps or routing.assistant is not None` 以一次报齐配置错误），不满足时报 `RUN_CONFIG_INVALID`。

`referenced_profile_ids(routing)` 按稳定顺序去重收集四项常驻阶段、非空 `routing.assistant`、按键排序的 `routing.assistant_apps` 值及按人物编号升序遍历 `OVERRIDE_MODEL_STAGES` 的全部非空覆盖档案名。`ModelProfileConfig` 与 `ModelRoutingConfig` 的键只有上表这些：人物卡片不经模型，没有给它用的校验预算，写 `persona_validation_max_retries` 就是未知字段；`referenced_profile_ids(routing)` 引用不存在的模型档或 `agent_overrides` 指向未登记人物时，均以 `RUN_CONFIG_INVALID` 拒绝。
凭据值不进入文件、清单、提示或日志。两类服务重试由模型客户端的同一个发送循环计数，每次失败只消耗一类预算，计数内的
退避：传输失败第 n 次（从 0 起）等 `2·2ⁿ` 秒；限流 429 只按 litellm 的 `RateLimitError` 类型判定，等 `2ⁿ` 秒、至多 60 秒，不短于服务给出的 `Retry-After`；其他普通失败计数内立即重发；错误文字不参与判定。

计数用尽后，传输失败与限流 429（按类型判定）不使运行失败而是停放：同一请求原样重发，两次发送之间按同一指数退避、
至多 120 秒（429 不短于 `Retry-After`），从停放开始至多十二小时；无论计数内还是停放中，任何一次等待长于十二小时都立即
失败。十二小时、120 秒与整次期限都是引擎常量，随代码身份冻结，不在配置档里，也不是命令行参数。
停放期间模拟时间不前进，发送的字节与第一次相同，所以停放过的运行与一次没断网、拿到同样回答的运行结算相同。
十二小时内仍未成功才失败，错误写明发送次数、耗时、最后的错误类型和根因异常链（只有类型名，不含服务返回的正文）；
不合成成功或跳过模拟时间。

其他普通失败（含 HTTP 502 `BadGatewayError`）在 `max_retries` 用尽后失败；鉴权与参数错误立即失败；底层隐式重试关闭：每次发送显式传 SDK 重试 0 次与请求超时 300 秒，两项均为引擎常量（不传时 litellm 会分别用 2 次与 600 秒）。
每次发送受整次期限约束：120 秒加请求 `effective_max_tokens` 每个 7.5 毫秒。到期按
传输超时计，重发同一请求；这是同一请求会得到新回答的唯一情形，只在服务卡住时发生。
输出纠正是新的逻辑请求，各自受同一规则约束。

<a name="configuration-模型客户端"></a>
### 模型客户端与模型注册表

模型通道由 [model_registry.py](../../src/worldmock/configuration/model) 提供的 `ModelRegistry` 与 `src/worldmock/configuration/model/model_client.py` 中的 `ModelClient` 共同承载：人物主唤醒、搜索子会话、零点计划与日/月/年回顾统一通过 `ModelRegistry.resolve(stage, agent_id)`（二维 `ModelStage = Literal["action", "search", "plan_day", "digest"]`）获取冻结 `ResolvedModelBinding(profile_id, profile, metadata, client, effective_max_tokens)`；个人助手子会话通过专用方法 `ModelRegistry.resolve_assistant(app_id, agent_id)` 按三级优先级解析返回 `ResolvedModelBinding`（未命中或不在已冻结绑定中时记录英文错误日志并抛 `IntegrityError`）；构造与关闭时机见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」。
`ModelRegistry` 内部按 `(profile.base_url, profile.api_key_env, profile.max_retries, profile.transport_max_retries)` 键复用共享 `ModelClient` 连接池，并在运行结束或异常清理时通过 `async def close()` 统一关闭全部连接。
`ModelClient` 直接调用 `litellm.acompletion`，不经 Router，也不用 litellm 的客户端缓存：构造时建一个 OpenAI SDK 异步网络客户端（SDK 重试 0 次、超时 300 秒），每次发送作为 `client=` 传入，关闭时关掉它。
两类重试次数从对应的冻结 `StageProfileIdentity`（存于运行清单 `model_identity.profiles`）读取并在构造时校验，不是 `0–10` 的严格整数时以 `Model retry budgets must be integers in [0, 10]` 拒绝；请求里不带重试次数。
它只接受键集合恰为 `model`、`messages`、`tools`、`tool_choice`、`max_tokens`、`extra_body` 的请求（`REQUEST_KEYS` 严格保持六键契约不变），不合时以 `Model request keys must be exactly model, messages, tools, tool_choice, max_tokens, extra_body` 拒绝、不发送；同一请求的每次重发参数逐值相同。当 `resolved.profile.prompt_cache_key` 为 `True` 时，仅主循环 `action` 请求在 `extra_body` 字典内注入 `"prompt_cache_key": f"{run_id}:a{agent_id}:{local_date}"`（与 `"thinking"` 并存于 `extra_body` 中）；`prompt_cache_key` 为 `False` 时不在 `extra_body` 写入该键；后台 `plan_day`、`memory_digest`、搜索子会话 `search_session` 与个人助手子会话 `assistant_session` 均不注入 `prompt_cache_key`。
最终失败抛 `LLMDispatchError`，文字为 `Failed to get valid response after {N} attempts in {s:.1f} s. Last error type: {T}. Error chain: {chain}`，错误链只有类型名。
`src` 里只有 `model_client.py` 导入 litellm；它在导入 litellm 之前把 `LITELLM_LOCAL_MODEL_COST_MAP` 设为 `True`，不联网拉取价目表；token 计数用的 `token_counter` 也经这个模块取得。`model_metadata.py` 与 `model_registry.py` 严格保持不反向导入 `litellm`。

<a name="configuration-上下文核验"></a>
## 权威上下文核验

只读取实际服务元数据，针对 `referenced_profile_ids(model_routing)`（涵盖常驻四阶段、`assistant`、`assistant_apps` 与 `agent_overrides`）实际引用的每个模型档分别按 `requested_model` 精确匹配唯一 `data[].id`：总容量从同源字段 `context_window`、`context_length` 与 `limit.context` 读取（至少存在一项非空值；所有出现的非空值均须为严格正整数且数值一致，`limit` 非空但不是对象时拒绝），`max_output_tokens` 为可选正严格整数（缺失或 `null` 时冻结为 `None`；存在时须为严格正整数且不超过总容量）。总容量不得低于模型档声明的 `context_window`，且 `effective_max_tokens(profile.max_output_tokens, metadata)` 不得超过服务端总容量。
元数据缺失、身份不存在、字段冲突或能力不足直接失败（`_config_reason` 对 `("models", profile_id, ...)` 等路径生成精确字段错误并报 `RUN_CONFIG_INVALID`），不使用社区表、静态模型表或估算。
接口位于 `model_metadata.py`，token 计数用 litellm 的 `token_counter`，经模型客户端模块取得。

纯环境校验允许只读元数据 HTTP，不发生成请求。连接（含 TLS 与代理）、超时、响应体中断与 429/5xx 整次重试（GET、核对
状态与解析 JSON 一起重来），至多五次，间隔 2、4、8、16 秒；鉴权失败、内容不合法与容量不足不重试。五次都失败时仍报
`model context metadata is unavailable`。
新运行只在运行进程准入时对实际引用的配置档读一次，按 `profile_id` 冻结核验后的 `model_metadata` 映射与来源。
恢复与重放不访问模型服务：运行进程读父运行清单 `model_identity.profiles` 冻结的 `model_metadata`；
清单里的值缺失或不合法时报 `Frozen model metadata is missing or invalid`。
服务容量在运行途中变小时，恢复不会提前发现，第一次模型调用以参数错误失败。
发送容量与浓缩阈值取对应绑定档已核验的实际总容量，预留输出取 `effective_max_tokens(profile.max_output_tokens, metadata)`。

<a name="configuration-配置验证"></a>
## 校验与输入冻结

`validate --environment ROOT` 汇总独立可检查输入的 `{path,code,reason}`，失败非零退出。
登记失败的 `reason` 是固定英文原因后接一个空格和详情，没有详情时只有固定原因；
行号、实际路径、地点对和更短路线等详情都经这一处到达作者。
成功只返回 `valid`、`environment_id`、`environment_version`。
完整加载与 `validate --environment ROOT` 在逐个将每位人物的 `home_location` 解析到住宿地点（须标为 `is_home: true` 与 `sleepable: true`）之后核验驿站准入（`PARCEL_STATION_REQUIRED`）：只有当目录存在至少一件非即时的 app 侧商品（`app_ids` 非空且 `instant` 为假）时，才要求每位人物住处所属城市（`home_location.city_id`）内至少登记一个 `accepts_parcels: true` 驿站；仅含店铺商品或 `instant: true` 电子商品的目录不强制要求驿站。任何已声明的 `accepts_parcels: true` 驿站仍须在其地点类型上绑定至少一条地点内容。
新建运行在纯加载成功后按 `agent_id` 升序为 `personas/*.toml` 构造全员人物卡片，不调用模型；恢复和重放在每次运行开始时同样由冻结的 `personas/*.toml` 构造卡片，不比对人物工作区，
全部人物文件与父运行的一致由运行清单的 `persona_sha256s`（映射每个 `agent_id` 到对应文件原字节 SHA-256）核对，见[人物](06-agent.md)「人物身份与画像」。命令行没有单独的人物卡片命令。
运行输入警告在全员加载后统一检查，新建运行时算出、冻结进运行清单的 `input_warnings`、计入质量报告并各写一条运维日志，不使运行失败：
没有任何 app 绑定内容而人物写了媒体口味或带「看、刷、听」的习惯（`CONTENT_EMPTY_WITH_MEDIA_TASTES`），
以及地点显示名带坐标或标识形态（`LOCATION_NAME_SUSPICIOUS`）。警告条目的形状是 `{code, agent_id, message, details}`，
警告码是这两个值的闭集，闭集之外的码在写入清单时拒绝。
所有人物文件 `personas/*.toml` 与 `config.toml` 不进入目录清单和目录摘要，各自身份（`persona_sha256s`、`config_sha256`、`model_identity`）在运行清单冻结。
改变任何原字节后使用新运行目录；恢复、重放与跨臂比较核对这些身份。

<a name="configuration-随机键"></a>
## 唯一种子与随机键

配置的 `seed` 是唯一随机种子；保持 `random_state = sha256(f"random:{seed}")` 与 `random_seed = seed`。
所有随机流使用 `random_stream(random_state, key)`，不推进持久随机态；候选按身份升序。
禁止墙钟、事件 UUID、`hash()`、集合迭代序及独立评估种子参与派生。

| 用途 | 稳定键与取值 |
| --- | --- |
| 地图 | `map:{city_id}`，按已登记城市分别抽取六十四位整数作该城地图种子；同一个城市地图种子用于该城内部不少于两个地点时的同城随机树、额外边抽取和边长（单地点城市保持零条内部边，跨城不生成随机边），声明边不消耗随机数 |
| 天气 | `weather:{city_id}:{local_date}`，按已登记城市分别抽取当日天气 |
| 睡过头 | `oversleep:{action_id}`，`action_id` 是开始这段睡眠的那条动作；只在这段睡眠开始的时刻往回 24 小时的睡眠合计（不含这段睡眠自己）不足四小时时取流，先抽一位，抽中再抽二十至六十的整数分钟，两端都能取到；每段睡眠只抽一次 |
| 购买总时长 | `purchase-duration:{action_id}`，六十至三百整数秒，一次请求只抽一次；实际购买时长取它与各张订单付款时长合计中较大的一个 |
| 支付段时长 | `payment-duration:{action_id}:{payment_order_key}`，每张订单十至二十整数秒，在内容 app 里直付也抽；只有到店订单抽到直付时为零，不抽取 |
| 购买功能 app | `function-app:{action_id}:{payment_order_key}`，每张订单抽一次，排序候选与唯一 null 等概率选择 |
| 出行功能 app | `function-app:{activity_id}`，候选是绑定了这次出行方式的功能 app 按身份升序，等概率选择，不增加 null；没有候选就没有导航记录 |
| 导航回到前台 | `navigation-return:{travel_activity_id}:{side_activity_id}`，路上一项副槽位活动（含用内容 app、线上购买或个人助手咨询）停止执行时抽一位，抽到 1 导航回到前台；每项副槽位活动一个键，没有导航候选的出行不抽 |
| 下单 app | 只在人物的意向用不上时取。店铺商品选中的店没有登记意向 app 时用 `order-app:{store_id}:{local_date}`，同一家店同一本地日抽到同一个 app；绑定在 app 上的商品在意向 app 不在商品登记的 app 之内时用 `order-app:{goods_id}:courier:{local_date}`。意向用得上时下单 app 就是意向 app，不抽取 |
| 快递天数 | `courier-days:{goods_id}:{app_id}:{local_date}`，二、三、四、五天等概率；`app_id` 是最终的下单 app，意向用得上时就是意向 app |
| 快递费 | `courier-fee:{goods_id}:{app_id}`，零或五百分等概率，跨日期稳定；`app_id` 是最终的下单 app，意向用得上时就是意向 app |
| 到手商品的品质 | `goods-quality:{order_id}`，每份到店或外卖商品在首次真实收货时取一次流，用标准库的 `Random.gauss` 抽样。分档见[交换引擎](02-exchange-engine.md)「收货与费用」 |
| 搜索时长 | `search-duration:{action_id}`，`action_id` 是开始这次 `search_world` 搜索的那条动作；一百八十至四百二十整数秒（`180` 至 `420`，两端都能取到），受理时抽一次，恢复和重放读活动上的值 |
| 搜索默认下单 app 归属 | `search-app:{action_id}`；仅当开始时 `prefer` 为空或未匹配到开放下单 app（`data.app_id` 为 `None`）、且完成结算 `complete_searches` 返回的 `goods_rows` 中也不存在可下单 `selling_app_id` 众数时，从当前范围可用下单应用按 `app_id` 升序确定性抽取用于 `app_use` 归属；命中 `prefer` 或存在众数时不抽 |
| 搜索候选次序 | `search-order:{action_id}:{goods_id}`。`action_id` 是开始这次 `search_world` 搜索的那条动作，个人助手查商品时是开始这次 `ask_assistant` 咨询的那条动作；`search_goods` 给每件通过筛选的候选商品取这条流的第一个 `random()`，怎样用它排序见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」 |
| 个人助手时长 | `assistant-duration:{action_id}`，`action_id` 是开始这次 `ask_assistant` 咨询的那条动作；六十至二百四十整数秒（`60` 至 `240`，两端都能取到），受理时抽一次，恢复和重放读活动上的值；个人助手会话身份 `assistant-thread:{agent_id}:{app_id}:{now}:{seq}` 为确定性构造，不抽取随机流 |
| 内容选择 | `{activity_id}:{draw_index}`，只用于内容 app：打开时 `draw_index` 为 0；一次 app 使用每自动接续一条加一，接下一集或另一部系列不抽，接一条没看过的独立内容时用加一后的键抽一次；在地点点名内容单元不抽随机数 |
| 回调链 | `callback:{rule_id}:{anchor}:{step_index}`，步骤下标从零开始 |

`group_key` 是 `[store_id,destination_id,app_id,fulfillment]` 的规范 JSON，是配送组的键，运费按它合并。
`payment_order_key` 是 `[app_id]` 的规范 JSON，序列化方式与 `group_key` 相同，是订单的键，付款按它抽取和结算：
带下单 app 的订单形如 `["meituan"]`，到店订单是 `[null]`；订单一律按这个字符串升序处理，`[null]` 排在所有带下单 app 的订单之后。
订单不新增持久字段，也不新增身份，由购买活动列出的商品履约记录和记录上的 `app_id` 得出。
预览按没有意向的路线计算，只使用已知商品、店铺、app 与日期，不提前分配动作身份；受理按请求里的意向报价并冻结，可以与预览不同，恢复不得重抽。
商家选择按 `(总价款和配送费, 店铺到收货地点的最短距离, 店铺身份)` 取最小值，不随机选择远程店铺：
同价时选最近的店，同距取较小的店铺身份；配送时长随距离只增不减，最近的店也最早送达，两家店折算到同一秒送达时仍选距离更短的一家。
意向用得上时，取最小值的范围先限定为登记了意向 app 的营业店铺，可以因此换到更远的店；完整的判断次序见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」。
同组全部商品配送策略为零才免配送费，否则整组只收五百分。

普通推送事件身份为 `push-{agent_id}-{local_date}T{HH}`；时间事件为 `time-{key}-{due_at}`，
同一键同一绝对秒一次，夏令时不同绝对秒分别登记。天气按已登记城市升序各排一条，使用 `weather-{city_id}-{local_date}`，
起始日只初始化各城当日事实；日历使用 `calendar-{local_date}`。到达排程按一趟配送登记：
一趟配送是同一个配送组里预计到达时刻相同的已付款外卖或快递记录，身份是 `delivery-{这一趟里 order_id 最小的记录}`，按字符串比较。
每趟配送另有一条发货通知排程，身份是 `shipped-{order_id}`，取同一条记录；排程序号先分给各趟的发货排程，再分给各趟的到达排程。

回调受理锚点为 `{action_id}:0`，一条动作只开始一项活动；凭状态的地点内容、声明边或商业住宿开始时减 1 用 `{action_id}:consume`，与受理锚点区分；按日动作效果用 `{origin_action_id}:{local_date}`；
预排事件使用其 `scheduled_id`；周期重估推进唤醒类别用 `wake:{agent_id}:{current_time}`，单次唤醒统一赋予确定性 `wakeup_id = f"{run_id}:wake:{current_time}:v{state.version}:a{agent_id}"`。阈值触发沿用造成越阈的锚点，不触发级联。
回调效果与资金账本原因均为 `callback:{rule_id}:{anchor}`，`caused_by` 必须指向真实触发事件。

评估从已认证 WorldMock 检查点读取非空字符串 `random_state`，缺失时抛出
`EvaluationError("invalid_input", "WorldMock checkpoint random_state is missing")`。
只读重放不得引入另外的种子；测试的字节签名可规范化壁钟、UUID 和运行路径，但不得改变生产随机键。
