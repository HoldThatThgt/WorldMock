# 睡前门禁可见性、内容过滤意图边界、可用余额公开与门店打烊消歧方案

- **状态**：提案已按评审裁决修订，待授权进入设计文档与代码实现；本文尚未改动运行代码
- **关联议题**：[Issue #27 晚睡生物夜提示冲突、内容过滤题材盲区与隐藏余额盲猜：uid_06 三十九天全周期实跑业务拒绝与标签假阳性归因](https://github.com/HoldThatThgt/WorldMock/issues/27)
- **分析基线**：`WorldMock` 提交 `598bf4ad`（`RULES_VERSION = 13`、`WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`PersonaConfig.schema_version = 6`、`RunConfig.schema_version = 6`、`CatalogManifest.format_version = 9`、`EXPORT_SCHEMA_VERSION = 13`、`quality.json schema_version = 14`；注：议题页眉所写 `EXPORT_SCHEMA_VERSION = 14` 实为 [quality.py](../../../src/worldmock/recording_engine/reports/quality.py) 质量报告结构号 `14`，[export.py](../../../src/worldmock/recording_engine/export/export.py) 的 `EXPORT_SCHEMA_VERSION` 在 `598bf4ad` 为 `13`）
- **相关模块设计**：[模拟引擎](../../design/04-simulation-engine.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)
- **证据范围**：本机已核对 `WorldMock-Dataset` 提交 `8447ea9e` 下 `26_1223_user6` 环境包的人物声明（`uid_06` 林远，`chronotype_midsleep = 5.5`、`sleep_need_hours = 7.0`、`balance_fen = 180000`）与涉事门店目录定义（`盒马鲜生海淀店`、`校园超市`、`曼玲粥`、`猪脚饭小馆` 均绑 `meituan`），并对全部涉及模块逐行核对了 `598bf4ad` 源码、双过程睡眠方程与存量测试契约；39 天单链段实跑（`run_id = 220c524bd4944938ba10f8303d85aa64`，`5,840` 次动作请求、`209` 次业务拒绝）的导出归档保存于外部快照，事件统计按议题引用。

---

## 1. 议题核查结论与心智模型总览

`#26` 合入主线后的首个 39 天单链段实跑已验证既有核心修复稳定生效：`detail = null` 打开内容应用被旧自述误杀降为 `0` 次、窗外应用推送降为 `0` 次、睡眠期间外卖自动进食降为 `0` 次、整晚 `2` 小时碎睡死锁未再复发。

在此干净基线上，扣除 `12` 次模型偶发指令遵循失误，其余 `197 / 209`（`94.3%`）次业务拒绝共同指向同一个心智模型断层：**引擎准入施加了精确的内部状态约束（个人生物夜开启钟点、内容应用静态目录边界、账户真实可用余额、外卖门店营业时段），但人物在六层观察与系统层规则中要么收到自相矛盾的引导，要么完全看不见对应事实，只能靠盲猜与试错碰壁**；此外，时间线标签检查把人物向个人助手请教数学题时写出的下标 `x_ij` 误判为目录内部标识泄漏。

```mermaid
flowchart LR
    subgraph Gaps["人物视角与引擎规则断层"]
        G_Sleep["睡前门禁黑盒与提示冲突: 107 次业务拒绝"]
        G_Content["静态内容应用误用与排他 detail 判空: 84 次业务拒绝"]
        G_Balance["环境层隐藏可用余额致低余额盲猜: 2 次余额不足并诱发查账与借粮"]
        G_Store["外卖门店未开门误报须本人到店: 4 次业务拒绝"]
        G_Label["时间线标签检查误伤个人助手数学下标: internal_ids 为 1"]
    end

    subgraph Fixes["最小正交治理方案"]
        F_Sleep["双分支睡前提示披露生物夜开启钟点 + 修正系统层矛盾措辞"]
        F_Content["澄清内容应用边界禁写排他死命令 + 非空 detail 判空给出浏览引导"]
        F_Balance["环境层公开格式化 balance 并纳入差量更新"]
        F_Store["购买报价四分支消歧: 无营业到店且有外卖店打烊时返 LOCATION_CLOSED 与营业时段"]
        F_Label["时间线标签检查结构化剥离用户自由提问与搜索意图段"]
    end

    G_Sleep --> F_Sleep
    G_Content --> F_Content
    G_Balance --> F_Balance
    G_Store --> F_Store
    G_Label --> F_Label
```

### 1.1 议题归因核对与源码评审补充修正

逐条核对 `598bf4ad` 源码、Borbély 双过程方程与存量测试契约后，议题全部五处现象与主根因均属实，同时发现若干必须纳入正式方案的边界细节与修正：

| 序号 | 议题归因项 | 源码与方程核对事实 | 评审结论与补充修正 |
| :---: | --- | --- | --- |
| 1 | 晚睡生物夜黑盒、系统层「`note` 只供参考」冲突与增量工具层不重发（`107 / 209` 次） | [sleep.py](../../../src/worldmock/simulation_engine/body/sleep.py) 为 `uid_06`（`midsleep = 5.5`、`sleep_need = 7.0`）算出生物夜 `00:45~09:00`；[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py) 同条规则先写「非夜间睡眠时段至多小憩 45 分钟」，后写「`sleep` 一行的 `note` 只供参考，不欠觉写常规整夜时长即可」；[observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py) 的 `_tool_changes` 仅在目标行变化时输出 `group_deltas`。按双过程方程实算：`00:28` 困意 `0.785` 后单次 `45` 分钟小憩仅使困意降至 `0.634`（高于 `NOCTURNAL_HYSTERESIS_MIN = 0.15`）；实跑 `01:25` 出现 `sleepiness = 0.000`、`deficit = 0.85h` 是因为多次被拒后连续睡了多段免检 `45` 分钟小憩（累计 `3.5~5` 小时）泄空压力 | **核心属实，补充两处修正**：在睡前提示上，未开放长睡分支不能一刀切写「`00:45` 前至多小憩 45 分钟」，否则在 `01:25` 连续小憩后或 `08:30` 晨醒后（已过 `00:45` 且仍在生物夜内，但 `sleepiness < 0.15`）会输出时间倒置的假提示，必须按 `in_biological_night` 真假拆为双分支并与 `_sleep_call_refusal` 同源；在增量观察上，保持 `ObservationBuilder.layer_changes` 纯无状态值差量，不加夜间强制重发特判——跨零点初始 `messages[1]` 与归家差量均已携带精确开启钟点 `HH:MM`，跨窗瞬间 `allow_long` 翻转会自动触发 `group_deltas.updated` |
| 2 | 内容应用细分题材耗尽黑盒与排他 `detail` 耦合触发 `ContentFilterEmptyError`（`84 / 209` 次） | [interact.py](../../../src/worldmock/simulation_engine/activities/content/interact.py) `ContentFilterEmptyError` 仅固定输出 `No suitable new content is currently available in <app>.` 与默认 `next_step = "Choose another action."`；[filter_prompt.py](../../../src/worldmock/agents/content_filter/filter_prompt.py) 要求严格遵守 `detail` 中的明确排除条件，使「此前未读过」「不接拉片」「不另开新专辑」直接淘汰目录内可重复或近似条目；同时有 `16` 次将静态内容应用误作实时账单、在途外卖追踪或定向新私聊 | **属实，补充确定性英文约束**：遵循全仓业务拒绝统一确定性英文模板规范，不透传过滤子模型的自由中文 `reason`；由于能走到 `ContentFilterEmptyError` 的请求已通过沙盒 `app_prerequisite_refusal`，应用内必然尚有其他可用内容，故按 `detail` 是否非空区分确定性拒绝原因与 `next_step`，并在系统层写明静态内容应用边界与 `detail` 禁写排他控制死命令 |
| 3 | 六层观察隐藏可用余额致低余额盲猜（`INSUFFICIENT_FUNDS` `2` 次 + 查支付宝账单 `6` 次 + 微信/QQ 借粮 `2` 次） | [environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py) 未暴露余额；核对 [narration.py](../../../src/worldmock/agents/prompt/narration.py) 可知 `FORBIDDEN_OBSERVATION_KEYS` 仅禁内部整分 `balance_fen` 与账户标识，未禁可读 `balance`；且 [assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 早已向个人助手暴露 `"balance": money_phrase(...)`，存在「个人助手看得见余额、人物本人看不见」的跨模块不对称 | **属实，同步补齐对齐**：在 `环境层` 公开 `"balance": money_phrase(...)` 并纳入 `_environment_changes` 差量与日内 Compaction 摘要；`LLM Search Session` 维持零余额隔离；并按裁决在 `零点计划` 动态输入尾段同步注入 `"当前可用余额"` |
| 4 | 支持外卖门店未营业时远程下单误报须本人到店（`4 / 209` 次） | 本机 `26_1223_user6/catalog/location.jsonl` 确认涉事四家门店均绑 `meituan`；[purchase_offers.py](../../../src/worldmock/simulation_engine/commerce/purchase/purchase_offers.py) 在 `eligible` 为空时无条件走 `_require_store` 抛 `Purchase requires presence at <店名> while it is open.`。同时核对 [search_catalog.py](../../../src/worldmock/simulation_engine/activities/search/search_catalog.py) `_unavailable_reason` 与存量测试 [test_purchase_prefer.py](../../../tests/integration/start_interfaces/test_purchase_prefer.py) 发现：当外卖店打烊但本城存在**正在营业的纯到店门店**（如 `四季便利`）时，确实应指引前往该营业门店 | **属实，补充完备四分支与选店修正**：不能简单把全部 `eligible` 为空且存在外卖店的情况都改成 `LOCATION_CLOSED`；必须先看本城是否存在营业中的纯到店门店（并在其中而非全部含打烊门店中取最近者，同时修复原实现可能指往打烊店的隐患），仅在本城无任何营业门店且存在绑外卖应用门店时返回 `LOCATION_CLOSED` 与最近外卖店的 `time_phrase`（选店与 `prefer` 无关，严守「意向不改变拒绝」原则） |
| 5 | 时间线标签检查将个人助手提问数学下标 `x_ij` 误判为 `internal_id`（`internal_ids = 1`） | [display_wording.py](../../../src/worldmock/recording_engine/projections/presentation/display_wording.py) 生成 `咨询<app 名>：<提问摘要>` 与 `搜索<query>`；[timeline_labels.py](../../../src/worldmock/recording_engine/projections/presentation/timeline_labels.py) 的 `_QUOTED` 仅剥离 `《…》` 与 `「…」`，`_ID_SHAPE` 第一支 `[a-z][a-z0-9]*(?:[-_:][a-z0-9]+)+` 直接命中 `x_ij` 以及潜在的 `type-c`、`usb-c`、`wi-fi` | **属实，否决引号包裹方案、采用检查器结构豁免**：若在 `display_wording.py` 为提问外包 `「…」`，当用户提问自带 `」` 时非嵌套正则 `「[^」]*」` 会提前闭合失效，且改动四处共用显示文本、漏掉 `搜索` 行同类假阳性；改为仅在 `timeline_labels.py` 对自由文本段做结构切分，保留 `<app 名>` 全量检查与全文 `12` 位以上长十六进制摘要检查 |

---

## 2. 分项设计方案

### 2.1 睡前门禁可见性与系统层睡眠规则对齐

物理上保持 `#26` 已验证稳定的生物夜睡眠窗口与两过程方程不变，不放宽晚睡型人物的禁睡维持带，只把引擎准入条件如实、无矛盾地呈现给人物。

对任意人物，生物夜开启时刻由既有的 `chronotype_midsleep`、`sleep_need_hours` 与 `BIOLOGICAL_NIGHT_ONSET_BUFFER_H`（`1.25` 小时）唯一确定：

$$t_{\text{onset}} = \left(t_{\text{midsleep}} - \frac{\text{sleep\_need}}{2} - 1.25\right) \bmod 24$$

在 [sleep.py](../../../src/worldmock/simulation_engine/body/sleep.py) 新增唯一共享纯函数 `biological_night_onset_clock(sleep_need_hours: float, midsleep_hour: float) -> str`：把 $t_{\text{onset}}$ 换算为自午夜起的秒数并按整分钟向上取整（`math.ceil(seconds / 60) % 1440`）格式化为 `HH:MM`。对整分钟边界（如 `uid_06` 的 `00:45:00` 得 `"00:45"`、默认作息的 `23:00:00` 得 `"23:00"`）保持精确值；对含非零秒数的配置向上取整到下一整分钟，保证时钟到达所示 `HH:MM` 时 `in_biological_night` 必然已经为真，杜绝跨秒误拒。

[felt.py](../../../src/worldmock/simulation_engine/body/felt.py) 的 `sleep_debt_phrase` 与 [admission.py](../../../src/worldmock/simulation_engine/actions/admission.py) 的 `_sleep_call_refusal` 共享同一套四分支判定，严格区分「尚未进入生物夜」与「已在生物夜内但近期已睡致毫无睡意」：

```mermaid
flowchart TD
    Start["评估睡前提示与长睡准入"] --> Debt{"跨日净欠觉是否达到 0.25 小时"}
    Debt -->|"是"| DebtMsg["开放 10 至 720 分钟长睡: note 写半小时一档补觉参考时长"]
    Debt -->|"否"| Allow{"long_sleep_allowed 是否为真"}
    Allow -->|"是"| OpenMsg["开放 10 至 720 分钟长睡: note 写「现在不欠觉」"]
    Allow -->|"否"| Night{"当前时刻是否已在 in_biological_night 内"}
    Night -->|"否: 处于日间或睡前禁睡带"| PreNight["未入生物夜受限分支: 披露 HH:MM 开启钟点, 至多小憩 45 分钟"]
    Night -->|"是: 困意低于 0.15 迟滞下界"| LowPress["已入生物夜低困意分支: 提示刚睡过此刻毫无睡意, 至多小憩 45 分钟"]
```

各分支在工具层 `sleep.note` 与准入拒绝中的精确文案映射如下：

| 序号 | 生理状态分支 | 工具层 `sleep` 行 `note` | 超 `45` 分钟准入拒绝 `reason` 与 `next_step`（[admission.py](../../../src/worldmock/simulation_engine/actions/admission.py)） |
| :---: | --- | --- | --- |
| 1 | 跨日净欠觉 $\ge 0.25\text{h}$ | 保持既有半小时档补觉提示（如「除日常睡眠外，多睡约 1 小时可补齐往日欠的觉」） | 准入放行（不拒绝） |
| 2 | 净欠觉 $< 0.25\text{h}$ 且 `allow_long` 为真 | 「现在不欠觉」 | 准入放行（不拒绝） |
| 3 | 净欠觉 $< 0.25\text{h}$、`allow_long` 为假且 `not in_biological_night` | 「现在不欠觉；此刻清醒，`<HH:MM>` 前至多小憩 45 分钟（到 `<HH:MM>` 或困意升至有点乏后可长睡）」 | `reason`：`Long sleep over 45 minutes requires feeling tired, having prior-day sleep debt, or reaching your nocturnal sleep window (opens at <HH:MM>); the body is currently wide awake.`；`next_step`：`Do other activities until <HH:MM> or until tired, or take a short nap of at most 45 minutes.` |
| 4 | 净欠觉 $< 0.25\text{h}$、`allow_long` 为假且 `in_biological_night`（`sleepiness < 0.15`） | 「现在不欠觉；刚睡过此刻毫无睡意，至多小憩 45 分钟（稍作活动恢复睡意后可长睡）」 | `reason`：`Long sleep over 45 minutes requires minimal sleep pressure even during your nocturnal sleep window; recent sleep has left the body wide awake.`；`next_step`：`Do other activities until sleepiness recovers, or take a short nap of at most 45 minutes.` |

同步修改 [life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py) 睡眠规则条目：
- **删除自相矛盾措辞**：移除模糊的「非夜间睡眠时段」表述，以及「`sleep` 一行的 `note` 写往日欠觉与当前可睡提示，只供参考……不欠觉时按日常需要写常规整夜时长即可」的弱化语句；
- **明确硬门禁与参考项边界**：写明「当工具层 `sleep` 一行的 `note` 写明『至多小憩 45 分钟』时属于硬限制，填超过 45 分钟必定被拒绝，可先做其他事等到 `note` 标明的钟点或犯困后再长睡，或先小憩不超过 45 分钟；当 `note` 写『现在不欠觉』或补觉时长时已开放整夜长睡，补觉时长只供参考，具体睡 10 到 720 分钟结合人设层 `physiology.sleep_style`、困意与安排由你自己写」。

关于日会话增量工具层的刷新机制，保持 [observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py) `_tool_changes` 纯无状态值差量不变：跨零点重置日会话时新 `messages[1]` 与傍晚回到可睡地点时的差量均已清晰写明具体钟点（如 `00:45`）；在 `00:45` 之前 `sleep.note` 保持静态不产生白天冗余差量；一旦时钟越过 `00:45`（或困意升至「有点乏」）使 `allow_long` 翻转为真，`sleep.note` 自动切换为「现在不欠觉」，`_tool_changes` 自然在跨窗后的首次唤醒发出 `group_deltas.updated` 通知人物长睡已开放。

### 2.2 内容应用能力边界澄清与细分方向判空反馈

保持 [CatalogManifest](../../../src/worldmock/resource_engine/catalog/models.py) `format_version = 9` 零字段扩展，也不在工具层提前泄露未读目录标题或统计，而从「输入意图边界」与「判空反馈消歧」两端收口：

- **系统层澄清静态内容应用能力边界与 `detail` 写法（[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py)）**：
  - 明确说明内容应用只用来浏览目录中已有内容，**不提供实时余额与消费账单核对、在途外卖配送进度查询，也不支持临时向他人发起新的定向私聊问答**；当前可用余额直接看 `环境层.balance`，在途订单看 `待办层.orders`，新近送达与消费看 `进度层.events` 与 `记忆层.今天`（启用个人助手时，复盘开销与日程可调用 `ask_assistant`）。
  - 明确说明 `start_side_activity(action="interact")` 的 `detail` 仅在有明确方向时写简短宽泛主题词，**不要附加「此前没看过」「没有就立即停止」「不接近似内容」或「只续播某具体作品下半部」等排他控制指令**；随便浏览或点看「有推送」填 `null`，恢复已暂停的内容应用使用 `report_status`。
- **非空 `detail` 触发 `ContentFilterEmptyError` 给出确定性英文引导（[interact.py](../../../src/worldmock/simulation_engine/activities/content/interact.py)）**：
  - 扩展 `ContentFilterEmptyError(app_name: str, *, has_detail: bool = False)`，由 `_app_plan` 与 `_staged_app_plan` 按 `bool(pending.request.get("detail"))` 传入；当 `has_detail = True` 时通过 `suggested = {"next_step": ...}` 注入下一步动作建议（复用既有 [guidance.py](../../../src/worldmock/simulation_engine/observation/wording/guidance.py) `rejection_guidance` 通道，零新增错误码）：

| 序号 | 触发条件 | `error_code` | `public_reason` | `next_step` | `fix` |
| :---: | --- | --- | --- | --- | --- |
| 1 | `detail` 非空，经按需内容过滤重抽耗尽返回 `empty` | `CONTENT_PREREQUISITE_UNMET` | `No content in <app 名> currently matches this specific detail; other content in <app 名> remains available.` | `Open <app 名> with detail set to null to browse available content, try a broader topic without exclusive conditions, or choose another action.` | `null` |
| 2 | `detail` 为 `null`（或沙盒预览无合格代表），过滤返回 `empty` | `CONTENT_PREREQUISITE_UNMET` | `No suitable new content is currently available in <app 名>.` | `Choose another action.`（复用默认下一步） | `null` |

### 2.3 环境层公开本人当前可用余额

对齐 [assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 既有写法，在主循环 `环境层` 直接向本人展示格式化后的可用余额，消除低余额靠打车门槛盲猜与反复打开支付宝查流水：

- **构建与键序（[environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py)）**：在 `"palate"` 之后、`"location"` 之前新增 `"balance": money_phrase(context.state.accounts[context.agent.balance_account_id])`（例如 `"1800 元"`、`"7.9 元"`、`"0 元"`），保持 `"tomorrow"` 为 `环境层` 末键的既有契约。
- **Schema 校验（[prompt_schemas.py](../../../src/worldmock/agents/prompt/prompt_schemas.py)）**：在 `ENVIRONMENT_LAYER_SCHEMA` 中加入必填键 `"balance": {"type": "string", "pattern": r"^(0|[1-9][0-9]*)(\.[0-9]{1,2})? 元$"}`，与 [readable.py](../../../src/worldmock/foundation/time/readable.py) `money_phrase` 的输出格式一一对应。
- **增量差量（[observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py)）**：将 `"balance"` 加入 `_environment_changes` 比对键集合；仅当车费扣款、购买付款或津贴发薪回调改变余额时才下发 `changes["环境层"]["balance"]`，余额不变时零额外令牌。
- **系统层与日内 Compaction 对齐（[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py)、[prompt_capacity.py](../../../src/worldmock/agents/prompt/prompt_capacity.py)）**：系统层首条职责说明补齐为「环境层写身体感觉、胃口、可用余额、位置、天气、气温和工作安排」；`_body_and_balance_notes` 在读取到 `env_layer.get("balance")` 时同步附记 `当前可用余额：<balance>`。
- **零点计划同步公开（[day_plan_inputs.py](../../../src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py)）**：按裁决在 `plan_inputs` 动态尾段加入 `"当前可用余额": money_phrase(state.accounts[agent.balance_account_id])`，前置静态键（`人设层`、`既往事实`、`当前阶段目标`、`上班安排`、`计划日期`）次序不变，保持规划层与执行层资金视野一致且不破坏静态前缀缓存。
- **隔离不变量**：[narration.py](../../../src/worldmock/agents/prompt/narration.py) `FORBIDDEN_OBSERVATION_KEYS` 继续严禁内部整分 `balance_fen` 与账户标识进入提示；`LLM Search Session` 继续严守人设、记忆与余额隔离边界，不注入余额。

### 2.4 外卖门店打烊与纯到店购买的四分支拒绝消歧

在 [purchase_offers.py](../../../src/worldmock/simulation_engine/commerce/purchase/purchase_offers.py) 中，人物停留在非售卖地点（`here is not None and here not in stores`）且当前无营业外卖门店（`eligible` 为空）时，按当前城市 `stores` 的真实渠道与营业状态完备划分为四个互斥分支，与 [search_catalog.py](../../../src/worldmock/simulation_engine/activities/search/search_catalog.py) `_unavailable_reason` 保持完全同源的世界事实：

```mermaid
flowchart TD
    Empty["本城无此刻营业的外卖门店 (eligible 为空)"] --> HasStore{"本城 stores 是否非空"}
    HasStore -->|"否"| NoCity["抛 ACTIVITY_PRECONDITION_UNMET: 本城无门店售卖"]
    HasStore -->|"是"| OpenPickup{"是否存在此刻营业的纯到店门店 open_pickup"}
    OpenPickup -->|"是"| GoPickup["在 open_pickup 取最近店, 抛 ACTIVITY_PRECONDITION_UNMET: 须到店购买"]
    OpenPickup -->|"否"| HasDelivery{"是否存在绑定外卖应用的门店 delivery_stores"}
    HasDelivery -->|"是"| ClosedDeliv["在 delivery_stores 取最近店, 抛 LOCATION_CLOSED 并附 time_phrase"]
    HasDelivery -->|"否"| ClosedPickup["仅有纯到店门店且均打烊: 取最近店, 抛 ACTIVITY_PRECONDITION_UNMET 并附 time_phrase"]
```

四分支精确契约如下（注意 `delivery_stores` 选店一律按 `(shortest_m(origin, key), key)` 与 `prefer` 无关，严格遵守「意向从不产生、消除或改写拒绝」与工具层无意向预览逐字一致原则）：

| 序号 | 本城门店状态 | 拒绝码与 `unmet` | `public_reason` | 典型场景 |
| :---: | --- | --- | --- | --- |
| 1 | `not stores`（本城无门店售卖） | `ACTIVITY_PRECONDITION_UNMET`，`["required_location_id"]` | `No stores in the current city sell this item.` | 跨城停留在无售门店的城市 |
| 2 | `open_pickup` 非空（存在营业中的纯到店门店） | `ACTIVITY_PRECONDITION_UNMET`，`["required_location_id"]` | `Purchase requires presence at <最近营业到店店名> while it is open.` | 存量测试 [test_purchase_prefer.py](../../../tests/integration/start_interfaces/test_purchase_prefer.py) 外卖店打烊但 `四季便利` 营业，同时修复原实现可能指往打烊店的隐患 |
| 3 | `open_pickup` 为空且 `delivery_stores` 非空（全部外卖店打烊且无营业到店门店） | `LOCATION_CLOSED`，`["opening_hours"]` | `No delivery store is open right now; <最近外卖店名> is <time_phrase>.` | `uid_06` 早间点 `盒马鲜生海淀店`、`曼玲粥`、`猪脚饭小馆` 全部 `4` 次拒单 |
| 4 | `open_pickup` 为空且 `delivery_stores` 为空（仅有纯到店门店且均已打烊） | `ACTIVITY_PRECONDITION_UNMET`，`["required_location_id"]` | `Purchase requires presence at <最近纯到店店名> while it is open (<time_phrase>).` | 纯线下门店非营业时段远程尝试购买 |

复用 [content_prerequisite.py](../../../src/worldmock/simulation_engine/observation/wording/content_prerequisite.py) 唯一时间短语函数 `time_phrase(store.opens, local.date())`（处于关闭状态的门店必有 `store.opens is not None`），不重复定义日期与星期格式。

### 2.5 时间线标签检查的结构化自由文本豁免

保持 [display_wording.py](../../../src/worldmock/recording_engine/projections/presentation/display_wording.py) 既有显示格式逐字不变（不影响时间线导出、运行查看器、`inspect_run.py` 与零点计划已核验经历句），仅收口 [timeline_labels.py](../../../src/worldmock/recording_engine/projections/presentation/timeline_labels.py) 的 `label_findings(label)` 扫描边界：

- **结构切分**：
  - 先按既有逻辑对常规结构段应用 `_QUOTED` 剥离 `《…》` 与 `「…」`；
  - 当标签满足个人助手前缀 `label.startswith("咨询")` 且含全角冒号 `"："` 时，以首个 `"："` 拆分为**系统投影前缀** `咨询<app 名>` 与**用户自由提问正文** `<提问摘要>`；
  - 当标签满足搜索前缀 `label.startswith("搜索")` 时，将前导 `"搜索"` 及末尾可选的 `（<app 名>）` 作为**系统投影段**，中间的 `<搜索意图>` 作为**用户自由文本段**。
- **分级检查**：
  - **系统投影段**（含全部目录对象名、`咨询<app 名>` 中的 `<app 名>` 与 `搜索…（<app 名>）` 中的 `<app 名>`）：维持现行全量 `ENGLISH_KIND_NAMES` 与完整 `_ID_SHAPE` 检查，继续拦截 `assistant`、`deepseek_v3`、`hema-store` 等真实目录或种类泄漏；
  - **用户自由文本段**（`<提问摘要>` 与 `<搜索意图>`）：仅检查长十六进制内部摘要形态（`_HEX_ID_SHAPE = re.compile(r"[0-9a-f]{12,}|#[0-9a-f]{6}")`），豁免数学下标与型号词（`x_ij`、`type-c`、`usb-c`、`wi-fi`）及普通英文词（如请教编程时写到的 `sleep`）。

---

## 3. 契约演进、影响模块与验证计划

### 3.1 契约版本演进矩阵

本次治理不新增任何世界状态、目录字段或配置键，**对现有 `WorldMock-Dataset` 环境包零文件改动**：

| 序号 | 契约常数或资产 | 变更前（`598bf4ad`） | 变更后 | 说明 |
| :---: | --- | :---: | :---: | --- |
| 1 | `RULES_VERSION`（[constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py)） | `13` | **保持 `13` 不变** | `RULES_VERSION` 在目录加载与登记入口（[loader.py](../../../src/worldmock/resource_engine/catalog/loader.py)、[admission.py](../../../src/worldmock/resource_engine/registration/admission.py)）直接核验环境包 `catalog/manifest.json` 的 `rules_version`；本次未改动 `constants.py` 固定规则常数与目录登记契约，保持 `13` 才能实现 `WorldMock-Dataset` 现有环境包零文件重发（与 `#25`、`#26`、`598bf4ad` 保持 `13` 不变的口径一致），新旧代码与检查点隔离已由 `RunManifest.code_sha256` 与 `ModelIdentity.prompt_sha256s` 严格保证 |
| 2 | `life_prompt_sha256`（`ModelIdentity.prompt_sha256s["action"]`） | 随旧系统层与旧 Schema 冻结 | 随新系统层与 `ENVIRONMENT_LAYER_SCHEMA` 自动更新 | 同步重冻 `tests/fixtures/` 整日基线与查看器样例 |
| 3 | `PersonaConfig.schema_version`、`RunConfig.schema_version`、`CatalogManifest.format_version` | `6` / `6` / `9` | **均保持不变** | 不改动人设、运行配置与目录结构，`26_1223_user6` 等环境包直接运行 |
| 4 | `WORLD_SCHEMA_VERSION`、`RUN_MANIFEST_SCHEMA_VERSION` | `22` / `11` | **均保持不变** | 不增删持久化状态模型字段 |
| 5 | `EXPORT_SCHEMA_VERSION`、`quality.json schema_version` | `13` / `14` | **均保持不变** | 导出工件与质量报告字段形状不变，仅消除自由文本 `internal_ids` 假阳性 |

### 3.2 受影响模块与设计文档清单

| 序号 | 所属模块或设计章 | 文件路径 | 改动职责 |
| :---: | --- | --- | --- |
| 1 | 设计说明书 | [04-simulation-engine.md](../../design/04-simulation-engine.md)、[05-recording-engine.md](../../design/05-recording-engine.md)、[06-agent.md](../../design/06-agent.md) | 同步更新睡前提示与准入双分支、`ContentFilterEmptyError` 细分方向引导、`环境层.balance` 与差量、外卖门店四分支拒绝消歧及 `timeline_labels` 自由文本豁免规则 |
| 2 | 睡眠与准入 | [sleep.py](../../../src/worldmock/simulation_engine/body/sleep.py)、[felt.py](../../../src/worldmock/simulation_engine/body/felt.py)、[tool_layer.py](../../../src/worldmock/simulation_engine/observation/targets/tool_layer.py)、[admission.py](../../../src/worldmock/simulation_engine/actions/admission.py) | 新增 `biological_night_onset_clock`，将 `sleep_debt_phrase` 与 `_sleep_call_refusal` 升级为双分支同源提示与拒绝 |
| 3 | 提示协议、环境层与零点计划 | [life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py)、[prompt_schemas.py](../../../src/worldmock/agents/prompt/prompt_schemas.py)、[environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py)、[observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py)、[prompt_capacity.py](../../../src/worldmock/agents/prompt/prompt_capacity.py)、[day_plan_inputs.py](../../../src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py) | 修正睡眠与内容应用系统层规则；`环境层` 公开 `"balance"` 并接入 Schema、`_environment_changes` 与折叠摘要；`零点计划` 动态输入尾段同步加入 `"当前可用余额"` |
| 4 | 内容过滤与商业报价 | [interact.py](../../../src/worldmock/simulation_engine/activities/content/interact.py)、[purchase_offers.py](../../../src/worldmock/simulation_engine/commerce/purchase/purchase_offers.py) | `ContentFilterEmptyError` 区分非空 `detail` 引导；`_require_store` 实现四分支消歧并返回 `LOCATION_CLOSED` + `time_phrase`（不升 `RULES_VERSION`） |
| 5 | 记录引擎质量检查 | [timeline_labels.py](../../../src/worldmock/recording_engine/projections/presentation/timeline_labels.py) | 实施 `label_findings` 结构化自由文本豁免与长十六进制保留校验 |
| 6 | 测试与冻结夹具 | 对应单测、集成测试、[test_single_source.py](../../../tests/unit/engineering/test_single_source.py) 与 `tests/fixtures/` 基线 | 补齐五类机制单测与集成测试，登记唯一归属符号，重冻整日基线并通过全量测试与设计 HTML 构建 |

### 3.3 验证验收标准

- **睡前门禁与提示对齐**：覆盖默认作息与晚睡型（`5.5` / `7.0`）以及非整分钟边界，验证 `biological_night_onset_clock` 向上取整后到达当刻 `in_biological_night` 恒为真；验证未入生物夜分支与生物夜内 `sleepiness < 0.15` 分支在 `sleep.note` 与 `_sleep_call_refusal` 上均不出现时间倒置；验证跨越 `00:45` 后 `_tool_changes` 自动产出 `group_deltas.updated` 且系统层不再含「只供参考」冲突句。
- **内容应用边界与判空引导**：验证 `detail` 非空触发 `ContentFilterEmptyError` 时返回带 `detail: null` 浏览建议的 `reason` 与 `next_step`，`detail = null` 维持原句；验证系统层包含内容应用不查余额/在途单/新私聊与 `detail` 禁写排他指令的规则。
- **环境层余额可见性与隔离**：验证 `environment_layer` 含 `"balance"` 且通过 `ENVIRONMENT_LAYER_SCHEMA` 与 `FORBIDDEN_OBSERVATION_KEYS` 黑名单校验；验证余额变动时 `_environment_changes` 仅在变化当轮下发 `"balance"`；验证 `零点计划` `plan_inputs` 动态尾段包含 `"当前可用余额"` 且前置静态键次序不变；验证 `SearchSessionRunner` 载荷仍不含任何余额信息。
- **外卖打烊四分支消歧**：验证无门店、有营业纯到店门店（含打烊外卖店距离更近时不误指打烊店）、全打烊但有外卖店（返 `LOCATION_CLOSED` 与 `time_phrase`，且不随 `prefer` 变化、与工具层预览逐字一致）及全打烊纯到店门店四类用例。
- **时间线标签豁免**：验证 `咨询DeepSeek：我的纸面作答：V={0,A,B,C}，x_ij∈…`（含内嵌 `「…」` 与 `sleep`）及 `搜索type-c充电器（京东）` 返回 `[]`，同时 `咨询deepseek_app：测试`、`搜索充电器（jd-mall）` 与自由正文中混入的 `12` 位以上十六进制串仍能可靠检出。
- **全仓回归门禁**：执行 `python -m pytest tests` 与 `python scripts/build_design_doc.py` 全部通过。

---

## 4. 裁决记录

所有者已确认按推荐落地以下边界，并确认 `RULES_VERSION` 保持 `13` 不升级：

| 序号 | 事项 | 背景与后果 | 裁决结论 |
| :---: | --- | --- | --- |
| 1 | 零点计划输入是否同步公开本人当前可用余额 | `环境层` 公开 `"balance"` 后，若每日 `00:00` 的 `零点计划`（[day_plan_inputs.py](../../../src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py)）仍看不到余额，低余额临界日仍会排入高消费目标迫使白天再改计划 | **按推荐：同步公开**——在 `plan_inputs` 动态输入尾段加入 `"当前可用余额"`（`money_phrase` 格式），不破坏前置静态前缀缓存 |
| 2 | 凌晨连续小憩泄压后的短睡门禁边界 | 单次 `45` 分钟小憩不会打穿 `NOCTURNAL_HYSTERESIS_MIN = 0.15`，实跑凌晨低困意拒单源自 `00:45` 前盲撞引发的连环小憩；对小憩增设最低睡意门槛会打破可睡地点 `sleep` 行恒 `available: true` 契约 | **按推荐：维持物理准入不变**——保留 `10..45` 分钟小憩免检，仅落地双分支 `sleep.note`/拒绝消歧与系统层矛盾修正 |
| 3 | 时间线标签自由文本豁免是否同步覆盖搜索意图 | `display_wording.py` 的 `搜索<搜索意图>` 与 `咨询<app 名>：<提问摘要>` 同属自由文本输入，搜索 `type-c`、`usb-c`、`wi-fi` 同样会命中 `_ID_SHAPE` 触发 `internal_id` 假阳性 | **按推荐：同步覆盖搜索意图**——在 [timeline_labels.py](../../../src/worldmock/recording_engine/projections/presentation/timeline_labels.py) 对 `咨询` 与 `搜索` 自由文本段统一豁免英文种类词与蛇形/连字符词，保留 `<app 名>` 全检与全文 `12` 位以上长十六进制摘要检查 |
| 4 | 是否升级 `RULES_VERSION` | `RULES_VERSION` 在 [loader.py](../../../src/worldmock/resource_engine/catalog/loader.py) 与 [admission.py](../../../src/worldmock/resource_engine/registration/admission.py) 直接校验环境包 `catalog/manifest.json`；升级会迫使 `WorldMock-Dataset` 全量重发清单，且本次未改动 `constants.py` 固定常数与目录契约，运行隔离已由 `code_sha256` 与 `prompt_sha256s` 保证 | **保持 `RULES_VERSION = 13` 不变**——与 `#25`、`#26` 口径一致，确保 `WorldMock-Dataset` 现有环境包零改动直跑 |
