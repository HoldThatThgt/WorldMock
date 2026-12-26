# WorldMock 产品设计说明书 — 记录引擎

## 权威事实与投影

运行的权威记录是按提交顺序保存的事件和共同世界状态。导出、查看器、记忆层与评估只消费这些事实，
不能根据模型自述、资金变化或活动名称补造内容、收货和世界事件。
进度层与记忆层「今天」不按 session 的事件序号区间投影，两层按来源事件序号不相交，只有写明的带入记录重叠；session 的事件序号下界
（[session_bounds.py](../../src/worldmock/recording_engine/projections/activities/session_bounds.py)）只用来判定本段停留里做完的搜索（`ActivityKind.SEARCH`）以及本段停留或路程里做完的个人助手咨询（`ActivityKind.ASSISTANT`）；已发布界、重叠与带入规则只在[人物](06-agent.md)「进度层的下界与带入的记录」定义。

```mermaid
flowchart LR
    Commit["世界与事件同一事务"] --> Events["事件前缀"]
    Inputs["原始环境与生成地图"] --> Assets["不可变摘要素材"]
    Events --> Checkpoint["共同检查点"]
    Assets --> Checkpoint
    Checkpoint --> Export["认证导出"]
    Events --> View["运行查看器（python -m tools.run_viewer）"]
    Export --> View
    Export --> Evaluation["行为评估"]
```

运行查看器（`python -m tools.run_viewer [<目录>]`，或 Windows 下直接双击 `tools\run_viewer.cmd`）直连运行目录（含运行中模拟，无需预先导出）或导出目录，支持拖放或选定目录切换、对源目录严格零写入、将观察索引建在目录外缓存并按需水合冻结的目录素材与原始事件正文，见「显示写法与检查工具」。

运行库只有一个写入者，就是运行进程里的生活引擎：引擎的全部公共方法同步执行；多人物并发推理期间仅在各自的私有内存沙盒（`AgentSandbox`）内收集草稿，退出并发段后由 `RunHost` 交还 `LifeEngine.commit_barrier`（`BarrierMerger`）在单次事务中按 `agent_id` 升序写库（见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」），不引入并发写锁或 WAL 假设。写入分两种，每次都是一个 SQLite 事务。

- **一步世界推进**：版本恰好加一的新世界与至少一条因果事件。调用方同时交上这一步出发时的世界，存储先核对它与已提交
  世界的规范 JSON 逐字节相同，不同即以 `Engine world differs from the committed world` 拒绝；新世界在写入前已按加载口径
  复校。事件的 `state_version_before` 与 `state_version_after` 是推进前后的两个版本。
- **证据追加**：只写事件，不接收、不改写世界。观察、模型请求与响应（含 `purpose = "search_session"`、`purpose = "assistant_session"` 指向所属活动的子会话证据，以及 `purpose = "content_filter"` 的按需内容过滤证据）、记忆更新、`decision_started` 与
  `action_requested`、`run_failed` 和零点计划与回顾失败时的模型证据都是证据追加，事件的前后版本都等于当前已提交版本。
  证据追加不能带资金变化；初始注资只属于创建世界的那一步推进。

检查点不改世界：调用方交上的世界必须与已提交世界逐字节相同，载荷只按规范 JSON 编码一次，`record_sha256` 是这份字节的
SHA-256，存储的正文是它的 zlib 流（见「冻结输入、检查点与分支」）。

写入者在内存里保存最近一次提交的世界的版本、时钟、账户与规范字节：第一次写入时从库里读一次，之后只在推进世界的事务
成功后换成新世界；最近事件的发生时刻每次按主键从库里取，不缓存。每个写事务提交前核对库里的世界版本仍是缓存的版本，
不同说明有别的写入者，以 `World state was changed outside this store` 拒绝并整体回滚。只读的打开者（导出、恢复时读取
父运行）不载入这份缓存，也就不为它解析世界。

## 事件与来源

事件信封携带运行、顺序、时间、人物、唤醒（`wakeup_id`，替换旧 `decision_id`；`app_push` 触发的 `content_filter` 证据允许为 `null`）、动作（`app_push` 触发的 `content_filter` 为 `null`）和活动身份（`activity_id`，搜索与个人助手子会话调用证据填所属搜索或个人助手活动身份，`content_filter` 为 `null`），以及 `resource_changes`。
资金变化只允许信封字段，删除 data 内的重复账本。付款与收入支出必须引用真实两个账户并守恒。
当前活动种类只有 `sleep`、`travel`、`interact`、`purchase`、`search`（`ActivityKind.SEARCH`）、`assistant`（`ActivityKind.ASSISTANT`）。拒绝旧等待、工作、社交、消息、旧 `query` 与旧 app 活动快照。
活动快照只出现在环境写下、人物可见的事件里：受理、拒绝、动作结果、活动进度和环境事件。
人物有活动在进行时被业务拒绝，拒绝事件带着那一刻仍在进行的那项活动的快照；世界没有变，
导出把它当作这项活动的一个真实来源，不因此增加执行区间、内容消费或推送转换。
活动进度事件 `activity_progress` 里的 interact 快照不带 `data.played`，改带整数 `data.played_count`，等于这项活动到这一刻放完或做完的条数；
这一段放过或做过的那一条在正文的 `data.content` 里，所以进度事件的大小不随一次 app 使用放了多少条而增长。
受理、拒绝、动作结果、活动生命周期事件和运行截止时写下的截断快照（`environment_event`）里的快照，以及观察作为证据记下的进行中活动，照旧带完整的 `data.played`；世界状态只存完整列表。
`activities.jsonl` 取哪一份快照见「完整导出认证」。

日内 Compaction 触发时由 `BarrierMerger.commit_barrier` 写入 `environment_event`（`visibility="system"`、来源 `environment`、没有资金变化），`data.kind` 为 `day_session_compacted`，载荷含 `compaction_count`、`compacted_through_seq`、`before_tokens`、`after_tokens`、`folded_groups` 与 `kept_tail_groups`，供质量报告与评估工具审计日内上下文折叠，不进入任何提示层或人物记忆。

`callback_effect`、`callback_reminder`、`time_trigger`、`weather` 使用闭合字段合同。
效果包含一项实际触发原因和完整类型化结果；收入支出方向与信封资金变化一致，未支付结果没有资金变化。
独立时间事实不能伪装成上游事件的附加效果；`weather` 的 `data` 闭合字段为 `{kind, city_id, local_date, condition, speed_factor, min_temp_c, max_temp_c, scheduled_id}`，在本地午夜按目录已登记城市升序各记一条（`scheduled_id` 为 `weather-{city_id}-{local_date}`），天气条件、速度系数与日极值必须来自冻结目录并满足物理约束。

日、月、年回顾的登记事件 `memory_digest_generated` 同样使用闭合字段合同。信封是 `environment_event`，来源 `model`、可见性
`system`、属于一个人物、没有资金变化，起因恰一项，是这一期最后一次模型响应；唤醒、动作与活动身份为 null。`data` 恰为
`{kind, tier, period, digests, fallback}`：`tier` 是 `day`、`month` 或 `year`，`period` 依次写成 `YYYY-MM-DD`、`YYYY-MM` 或
`YYYY`；`digests` 恰有 `food`、`work`、`life` 三个键，每项为 null 或 `{text, source_event_ids, cited_event_ids}`。`text` 是模型
写的原文，不修剪、不改写；`source_event_ids` 是这一类全部输入行背后的事件（日回顾是各行所属今天条目的来源事件，月回顾是那天
的日回顾事件，年回顾是那个月的月回顾事件），按行序去重；`cited_event_ids` 由模型交的编号 `refs` 推出，按 refs 次序去重，只是
模型自报的依据，不作来源证明。`fallback` 是校验重试用尽、没能整理的类别键，按 `food`、`work`、`life` 次序：某类为 null 且在
`fallback` 里表示没能整理，为 null 而不在里面表示这一期没有这一类的输入；三类都没有输入的期次不写事件。登记事件与这一期的
模型请求、响应证据在版本加一的同一次提交里写入，世界除版本外不变。回顾正文是整理出来的主观回忆，不是核验事实，环境从不据它
结算或核验请求；同一人物同一级同一期至多一条，读到第二条是完整性故障。写入与读取时只核对形状（不重跑生成时依赖输入的
依据归属守卫），任一条不成立都先写同文错误日志再拒绝：

| 检查 | 拒绝消息 |
| --- | --- |
| `data` 的键集恰为五个；来源 `model`、可见性 `system`、没有资金变化、属于一个人物、起因恰一项 | `Memory digest event fields or source are invalid` |
| `tier` 是三级之一；`period` 是字符串且与 `tier` 对应：日期往返为同一个 ISO 日期，月份为 ASCII 数字的 `YYYY-MM`（01–12），年份为四位 ASCII 数字 | `Memory digest event tier or period is invalid` |
| `digests` 恰有三个键；每项为 null 或恰有三个键，`text` 去掉首尾空白后非空、不超过该级上限（日 1000、月 800、年 2000 字，按 `len` 计，标点也算），两种身份列表非空、元素是非空白字符串且不重复，`cited_event_ids` 是 `source_event_ids` 的子集；至少一类非 null 或 `fallback` 非空 | `Memory digest event digests are invalid` |
| `fallback` 是列表，元素属于三个键、不重复、按 `food`、`work`、`life` 的相对次序，其中每一类在 `digests` 里为 null | `Memory digest event fallback is invalid` |

生成规则见[人物](06-agent.md#agent-日月年回顾)「日、月、年回顾」。

状态效果共有四种正文：回调规则的增量 `state_delta`（`StateDeltaResult`）、收货按 `reset_on_goods` 把状态置为上限的 `reset_to_cap`（`StateResetResult`）、收货按 `gain_on_goods` 把状态加 1 并钳位至上限的 `gain_on_receipt`（`StateGainResult`），以及凭状态的活动或地点开始时把状态减 1 的 `consume_on_start`（`ConsumeOnStartResult`）。
`gain_on_receipt` 的 `data` 恰为 `{kind, type, rule_id, state, goods_id, before, after}`：`kind` 为 `callback_effect`，`type` 为 `gain_on_receipt`，`rule_id` 为 `null`，`state` 是状态名，`goods_id` 是本次收货的商品身份，`before` 是收货前的值，`after` 等于 `min(cap, before + 1)`；`caused_by` 恰一项，指向这次 `goods_received` 事件。
`consume_on_start` 的 `data` 恰为 `{kind, type, rule_id, state, content_id, before, after}`：`kind` 为 `callback_effect`，`type` 为 `consume_on_start`，
`rule_id` 为 `null`，`state` 是状态名，`before`、`after` 是减 1 前后的值且都不小于 0；`content_id` 为可选字段（缺省或为 `null`）：凭状态的地点内容开始时为开始的那条内容身份（非空字符串），地图声明边出发消耗 `consumes_state` 或商业住宿地点入睡消耗 `sleep_consumes_state` 时为 `null`。
信封与其余状态效果相同：`environment_event`，来源 `environment`，可见性 `system`，`resource_changes` 为空，`caused_by` 恰一项，
是开始这件事那次调用的受理 `action_result`；`AgentSandbox` 与 `BarrierMerger` 共用的 `_start_effects` 登记阈值比较沿用的 `CallbackCause` 时按实际动作种类绑定 `"interact"`、`"travel"` 或 `"sleep"`（锚点为 `{action_id}:consume`）。什么时候减见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。

唤醒原因写在共同身体结算、`decision_started` 和观察里，取值是[模拟引擎](04-simulation-engine.md)唤醒表里的名称。
每次睡醒的原因列表同时含 `planned_end` 与 `session_open`，质量报告和行为评估按原因名的计数各加一。

共同身体结算写成 `body_settlement`，带「结算前」`before`、「结算后」`after` 和这一笔的分录 `resource_flows`。对能量、睡眠不足、放松需要、社交需要四项，「结算后」等于「结算前」加上本记录该项的全部 `source` 分录、减去全部 `drain` 分录。这条记录上只有两类分录：共同结算的分录，和这次推进的不适脉冲。不适脉冲对着共同结算之后的身体计算，数额取三者中最小的一个：超出两小时的计费小时数乘[交换引擎](02-exchange-engine.md)「放松与社交需要」的每小时增量、1 减「结算后」的放松需要、1 减此刻世界里这位人物的放松需要（同一秒先结算的吃腻那一笔可能已使世界里的值高于「结算后」）；世界里加的是分录登记的同一个数额。同一秒的收货（到店购买完成、即时电子收货、外卖送达、驿站取件）、地点内容的完成效果，以及随它们结算的胃口那一笔都不进这条记录，只记在各自的事件上。`goods_received` 的 `applied` 等于这一份原有效果（食品与零食的补能、饮料与商品的缓解）登记的分录数额之和，不含胃口那一笔，不用前后两个数相减；没有这类分录时是 `0.0`。业务拒绝带来的放松脉冲，分录记在这组拒绝的第一条 `action_result` 事件正文顶层的 `resource_flows` 上，`action_rejected` 不带；没有施加脉冲时不写这个键。

收到食品、零食或饮料时，`goods_received` 的 `data` 在原有字段上恒带胃口结论 `palate`，四种履约都带；商品类的收货不带这个键。值为 null（这一份没有胃口结论，没有那一笔），或恰为 `{verdict, provided, applied}`：`verdict` 是 `fatigued`（这件东西腻了）、`store_fatigued`（卖它的这家店腻了，只在到店与外卖上出现）、`familiar`（吃顺口了）之一；`provided` 是这一笔的定额，`applied` 是到 1 或到 0 为止后实际改变的量，可以为 0；方向由结论定，判定与数额见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」，本文不复写数值。`applied` 不为 0 时写一条分录：资源 `relaxation_need`，`owner` 为 `agent:{agent_id}`，`fatigued` 与 `store_fatigued` 是 `source`、`familiar` 是 `drain`，数额等于 `applied`，`cause` 为 `palate:verdict`，排在这一份原有效果的分录之后；为 0 时不写分录。结论与分录只在结算那一刻写一次；重复处理已收货的记录不再写。这一笔从不写在 `action_result` 上，所以不会被当作业务拒绝的放松脉冲。

收到商品类（`category == "goods"`）时，`goods_received` 的 `data` 与 `purchases.jsonl` 的 `receipt` 行在原有字段上恒带执念结论 `craving`（饮食三类收货不带这个键；`verified-experiences.jsonl` 的 `received` 经历行不带）：值为 `null`（未达惦记线，或该商品为食材包 `Catalog.kit_goods()`）或恰为 `{verdict, provided, applied}`，其中 `verdict` 为 `on_mind` 或 `itching`，`provided` 为对应圆梦定额，`applied` 为实际减少的放松需要（可为 `0`）；`applied > 0` 时写一条 `relaxation_need` 的 `drain` 分录（`owner = agent:{agent_id}`，`cause = "craving:fulfilled"`），排在该份基础 `goods:receipt` 分录之后。

非饮食非食材包商品跨过 `sale_window.ends` 仍未购入且截止存量不低于惦记线时，写入一条 `environment_event`（来源 `environment`、可见性 `agent`、无资金变化、`caused_by` 为空），`data` 恰为 `{kind: "craving_expired", goods_id, provided, applied, resource_flows}`：`goods_id` 是冻结目录中已登记的非饮食非食材包商品且声明了 `sale_window.ends`，`provided` 等于 `CRAVING_MISSED_RELAXATION`（`0.15`），`applied` 在 `[0, provided]` 内，`applied > 0` 时 `resource_flows` 恰含一条 `relaxation_need` 的 `source` 分录（`owner = agent:{agent_id}`，`amount = applied`，`cause = "craving:missed"`），`applied == 0` 时为空数组。

地点内容的完成效果（`completion_effects`，见[资源引擎](03-resource-engine.md)「app、内容与候选呈现」）证据记在这条内容做完的那条 `activity_progress` 上，不新增事件种类：
内容证据 `data.content` 的字段闭集含 `completion_effects`。这次推进没有做完内容、做完的内容没写 `completion_effects` 或是 app 内容时，它为 null；
做完了一条写了 `completion_effects` 的地点内容时，它是恰含 `food`、`relaxation_relief`、`social_relief`、`palate` 四个键的对象，没有声明的成员为 null，`food` 为 null 时 `palate` 也为 null。

| 成员 | 证据 |
| --- | --- |
| `food` | `{tier, provided, applied, efficiency}`：`tier` 是档位名；`provided` 是档位的热量（整数）；`applied` 是这一笔实际登记的补能数额，到上限时为 0；`efficiency` 是这一笔用的食品利用率 |
| `relaxation_relief`、`social_relief` | `{tier, provided, applied}`：`provided` 是档位的量；`applied` 是实际减少的量，需要已为 0 时为 0 |
| `palate` | 与 `goods_received` 的 `palate` 同形：null，或 `{verdict, provided, applied}`；供餐的事没有商铺，`verdict` 只取 `fatigued` 或 `familiar` |

`applied` 一律取登记的分录数额，不用结算前后的值相减。每个实得不为 0 的成员一条分录，按 `food`、`relaxation_relief`、`social_relief`、`palate` 的次序排在这条事件 `resource_flows` 的最前：
`food` 是 `energy_kcal` 的 `source`，`cause` 为 `settle:shared:energy_kcal`；两项缓解是 `relaxation_need`、`social_need` 的 `drain`，`cause` 为 `content:completion`；`palate` 是 `relaxation_need` 的 `source`（`fatigued`）或 `drain`（`familiar`），`cause` 为 `palate:verdict`。
下面任何一条不成立都是运行故障，先写英文错误日志，再抛 `IntegrityError("Activity completion effects must use the current location completion contract")`：
值为 null 或对象；为对象时键恰为四个成员、`data.content.completed` 为真、`data.content.app_id` 为 null；`food`、`relaxation_relief`、`social_relief` 中每个非空成员的键恰如上表、`tier` 在该成员的档位表内；`food` 为 null 时 `palate` 为 null；`palate` 不为 null 时键恰为 `verdict`、`provided`、`applied`，`verdict` 是 `fatigued` 或 `familiar`，两个数是有限数（不收布尔），`provided` 为正，`applied` 不小于 0、不大于 `provided`。

`memory_updated` 登记人物工作区已落盘的记忆，所有登记用同一组键，恰为十一个：`operation`、`created_episode_ids`、`merged_episode_ids`、
`episodes`、`memory_before_sha256`、`memory_sha256`、`episodes_sha256`、`observation_event_id`、`verified_event_ids`、`trigger` 与 `wakeup_id`（替换旧 `decision_id`）。
记忆落盘由 `BarrierMerger.commit_barrier` 核验无冲突并在单次 SQLite 事务写入全部草稿后才调用 `save_step` 写入工作区 `MEMORY.md` 并持久化 `memory_updated`（挂起与冲突回滚分支不写入）：

| 键 | 要求 |
| --- | --- |
| `operation` | `append_episodes` 时至少有一个新建或合并的编号；`refresh_summary` 时没有编号，且写入前后的 `MEMORY.md` 摘要不同 |
| `memory_before_sha256` | `null` 或六十四位小写十六进制摘要：人物在整条运行谱系里的第一条为 `null`，此后等于本人上一条的 `memory_sha256`（由步尾保存的写法保证，环境不另核） |
| `memory_sha256`、`episodes_sha256` | 写入后 `MEMORY.md` 与 `memory/episodes.jsonl` 字节的六十四位小写十六进制摘要 |
| `episodes` | 新建在前、合并在后，每条恰为 `{id, type, text, epistemic_status}` 四个键，与两组编号一一对应 |
| `observation_event_id` | 非空字符串，是本唤醒的冻结观察 |
| `trigger` | 环境推导：`[]` 或 `["activity_conclusion"]`；写入点的闭集只有 `activity_conclusion` |
| 其余 | 新建与合并的编号合起来不重复，已核验事件身份不重复；观察属于本唤醒，事实窗口与观察里的 `verified_experiences` 一致 |

任一条不满足先记英文错误日志，再以 `ProtocolError("Memory update evidence is invalid")` 作为运行故障拒绝。每次提交唤醒至多一条 `memory_updated`。
质量报告对每条记忆更新只凭事件独立核对：键集合不是上面十一个、`memory_before_sha256` 既不是 `null` 也不是摘要、或其余形状不符时记 `invalid_memory_update`；
每条更新都核对观察与事实窗口；收尾写入点没有同一唤醒（`wakeup_id`）的 `conclude_activity`，或写入了条目却没有写入点时，记 `memory_update_without_source`。

手机上的三类事由引擎写成四种环境事件：app 的开和关、进出地点、订单通知。
它们都是 `environment_event`，来源是环境，可见性是 `system`，不带资金变化，事件类型的闭集不变。
人物看不到它们：不进任何提示层、记忆、零点计划和回顾的输入，不能被回调规则订阅，不产生公开评估证据；
它们也不是唤醒机会，不新增唤醒原因，不改人物的下一次决策时刻。
人物从购买结果的 `channel` 读到实际的下单 app，从搜索（`search_world`）的答案与归属应用读到相关途径，从个人助手（`ask_assistant`）的解答与核验卡片读到参谋结论；来源是商品履约记录、搜索活动与个人助手活动，不是这四种事件。
恢复和重放读已提交的事件，不重写、不重抽。

| `data.kind` | `data` 恰为 | 何时写 | 起因 |
| --- | --- | --- | --- |
| `app_foreground` | `{kind, app_id, step, interval_start, interval_end}` | 一段前台区间关闭的那一秒；打开时不写，长度为 0 的区间不写 | 恰一项：所属活动受理的 `action_result` |
| `location_entered` | `{kind, session_id, location_id, entry_kind}` | 一段停留开始 | 随 `entry_kind` 而定，见下表 |
| `location_left` | `{kind, session_id, location_id}` | 人物出发，这段停留结束；运行截止不写 | 恰一项：受理这次出发的 `action_result` |
| `order_notification` | `{kind, app_id, order_ids, title, summary}` | 订单已下单、已发货、已送达各自发生的那一秒 | 恰一项，随标题而定，见[模拟引擎](04-simulation-engine.md)「购买、付款与收货」 |

`app_foreground` 的 `step` 是 `navigation`、`ordering`、`payment` 之一，`interval_end` 等于事件时刻、晚于 `interval_start`；
信封的 `activity_id` 是所属活动，导航是出行活动，下单和支付是购买活动。「前台」指手机上此刻开着的那个 app，同一时刻至多一个。
`order_notification` 的 `title` 是「订单已下单」「订单已发货」「订单已送达」之一，`order_ids` 是非空、按字符串升序、不重复的商品履约记录身份。
「支付成功」沿用 `payment_notification`，字段不变。

| `entry_kind` | 含义 | 起因 |
| --- | --- | --- |
| `run_start` | 运行开始时人物已在这个地点，不是一次真实的进入；随世界创建的首次提交写入，整次运行恰一条 | 空 |
| `arrival` | 出行按计划走完，到达目的地 | 恰一项：这趟出行走完那一秒的 `activity_progress` |
| `travel_ended_early` | 人物途中提前结束出行，回到出发地开始一段新停留 | 恰一项：这次 `conclude_activity` 的 `action_result` |

停留就是地点停留会话，`session_id` 是会话身份。路上不是停留，不写这两种事件；
到达时刻恰好等于运行截止时照常写 `location_entered`，截止时人物还在的那段停留没有离开事件。

模型请求与观察里的大表各只存一次，读出的证据与写入前相同：

- **模型证据**：模型调用逐次留证。
  - 请求事件 `model_request` 的 `data.request` 是交给模型客户端的完整请求：人物唤醒回合、搜索子会话、个人助手子会话、按需内容过滤重抽（`content_filter`）、零点计划与回顾都恰为 `model`、`messages`、`tools`、`tool_choice`、`max_tokens`、`extra_body` 六个键，消息与工具原样（主唤醒请求发出前已过日内 Compaction 校验与必要重建）；HTTP 正文由 litellm 从这六个键生成，`extra_body` 的键并入正文顶层。当绑定档案的 `prompt_cache_key` 为 `True` 时，仅主循环 `action` 请求在 `extra_body` 内注入 `"prompt_cache_key": f"{run_id}:a{agent_id}:{local_date}"`（与 `"thinking"` 并存）；`plan_day`、`memory_digest`、`search_session`、`assistant_session` 与 `content_filter` 均不注入 `prompt_cache_key`。两类重试次数不在请求里，记在运行清单的 `model_identity`（按档案表逐档冻结）。存储层的 `last_agent_action_request_seq` 查询不依赖 `thinking` 开关，精确匹配 `data.purpose IS NULL`、`tool_choice = 'auto'` 且 `tools` 含 `start_main_activity` 的主循环请求；`read_wakeup_observations(agent_id, wakeup_id, observed_at)` 替代旧的 `read_decision_observations`。
  - 搜索子会话 `LLM Search Session` 内部产生的所有 `model_request` 与 `model_response`，在事件信封上填写 `activity_id = search_activity_id`，`data.purpose` 写 `"search_session"`，`call_id` 写 `{action_id}:search:{turn:04d}:attempt:1`；个人助手子会话 `AssistantSessionRunner` 内部产生的所有 `model_request` 与 `model_response`，在事件信封上填写 `activity_id = assistant_activity_id`、`wakeup_id = origin_wakeup_id`、`action_id`，`data.purpose` 写 `"assistant_session"`，`call_id` 写 `{action_id}:assistant:{turn:04d}:attempt:1`；按需内容过滤运行器 `ContentFilterRunner` 产生的所有 `model_request` 与 `model_response`，在事件信封上填写 `activity_id = None`、`data.purpose = "content_filter"`，其中 `interact` 通道填所属 `wakeup_id`、`action_id` 与 `call_id = "{action_id}:content-filter:b{batch_index}:attempt:{attempt}"`，`app_push` 通道填 `wakeup_id = None`、`action_id = None` 与 `call_id = "{scheduled_id}:content-filter:b{batch_index}:attempt:{attempt}"`（草稿阶段 `occurred_at` 强制占位 `0`，正常提交由主线程覆写为当刻 `current_time`，异常中止由 `record_failed_evidence` 对齐至已提交 `state.current_time` 后无损补写落盘）。三者均自动纳入 `token_stats` 与 `by_call_class` 计量。
  - 同一调用的响应或失败事件 `model_response` 的 `data.request` 恒为 null（键照常出现），`caused_by` 恰一项，指向它的请求事件。请求只存一次；零点计划与回顾的证据本就如此。其余键照旧：`phase`、`call_id`、`attempt`、`response`、`error`，响应带 `protocol_feedback` 时也照旧。
  - 环境登记请求时记下请求规范 JSON 的 sha256；登记响应或失败时，核对它带来的请求与之相同。比较按规范内容，内容相同、只是重新构造（例如键的插入次序不同）的请求照常接受。
  - 不同说明请求在调用途中被改动：先写英文错误日志 `Model <phase> for call <call_id> carries a request that differs from its recorded request`，再抛 `ProtocolError("Model exchange request differs from its recorded request")`。这条响应不写入，运行按故障停下。
- **观察分件**：观察里七张随时间增长或几乎不变的表按内容单独存放一次，观察事件的正文只带它们的 sha256。存储形式如下表。

| 键 | 存储形式 |
| --- | --- |
| `activity_bindings` | 按行序，把所指活动开始时刻 `started_at` 的场景本地日期相同的相邻行归为一段，每段一个观察分件；正文存这些分件 sha256 的列表，次序即行序，没有行时是空列表 |
| `catalog_bindings`、`errand_item_bindings`、`known_activity_actions`、`locations`、`memory_layer`、`persona_views` | 整表一个观察分件，正文存一个 sha256 |
| 其余键（含 `todo_layer`、`goal_bindings`） | 照旧内联 |

- **观察分件的写入**：
  - 观察分件的正文是那张表或那一段行的规范 JSON 文本，sha256 按它的 UTF-8 字节计算；引用是 64 个小写十六进制字符的裸字符串，不是带标记的对象。
  - 观察分件存在运行库的 `parts` 表（`sha256` 主键、`body` 正文），只能新增，不能修改或删除；同一内容只存一次。
  - 观察与它的全部观察分件在同一事务写入：先登记分件（已有的同一分件不重写），再写观察；观察引用的每个分件都必须已在表中，否则整笔回滚。登记时正文的 sha256 与键不符报 `Observation part content does not match its sha256`，引用的分件不在表中报 `Observation part is missing`。
  - 每次观察都把全部分件重新编码、求摘要，不按日期缓存：过去某天的一段会因活动阶段变化、改称「（第二次）」或记忆层标注变化而改变。
  - 拆分不改动 `observe` 交给宿主的观察及其中任何容器；只给宿主的 `progress_layer`、`progress_meta` 不写入观察事件。要写入的观察缺少这七张表之一，报 `Observation lacks a table stored as a part`。
- **读取**：存储层读取任何事件都经同一个解码。
  - 观察的引用换回原表；换回前核对分件存在、正文的 sha256 与引用相同。
  - 不成立先写英文错误日志，再以 `IntegrityError` 拒绝，原因是 `Observation part is missing`、`Observation part content does not match its sha256` 或 `Stored observation part reference is invalid`。
  - 冻结观察、回看、名称解析与结算读到的观察，与写入前逐字节相同，键序也相同。
  - 没经过这个解码的读取拿到的是裸 sha256 字符串，按行取字段立即失败，不会静默读到别的内容。
  - 任何 SQL 条件只读信封字段和内联键，不读这七个键的内部。
  - 宿主照旧用 `observe` 返回的内存观察生成提示，存储形式不进入任何提示。
- **观察分件不是素材**：
  - 素材按 `AssetRef`（带模态与来源）引用，逐个文件落盘刷盘，在事务之外先发布，每次提交与恢复都重读复核，导出时逐个复制。
  - 观察分件是运行库里与观察同一事务的行，按裸 sha256 引用；导出时换回原表，不另成工件。
  - 观察分件与素材不共用名称。

```mermaid
flowchart LR
  O["observe"] --> M["内存观察"]
  M --> H["宿主提示"]
  M --> S["拆分"]
  subgraph T["同一事务"]
    P["parts 表"]
    E["带引用的观察事件"]
  end
  S --> P
  S --> E
  R["读取"] --> D["唯一解码"]
  D --> F["完整观察"]
  F --> X["冻结观察、导出与检查工具"]
```

## 数字足迹

`app-usage.jsonl` 的事实共八种，共同字段是 `fact_kind`、`agent_id`、`activity_id`、`app_id`、`source_event_id`。

| `fact_kind` | 另带字段 | 来源 |
| --- | --- | --- |
| `app_use` | `segments`、`status` | 自带 app 的活动（人物点名使用的内容 app、搜索最终锁定或归属的下单 app，以及人物打开咨询的个人助手 app）；引擎代为打开的 app 的 `app_foreground` 事件 |
| `content_consumed` | 内容身份、结算区间、位置、是否完成、推送身份 | 实际内容结算 |
| `push_delivered`、`push_opened`、`push_released` | 推送身份、内容身份、会话身份、时刻 | 推送的送达与实际转换 |
| `app_touch` | `occurred_at` | 回调规则 `footprint_chain` 的足迹；出行和付款不再写自动时间点 |
| `payment_notification` | `occurred_at`、`amount_fen`、`order_ids`、`title`、`summary` | `payment_notification` 事件 |
| `order_notification` | `occurred_at`、`order_ids`、`title`、`summary` | `order_notification` 事件；`activity_id` 为 null |

`app_use` 是 app 真实在前台的区间，分两种来源。自带 app 的活动（`APP_BOUND_ACTIONS = ("interact", "search", "assistant")`），活动数据里有 `app_id`：人物点名使用的内容 app，区间是这项 interact 活动的正秒结算；
搜索所在的 app（由开始时 `prefer` 锁定，或完成结算按命中商品所属关联下单应用众数归属），区间是这项 `search` 活动的执行区间，`data.app_id` 为 `None` 的纯地点或纯到店搜索没有 `app_use` 行；人物咨询的个人助手 app（`assistant` 恒带真实个人助手 `app_id`，如 `"chatgpt"`、`"claude"`），区间是这项 `assistant` 活动的正秒结算执行区间；搜索与个人助手均不写 `app_foreground`。
引擎代为打开的 app（导航、购买时下单的内容 app、支付 app；下单的内容 app 可以是人物在 `prefer` 里写的那个）由 `app_foreground` 投影：同一活动、同一 app 一行，字段与人物点名使用的行完全相同；
`segments` 是这一对活动与 app 的全部前台区间，按时间升序，首尾相接的并成一段；`status` 是所属活动在导出截止时的状态；
`source_event_id` 是最后一条贡献区间的 `app_foreground` 事件。
下游区分来源看 `activity_id` 在 `activities.jsonl` 里的 `activity_type`：`interact` 是人物点名使用内容 app，`search` 是搜索所在的下单 app，`assistant` 是咨询个人助手 app，`travel` 是导航，`purchase` 是下单或付款。
`app_use` 行排在文件最前，按各行第一条来源事件的先后排列；其后是其余事实，按事件先后。
app_touch、payment_notification 和 order_notification 是系统点事实，不拥有播放、停留或复看时长。
「支付成功」由抽到的支付 app 发；抽到直付时由下单的内容 app 发，到店且直付不发。三种订单通知都由下单的内容 app 发。
内容消费使用实际内容结算区间和当前内容身份，不能使用活动起止墙钟差计算，暂停时间不计入。
人物点名使用的内容 app 休闲浏览沿已审短队列 `approved_queue` 顺播下一条（见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」），条与条之间是结算边界，前后两段首尾相接，
所以一次使用不论放了几条都只有一行 `app_use`，`segments` 只被暂停分开；每一条各有自己的进度事件、`content_consumed` 行和 `played` 经历，
一条被别的结算边界切成几段时照旧是几行。人物收尾结束的一次使用 `status` 是 `cancelled`；人读文字的终局写「结束使用」（见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」），不改这个机器字段。

`location-stays.jsonl` 每段停留一行，由 `location_entered` 与 `location_left` 按 `session_id` 配对投影，按进入事件的先后排列。

| 字段 | 取值 | 含义 |
| --- | --- | --- |
| `agent_id` | 人物编号 | 所属人物 |
| `session_id` | 停留会话身份，文件内唯一 | 这段停留；与推送事实的 `session_id` 是同一套身份 |
| `location_id` | 已登记地点 | 地点 |
| `entry_kind` | `run_start`、`arrival`、`travel_ended_early` 之一 | 这段停留怎样开始 |
| `entered_at` | 纪元秒；`run_start` 的那一行等于运行开始时刻 | 进入时刻 |
| `left_at` | 纪元秒或 null，不早于 `entered_at` | 离开时刻；导出截止时还在这里则为 null |
| `enter_source_event_id` | 一条 `location_entered` 事件 | 进入的来源 |
| `leave_source_event_id` | 一条 `location_left` 事件，`left_at` 为 null 时为 null | 离开的来源 |

购买投影保存实际订单商品、门店、平台、付款 app、数量、价格与履约事实。人物写的 `prefer` 原文只在 `action_requested` 事件的请求里，购买工件不为它加字段。
付款、到站与收货分开；收到的经历只能来自已提交的本人真实收货事件。地点内容的完成效果（含 `food` 补的能量）不是收货，不进购买投影，也不是「收到」这种已核验经历。
到店与外卖每条 `goods_received` 事件在原有字段上记录实际卖出商铺 `store_id` 与该份商品的 `quality`（好、中、坏）。导出的购买事实中，每条 `receipt` 收货行与 `verified-experiences.jsonl` 中的 `received` 经历行沿用来源事件的这两个字段。即时电子收货（`instant`）与快递取件（`station_pickup`）既不写 `store_id` 也不写 `quality`；食品、零食与饮料的这两种收货照样带胃口结论 `palate`（见「事件与来源」）。核验按 `order_id` 对应已履约订单，检查商铺一致、品质合法、来源事件一致，每份只有一条收货。食品、零食与饮料的收货另带胃口结论 `palate`（见「事件与来源」），`receipt` 收货行沿用来源事件的 `palate`，`received` 经历行不带。核验另查：`palate` 恰出现在这三类的收货事件与收货行上、行与事件的值相等、形状合法、`store_fatigued` 只出现在到店与外卖上；不按分录重算、不复核定额。任一条不成立先写英文错误日志，再报 `Goods receipt palate disagrees with its order or source`。商品类（`category == "goods"`）收货另带执念结论 `craving`，`receipt` 收货行沿用来源事件的 `craving`，核验查 `craving` 恰出现在商品类收货事件与收货行上、行与事件值相等且通过 `valid_craving`（且冻结目录核对食材包商品恒为 `null`、`craving_expired` 指向声明了 `sale_window.ends` 的非饮食非食材包商品），任一条不成立先写英文错误日志再报 `Goods receipt craving disagrees with its order or source`。
有延误的外卖在一趟配送的 `delivery_arrival` 事件顶层记录天气总延长 `weather_delay_seconds` 和实际比下单预计晚的 `late_by_seconds`。这两项是已经发生的秒数。该趟「订单已送达」通知用同一到达事实解释延误一次。外卖的购买与在途订单事件快照只公开下单预计；快递到站沿用原有正文。
对象的显示名一律取自这次运行冻结的环境目录，不从观察记录里取；日时间线的写法见「显示写法与检查工具」。

## 显示写法与检查工具

运行查看器、导出的一天时间线、`scripts/inspect_run.py`、人物零点做计划时读到的「已核验经历」句，四处用同一套写法；
质量报告 `timeline_labels` 检查的一天时间线各行跟着一天时间线走。写法是说明一项活动或一条手机事件是什么的那几个字，
不含时刻、状态和时长，这些由各处另写。Python 一侧的使用方都调用同一处实现（`display_wording.py`），运行查看器经 `tools/run_viewer/wording_adapter.py` 直接调用该唯一实现，不再维护跨语言镜像。

### 写法总表

尖括号里是从冻结的环境目录取到的名称；「·」两侧各有一个半角空格；括号、冒号、分号、顿号都是全角；「×」是乘号。
「样例环境」指 `tests/fixtures/dataset-environment/`。

| 情形 | 格式 | 例子 | 样例环境的例子 |
| --- | --- | --- | --- |
| 用 app 看到一条内容 | 使用<app 名>《<标题>》 | 使用哔哩哔哩《散步装备准备》 | 使用哔哩哔哩《测试文章》 |
| 一次使用里连着看了两三条 | 使用<app 名>《<标题一>》《<标题二>》…… | —（运行查看器时间轴副槽位把首尾相接的几次使用归入同一连续使用链并在悬浮分录与抽屉详情中合并展示，不多于三条时也用这个格式，多于三条照下一行；见下文「运行查看器里的连续使用」） | 使用哔哩哔哩《测试剧集第一集》《测试剧集第二集》 |
| 一次使用里连着看了超过三条 | 使用<app 名>《<标题一>》《<标题二>》《<标题三>》等 <K> 条 | — | 使用抖音《测试短视频》《测试短视频二》《测试实况》等 4 条 |
| 在地点做一件独立的事 | 在<地点显示名>：<单元名> | 在淀山湖大道东渡悦来城公寓：早上洗漱 | 在家：测试休息 |
| 在地点做一个系列 | 在<地点显示名>：<系列名>《<集一>》《<集二>》…… | 在淀山湖大道东渡悦来城公寓：做晚饭《备菜做饭》《吃晚饭》《洗碗收拾厨房》 | 样例环境没有地点系列，测试在副本上加 |
| 购买，一张经 app 下单的订单 | 购买<商品列表>（经<app 名>下单） | 购买冰美式咖啡（经瑞幸咖啡下单） | 购买牛肉面（经美团下单） |
| 购买，到店 | 购买<商品列表>（到店） | 购买冰美式咖啡（到店） | 购买饭团、纸巾（到店） |
| 购买，一次分成几张订单 | 购买<首张订单商品列表>（……）；<其余订单商品列表>（……） | 购买冰美式咖啡（经瑞幸咖啡下单）；薯片（到店）（示意） | 购买牛肉面（经美团下单）；纸巾（到店） |
| 搜索，有 app 归属 | 搜索〈搜索意图〉（<app 名>） | 搜索热汤面（美团外卖） | 搜索食品（美团） |
| 搜索，没有 app | 搜索〈搜索意图〉 | — | 搜索纸巾 |
| 个人助手 | 咨询<app 名>：<提问摘要> | 咨询 Claude：帮我看看最近三天外卖花了多少 | 样例环境未配个人助手；多人夹具例：咨询 ChatGPT：今天晚饭吃什么清淡点 |
| app 前台区间 | app 前台 · <app 名> · <步骤> | app 前台 · 淘宝闪购 · 下单 | app 前台 · 高德地图 · 导航 |
| 订单通知 | 订单通知 · <app 名> · <标题> | 订单通知 · 淘宝闪购 · 订单已送达 | 订单通知 · 美团 · 订单已下单 |
| 消费通知 | 消费通知 · <app 名> · 支付成功 | 消费通知 · 支付宝 · 支付成功 | 消费通知 · 微信 · 支付成功 |
| 出行 | <出行方式名>去<地点显示名> | — | 驾车去公司 |
| 睡眠 | 睡觉 | — | 睡觉 |

选哪一行看活动快照的 `kind` 和 `data.app_id`；在地点做的事再看这一行第一条内容的目录行：

```mermaid
flowchart TD
    A["一项活动的快照"] --> B{"kind"}
    B -->|"interact"| C{"data.app_id 为空吗"}
    C -->|"不为空"| D["使用 app 的写法"]
    C -->|"为空"| E{"这一行第一条内容的目录行有 series 吗"}
    E -->|"没有"| F["在地点做独立的事"]
    E -->|"有"| G["在地点做一个系列"]
    B -->|"purchase"| H["按 data.order_ids 找订单记录，按订单分段"]
    B -->|"search"| I["搜索的写法"]
    B -->|"assistant"| N["个人助手的写法"]
    B -->|"travel"| J["出行"]
    B -->|"其余种类"| K{"在中文种类表里吗"}
    K -->|"在"| L["写表里的种类名：睡眠是「睡觉」"]
    K -->|"不在"| M["运行故障"]
```

没有专门写法的种类，写中文种类表 `ACTIVITY_KIND_LABELS` 里的种类名；不在这张表里的种类是运行故障。

### 各情形的细则

**标题怎样列。**

- 标题一律按内容身份 `content_id` 到冻结的环境目录里取，不读快照里随带的 `content_title`。
- 一条事件指向哪条内容：进度事件 `activity_progress` 的正文带着 `data.content` 时，取其中的 `content_id`，也就是这一段里真正放过或做过的那一条；
  事件没有这一项时（受理事件都没有），取活动快照的 `data.content_id`。一集做到头的那条进度事件，快照已经换成下一集，所以不能一律读快照。
- 一行覆盖几条事件，就按事件的先后把它们指向的内容依次列出，每条一个书名号，书名号之间不加任何字符；相邻两条是同一条内容（`content_id` 相同）时只写一次。
- 没看完、没做完的也照列，不标「未完」。一行覆盖哪些事件，四处各不相同，见「四处各自怎样写」。
- 去掉相邻重复之后多于三条时只写前三条，后接「等 K 条」，K 是去重之后的总条数，数字两侧各一个半角空格，例如「《一》《二》《三》等 12 条」；
  恰好三条及以下照列。用 app 和在地点做系列都一样。上限是 `display_wording` 的常量 `TITLE_LIST_LIMIT`（3），四处的截断只由同一个公开函数 `title_list` 完成，
  运行查看器经 `wording_adapter.py` 直接调用该唯一函数，零点计划「动作结果」里的活动句（见[人物](06-agent.md)「零点计划」）也调用它。没写出来的各条仍逐条按身份取名，取不到照「取不到名称」处理。
- 同一个上限另有两处使用：今天条目结束行的标题段，写法只在[人物](06-agent.md)「今天条目」里定义（「等N条」，数字两侧不留空格）；
  进度层结果的 `details.contents` 只列这么多行（见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」）。

**在地点做的事。**

- 地点取活动快照的 `location_id`，也就是开始这件事时所在的地点，写它的显示名：`name`，有 `branch_label` 时是「`name`（`branch_label`）」。
- 单元名是人物点名时写的名称：独立内容是它的标题，不再重复写书名号；系列是系列名（内容行的 `series.title`），先写系列名，再列这一行覆盖的各集，只覆盖一集时是「在家：做晚饭《吃晚饭》」。
- 是不是系列，看这一行第一条内容的目录行有没有 `series`；一项在地点做的活动里的各条内容同属一个单元。app 里的系列不写系列名，只列各集标题。

**购买。**

- 商品和渠道都取订单记录：按快照的 `data.order_ids` 找到这次购买的各条商品履约记录，读其中的 `goods_id` 和 `app_id`。不读人物在请求里写的 `prefer`，也不读活动名。
- 订单是一次购买里下单 app 相同的全部商品履约记录，到店买的记录合成一张到店订单。按订单分段：带下单 app 的订单按 `app_id` 升序，到店订单排在最后；
  段与段之间用「；」，「购买」两个字只在最前面写一次。同一个下单 app 上点了两家店仍是一张订单、一段。
- 段内的商品按 `goods_id` 升序，同一件商品买了几份合写成「名称×份数」，各项以「、」相连，与订单通知正文同一写法。
- 渠道：`app_id` 不为空写「（经<app 名>下单）」，为空写「（到店）」。只在 app 里卖的快递商品与即时电子商品都有下单 app，同样写「（经<app 名>下单）」。
- 余额不足而失败、被提前结束的购买照写同一句，状态由各处另写。

**搜索。**

- 搜索意图取搜索活动私有数据的 `query`（见[状态与序列化](09-io-formats.md)「世界、人物与活动」）。
- 搜索活动的 `data.app_id`（开始时由 `prefer` 锁定，或完成时按提交商品关联下单应用众数归属）不为空时在后面加「（<app 名>）」，为空时不写括号。
- 搜索期间的 app 前台由这项搜索活动自己带着，不是一条手机事件，没有「app 前台 · …… · 搜索」这样的行，app 只出现在搜索这一行里。

**个人助手。**

- 应用名按个人助手活动私有数据的 `data.app_id` 从冻结的 `app-catalog.jsonl` 读取（缺失时报与其他对象一致的未登记错误）。
- `<提问摘要>` 统一调用 `state/observation/labels.py` 单源定义的 `prompt_summary(data.prompt, limit=24)`（将连续空白折叠为单个半角空格，半角竖线 `|` 替换为全角 `｜` 以防破坏时间线 Markdown 表格，超过 `24` 个 Unicode 码点时截断并加 `…`），运行查看器经 `wording_adapter.py` 直接调用 `display_wording.py` 复用同一算法，拼为「咨询<app 名>：<提问摘要>」。
- 个人助手咨询期间的手机前台同样由这项 `assistant` 活动自己承载，不写 `app_foreground` 手机事件。

**手机事件。**

| 记录 | 写法 | 取值 |
| --- | --- | --- |
| `app_foreground` | app 前台 · <app 名> · <步骤> | 步骤的中文名：`navigation`「导航」、`ordering`「下单」、`payment`「付款」，闭集只有这三个 |
| `order_notification` | 订单通知 · <app 名> · <标题> | 标题取事件自带的 `title`：「订单已下单」「订单已发货」「订单已送达」 |
| `payment_notification` | 消费通知 · <app 名> · <标题> | 标题取事件自带的 `title`，恒为「支付成功」 |

app 名按事件的 `app_id` 取；功能 app 也在冻结的 app 目录里，所以取得到。直付时消费通知由下单的内容 app 发，写的就是它的名称。
遇到这三个之外的步骤时，`display_wording.py` 照旧抛错拒绝，查看器端 `wording_adapter.py` 捕获后按原值拼为 `app 前台 · <app> · <step>`，不更改 `display_wording.py` 自身契约。

**出行和睡眠。** 出行按快照的 `travel_method_id` 和 `destination_id` 取名，引擎自带的步行固定是 `walking`「步行」；睡眠写中文种类表里的「睡觉」。

### 四处各自怎样写

| 哪里 | 用到写法的行 | 一行覆盖哪些事件 | 写法前后还写什么 |
| --- | --- | --- | --- |
| 导出的一天时间线，以及质量报告 `timeline_labels` 检查的行 | 每行的「活动」一栏 | 同一活动首尾相接的结算段合成一行，覆盖这些段的进度事件。时间线不读受理事件。活动暂停后再恢复是两行，各列各的 | 起止、总时长、段数三栏 |
| `scripts/inspect_run.py` 的 `events` | `activity_progress` 行、`action_accepted` 行里的活动；`environment_event` 里的三种手机事件 | 一条事件，只有它指向的那一条内容 | 见下文「检查工具」 |
| 人物零点做计划时读到的「已核验经历」 | 内容经历句 | 一条内容推进经历，只有那一条内容（经历的 `content_id` 取自进度事件的 `data.content`） | 「<起>–<止> <写法>」，句子见[人物](06-agent.md)「进度、待办与记忆」 |
| 运行查看器 | 时间轴主/副槽位条块标签与悬停分录、右侧检查抽屉的当刻处境/活动与订单详情、事件流摘要；时间轴微尺度手机事件标记与消费账本订单段 | 时间轴条块与抽屉活动详情：一项活动的全部受理事件与进度事件，按事件序号；时间轴副槽位中的连续使用组覆盖其全部成员各个执行段的进度事件。事件流与微尺度标记：单条事件 | 见下文「运行查看器」 |

一段不间断、不跨零点的活动，时间线的行和查看器时间轴该活动的标签写出的是同一句。暂停后恢复、或跨过零点的活动，时间线分成几行、各列各的，查看器按活动与执行段保留同一显示名并在悬停与抽屉详情中把各段的内容列全；
受理之后一秒都没有推进就结束的活动，时间线没有这一行，查看器仍写出受理时选中的那一条。
标题上限只在同一条写法包含多条内容时起作用：时间线的一行覆盖休闲顺播或单次使用的一整次活动，查看器抽屉与时间轴副槽位连续使用组也是；`inspect_run.py` 与经历句每行只有一条内容。

**时间线标签质量检查（`timeline_labels.label_findings`）。**
质量报告逐行检查时间线活动标签不得泄漏英文活动种类名（`ENGLISH_KIND_NAMES`）与内部标识形态（`_ID_SHAPE`），并按标签结构区分系统投影段与人物自由文本段（保持从左到右出现次序）：
- `咨询<app 名>：<提问摘要>`：`咨询<app 名>` 段去书名号与引号后执行全量检查（英文种类名与 `_ID_SHAPE`），`<提问摘要>` 自由文本段仅检查内部十六进制摘要形态 `_HEX_ID_SHAPE`（`[0-9a-f]{12,}|#[0-9a-f]{6}`），避免把数学变量、英文词或嵌套引号误判为内部标识泄漏，同时继续捕获未解析的 `<app 名>` 标识与长十六进制泄漏；
- `搜索<搜索意图>` 与 `搜索<搜索意图>（<app 名>）`：`搜索` 与末尾可选 `（<app 名>）` 段执行全量检查，`<搜索意图>` 自由文本段仅检查 `_HEX_ID_SHAPE`，避免把日常连字符商品词（如 `type-c`、`wi-fi`）误判为内部标识，同时继续捕获异常 app 标识与十六进制泄漏；
- 其余活动标签行照旧先去掉书名号《》与引号「」内的内容标题，再执行全量英文种类名与 `_ID_SHAPE` 检查。

经历句交给写法的快照只有三项：`kind` 是 `interact`，`location_id` 是这项活动的地点，`data.app_id` 是经历的 `app_id`；内容序列只有经历的 `content_id` 一条。
一条内容被结算边界切成几段仍是几句，系列逐集一句。

### 名称的唯一来源

名称只有一个来源：这次运行冻结的环境目录。任何一处都不从观察记录里取名称。

| 素材名（`environment_assets` 的键） | 读哪些字段 | 得到什么 |
| --- | --- | --- |
| `catalog/app-catalog.jsonl` | `app_id`、`name` | 全部 app 的名称，内容 app、功能 app 和个人助手 app 都在 |
| `catalog/content-catalog.jsonl` | `content_id`、`title`、`series.title` | 标题；单元名（有 `series` 取 `series.title`，否则等于标题） |
| `catalog/merchant-catalog.jsonl` | `goods_id`、`name` | 商品名 |
| `catalog/location.jsonl` | `location_id`、`name`、`branch_label` | 地点显示名 |
| `catalog/travel-method.jsonl`（可选，环境没有这份文件时清单里没有这个键） | `travel_method_id`、`name` | 出行方式名；步行不在文件里，固定为 `walking`「步行」 |

| 使用方 | 清单 | 素材 |
| --- | --- | --- |
| `scripts/render_day.py` 的命令行、`scripts/inspect_run.py` | 数据库所在运行目录的 `manifest.json` | 同一目录的 `assets/<sha256>` |
| 导出写时间线和质量报告 | 足迹库持有的运行清单 | 运行目录的 `assets/<sha256>` |
| 导出认证重算质量报告 | 导出清单的 `frozen_run_manifest` | 导出目录的 `assets/<sha256>`：导出复制了全部环境素材，只凭导出目录就能重算 |
| 零点计划的经历句 | 不回读文件 | 运行中的引擎用内存里的目录，它与冻结的素材是同一份字节 |
| 查看器 | 目标运行目录的 `manifest.json`，或导出目录清单的 `frozen_run_manifest` | 目标运行目录或导出目录磁盘上的 `assets/<sha256>` 文件 |

Python 一侧读冻结素材时沿用导出认证的读取：先核对素材名集合，再逐个按摘要定位并复核字节数与摘要，然后用登记环境时的同一套严格行模型解析各行。

### 取不到名称

Python 一侧的使用方都是要出结论的工具或人物的输入，取不到名称就是运行损坏，一律抛 `IntegrityError`，下表三句新的英文先写同文的错误日志；
查看器是容错的阅读工具，标出缺失。

| 情形 | Python 一侧 | 查看器 |
| --- | --- | --- |
| 身份不在冻结的环境目录里 | `Displayed object is not registered in the frozen environment: <kind> <identity>`，`<kind>` 是 `app`、`content`、`goods`、`location`、`travel_method` 之一 | 显示成「名称缺失（<身份>）」，同一个 `(kind, key)` 在当前 `ViewerCatalog` 实例只写一次英文错误日志 `logging.error("Missing recorded object name: %s %s", kind, key)` |
| 清单登记的素材文件不存在 | `Frozen environment asset is missing` | `logging.error("Frozen catalog file is missing: %s", asset_name)`，这一份目录容错构建空映射并记入 `missing_assets`；`environment_assets` 缺少四份必需目录之一时同样写这一句 |
| 素材的字节与清单不符 | `Frozen environment asset identity is invalid` | 只核对 `size_bytes` 字节数：`logging.error("Frozen catalog file size disagrees with the run manifest: %s", asset_name)`，容错构建空映射并记入 `missing_assets` |
| 素材名集合与清单不符 | `Frozen environment asset set is invalid`、`Frozen catalog file set is invalid` | 不检查 |
| 某一行不是合法的 JSON 对象，或不合当前的行模型 | 登记环境时的同一句英文原因，带文件名和行号 | 只要求每非空行能解析成 JSON 字典：`logging.error("Frozen catalog file is unreadable: %s", asset_name)`，容错构建空映射并记入 `missing_assets`；多出来的字段不管 |
| 购买活动的 `order_ids` 在订单记录里找不到 | `Purchase activity has no recorded order: <order_id>` | 先写一次英文 `logging.error("Purchase activity has no recorded order: %s", order_id)`，再补占位渠道订单交由容错映射在订单位置显示「名称缺失（<order_id>）」 |
| 活动种类没有专门的写法，也不在中文种类表里 | `Unsupported activity kind for display: <kind>` | 没有专门写法的种类在查看器展示处显示「—」（其中个人助手空白或缺失 `prompt` 时保留应用名并补「名称缺失（prompt）」） |

Python 一侧取不到名称时：`render_day.py` 的命令行不写出时间线文件；导出不发布；导出认证失败；`inspect_run.py` 以该错误退出；零点计划是运行故障，运行停下并保留已确认的部分。
运行查看器遇到缺失或非法文件时写英文错误日志并按缺失展示。

### 运行查看器

本地只读运行查看器由 `python -m tools.run_viewer [<目录>] [--host 127.0.0.1] [--port 0] [--browser | --no-browser] [--cache-dir <路径>]` 提供（Windows 亦可直接双击 `tools\run_viewer.cmd` 或把目录拖到该脚本图标上启动）。HTTP 服务端、数据源适配与目录外观察索引仅使用 Python 标准库（`http.server.ThreadingHTTPServer`、`sqlite3`、`json` 等）并单向调用 `worldmock` 只读公开接口（绝不被 `src/worldmock/` 反向导入）；默认桌面窗口外壳（`tools/run_viewer/desktop.py`）通过开发依赖 `pywebview` 承载同一套零构建原生 ES Module 与 Canvas 2D 前端（无外部 CDN 请求、无说明性 `.hint` 横幅），传 `--browser` 时改用系统默认浏览器打开，传 `--no-browser` 时仅运行无头回环 HTTP 服务。查看器不做导出认证，支持无初始目录启动欢迎页、将运行目录或导出目录（或目录内 `manifest.json` 等文件）直接拖入窗口获取真实磁盘路径加载（或系统原生选目录框 / `.work/runs/` 本地运行发现），可直连**运行目录**（包括正在运行中的模拟，无需先执行 `worldmock export`）或**导出目录**，切换与运行全程对源目录坚持严格零写入。

```mermaid
flowchart LR
    Target["目标目录（可空启动，支持拖放或选定运行目录/导出目录，严格只读）"] --> Sources["sources.py + workspace.py：目录归一、最近运行发现与热切换"]
    Sources --> Indexer["indexer.py：目录外增量观察索引（.work/viewer-cache）"]
    Wording["wording_adapter.py + display_wording.py"] --> Indexer
    Wording --> Queries["queries_timeline / wakeup_inspector / queries_domain"]
    Cont["continuous_use.py：连续使用聚合"] --> Indexer
    Indexer --> Queries
    Queries --> Server["server.py：127.0.0.1 ThreadingHTTPServer + POST /api/open-source"]
    Server --> Desktop["desktop.py：pywebview 独立窗口 / 系统浏览器"]
    Desktop --> UI["static/*.js：欢迎拖放页 · 共享 TimeViewport · 右侧唤醒检查抽屉"]
```

- **数据源识别与运行活性**：`detect_source` 优先识别导出目录（存在 `manifest.json` 且顶层含 `frozen_run_manifest` 字典及 `artifacts.events.path`），其次识别运行目录（存在含 `agent_ids` 与 `window` 的 `manifest.json` 及 `footprints.sqlite`）。无初始目录启动时 `GET /api/meta` 返回 `{"loaded": false, "run_id": null, "source_kind": null, "recent_runs": [...]}`；`GET /api/sources` 返回当前路径与 `.work/runs/` 下按 `manifest.json` 更新时间倒序发现的运行列表；仅限本机回环客户端（`127.0.0.1` / `::1`）调用 `POST /api/open-source` 或桌面桥接 `open_path` / `pick_folder` / `pick_folder_path` 切换源（若传入目录内文件路径则自动归一到其所属父目录；若传入顶层无 `manifest.json` 但包含 `export/manifest.json` 或 `run/manifest.json` 的执行打包目录，优先归一至 `export` 目录，其次 `run` 目录；切换失败时保留原加载源不变）。运行身份 `run_id` 与运行时区 `window.timezone` 取自运行清单，工作区 `MEMORY.md` 直接读取运行目录 `agents/agent_<编号>/MEMORY.md`；当打开运行目录时复用 `worldmock.runtime.monitoring.status`（`read_status`、`event_type_counts`）报告 `liveness`（`running`、`waiting_for_model`、`stale`、`stopped` 或 `null`），仅在活性为 `running` 或 `waiting_for_model` 时前端默认开启每 `2500 ms` 一次串行 `GET /api/meta?sync=1` 实时盯盘刷新。
- **目录外缓存与严格零写入**：全部派生观察索引保存在源目录之外（默认仓库根或当前工作目录下的 `.work/viewer-cache/<run_id>-<source_kind>-<path_sha256_12>.sqlite`，支持 `--cache-dir` 覆盖且严禁置于 `target_dir` 内部或等于 `target_dir`）。打开运行目录的 SQLite 连接一律使用 `?mode=ro` URI 并执行 `PRAGMA query_only=ON;`，读 JSONL、清单、`MEMORY.md` 与 `assets/<sha256>` 仅用只读句柄，绝不在目标目录创建锁文件、WAL 或 `-shm` 副产物。
- **原子前缀指纹核对与增量分页同步**：查看器观察索引缓存结构版本为 `_CACHE_SCHEMA_VERSION = 3`（将 `purpose == "content_filter"` 纳入索引分类 `_PURPOSE_CLASS`，不增加主唤醒 `turn_count` 且不覆盖 `sub_session_kind`）。每次打开与同步先探测源头 `(first_event_id, check_event_id, latest_seq)`：若缓存缺失、`meta_state` 缺失、缓存版本不符，或缓存记录的 `(run_id, source_kind, first_event_id, indexed_through_seq, indexed_event_id)` 五元组与源头不符（如覆盖重跑、分支回退或空库截断），立即关闭并删除旧缓存及同前缀 `-wal`/`-shm` 并从 `event_seq = 1` 重建。同步期间严格沿用 `EVENT_PAGE_SIZE = 256` 分页：运行目录每页读完即在 `finally` 关闭只读连接，页间不持读锁以避免与运行宿主 `120` 秒写事务争锁；导出目录则由 `meta_state.source_byte_cursor` 记录续扫偏移，从 `events.jsonl` 按换行增量读取（遇末尾半行即停），持久化精确 `(byte_offset, byte_length)` 与 `balance_accumulators_json`（保证增量同步后的每笔 `balance_after_fen` 连续准确）。
- **观察分件与按需正文水合**：`observation` 的七张`观察分件`大表与完整 `model_request`/`model_response` 正文绝不复制进观察索引，索引建库阶段仅提取 `balance_fen`、`location_id`、`body.values.*` 与 `active_activities` 等标量字段。只有在右侧抽屉穿透单次`唤醒`或单条事件原文（`GET /api/wakeup/{wakeup_id}`、`GET /api/event/{seq}`）时，`read_raw_event` 才从运行目录按需开启只读连接调用 `rehydrate_observation` 解码`观察分件`，或从导出目录 `events.jsonl` 按 `(byte_offset, byte_length)` 单次寻址读取原行。
- **冻结目录容错读取**：`wording_adapter.py` 直接读取目标目录磁盘上的 `assets/<sha256>`，只要求文件存在、字节数等于清单 `size_bytes` 且每非空行能解析为 JSON 字典；任何必需目录缺失或损坏均写入对应英文 `logging.error(...)`、记入 `/api/meta` 的 `catalog.missing_assets` 并以 `_FaultTolerantMapping` 输出「名称缺失（<身份>）」，确保查看器不因残缺素材崩溃。

#### 多尺度时间视口与分轨工作台

主舞台首屏采用共享像素时间轴 `TimeViewport`（Canvas 2D 分轨渲染，全页所有时间轨与曲线共用 `[viewStart, viewEnd]`）与同步联动的**活动流水表**（`GET /api/activity-stream`，支持`分屏（图+表）`、`仅流水表`、`仅时间轴图`三种布局切换，默认`分屏`），并配套「记忆、足迹与长程诊断」及「事件流与只读 SQL 审计」两个协同视角与右侧可调宽/收起检查抽屉（未选中目标时默认收起以留出主舞台宽度，点击任意图元、流水行、事件或直达目标时自动展开）：

- **同步活动流水表（`GET /api/activity-stream`）**：与当前视口时间范围和人物筛选实时同步，按场景本地日分组依次列出全部活动条块及可选穿插的 `action_rejected` 异常行，展示起止时刻、可读中文时长、人物、槽位与类型徽章、所在地点、完整不截断的规范中文活动写法（附多段`连续使用`标号与购买花销）及状态；支持按`主槽位`/`副槽位`/`被拒动作`与关键词即时筛选、服务端分页展开、点击行直接联动高亮时间轴条块并在右侧抽屉定位所属`唤醒`（`wakeup_id`），点击「聚焦」将时间轴缩放至该活动区间。

- **多尺度交互、像素密度刻度与三档细节层次（LOD）**：支持顶部预设窗口切换（`全程`、`月`、`周`、`日`、`6小时`、`1小时`）、全程全局缩略导航带（Minimap Brush，叠加每日令牌开销与异常标尺，支持拖选聚焦）、以光标为中心的鼠标滚轮缩放、水平拖拽平移（带同档 LOD 视口预取缓冲以消除拖拽白边）、键盘快捷键及双击时间段或活动条聚焦放大至微观尺度；顶部时间轴按视口像素密度自适应生成跨夏令时对齐的日零点主刻度与日内整点次刻度。`GET /api/timeline` 依据窗口跨越天数 `span_days = (end - start) / 86400.0` 自动切换三档 LOD：`span_days > 7.0` 为 `macro`（宏观密度：主/副轨按像素桶堆叠活动类型时长占比、唤醒轨聚合异常钉、同城短停留合并）；`0.25 < span_days <= 7.0`（含 1 天「日」预设）为 `meso`（中观详情：真实活动条块、完整 `location_stays`、规范中文城市天气标签、跨城出行连线与全部唤醒节点）；`span_days <= 0.25`（`<= 6` 小时）为 `micro`（微观秒级：追加逐段 `activity_segments` 边界、内容完成标记与 `app_foreground`/`order_notification`/`payment_notification` 手机事件标记）。
- **多人物独立折叠分轨与 Min-Max 保真曲线**：以 `AGENT_PALETTE` 为任意多位数字人分配独立色带与可折叠分轨组，每组依次呈现：`地点停留`轨（含规范中文城市天气标签与跨城出行连线）、`主槽位`/`副槽位`双行活动轨（按条块像素宽度严格测量截断，同组`连续使用`悬浮与选中联动高亮并在连续跨度上显示合并展示名称与`悬停分录`）、`唤醒与异常`双层轨（区分常规、`action_rejected`、`truncation_retry`、`day_session_compacted` 与挂起恢复的`搜索子会话`/`个人助手子会话`，异常标记置顶呈现，密集常规唤醒退化为刻度细线以避免遮挡），以及拆分为上下两带的生理与资金曲线轨——`能量与胃口`轨（带千卡参考刻度、饥饿/紧急警戒底色与`顺`/`腻`胃口结论标记）与`状态与余额`轨（睡眠债、放松需要、社交需要与账户余额读数），左栏按曲线同色标注各指标名。`GET /api/series` 在采样点数 `N <= width_px * 2` 时返回原始点（`mode: "raw"`），在 `N > width_px * 2` 时按 `B = max(60, width_px // 2)` 个像素时间桶保留极值按时间先后输出（`mode: "minmax"`），确保短时饥饿低谷（`< 800 kcal` / `< 400 kcal`）与余额骤降绝不被均值平滑抹掉，并在进食/收货时刻叠加`胃口结论`标记。
- **右侧唤醒与日会话增量穿透抽屉**：点击时间轴条块、唤醒点、曲线点、拒绝榜单或事件行即自动展开抽屉并按需水合该次 `唤醒`（`GET /api/wakeup/{wakeup_id}`）。默认渲染以当次唤醒为中心的增量流：上/下唤醒与仅异常唤醒快速跳转、由 `model_request` `进度层`或 `errand_lifecycle` 提取的 `reminded_errands`、当刻客观处境卡与 `工具层.gate` 五项门禁灯、入站边界 `role: "tool"` 差量、双向提取的思考原文（兼容 `model_response` 的 `message.reasoning_content` / `provider_specific_fields.reasoning_content` 与同日 `model_request` 历史 `assistant` 思考轨迹）、原生工具调用与沙盒拒绝（突出 `error_code`、`reason` 与未核验 `self_note`），并在对应位置原地内嵌可折叠的`搜索子会话`、`个人助手子会话`及 `内容过滤重抽`（`purpose == "content_filter"`）轨迹与 `Fact Guard` 核验卡片（不混入主行动轮次）。切换 `include_full=1` 可按需水合完整七层切片（对紧凑 `groups` 形态调用 `expand_tool_layer` 展开为 `targets` 再生成下钻条目）、`day_session_compacted` `折叠摘要`、同人物同阶段前序请求块级 `diff` 与原始 JSON。
- **长程诊断与双目标受控只读 SQL 审计**：第二视角提供 `年回顾 -> 月回顾 -> 日回顾` 三级联查（点击 `cited_event_ids`/`source_event_ids` 直接定位右侧抽屉）、`今日计划`、`个人事务`生命周期、`memory_updated`（按需分批展开）与 `MEMORY.md` 原文，全量分页消费流水（补全逐笔 `balance_after_fen`）、门店品质与外卖天气延误（`weather_delay_seconds`、`late_by_seconds`）及`胃口结论`台账，以及按 `CALL_CLASSES`（含 `content_filter`「内容过滤重抽」）统计的日度令牌/缓存命中率堆叠与 `action_rejected` 排行榜。第三视角提供服务端分页事件流与 `POST /api/sql` 受控只读 SQL 控制台：同时施加单语句 `SELECT`/`WITH`/`EXPLAIN` 检查、`?mode=ro` + `PRAGMA query_only=ON`、`conn.set_authorizer` 白名单（拒绝一切写操作、`ATTACH`/`DETACH`、`PRAGMA` 与事务语句）、`5.0` 秒 `set_progress_handler` 超时保护与 `200` 行返回上限（`truncated` 标记）；运行目录开放 `index` 与只读 `run`（`footprints.sqlite`）双目标，导出目录禁止 `target="run"` 并返回 HTTP `403`。

### 运行查看器里的连续使用

一次 app 使用在休闲浏览沿已审队列 `approved_queue` 顺播时，本来就是一项活动；但一次使用停下（单条播完、已审队列播完而停下，或被人物收尾结束）、
人物同一秒又打开同一个 app 时，手机前台没有断过，库里却是几项活动。运行查看器把这样的几次使用连起来显示。

- app 使用是种类为 `interact`、`data.app_id` 不为空的活动；在地点做的事、购买、搜索、个人助手、出行、睡眠和引擎代为打开的 app 前台都不参加。
- 执行段是一项活动真正在执行的一段时间：区间为正的进度事件的结算区间，同一项活动里首尾相接的并成一段，暂停留下空档。
- 连续使用是同一个人物、同一个 app 的 app 使用的若干执行段，一个接一个，后一段开始的那一秒正是前一段结束的那一秒，取尽可能长的一串；每个执行段恰好属于一条连续使用，不与别的段相接的执行段自成一条。
  两个整数秒原样比较，没有容差：隔一秒、两段重叠、换了 app 都不连；不同人物各算各的。
- 由服务端 `continuous_use.py` 计算并随观察索引增量同步预计算落表（含分组编号、合并展示写法与段标号）：同一人物、同一 app 的执行段按开始时刻排好，并列时按结束时刻，再按这一段第一条进度事件的序号，从前往后逐段归组；视口缩放、平移、筛选与翻页均直接读取落表结果，不另行重算。
  跨零点仍是一条；运行在使用途中截止时，最后一段到最后一次结算为止。只有一段的连续使用照上文的写法显示。

两段及以上的连续使用在查看器三处这样写：

| 位置 | 写什么 |
| --- | --- |
| 时间轴副槽位条块与悬停/选中 | 有执行段同属一条两段及以上连续使用的几项 app 使用在共享时间轴副槽位中拥有同一个 `continuous_group_id`，悬浮或选中任一条块时联动高亮整条连续使用链，并在悬停分录与合并展示名称中按先后接续全部执行段放过的内容：「使用<app 名>《标题》《标题》……」，相邻的同一条只写一次，多于三条时照「标题怎样列」只写前三条加「等 K 条」。条块的悬停分录保留完整的「<起>–<止> · <这一条连续使用的写法>」，两段及以上的再加「 · 连续使用，共 <n> 段」；微观尺度按真实执行段绘制区间，暂停或空白没有结算记录处不画条块。 |
| 活动详情与抽屉标记（`continuous_mark`） | 这项活动有执行段属于一条两段及以上的连续使用时写「<整条的开始>–<整条的结束> · 第 <i> 段，共 <n> 段」，时刻是月/日 时:分，例如「09/28 20:19–09/28 20:43 · 第 1 段，共 3 段」；在同一条里占了几段时段号以「、」相连，例如「第 1、3 段，共 3 段」；执行段分属两条时两条都写，按先后以「；」相连，自成一条的那一段不写。其余活动这一栏是「—」 |
| 事件流与抽屉受理提示（接续标注） | 一次 app 使用的第一个执行段不是所在连续使用的第一段时，开始它的那条受理行（带着这项活动的受理事件里序号最小的那一条）末尾加「 · 接续 <整条的开始> 起的连续使用」，时刻是月/日 时:分，例如「已受理 · 使用哔哩哔哩《家庭合照挑选》 · 计划 1分 · 接续 09/28 20:19 起的连续使用」。其余各行都不加字 |

只在查看器里合并：连续使用在显示时算出，不写进数据库和导出；导出里每次使用仍是自己的一行 `app_use`，同一个 app 首尾相接的行不合并，
导出的一天时间线和 `inspect_run.py` 不因它变化。查看器里其余数到或列出 app 使用的地方（活动数、统计聚合、地点停留轨与微尺度手机事件标记中的 app 前台）都不变。

### 检查工具

`scripts/inspect_run.py <运行目录> <子命令>` 只读一次运行，有八个子命令（已移除过时的 `continuation` 子命令及 `same_moment_rounds` 统计）：

| 子命令 | 打印什么 |
| --- | --- |
| `summary` | 运行身份、状态、缓存命中/未命中令牌与各类事件的条数 |
| `events [--type] [--agent] [--tail] [--full]` | 一行一事件的事件流，含 `continue_activity`、`lookup_targets` 与 `day_session_compacted` 摘要，可按类型和人物过滤；`--full` 打印全文 |
| `event <序号>` | 一条事件的全文 |
| `money` | 全部资金流水与期末余额 |
| `body [--agent]` | 观察里的身体轨迹：能量、睡眠不足、饥饿与困意分级 |
| `flows [--tail]` | 事件正文 `resource_flows` 里的分录 |
| `rerun` | 真实复验的八项指标，只报告，不作门禁 |
| `workday --environment <环境目录>` | 全员工作量与作息统计（JSON）；班次、住处与播报间隔取自完整环境输入（`personas/*.toml`），`persona_sha256s` 须等于运行清单 |

`event` 与 `events`（含 `--full` 和一行摘要）读到的观察先把观察分件换回原表（见「事件与来源」），与存储层解码的结果相同，打印的与写入时的观察一致。
分件缺失或摘要不符时以 `IntegrityError` 退出；观察里在分件键上带整表的旧运行库同样以 `Stored observation part reference is invalid` 退出，不为旧库留读取分支。
其余子命令不读观察分件。

时刻一律按运行清单的 `window.timezone` 显示，格式是 `%m-%d %H:%M:%S`，与运行这条命令的电脑的时区无关；`events` 里前台区间的起止用同一个时区。

`inspect_run.py` 的各子命令按事件序号窗口分页读库：每条语句至多读 256 条事件，读完即放开读锁，只读命令开始时已提交的
事件，运行中可以使用。`summary` 的各类条数走类型表达式索引、不读事件正文，次序与以前相同：条数多的在前，条数相同按
首条事件的序号；`money` 只取资金变化非空的事件。输出与以前逐字节相同。`render_day.py` 的订单记录经类型索引读取。

`events` 每行的前半段是「`[序号] 时刻 a人物 事件类型`」，后半段是摘要；「活动短语」是上文的写法，出行和睡眠写活动名：

| 事件 | 摘要 | 例 |
| --- | --- | --- |
| `action_accepted`，事件带活动快照 | `<活动短语> → <status>` | `使用哔哩哔哩《散步装备准备》 → in_progress`；`购买冰美式咖啡（经瑞幸咖啡下单） → in_progress` |
| `action_accepted`，事件不带活动快照（例如修订当日计划） | `<message> → <status>` | `Day plan revised → completed` |
| `action_rejected` | `<error_code>: <reason>`，原样不截断 | `ACTIVITY_PRECONDITION_UNMET: Place the order after arriving at a location.` |
| `memory_updated` | `<episodes 的条数> 条` | `2 条` |
| `action_requested` | `<tool_name> <request 的 JSON，前 80 个字符>` | |
| `activity_progress` | `<活动短语> → <status>` | |
| 三种手机事件 | 写法后照次序跟上起止或订单身份 | 「app 前台 · 美团 · 下单 <起> → <止>」「订单通知 · 美团 · 订单已下单 <order_ids，以空格相连>」「消费通知 · 支付宝 · 支付成功 <order_ids>」 |
| 其余事件类型 | 信封上的 `resource_changes` 非空时是它的 JSON（前 100 个字符），否则是正文 JSON（去掉 `request`、`response` 两个键，前 90 个字符） | 付了车费的出行受理结果显示资金变化 |

受理、拒绝、记忆、请求四种行直接取所列的键，不设回退；键不存在说明事件不是当前格式，照 `KeyError` 失败。停留进出的行写种类、地点与进入方式。

`rerun` 的「进食次数」在本人零食、食品、饮料收货的不同订单数上，加上 `data.content.completion_effects.food` 不为 null 的 `activity_progress` 事件条数，每条计一次，两个档位都算；
「首次进食前最低能量」与它读同一组进食时刻：每人每个本地日最早的一次进食，取收货与这些事件中较早的那个，事件取 `occurred_at`。

`scripts/render_day.py` 写出的时间线文件是 UTF-8、LF。它读整个运行库，所以在任何平台上与截止在最后一条事件的导出里
同名的时间线逐字节相同；截止更早的导出只投影截止前缀，见「完整导出认证」。

`render_day.py` 和 `inspect_run.py events` 用严格的行模型解析冻结的目录，读不了冻结的 app 目录里还带着已删除字段的旧运行：当前的行模型按未知字段拒绝这样的行，
不为旧运行留读取分支；查看器只要求目录文件每行是 JSON 对象，仍打得开这些运行。

## 冻结输入、检查点与分支

运行素材按原字节冻结 `personas/*.toml`（按文件名升序）、`config.toml`、`catalog/manifest.json` 和目录清单文件表登记的每个目录 JSONL，另外冻结生成的 `map.json`。
`catalog/map.jsonl` 是数据集声明的距离，按原字节冻结；`map.json` 是引擎生成的整张图，按规范 JSON 冻结，这两项是不同的素材。
导出自查先读冻结的目录清单，再要求冻结素材的名字集合恰为前述环境根文件、`personas/*.toml`、`map.json` 加文件表里的每个 `catalog/` 路径；
冻结清单的文件表必须包含全部必需文件、且不含必需与可选文件名以外的路径，目录摘要按文件表里的全部文件重算。
清单保存原始字节摘要（含多人物 `persona_sha256s`）、五项环境身份、多模型档 `ModelIdentity` 元数据与非密模型参数。凭据正文不进入清单、事件或报告。

检查点绑定准确事件前缀、共同世界（含 `AgentState.assistant_threads` 个人助手会话历史、`AgentState.suspended_loop` 无栈挂起载荷、`AgentState.day_session` 日会话状态、`AgentState.craving_table` 执念表与内容活动 `ActivityState.approved_queue` / `autoplay_enabled`，`WORLD_SCHEMA_VERSION = 23`）和全体人物工作区素材。
运行宿主的每一步之后写一个共同检查点，只推进不唤醒的步也写（见[运行装配与决策循环](10-runtime.md)「时钟屏障与并发唤醒循环」）；检查点不更新、不删除，每一步都能恢复，恢复从失败的那一秒继续；反事实分支干预清空全部人物 `suspended_loop` 与 `day_session`（保留检查点前已提交的 `assistant_threads`）。
检查点表的一行是 `(checkpoint_id, body, record_sha256)`：`body` 是 zlib 流（RFC 1950，压缩级别 1，头两字节 `78 01`），
解压后恰为检查点载荷的规范 JSON 字节；`record_sha256` 是这些未压缩字节的 SHA-256。检查点记录、恢复分支写出的
`restored-checkpoint.json`、导出清单里的最终检查点和它的认证因此都与压缩无关。读取检查点先解压、再核对摘要：行不存在、
`body` 不是二进制、解不开或摘要不符，都报 `Checkpoint is missing or its record is damaged`。
人物工作区快照是 gzip 压缩（级别 6）的 POSIX tar，素材的 `media_type` 是 `application/gzip`，来源是 `{kind: workspace}`。
gzip 头部固定为 `1f 8b 08 00 00 00 00 00 00 ff`：修改时刻为 0、不写文件名、系统字节为 255。tar 与压缩前相同：只含普通文件，
按相对路径排序，权限 0600、修改时刻 0。同一工作区在任何时刻快照都得到同一素材。恢复先完整解压并核对 CRC 与长度，
解不开报 `Workspace snapshot archive is invalid`，再照下文核对成员后展开。导出与认证把快照当作按摘要和字节数核对的
素材，不打开它。
分支复制全部冻结环境素材和所需快照，
恢复前认证归档成员，拒绝绝对路径、符号链接、别名与覆盖已有目标文件。
人物工作区恢复只校验一次：每个人物的快照展开后，工作区里的普通文件恰为空集，或恰为 `MEMORY.md` 与 `memory/episodes.jsonl`，否则报 `Restored agent workspace members are invalid`；不为空时 `MEMORY.md` 去掉空白后不能为空，条目文件按[状态与序列化](09-io-formats.md)「人物工作区」逐行严格读回，任一不成立报 `Restored agent memory is invalid`；检查点缺某个人物的快照报 `Checkpoint is missing an agent workspace snapshot`。全部人物通过之后才发布子目录。统一静态 `Role`、名字与模型身份不在工作区里，恢复不另核它们：冻结的 `personas/*.toml` 与父运行的一致由运行清单的 `persona_sha256s` 核对，模型身份与代码身份由运行清单（v11）核对。

分支按存储字节复制父库截止前缀。先按事件序号分页经唯一的行解码器逐条校验父事件，核对每行的序号、身份与正文一致，逐个
读取并核对每条事件引用的素材，同时记下前缀里出现的运行身份；`source_run_ids` 仍是这些运行身份加新运行身份的升序集合。
然后把父库以只读方式附加，在子库一个事务里复制观察分件、按事件顺序插入素材索引行（同一摘要只留第一条），再用
`INSERT … SELECT` 按序号复制事件行；提交后子库与父库前缀的条数和逐行摘要（序号、身份、正文）必须相同，否则报
`Branch event copy disagrees with the parent prefix`，分支不发布。父库只被读取，不被改写。子库的事件行就是父运行当时
写下并读过的字节。

分支清单带 `lineage`：父运行清单的 `lineage` 加一项，描述父运行这一段，按段先后排列；新建运行的 `lineage` 为空数组。
该项依次记：父运行身份 `run_id`；这一段的模拟起点 `simulated_from`（前一项的 `checkpoint_time`，父运行自己的 `lineage`
为空时是运行窗口起点）；分出所用检查点 `checkpoint_id`、`checkpoint_event_seq`、`checkpoint_time`；父运行在分出时的最后
事件 `last_event_seq`、`last_event_time`、`last_recorded_at`；丢弃的事件数 `discarded_events`（最后事件序号减检查点事件
序号）；结束原因 `end_reason` 与 `end_error`；分出时刻 `branched_at`（UTC 墙钟）。
结束原因取父运行这一段自己的（前一项检查点事件之后的）最后一条 `run_failed` 或 `run_ended`，`run_failed` 时 `end_error`
是它的 `data.error`，否则为 null；都没有（被结束进程或仍在运行）为 `no terminal event`。查询只走主键和人物类型索引；
父运行没有任何事件时报 `Run has no committed event`。
`source_run_ids` 仍是排好序的来源集合，顺序只由 `lineage` 表示。

## 完整导出认证

导出固定事件截止、摘要素材、活动、app 使用、购买、已核验经历、地点停留、分城气象、日时间线及质量报告。
导出清单的结构号 `EXPORT_SCHEMA_VERSION` 是 14（`purchases.jsonl` 与收货事件新增商品类执念结论 `craving`，环境事件闭集新增 `craving_expired`）。`artifacts` 的键恰为 `events`、`activities`、`verified_experiences`、`purchases`、`app_usage`、`location_stays`、`weather`，
每个值是 `{path, rows, sha256}`，`location_stays` 的 `path` 是 `location-stays.jsonl`、`weather` 的 `path` 是 `weather.jsonl`（覆盖 `[daily_coverage[0] - 1 day, daily_coverage[-1] + 1 day]` 全城逐日气象，含 `{city_id, local_date, condition, weather_label, speed_factor, min_temp_c, max_temp_c}`，按 `(city_id, local_date)` 升序，由导出包内冻结环境资产投影）；
结构号不符报 `Export manifest is not a committed supported version`，键集不符报 `Export artifact set is invalid`。
app 的开关、订单通知和地点停留只进事件与这些工件，不进质量报告。
质量报告 `quality.json` 的结构号是 14。它的 `input_warnings.code_counts` 的键恰为运行输入警告码闭集的两个值
`CONTENT_EMPTY_WITH_MEDIA_TASTES` 与 `LOCATION_NAME_SUSPICIOUS`（见[配置](08-configuration.md)「校验与输入冻结」），
闭集之外的码只计入 `unrecognized_code_counts`。
质量报告的 `lineage` 节只读冻结清单：父运行各段 `parents`（身份、检查点、结束原因、错误、丢弃事件数、停机秒数 =
分出时刻减父运行最后一条事件的落盘时刻）、按结束原因的计数、停机总秒数与段数 `segment_count`；`decision_rhythm` 统计 `decision_started` 的 `wakeup_id` 计数；`errand_metrics.conclusion_memories` 按 `(agent_id, wakeup_id)` 关联；`CALL_CLASSES` 依次单列 `"search_session"`、`"assistant_session"` 与 `"content_filter"`，汇总 `kind == "day_session_compacted"` 环境事件次数为 `compaction_count`（移除对已退场记忆回填 `_backstop` 的检查），同步统计 `cached_input_tokens`、`uncached_input_tokens` 与 `cache_hit_ratio` 并按日会话与截断序列判定调用分类，新增 `"content_filter"` 是质量报告结构号升到 14 的原因。冻结清单的 `lineage` 不是数组时报 `Quality report manifest has no lineage`。它不计入
`transport_or_terminal_failures`，该统计仍只数导出事件里失败阶段的模型证据。导出认证按已认证的事件重算整份质量报告并逐值比较，
结构号或任何一个键与当前代码算出的不同，都报 `Export quality report disagrees with authoritative events`。

质量报告的 `model_usage.by_call_class` 按调用类分列模型用量。一次调用的类结合事件序列与它的 `model_request` 事件判定，
不读响应事件里的请求副本；读的是同 `wakeup_id` 前序紧邻 `model_response` 的 `protocol_feedback.error_code`、事件的 `purpose` 与 `call_id`，以及请求里的 `purpose`、`tool_choice`、`extra_body`、各工具的
`function.name` 与各消息的 `role`：

| 类 | 请求形状与判定条件 |
| --- | --- |
| `fresh_decision_turn` | 没有 `purpose` 的行动请求（`tools` 含 `start_main_activity`、不属于 `truncation_retry`），消息角色序列恰为 `["system", "user"]`（日初首轮） |
| `turn_with_history` | 同样的行动请求，消息长度大于 2（同日后续唤醒、唤醒内多轮、搜索或个人助手恢复、或 Compaction 后带尾部历史轮） |
| `truncation_retry` | 没有 `purpose`，`tools` 含 `start_main_activity`，且同一 `wakeup_id` 内前序紧邻 `model_response` 的 `protocol_feedback.error_code == "OUTPUT_TRUNCATED"`（无论 `thinking` 开启与否及 `tool_choice` 取值） |
| `search_session` | `purpose` 为 `"search_session"`：隔离上下文的 `LLM Search Session` 内部检索调用（不污染主唤醒统计） |
| `assistant_session` | `purpose` 为 `"assistant_session"`：个人助手子会话 `AssistantSessionRunner` 内部多轮检索与回答调用（不污染主唤醒统计） |
| `content_filter` | `purpose` 为 `"content_filter"`：按需内容过滤与重抽运行器 `ContentFilterRunner` 调用（覆盖 `app_push` 与 `interact` 通道，不污染主唤醒统计） |
| `consolidation` | 没有 purpose，不带工具：记忆巩固；只出现在历史运行里，新运行恒为 0 |
| `reflection` | 没有 purpose，工具恰为 `submit_reflection`：就寝反思及其校验重试；只出现在历史运行里，新运行恒为 0 |
| `plan_day` | `purpose` 为 `plan_day`：零点计划及其校验重试 |
| `memory_digest` | `purpose` 为 `memory_digest`：日、月、年回顾及其校验重试 |

上述十类按上表次序总是列出；请求形状不属于任何一类、或终态响应没有对应请求事件的调用归入 `unrecognized`，这一行只在出现时
列在最后。每行给出请求事件数、提供商响应数、已知 token（与 `model_usage.token_usage` 同一口径，兼容从 `usage.prompt_cache_hit_tokens` 或 `usage.prompt_tokens_details.cached_tokens` 提取 `cached_input_tokens`、`uncached_input_tokens` 与 `cache_hit_ratio`）、可计价响应数、
可计价响应的缓存命中输入（网关仅提供 `prompt_tokens_details.cached_tokens` 时同样按两者之和等于 `prompt_tokens` 派生 `prompt_cache_hit_tokens` 与 `prompt_cache_miss_tokens`）、未命中输入与输出 token 合计、峰时响应数、峰时占比（峰时响应数除以可计价响应数，保留六位小数）
与估算成本；没有可计价响应时，按计价拆开的 token、峰时占比和估算成本为 null，峰时响应数为零。
各行请求事件数与提供商响应数之和等于 `model_usage` 顶层的同名计数。
这一节只读已认证事件，不改变任何事件或请求。

计价时段按 `pricing_snapshot.peak_utc`：UTC 周一至周五 01:00–04:00 与 06:00–10:00，按请求事件的 `recorded_at` 判定。
供应商在中国法定节假日不按峰时计价，质量报告不读节假日：落在工作日节假日的调用按峰时估价，估算成本偏高。

完整运行要求正常运行终态和成功最终共同检查点；时钟到达终点不能单独宣称完整。
活动保留全部实际来源，来源身份去重；活动时长来自正秒结算，暂停不计入。
`activities.jsonl` 每行是这项活动在截止范围里的最后一份快照，加上执行区间与来源。interact 活动的最后一份快照来自活动进度事件时，这一行带 `data.played_count`，
例如导出截止在运行中途、截止前最后一条带它快照的是进度事件；其余 interact 行带 `data.played`：终结的活动最后一份快照是终态结果或生命周期事件，
运行截止时还在进行或暂停的活动另有截断快照，所以完整运行导出的 interact 行都带 `data.played`。模型响应与失败事件的 `data.request` 为 null（见「事件与来源」）是结构号升到 8 的原因；导出清单顶层带 `lineage`（与冻结运行清单的 `lineage` 相等）也是升到 8 的原因。
`lineage` 不是数组或与冻结运行清单不同时报 `Export lineage disagrees with the frozen run manifest`。
导出经存储层的同一解码读取事件，`events.jsonl` 里的观察是换回原表的完整观察，每行自足；
`parts` 表不进导出，下游读者（含 LabelKit 与数据集工具）不解析引用。

导出按事件序号分页读取截止前缀：每页一条读语句、至多 256 条，读完即放开读锁，截止之后的事件一条不读。每条事件经
运行库唯一的行解码器按事件模型校验，照旧以规范 JSON 写成 `events.jsonl` 的一行，边写边算 SHA-256。六份工件、质量报告和日时间线都由
这同一遍读出的截止前缀算出；日时间线也只读截止前缀里的活动进度与订单记录：截止早于最后一条事件时，截止之后才结算的
段不进时间线。截止在最后一条事件时，导出与以前逐字节相同。

导出、导出认证和行为评估在内存里保留每条事件的**事后读取视图**：观察、模型请求、模型响应三类大事件去掉下表的庞大
载荷，其余事件原样。表外的键（包括以后新增的键）原样保留；`events.jsonl` 与运行库里的事件始终完整。表里的键没有一个
事后读取会读；新的质量指标或检查要读其中一个，先把它移出表。

| 事件类型 | 内存里去掉的 |
| --- | --- |
| 观察 `observation` | `activity_bindings`、`persona_views`、`tool_layer`、`interaction_bindings`、`catalog_bindings`、`memory_layer`、`goal_bindings`、`locations`；`errand_item_bindings` 里没有被任何 `errand_bindings` 行引用的商品行（不是对象、缺 `product_id` 或 `name`、`product_id` 不是字符串的行一律保留） |
| 模型请求 `model_request` | `request` 里每条消息的 `content` 与 `reasoning_content`，每个工具 `function` 的 `description` 与 `parameters` |
| 模型响应 `model_response` | 同上的 `request` 部分；`response.choices` 每一项的 `message` |

导出认证读 `events.jsonl` 两遍。第一遍只按字节算 SHA-256 和行数（按 `bytes.splitlines` 切行），不解析任何一行，
摘要不符报 `Export artifact hash is invalid`，行数不符报 `Export artifact row count is invalid`。第二遍逐行解析，先做活动
快照检查（退役种类、退役 `title` 字段），再按事件模型严格校验，然后只把事后读取视图留在内存；读完再算一次摘要，两遍
读到的字节不同同样报 `Export artifact hash is invalid`。其余检查与重算不变，读的是事后读取视图。认证返回导出清单与
活动行，不返回事件；事件条数取清单的 `artifacts.events.rows`。

认证重算投影与摘要、核对实际源事件、资金历史和最终余额、冻结原字节及目录摘要，
并验证当前活动槽位、本人收货与内容区间。重新计算摘要不能为伪造事实提供可信来源。
付款自查按订单归组：商品履约记录属于最终检查点里列出它的那个购买活动，同一次购买里下单 app（`app_id`）相同的记录是一张订单，
到店记录合成一张到店订单。每张已付款的订单恰有一条付款事件，它的购买活动、记录集合、金额、时刻、账户差额和受理来源都与这张订单一致；
一张订单不得只付一部分。两次购买走同一路线（店铺、收货地、下单 app、履约方式都相同）时各算各的，不并成一张订单。
到站取件通知的来源到站事件，起因恰为列出该记录的付款事件；本人在驿站领取的收货事件，起因是带着该记录领取后快照的取件动作结果。
外卖收货的起因恰为所属订单的 `delivery_arrival` 事件且 `occurred_at == arrived_at <= received_at`：清醒送达时该到达快照状态为 `delivered`（`received_at == arrived_at`）；睡中送达而在睡醒当刻补结时该到达快照状态为 `arrived`（`received_at > arrived_at`），重算订单最终状态（`orders_by_id`）随对应的 `goods_received` 事件将 `arrived` 推进为 `delivered` 并写入 `received_at`。全部 `goods_received` 事件均须满足 `recipient_asleep` 不为真，否则报 `Goods receipt cannot occur while recipient is asleep`。
即时电子订单（`instant`）在付款完成当秒于同一事务内直接结算收货：它与到店订单（`pickup`）一样，`goods_received` 的起因恰为所属订单的 `purchase_payment` 事件且时刻等于 `paid_at`；其中 `instant` 与快递取件（`station_pickup`）一样既不写 `store_id` 也不写 `quality`（只有 `pickup` 与 `delivery` 写 `store_id` 与合法 `quality`）。

手机记录的自查都只读已导出的事件、工件和最终检查点，任一不成立导出不发布。

| 检查 | 要求 | 不成立时的英文错误 |
| --- | --- | --- |
| 前台事件与订单通知的来源 | 字段闭集、系统可见、恰一个起因；前台区间为正且结束于事件时刻；通知的标题、正文和记录集合合法 | `System app event fields are outside the current contract`、`App foreground step or interval is invalid`、`Order notification text or order set is invalid` |
| 停留事件的来源 | 字段闭集、系统可见、起因个数与 `entry_kind` 相符 | `Location stay event fields or source are invalid` |
| 自动 `app_use` | 所属活动是出行或购买；`segments` 等于该活动该 app 全部前台区间合并的结果，每段落在所属活动真实执行的区间之内；`status` 等于所属活动的状态 | `Automatic app use disagrees with its foreground events` |
| 导航区间 | 所属活动是出行，步骤全为 `navigation`，一趟出行只有一个导航 app；不越出这趟出行，不与同一人物任何购买、搜索、个人助手或用 app 的活动的执行区间重叠 | `Navigation app use overlaps a side activity or leaves its trip` |
| 下单与支付区间 | 所属活动是购买；下单区间的 app 是该购买某张订单的下单 app，且全部早于第一个付款段；每张付款时长大于 0 的订单，付款段 10 至 20 秒，按订单键的顺序排在购买末尾、互不重叠，订单上的付款起止与对应的支付前台区间一致，购买被截断时区间止于购买结束 | `Purchase app use disagrees with its order phases` |
| 同一时刻只有一个 app 在前台 | 同一人物全部 `app_use` 区间互不重叠、长度为正，导航、下单、支付、搜索所在的 app、个人助手 app 与人物点名使用的 app 一起查 | `App use intervals overlap or have no positive duration` |
| 「支付成功」 | 每张已付款订单，支付 app 与下单 app 不全为空时恰一条（`instant` 订单恒带下单 app，因此必有）；发送的 app 是支付 app，直付时是下单 app；金额、记录集合、时刻与起因和这张订单的付款事件一致 | `Payment notification count disagrees with actual payment`、`Payment notification disagrees with its actual purchase payment` |
| 订单已下单 | 每张带下单 app 的已付款订单（含外卖、快递与 `instant`）恰一条，时刻等于付款时刻，app、记录集合与起因和这张订单一致；未付款的订单没有 | `Order notification count disagrees with actual payment, shipment or delivery`、`Order notification disagrees with its actual order event` |
| 订单已发货 | 每趟已付款的外卖或快递配送至多一条；发货时刻不晚于导出里最后一条事件的时刻时恰一条；时刻等于付款时刻加「付款至公开预计的非负间隔」的十分之一，向上取整到秒；到店与 `instant` 订单没有 | 同上两句 |
| 订单已送达 | 每趟已送达的外卖配送（状态为 `arrived` 或 `delivered`）恰一条，时刻等于送达时刻 `arrived_at`，起因是这一趟的到达事件；快递、到店与 `instant` 没有 | 同上两句 |
| 冻结环境里的 app | 导航的 app 是绑定了该出行方式的功能 app，下单的 app 是内容 app，支付的 app 是绑定了购买的功能 app 或内容 app，个人助手活动的 app 是 `role == "assistant"` 的个人助手 app；「支付成功」的 app 同支付；订单通知的 app 是内容 app | `Foreground app disagrees with its frozen app role or binding`、`Payment notification disagrees with its frozen app`、`Order notification disagrees with its frozen content app` |
| 停留工件 | `location-stays.jsonl` 与由事件重新投影的结果逐行相同 | `Export location stays disagree with committed events` |
| 停留的先后 | 恰一行 `run_start` 且是第一行，进入时刻等于运行开始；各行按时间先后互不重叠，只有最后一行的离开时刻可以为 null | `Location stays overlap or are out of order` |
| 停留与出行 | 每个 `arrival` 对应一趟走完的出行：到达时刻、目的地相同，前一行的离开时刻和地点等于这趟出行的开始时刻和出发地；每个 `travel_ended_early` 的地点等于前一行的地点；每次离开对应一次被受理的出发 | `Location stay disagrees with its actual travel` |
| 停留与最终检查点 | 各行与检查点世界状态里的停留会话逐一对应：身份、地点、开始时刻相同；离开时刻非空时等于会话的结束时刻，为 null 的那一行对应结束于运行截止的会话 | `Location stays disagree with the final checkpoint` |
| 分城气象工件与事件 | `weather.jsonl` 与从冻结环境目录及配置种子投影的结果逐行相同，且 `events.jsonl` 中每条 `weather` 系统事件与之完全一致 | `Export weather facts disagree with frozen environment`、`Export weather events disagree with exported weather` |
| 身体结算 | 每条 `body_settlement` 的「结算后」等于「结算前」逐项加减本事件的分录，只看能量、睡眠不足、放松需要、社交需要四项，容差 1e-9；越过上下界、四项之外的分录、别的主体的分录都算不成立 | `Body settlement after-state disagrees with its own resource flows` |

`app_touch` 只剩回调足迹：`rule_id` 是冻结的 `catalog/callbacks.jsonl` 里登记的一条回调规则的身份，`step` 只取 `browse` 或 `payment`；
没有冻结这份文件的运行不得有 `app_touch`。规则身份没有登记、或步骤不在这两个值之内，都报 `App touch step disagrees with its source`。
坏素材或投影拒绝发布，已有正确导出不被半成品覆盖。评估同样先认证输入。运行查看器不做认证，它怎样直连运行目录或导出目录并读取冻结的目录素材见「显示写法与检查工具」。

## 运行比对

两次运行是否给了人物同样的经历按记录比对。字段分类只在这里定义，`scripts/compare_runs.py` 照此实现（支持 `WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`EXPORT_SCHEMA_VERSION = 13` 与 `quality.json` v14，并把 `weather.jsonl` 纳入导出 JSONL 比对清单）：

质量报告的 `day_plan_metrics.<代码摘要>.external_constraints` 下，`source_event_ids`、
`other_rejections.source_event_ids` 与 `missing_evidence_event_ids` 由报告生成器按随机事件身份排序。
这三组引用映射到事件序号后重新排序再比较；保留重复项，缺项和指向别的事件仍算不同，未知引用仍报错。
其他引用列表保持原有顺序。

- **身份**：事件的 `event_id`、`caused_by` 与工具里声明的引用字段，映射到所指事件的序号；检查点身份映射到它的 `checkpoint_created` 事件的序号；运行身份映射到段次序。映射是双射，引用指向别的事件仍然算不同。动作、活动、唤醒（`wakeup_id`）、订单等复合身份含运行身份，照原文比较：它们也是随机流的键，比对的两次运行必须使用同样的运行身份。人物工作区 `MEMORY.md` 已核验经历行里的「来源事件」身份同样映射到事件序号；`memory_updated` 记下的 `MEMORY.md` 摘要（`memory_sha256`、`memory_before_sha256`）随这些身份变化，按首次出现的次序成双射比较，文件内容在每个比较的工作区快照里逐行比较。
  世界状态中的 `agents.*.errands.*.origin_event_id` 与 `pending_events[].caused_by[]` 也是事件引用，
  在重启点、日终、全部检查点与终态比较中按所指事件的序号映射。未知事件身份报告 `REFERENCE_NOT_AN_ID`；
  自由文本中的身份与未声明路径上的同名字段照原文比较，不按字段名或 UUID 形状统一替换。
  回顾事件 `memory_digest_generated` 的 `data.digests.*.source_event_ids[]` 与 `data.digests.*.cited_event_ids[]`
  同样映射到所指事件的序号；某一类为 null 时照常比较 null。
- **壁钟**：只有事件顶层的 `recorded_at` 与 `wall_elapsed_ms`、运行清单 `lineage` 各项的 `last_recorded_at` 与 `branched_at`、质量报告 `acceleration` 下的实测墙钟项、按记录时刻定峰谷的估价项与峰时计数、`lineage` 节的停机秒数。data 里的模拟时刻是事实，照常比较，例如记忆层「今天」各条的「时刻」。
- **传输记录**：`model_response` 信封里的 `transport_attempts`（失败发送的壁钟毫秒数与传输错误），不进任何提示。
- **丢弃尾段**：`lineage` 各项描述父运行越过重启点走了多远、为何停下（`last_event_seq`、`last_event_time`、`discarded_events`、`end_reason`、`end_error`）及质量报告 `lineage` 节里对应的项。重放以拒绝重启点之后的第一次调用重现重启，来源那一段可能是被杀或传输失败，所以这几项在来源与重放之间本来就不同；丢弃尾段本身不比较。
- **运行位置与代码身份**：运行清单里的模型服务地址（`base_url`、`metadata_url`，含对历史基线清单 `stage_model_identity` 等旧对比键的只读屏蔽，用于将历史基线与当前头版比对），以及 `code_sha256`、`git_commit`、`git_dirty`。`config_sha256` 不屏蔽：去掉各 `[models.*]` 中的服务地址后按 `config.toml` 原文重算摘要，再比较。
- **其余一律是事实**，逐值比较。
- **记录形式**的变化只能用声明的重建规则对齐。规则只用于没有任何提示、决策、准入或导出路径读取的记录形式，每条写明所依据的读取者检索；观察、绑定、动作事件、结算事件、记忆写入、模型请求与世界事实不能重建、投影或过滤，也没有按事件种类过滤的规则。
  唯一的例外是去掉 AgentSociety2 那次变更声明的四条规则，只用于那次变更的基线与新代码两次运行的对比，只改写基一侧：`workspace-members` 把基一侧的人物工作区快照改写成两个保留文件的形式（不列新格式没有的成员、首次写入的英文模板与空的条目文件，条目去掉恒定的 `tick`、`tick_duration_sec`、`refs` 与 `step_index`、`step_count`，编号改成连续序号，行尾改成 LF）；`memory-updated-form` 对齐 `memory_updated` 删去的三个键、条目编号的写法与人物首条 `memory_before_sha256` 的模板摘要，两侧 `episodes_sha256` 按首次出现的次序成双射比较；`model-request-parameters` 只去掉基一侧 `model_request` 的 `data.request` 里从未发出的 `stream`、`max_retries`、`transport_max_retries`；`prompt-fingerprint` 是数值规则，两侧运行清单的提示指纹恰为声明的两个值时对齐。
  两侧记录形式相同时各按自己记下的形式读取（检查点行的 zlib 流、`application/gzip` 的工作区快照，见「冻结输入、检查点与分支」），不需要规则；一侧检查点行是文本、另一侧是 zlib 流而没有声明对应规则时拒绝比较，工作区快照的媒体类型不同照常报为不同。
  `processed-actions-pruned` 先按既定必留键集合裁剪基一侧的已处理动作，并记录符合终态覆盖条件的键；
  保留状态各按本侧身份与素材摘要规范化后，才将这些键的基一侧 `result` 对齐为头一侧规范化后的 `result`。
  不把头一侧的原始事件身份放入基一侧再查询，也不规范化已剪掉的历史条目；动作条目的其他字段和必留键检查保持不变。
  此顺序用于恢复点、日终、全部检查点、终态与导出清单中的检查点；原始输入里的 `<event:序号>` 仍不是合法事件身份。

模型证据是录音应答运行的录音带：`model_request.data.request` 与 `model_response.data.response` 完整保存提供商原文，含推理，不得裁剪；`scripts/recorded_response_run.py` 兼容 `RunConfig` v6、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`WORLD_SCHEMA_VERSION = 22`、`extra_body.prompt_cache_key`、日会话连续 `messages` 以及 `search_session`、`assistant_session` 与 `content_filter` 请求的逐字节比较。
