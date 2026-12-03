# 安装、运行与恢复

从仓库根使用锁定解释器与依赖，正式环境包括查看器需要的 Node.js SQLite 能力。

```powershell
python scripts/bootstrap.py --profile release
```

先按[环境素材](resources.md#resources-设计环境数据集)、[人物](personas.md#personas-编写-persona-toml)
和[运行配置](#runtime-编写-config-toml)准备完整环境。下列路径 `D:/datasets/my-world` 是需要自行准备的外部环境。
按 `config.toml` 各 `[models.*]` 档的 `api_key_env` 提供进程凭据；例如均声明 `WORLDMOCK_API_KEY` 时：

```powershell
$env:WORLDMOCK_API_KEY = 'your-key'
worldmock validate --environment D:/datasets/my-world
worldmock run --environment D:/datasets/my-world --output .work/runs/my-world
worldmock status --run-dir .work/runs/my-world
worldmock export --run-dir .work/runs/my-world --output .work/exports/my-world
```

status 的 `liveness` 是 `stale` 时驱动进程已经不在（例如被结束），用 `recent_checkpoints` 里的检查点恢复；
是 `waiting_for_model` 时运行正在等模型服务：断网时引擎原样重发同一请求至多十二小时，不需要人工恢复；
运行失败时 `runtime.error_message` 写着失败的根因。

完整验证先核对全部输入（含 `personas/*.toml` 与 `config.toml`）和所有被路由引用的实际模型元数据，失败时按所属路径与英文原因修正。
这些命令可以在任何目录执行，只需要对应配置档 `api_key_env` 指的环境变量。
`run` 不接受 `--scenario` 或 `--same-second-continuation`；不读取固定供应商私密文件，不使用默认模型或另一份目录路径。
凭据正文不写进输入包、运行清单或报告。

<a name="runtime-编写-config-toml"></a>
## 编写 config.toml

在环境根的 `config.toml` 声明时间、唯一种子、活动结算、重估与进度播报节奏、日历以及具名模型档案表 `[models.*]` 和多维路由表 `[model_routing]`。
顶层先写 `schema_version = 5`；写其他值（含旧版 `4` 或已删除的商品轮转字段 `candidate_presentation_limit`、`rotation_quota_ratio`、`rotation_stale_seconds`）的文件被 `worldmock validate` 以 `RUN_CONFIG_INVALID` 拒绝，原因是 `schema_version: Input should be 5`。
模型档里没有 `persona_validation_max_retries`：全员人物卡片由 `personas/*.toml` 直接填写，写了这个键的文件同样被拒绝。
当 `catalog/app-catalog.jsonl` 未登记任何 `role = "assistant"` 应用时，`[model_routing]` 只写四个常驻阶段（`action`、`search`、`plan_day`、`digest`），**必须省略** `assistant`、`assistant_apps` 与人物级 `assistant` 覆盖；当目录登记了一个或多个个人助手应用时，每位人物在每个个人助手 `app_id` 上都必须能按「人物覆盖 `agent_overrides.<agent_id>.assistant` → 应用覆盖 `assistant_apps.<app_id>` → 阶段默认 `model_routing.assistant`」解析到已声明的 `[models.*]` 档案，否则 `worldmock validate` 直接报 `RUN_CONFIG_INVALID`。
完整字段、模型档参数（`thinking`、`max_output_tokens`、`compact_trigger_tokens`、`prompt_cache_key`、`max_react_turns` 等）、路由器（含可选 `[model_routing.assistant_apps]` 与 `[model_routing.agent_overrides."<agent_id>"]`）和合法范围见[配置设计](../design/08-configuration.md)。
工作安排和每日差异在[人物](personas.md#personas-编写-persona-toml)声明。

```toml
schema_version = 5
seed = 20261019
timezone = "Asia/Shanghai"
start_time = 2026-10-19T07:00:00+08:00
stop_time = 2026-10-20T00:00:00+08:00

[models.primary]
provider = "openai_compatible"
base_url = "https://api.example.com/v1"
requested_model = "deepseek-chat"
api_key_env = "WORLDMOCK_API_KEY"
metadata_url = "https://api.example.com/v1/models"
context_window = 262144
thinking = true
max_output_tokens = 8192
compact_trigger_tokens = 80000
prompt_cache_key = false

[model_routing]
action = "primary"
search = "primary"
plan_day = "primary"
digest = "primary"
```

若环境目录安装了 `chatgpt` 与 `claude` 两个个人助手应用并希望绑定不同参谋模型档，可在声明对应 `[models.*]` 档案后补充个人助手路由：

```toml
[model_routing]
action = "primary"
search = "primary"
assistant = "claude_assistant"
plan_day = "primary"
digest = "primary"

[model_routing.assistant_apps]
chatgpt = "gpt_assistant"
claude = "claude_assistant"
```

`start_time` 与 `stop_time` 使用带偏移的 TOML 原生日期时间，按自身偏移整点并与 `timezone` 一致。
`stop_time` 必须晚于开始时刻。唯一整数 `seed` 控制地图、天气、内容、功能 app、购买时长、搜索时长（`search-duration:{action_id}`）、搜索默认下单 app（`search-app:{action_id}`）、搜索候选次序（`search-order:{action_id}:{goods_id}`）、个人助手咨询时长（`assistant-duration:{action_id}`）与推送。

每个被路由引用的 `[models.<profile_id>]` 声明实际 OpenAI 兼容服务、`base_url`、`requested_model`、`api_key_env`、`metadata_url`、`context_window`、`thinking` 与 `max_output_tokens`。
`api_key_env` 填进程环境变量的名称。实际服务必须返回唯一匹配模型的上下文容量（及可选输出上限）；
容量不足、缺失或身份不一致时停止，不能通过填写更大的声明绕过核验。

```mermaid
flowchart LR
    Config["运行、模型档与多维路由声明"] --> Metadata["核验全部引用模型档的实际服务容量"]
    Metadata --> Identity["冻结全员输入和 ModelIdentity v10"]
    Identity --> Run["并发屏障运行"]
```

## 检查工具交互

人物主唤醒循环按目录是否登记个人助手应用在整次运行内恒定开放 `11` 个或 `12` 个原生工具：使用边界工具（`start_main_activity`、`start_side_activity`、`search_world`、启用个人助手时的 `ask_assistant` 与 `continue_activity`）开启活动、发起搜索或个人助手咨询、或显式维持当前活动并结束唤醒；使用四个控制工具（`report_status`、`pause_activity`、`conclude_activity`、`revise_day_plan`）管理进行中或待收尾活动与日计划；使用三个只读工具（`recall_task_summary`、`search_memory`、`lookup_targets`）回看任务、检索记忆或分页按需加载核心常驻工具层未列出的同城地点、内容 app 与门店商品。要同时开始主、副槽位两项活动，就在同一次回复里 `start_main_activity` 与 `start_side_activity` 各调用一次（`search_world`、`ask_assistant` 与 `continue_activity` 均须单独提交）。

```text
start_main_activity  {"action": "travel",   "target": "公司", "detail": "驾车"}
start_main_activity  {"action": "interact", "target": "家",   "detail": "测试休息"}
start_main_activity  {"action": "sleep",    "target": "470",  "detail": null}
start_side_activity  {"action": "purchase", "target": ["牛肉面", "柠檬茶", "柠檬茶"], "prefer": "美团"}
search_world         {"query": "想点一份热汤面，有没有还在营业的店", "prefer": null}
ask_assistant        {"app": "Claude", "prompt": "帮我看看最近三天外卖花了多少，今晚吃什么清淡点", "new_chat": false}
start_side_activity  {"action": "interact", "target": ["哔哩哔哩"], "prefer": null}
continue_activity    {"reason": "继续手头安排，暂不调整"}
lookup_targets       {"kind": "product", "keyword": "咖啡", "limit": 10, "offset": 0}
```

出行的 `detail` 照工具层该目的地下列出的出行方式名称写（步行，以及数据集定义的方式）；在地点做事的 `detail` 照工具层当前地点下列出的名称写。
睡眠的 `target` 写 10 到 720 的分钟数，只写数字，`detail` 写 `null`。购买逐份写商品名，同一个名称写两次就是两份。
购买和 `search_world` 的 `prefer` 写想用的下单 app 完整名称，照工具层 `prefer_apps` 列出的写，没有想法写 `null`；使用内容 app 时 `prefer` 写 `null`。
`search_world` 的 `query` 用自然语言描述想找的商品特征、预算或同城与直达枢纽地点诉求（1 至 200 字）。
`ask_assistant` 的 `app` 照工具层 `callable_index.assistant_apps` 列出的个人助手应用完整名称写，`prompt` 写具体问题或追问（1 至 1000 字），接着该应用当前对话追问时 `new_chat` 写 `false`，换新话题重开对话时写 `true`。
`continue_activity` 在没有待收尾活动且已有进行中活动时调用，`reason` 填简短说明或 `null`（已废除纯文本空闲退出）；`lookup_targets` 支持按 `kind`（`location`、`app`、`product` 或 `null`）与 `keyword` 分页检索并将命中目标载入 `loaded_target_keys`。
例子里的地点、内容、商品和 app 名称取自所用的环境数据集。
`search_world` 与 `ask_assistant` 均占**副槽位**且不可暂停，受理后无栈挂起当前唤醒、到期自动结算释放副槽位并恢复日会话：`search_world` 时长 `180` 至 `420` 秒（`3` 至 `7` 分钟），仅限原地停留且隔离私有记忆与余额；`ask_assistant` 时长 `60` 至 `240` 秒（`1` 至 `4` 分钟），在地点停留与出行在途均可调用且不阻断出发，按应用保留跨唤醒与跨零点的最近 `12` 轮对话，由 `AssistantSessionRunner` 只读调阅记忆、客观数字足迹与实时目录后带回自然语言解答及 `Fact Guard` 核验过的 `goods_rows`、`place_rows` 报价卡片。
记忆查询（`search_memory`）、回看任务（`recall_task_summary`）与按需目标检索（`lookup_targets`）均当场零耗时只读完成。
用内容 app 时看到什么由环境选择，功能 app 由环境执行，人物按真实活动名称报告、暂停与结束。
工具字段、名称解析、槽位与提醒规则见[模拟引擎](../design/04-simulation-engine.md)。

实际模型请求和事件可在**运行查看器**（`tools/run-viewer.html`）中核对：先用 `worldmock export` 导出（运行中或中途停下的运行加
`--cutoff` 导出到某个事件），再把导出目录拖进去；查看器在页面里从 `events.jsonl` 建索引，拖放区显示读取进度，保留完整日会话多轮 `messages` 索引。对象名称取自
导出冻结的环境目录；全部数字人的 `MEMORY.md` 总结按需拖入对应工作区所在运行目录查看。SQL 控制台查的是这个索引，观察与响应的大字段已裁剪，完整的行用
`sqlite3` 或 `scripts/inspect_run.py` 读。分发查看器时带上同目录的全部 run-viewer 脚本和样式文件。
载入后顶栏显示本次拖入或选择到总览准备好的秒数，首次加载 sql.js 的等待也计入。
查看器按 `agent_id` 支持多人物切换，并在总览令牌表展示缓存命中令牌、未命中令牌与缓存命中率；`TOOL_LABELS` 包含 `continue_activity`（「继续当前活动」）、`lookup_targets`（「检索目标」）与 `ask_assistant`（「咨询个人助手」），模型请求筛选面板提供 `all`、`action`、`search_session`、`assistant_session`、`other` 五个阶段视图（其中 `LLM Search Session` 与个人助手子会话分别依据 `purpose === 'search_session'` 与 `purpose === 'assistant_session'` 按 `activity_id` 隔离折叠归并展示内部多轮工具检索轨迹，不污染主唤醒列表），上下文画面支持解析 `工具层.gate`、追加的 `role: "tool"` 差量及日内 Compaction 节点；提取 SQL 采用 `wakeup_id` 与 `activity_id` 关联事件，`ACTION_WORDS` 将 `search` 展示为「搜索」、`assistant` 展示为「咨询」。`worldmock status` 的 `observed_model_usage` 与 `result.json` 的 `token_stats` 同步输出 `cached_input_tokens`、`uncached_input_tokens` 与 `cache_hit_ratio`。
活动日历按运行当地日期切换，默认总览全天，顺序执行的活动复用显示行；可放大到六小时或一小时并前后移动。
点击条块或搜索选择当天活动可读完整名称、准确时段和相关事件；短活动与没有结算区间的活动也可通过选择器访问。
在**活动日历**点击个人助手咨询活动或在**时间线**展开个人助手相关事件，可直接阅读完整提问、个人助手回复、核验推荐卡片与子会话多轮工具调用轨迹，并一键跳转至**上下文**或对应活动日历条目。
时间图、活动表、活动数量和地点会话共用所选日期；展开「当天活动表」可查看当天起止与结算时长。
跨日活动的完整起止、累计时长与事件原文在「完整活动与来源（可跨日）」中查看。
人物可见范围见[人物设计](../design/06-agent.md)。

<a name="runtime-长时间运行的启动时刻"></a>
## 长时间运行的启动时刻

DeepSeek 在 UTC 周一至周五 01:00–04:00 与 06:00–10:00（北京时间 09:00–12:00 与 14:00–18:00）按峰时价计费，其余
时段半价；按供应商的说明，中国法定节假日不算峰时。人物决策输入不读墙钟，人物经历的一切与启动时刻无关，启动时刻只影响费用。

长时间的模型运行尽量放在非峰时段：

| 时段（UTC） | 北京时间 | 长度 |
| --- | --- | --- |
| 周五 10:00 至周一 01:00 | 周五 18:00 至周一 09:00 | 连续 63 小时 |
| 工作日 10:00 至次日 01:00 | 18:00 至次日 09:00 | 15 小时 |
| 工作日 04:00 至 06:00 | 12:00 至 14:00 | 2 小时 |

省下的钱是落在峰时的那部分调用费用的一半。一周 168 小时里有 35 小时是峰时，随意时刻启动的运行约有两成调用落在
峰时；整段放进非峰时段，比随意时刻启动平均省约 16%。例如一次 30 天白领运行共 19.70 美元，35% 的调用在峰时，
整段放在非峰时可省 4.86 美元。模型时间每模拟日约半小时，30 天的运行至少要十几个小时；放不进一个非峰时段的运行
会跨过峰时，照常完成，只是那段费用高一倍。

导出后在 `quality.json` 的 `model_usage.by_call_class` 里看每类调用的 `peak_share`：整段落在非峰时段的运行，有可计价响应的类都是 0；没有可计价响应的类为 null。
质量报告按 UTC 工作日时段判定峰时，不读节假日：落在工作日法定节假日的调用实际按非峰时计费，报告里仍按峰时估价。
启动前先看一眼供应商的价格页（https://api-docs.deepseek.com/quick_start/pricing/），时段或价格变了以价格页为准；
质量报告按冻结的 `pricing_snapshot`（核对日期写在 `checked_at`）估价。

## 从检查点创建分支

父运行的共同检查点同时冻结世界和人物工作区。恢复必须使用同一完整输入及实际服务身份，
新输出目录不能覆盖父运行。

```powershell
worldmock resume --environment D:/datasets/my-world --parent .work/runs/my-world --checkpoint CHECKPOINT_ID --output .work/runs/resumed
worldmock replay --environment D:/datasets/my-world --parent .work/runs/my-world --checkpoint CHECKPOINT_ID --intervention .work/intervention.json --output .work/runs/replay
```

检查点身份从实际运行记录读取，不猜测身份。只读历史查询使用冻结事实；恢复与重放使用父运行冻结的模型元数据，不访问模型服务的 /models；检查点身份不对时在复制任何文件之前报错。
没有旧结构迁移或失败后的替代执行。完整运行要求正常终态和成功最终检查点；失败或只到截止时间不能宣称完整。

## 验证与报告

```powershell
python -m pytest tests
python scripts/build_design_doc.py
```

机器报告、覆盖率、执行回执与生成设计 HTML 在 .work。当前设计从[文档入口](../INDEX.md)阅读，
行为与工作统计的使用方法见[分析手册](evaluation.md)。
