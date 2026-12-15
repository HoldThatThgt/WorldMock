# Persona Harness 与按需内容过滤开发规格说明书（SPEC）

- **状态**：已冻结，供五条互斥并行实现轨道同步执行
- **需求基线**：[PROPOSAL.md](PROPOSAL.md)（零需求漂移、零向后兼容、零兼容层、零迁移脚本、零静默兜底）
- **开发工作树**：`d:\code\WorldMock\.work\persona-harness`（严禁改写主仓根或下游 `WorldMock-Dataset`）
- **编码铁律**：生产源代码中文注释（公开接口 Doxygen `@brief`/`@param`/`@return` 风格，数据模型成员逐项注明语义）、英文代码与日志报错、异常分支必写英文错误日志；每行至多 `120` 字符、每文件至多 `2000` 行、每函数至多 `50` 行、每函数至多 `5` 入参（不含 `self`/`cls`）

---

## 1. 心智模型与总体架构

本次演进将 `WorldMock` 人物模拟收敛为正交的三层架构，根治 `uid_25` 实证暴露的六类结构性失守：

- **领域本体与起点快照解耦（`PersonaConfig` v6）**：按生物—心理—社会三维建表，严格区分跨时间不变的人物本体（`[physiology]`、`[psychology]`、`[sociology]`）与仅在 `t = start_time` 生效一次的模拟起点快照（`[initial_state]`）。彻底废除静态钟点锚点与重叠习惯字段，杜绝静态人设与物理睡眠引擎、考勤排班或历史已完成事项打架。
- **Agent Harness 四通道上下文编排**：从三维本体确定性编译唯一静态 `Role`（预算 `PERSONA_ROLE_HANZI_BUDGET = 800` 汉字），在 `生活决策`、`零点计划`、`日回顾` 与 `个人助手子会话` 四处逐字节共享；宿主超参仅驱动底层物理、睡眠、味觉与账本引擎，绝不裸写进提示；`[initial_state].prior_facts` 垫底进入 `记忆层` 与 `零点计划`，随运行中真实行动自然销账；`日会话` 全天锁定前缀缓存并严守单 `role: "user"` 不变量。
- **百 GB 级可扩展按需内容过滤与重抽（`Recall-K` + `content_filter` + `Reroll` + `Fact Guard`）**：保持冻结目录 `CatalogManifest.format_version = 9` 零改动，废除盲抽 `select_content` 与无脑连播 `autoplay_content`；仅在到期 `app_push` 与主动打开内容应用 `interact` 时，按确定性粗召回每次拉取至多 `K = 12` 条候选，由后台无状态轻量模型 `ContentFilterRunner` 对照当前日期时刻、通道模式、人物意图与近期记忆执行过滤，整批淘汰时沿同一确定性随机流最多重抽 `R = 3` 批（共至多四批互不相交候选），经 `Fact Guard` 严格闭集核验真实 `content_id` 后同步提交单条推送、目的性单条活动或已审顺播短队列。

### 1.1 四通道 Harness 与按需过滤总体架构图

```mermaid
flowchart TD
    subgraph Ontology["领域定义平面：personas/*.toml（schema_version = 6）"]
        PHY["生理本体 physiology：age · constitution + 代谢/睡眠/餐窗超参"]
        PSY["心理本体 psychology：drives 超参 + traits（大五 OCEAN）+ adaptations + preferences"]
        SOC["社会本体 sociology：occupation · living_arrangement · mobility · social_style + home_location · work_schedule · relationships"]
        INIT["起点快照 initial_state：起点物理与资金水位 + prior_facts · current_goals"]
    end

    subgraph Harness["Agent Harness 四通道平面"]
        ROLE["角色基座 Role：compile_persona_role（<= 800 汉字，四阶段逐字节共享）"]
        HYPER["宿主运行时超参：驱动 Body / Sleep / Palate / Ledger（绝不裸写进提示）"]
        CTX["演进上下文 Context：记忆层（可查 + 既往事实 + 近三天 + 今天）+ 零点计划目标"]
        ENV["动态执行环境 Environment：实时位置/天气/排班/体感/胃口 + 按需过滤后的推送与内容队列"]
    end

    subgraph Filter["按需内容过滤与重抽子系统（O(1) 短上下文，不污染日会话）"]
        RECALL["确定性粗召回 content_filter_recall（K = 12，最多 1 + 3 批互不相交）"]
        RUNNER["隔离轻量运行器 ContentFilterRunner（purpose = content_filter）"]
        GUARD["主线程 Fact Guard 核验与原子落盘（approved_queue / autoplay_enabled）"]
        RECALL --> RUNNER --> GUARD
    end

    PHY -->|"age · constitution"| ROLE
    PHY -->|"质量/睡眠/餐窗超参"| HYPER
    PSY -->|"traits · adaptations · preferences · palate_style"| ROLE
    PSY -->|"drives 动力学与口味档位"| HYPER
    SOC -->|"身份/居住/出行/社交/关系"| ROLE
    SOC -->|"home_location · work_schedule · person 白名单"| ENV
    INIT -->|"起点数值水位"| HYPER
    INIT -->|"prior_facts 与可选 current_goals"| CTX
    HYPER -->|"物理与味觉结算"| ENV
    GUARD --> ENV
```

### 1.2 全生命周期屏障与按需过滤时序图

```mermaid
sequenceDiagram
    participant Host as "RunHost（单事件循环调度）"
    participant Engine as "LifeEngine（主线程同步写面）"
    participant Agent as "LifeAgent（日会话 + AgentSandbox）"
    participant Filter as "ContentFilterRunner（content_filter 档）"
    participant Store as "SQLite 足迹库与检查点"

    Host->>Engine: due_searches() / due_assistants() 结清到期子会话
    Host->>Engine: scheduling_state() 与 prepare_barrier() 生成只读 AgentWakeupInput
    Host->>Agent: asyncio.gather 并发执行日会话与沙盒（含 start_side_activity.detail）
    Agent-->>Host: 返回 SandboxOutcome（start_side_activity 在沙盒仅做准入校验）
    Host->>Engine: prepare_interact_filters(outcomes) 提取非钉住推送的内容 app 过滤任务
    opt 存在待过滤的内容 app 打开任务
        Host->>Filter: asyncio.gather 并发执行 Recall-K 批次过滤与 Reroll
        Filter-->>Host: 返回 ContentFilterOutcome（含模型交互证据草稿）
        Host->>Engine: stage_content_filters(filter_outcomes) 暂存待提交结果
    end
    Host->>Engine: commit_barrier(outcomes)：Fact Guard 核验、写 approved_queue/autoplay_enabled 或空结果业务拒绝
    Engine->>Store: 单事务原子落盘 WorldState v22、动作与 content_filter 证据
    opt 推进时钟至 next_event_at
        Host->>Engine: prepare_push_filters(target) 识别到期 app_push 并计算粗召回批次
        opt 存在待过滤的到期推送任务
            Host->>Filter: asyncio.gather 并发执行 app_push 过滤与 Reroll
            Filter-->>Host: 返回 ContentFilterOutcome（含模型交互证据草稿）
            Host->>Engine: stage_content_filters(push_outcomes)
        end
        Host->>Engine: advance(tick, target)：Fact Guard 核验推送或静默不推，顺播消费 approved_queue
        Engine->>Store: 单事务原子落盘推进事件与 content_filter 证据
    end
```

### 1.3 Recall-K + `content_filter` + Reroll + Fact Guard 决策流程图

```mermaid
flowchart TD
    Entry["触发入口：到期 app_push 或 人物提交 start_side_activity(interact)"] --> IsInteract{"是否为 interact 且 detail 为 null 且命中 pinned_push_content?"}
    IsInteract -->|"是"| FastPath["钉住推送直通：零模型调用，播放已审推送条目，autoplay_enabled = false，approved_queue = ()"]
    IsInteract -->|"否"| Recall["确定性粗召回：在 eligible_contents 代表集上结合可选 detail/self_note 词面提升与随机流切分 1 至 4 批（每批至多 12 条）"]
    Recall --> HasBatch{"是否存在候选批次?"}
    HasBatch -->|"否"| EmptyPath["直接进入空结果处理"]
    HasBatch -->|"是"| CallModel["ContentFilterRunner 调用 submit_content_filter（严格闭集工具 + 协议重试）"]
    CallModel --> Validate{"参数合法、通道模式匹配且全部 selected_ids 属于当批 K 个 content_id?"}
    Validate -->|"否且未耗尽 content_filter_validation_max_retries"| Retry["附英文纠错消息重试本批"]
    Retry --> CallModel
    Validate -->|"否且重试耗尽"| FailClosed["写模型失败证据并抛 ProtocolError（绝不静默回退）"]
    Validate -->|"是"| CheckMode{"返回 mode 是否为 empty?"}
    CheckMode -->|"是且仍有下一批（batch_index < max_rerolls）"| NextBatch["Reroll 切换下一互不相交批次"]
    NextBatch --> CallModel
    CheckMode -->|"是且批次耗尽"| EmptyPath
    CheckMode -->|"否（push / single / browse）"| CommitGuard["主线程 Fact Guard 二次核验当前世界资格与闭集归属"]
    CommitGuard --> CommitOK["app_push 落单条推送；interact(single) 置 autoplay_enabled = false；interact(browse) 写 approved_queue 供零调用顺播"]
    EmptyPath --> ChannelSplit{"按触发通道分流"}
    ChannelSplit -->|"app_push"| SilentNoPush["落库 {kind: app_push, pushed: false, session_id}，wake = None，仍保存过滤模型证据"]
    ChannelSplit -->|"interact"| CleanReject["BarrierMerger 提交 CONTENT_PREREQUISITE_UNMET 业务拒绝，保留前序控制动作与 day_session，立即经 role:tool 交付拒绝"]
```

---

## 2. 契约版本演进、退役清单与无人值守裁决台账

### 2.1 冻结版本常量演进表

所有版本常量一次性推进，不保留任何旧版本兼容读取分支、迁移脚本或静默回退逻辑：

| 序号 | 契约常数与唯一归属位置 | 变更前 | 变更后 | 升版原因与关联结构变更 |
| :---: | --- | :---: | :---: | --- |
| 1 | `PersonaConfig.schema_version`（`src/worldmock/configuration/inputs/models.py`） | `5` | `6` | 生物—心理—社会三维静态本体加 `[initial_state]` 起点快照，彻底退役旧平铺人设字段 |
| 2 | `RunConfig.schema_version`（`src/worldmock/configuration/inputs/models.py`） | `5` | `6` | `MODEL_STAGES` 与 `OVERRIDE_MODEL_STAGES` 增加 `"content_filter"`；新增 `content_filter_validation_max_retries` 与可选 `world_context` |
| 3 | `CatalogManifest.format_version`（`src/worldmock/resource_engine/catalog/models.py`） | `9` | **`9`（不变）** | 目录行模型零改动，无需在海量内容库人工补标 |
| 4 | `RULES_VERSION`（`src/worldmock/exchange_engine/definitions/constants.py`） | `11` | `12` | 冻结统一 `Role`（`800` 汉字预算）、`StartSideActivityRequest.detail` 与按需内容过滤引擎常量 |
| 5 | `RUN_MANIFEST_SCHEMA_VERSION`（`src/worldmock/state/identity.py`） | `10` | `11` | 移除 `persona_habit_responses`；`ModelIdentity` 冻结 `"content_filter"` 提示与工具指纹及重试预算 |
| 6 | `WORLD_SCHEMA_VERSION`（`src/worldmock/state/world/world.py`） | `21` | `22` | `ActivityState` 新增持久化字段 `approved_queue: tuple[str, ...] = ()` 与 `autoplay_enabled: bool = True` |
| 7 | `quality.json` `schema_version`（`src/worldmock/recording_engine/reports/quality.py`） | `13` | `14` | `CALL_CLASSES` 新增 `"content_filter"` 调用类，同步更新查看器与录音工具 |
| 8 | `EXPORT_SCHEMA_VERSION`（`src/worldmock/recording_engine/export/export.py`） | `13` | **`13`（不变）** | 导出工件集与单行投影形状不变 |

### 2.2 直接删除的过时文件、模型与符号清单

| 序号 | 类型 | 过时对象与原路径 | 清理动作 |
| :---: | --- | --- | --- |
| 1 | 源码文件 | `src/worldmock/configuration/persona/persona_card.py`、`src/worldmock/configuration/persona/persona_text.py` | 整文件直接删除，由 `src/worldmock/configuration/persona/role.py` 取代 |
| 2 | 人设模型与类型 | `BodyInitialConfig`、`Identity`、`HabitDeclaration`、`Tastes`、`HourWindow`、`LEGACY_TEMPLATE_FIELDS`（`configuration/inputs/models.py`） | 直接删除，任何旧字段由 `extra="forbid"` 统一以 `PERSONA_INVALID` 拒绝 |
| 3 | 人设旧字段 | `wake_window`、`leave_home_window`、`bedtime_window`、`leave_work_window`、`arrive_home_window`、`background_story`、`health_habits`、`body`、`identity`、`habits`、`tastes`、`initial_location`、`initial_balance_fen`、`initial_relaxation_need`、`initial_social_need` | 全部删除，归位至 `[physiology]`、`[psychology]`、`[sociology]`、`[initial_state]` 或彻底退役 |
| 4 | 提示常量与旧字段 | `PERSONA_CARD_HANZI_BUDGET`（`agents/prompt/narration.py`）、`AssistantTaskSpec.persona_summary`（`state/decisions/barrier.py`）、`PersonInputs.{persona_card,persona_card_struct}`（`agents/life_agent.py`）、`setup.creation_inputs` 的 `"persona_card"` 与 `"persona_card_struct"` 键 | 删除；统一改为 `PERSONA_ROLE_HANZI_BUDGET = 800`、`AssistantTaskSpec.persona_role: dict[str, Any]`、`PersonInputs.{persona_role,role_markdown}` 与 `creation_inputs` 的 `"persona_role"` / `"role_markdown"` |
| 5 | 清单与运行器死代码 | `persona_habit_responses`（`world_setup.py::_run_manifest`）、`habit_responses()`（`runtime/lifecycle/runner.py`） | 直接删除 |
| 6 | 盲抽与盲连播函数 | `select_content`、`select_from_contents`、`autoplay_content`、`_started_series`、`_started`、`_same_unit`、`_unfinished_content`、`_exclude_reserved`、`_unit_round`、`_last_consumed`（`activities/content/content_select.py`） | 直接删除，由 `content_filter_recall.py` + `ContentFilterRunner` + `ActivityState.approved_queue` 取代 |
| 7 | 离线窗口偏离死代码 | `AgentWorkday.{leave_work_window,arrive_home_window}`、`leave_vs_window_minutes`、`arrive_home_vs_window_minutes`、`_window`、`_window_minutes`、`_occurrence_seconds`（`tools/analysis/behavior/workday.py`） | 直接删除，保留基于 `[sociology.work_schedule]` 的 `leave_vs_shift_end_minutes` 等班次指标 |
| 8 | 重复星期字面量 | `src/worldmock/resource_engine/catalog/models.py` 顶层字面量 `WEEKDAYS = ("mon", ..., "sun")` | 删除重复字面量，改从 `worldmock.foundation.time.calendar` 导入 `ISO_WEEKDAYS as WEEKDAYS`，消除单源规则表克隆 |

### 2.3 无人值守裁决台账（已冻结，各轨道逐字遵照执行）

| 序号 | 裁决主题 | 采纳方案与精确冻结规格 | 责任轨道 |
| :---: | --- | --- | --- |
| 1 | 主动打开内容应用意图输入（`PROPOSAL.md`「需要您裁决的设计事项」） | 扩展 `StartSideActivityRequest`（`state/interaction/requests.py`），增加必填可空字段（无默认值以满足 DeepSeek strict schema）：`detail: Annotated[str, Field(pattern=r"\S")] \| None = Field(description="purchase 写 null；interact 打开内容 app 有明确目的时写简短意图，随便浏览写 null。")`。校验规则经既有 `_cross_errors(type(self).__name__, problems)` 逐字段上报：`purchase` 要求 `detail is None`；`interact` 允许 `None`（休闲浏览）或去首尾空白 `1..200` 字（目的性单次操作）。同步更新 `name_resolution.py::start_items` 传入 `request.detail`，并更新 `name_resolution.py::call_candidate` 为 `SIDE_TOOL` 输出 `"detail": item.detail if item.tool == SIDE_TOOL and option.action == "interact" else None`（防止地点动作的 `detail` 泄漏到副工具候选） | 配置与状态轨道、智能体轨道、仿真与运行时轨道、测试与门禁轨道 |
| 2 | 粗召回批大小与最大重抽轮数归属（`PROPOSAL.md`「需要您裁决的设计事项」） | 作为引擎固定常数写入 `src/worldmock/exchange_engine/definitions/constants.py` 并随 `RULES_VERSION = 12` 冻结：`CONTENT_FILTER_BATCH_SIZE = 12`、`CONTENT_FILTER_MAX_REROLLS = 3`、`CONTENT_FILTER_QUEUE_MAX_ITEMS = 5`。严禁向 `config.toml` 添加多余配置旋钮 | 配置与状态轨道、仿真与运行时轨道、文档轨道 |
| 3 | 端到端验证先行范围（`PROPOSAL.md`「需要您裁决的设计事项」） | 在 `WorldMock` 交付完整引擎、设计文档、操作手册、测试夹具、源码变异与确定性 `uid_25` 六类缺陷端到端回归测试套件，随后合并推送 `WorldMock` `main`。不改写 `WorldMock-Dataset`；将下游 `WorldMock-Dataset`（`tools/native_day.py` 清理、`uid_25` 包升版与真实付费运行）列为 `REPORT.md` 后续跟进项 | 全轨道 |
| 4 | `quality.json` 与观测工具同步 | `quality.json` `schema_version` 由 `13` 升至 `14`，`CALL_CLASSES` 在 `"assistant_session"` 后插入 `"content_filter"`（对应 `CONTENT_FILTER_PURPOSE = "content_filter"`），同步更新 `tools/run_viewer/{models.py,indexer.py,wakeup_inspector.py,static/drawer.js,static/views.js}`（查看器缓存版本 `_CACHE_SCHEMA_VERSION` 升至 `3`）及 `scripts/recorded_response_run.py`。`CatalogManifest.format_version` 维持 `9`，`EXPORT_SCHEMA_VERSION` 维持 `13` | 仿真与运行时轨道、文档轨道、测试与门禁轨道 |
| 5 | `ModelIdentity` 指纹覆盖 | 在 `RUN_MANIFEST_SCHEMA_VERSION = 11` 下，`ModelIdentity.prompt_sha256s` 与 `ModelIdentity.tool_schema_sha256s` 恒定纳入 `"content_filter"`（无助手模式为 `{"action", "search", "content_filter"}`，启用助手模式为 `{"action", "search", "assistant", "content_filter"}`）；`StageProfileIdentity` 新增 `content_filter_validation_max_retries` | 配置与状态轨道、仿真与运行时轨道、文档轨道 |
| 6 | `[physiology].constitution` 钟点禁令守卫 | 加载校验器以正则拒绝显式钟点（`\b(?:[01]?\d\|2[0-3]):[0-5]\d\b`、`(?<!\d)(?:[01]?\d\|2[0-4])\s*点(?:半\|[0-5]?\d分?)?`）与睡眠钟点锚句（`(?:起床\|入睡\|就寝\|睡觉\|熬夜)[^\n，。；]{0,10}\d`），确保日常散文（如「平时」「点外卖」「以观赛为主」）绝不误报 | 配置与状态轨道、文档轨道、测试与门禁轨道 |
| 7 | `content_filter` 重抽耗尽后空结果处理 | 全部批次返回 `mode == "empty"` 且 `selected_ids == ()` 时：在 `app_push` 通道，`issue_app_push` 静默落库 `{"kind": "app_push", "pushed": False, "session_id": session.session_id}` 且 `wake = None`（同事务仍保留过滤模型证据）；在 `interact` 通道（非钉住推送），`BarrierMerger` 提交干净业务拒绝（`error_code = "CONTENT_PREREQUISITE_UNMET"`，`reason = "No suitable new content is currently available in <app_name>."`），绝不开启错误内容的 `interact` 活动、绝不破坏「已受理开始必有活动」不变量，保留前序非边界控制动作与当前 `day_session` 并调度同刻唤醒，经配对 `role: "tool"` 交付该拒绝（成组开始拒绝时向组内全部挂起调用传递 `{"ok": False, ...}`，同事务仍保留过滤模型证据） | 智能体轨道、仿真与运行时轨道、文档轨道、测试与门禁轨道 |

---

## 3. 配置模型与输入校验规格（`PersonaConfig` v6 与 `RunConfig` v6）

### 3.1 钟点与星期单源工具（`src/worldmock/foundation/time/calendar.py` 与 `models.py`）

为严格避免与 `recording_engine/projections/presentation/timeline_renderer.py` 的中文 `WEEKDAYS = ("一", ...)` 同名冲突及与 `resource_engine/catalog/models.py` 的七元字面量克隆，钟点与星期单源归属至基础层（`FOUNDATION`）：

- **唯一归属 `src/worldmock/foundation/time/calendar.py`**（注册至 `test_single_source.py::OWNERS`）：
  - `ISO_WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")`
  - `clock_minutes(value: str, *, allow_day_end: bool = False) -> int`：使用 `re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value)` 严格匹配 ASCII `HH:MM`，仅当 `allow_day_end=True` 时额外接受 `"24:00"` 返回 `1440`；不合法时先经模块 `_LOGGER.error("Invalid clock time: %r", value)` 记录英文错误日志，再抛 `ValueError("must be HH:MM (00:00..24:00)")` 或 `ValueError("must be HH:MM (00:00..23:59)")`（函数体带英文错误日志与 `ValueError`，与 `admission.py::_time_minutes` 抛 `RegistrationError` 的 AST 截然不同，不触发克隆门禁）。
  - `clock_window_hours(window: tuple[str, str]) -> tuple[float, float]`：返回 `(clock_minutes(window[0]) / 60.0, clock_minutes(window[1], allow_day_end=True) / 60.0)`，供 `felt.MealWindows`、`world_updates.meal_windows_by_agent`、`observe._body` 与 `assistant_activity._environment_snapshot` 复用。
- **`src/worldmock/resource_engine/catalog/models.py` 复用单源**：
  - 删除原重复字面量 `WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")`，改为 `from worldmock.foundation.time.calendar import ISO_WEEKDAYS as WEEKDAYS`（`admission.py` 的导入路径保持不变，且 `resource_engine -> foundation` 符合依赖方向门禁）。
- **`src/worldmock/configuration/inputs/models.py` 导入与窗口类型**：
  - 导入 `ISO_WEEKDAYS`、`clock_minutes`、`clock_window_hours`；定义 `_clock_window`（内部调用 `clock_minutes` 校验恰好两项字符串且 `start < end`，任何异常均经 `_invalid("must be two HH:MM clock times with start < end")` 记英文错误日志并抛 `ValueError`）与 `ClockWindow = Annotated[tuple[str, ...], Field(strict=False), AfterValidator(_clock_window)]`（注册至 `test_single_source.py::OWNERS`）。

### 3.2 `PersonaConfig` v6 完整字段与校验表

全部配置子模型均继承 `InputModel`（`extra="forbid"`, `frozen=True`, `strict=True`），严格拒绝未知字段与隐式类型转换；**所有自定义校验器的拒绝分支均统一调用 `_invalid(reason)`（先写英文 `_LOGGER.error`，再抛 `ValueError`）**：

| 序号 | 模型类与字段路径 | 精确类型、约束与默认值 | 语义与拒绝原因 |
| :---: | --- | --- | --- |
| 1 | `PersonaConfig.schema_version` | `Literal[6]`（必填） | 非 `6` 报 `schema_version: Input should be 6` |
| 2 | `PersonaConfig.agent_id`、`name` | `int = Field(gt=0)`、`NonBlankText`（必填） | 全局唯一正严格整数与去首尾空白后全局唯一非空白姓名 |
| 3 | `PhysiologyConfig.age` | `int`（必填，不设范围） | 生理年龄，仅进静态 `Role`，不参与数值计算 |
| 4 | `PhysiologyConfig.mass_kg` | `float = Field(gt=0, le=300, allow_inf_nan=False)`（必填） | 体重（公斤），驱动基础代谢与活动消耗 |
| 5 | `PhysiologyConfig.chronotype_midsleep` | `float = Field(ge=0, lt=24, allow_inf_nan=False)`（必填） | 自由日睡眠中点（小时），驱动昼夜困意相位 |
| 6 | `PhysiologyConfig.sleep_need_hours` | `float = Field(ge=7, le=9, allow_inf_nan=False)`（必填） | 每日基础睡眠需要（小时），驱动欠觉公式 |
| 7 | `PhysiologyConfig.lunch_window`、`dinner_window` | `ClockWindow`（必填） | `"HH:MM"` 餐时窗口，经 `clock_window_hours` 驱动饥饿加成 |
| 8 | `PhysiologyConfig.constitution` | `NonBlankText \| None = None`（可选） | 躯体过敏/慢性特征与日常体力活动倾向；经三条钟点禁令正则校验，命中时经 `_invalid` 报 `constitution must not declare clock times or sleep-clock anchors; use physiology sleep parameters instead` |
| 9 | `PsychologyDrivesConfig.social_need_growth_per_hour` | `float = Field(ge=0.02, le=0.10, allow_inf_nan=False)`（必填） | 清醒时社交需要每小时自然增长 |
| 10 | `PsychologyDrivesConfig.repeat_fatigue`、`familiar_attachment` | `ReliefLevel`（必填，`none \| low \| medium \| high`） | 重样厌倦度与熟店依恋度，驱动口味表半衰期与 `Role` 定性句 |
| 11 | `OceanTraitsConfig` 五因子 | `openness`、`conscientiousness`、`extraversion`、`agreeableness`、`neuroticism`，均为 `NonBlankText`（必填） | 大五人格定性描述，整体进静态 `Role` |
| 12 | `AdaptationsConfig.values`、`coping` | `NonBlankText`（必填） | 消费与生活价值观、压力应对方式，进静态 `Role` |
| 13 | `PreferencesConfig.food`、`content`、`apps` | 均为 `Array[NonBlankText] = Field(max_length=8)`（必填，允许 `[]`） | 饮食喜好、内容题材与常用应用列表，进静态 `Role` |
| 14 | `WorkShift.starts`、`ends`、`breaks` | `starts: str`、`ends: str`、`breaks: Array[ClockWindow] = ()` | 以属性暴露 `start_minutes`、`end_minutes`、`break_ranges`；校验 `0 <= start_minutes < end_minutes <= 1440`，各休息窗严格落在班次内、升序且不重叠，违规经 `_invalid` 拒绝 |
| 15 | `WorkSchedule.workplace`、`weekly`、`exceptions` | `workplace: NonBlankText`、`weekly: dict[str, WorkShift]`、`exceptions: dict[str, WorkShift \| Array[WorkShift]] = Field(default_factory=dict)` | `weekly` 键集必为 `set(ISO_WEEKDAYS)` 子集，否则经 `_invalid` 报 `work_schedule weekly contains an invalid weekday`；`exceptions` 键为规范 ISO 日期，列表取值必须为空数组 `[]` |
| 16 | `Relationship` | `person: NonBlankText`、`role: NonBlankText`、`closeness: Literal["strong", "moderate", "weak"]`、`channels: Array[NonBlankText] = Field(min_length=1, max_length=3)` | Granovetter 三档语义亲密关系；`person` 作为已知人物关系白名单 |
| 17 | `SociologyConfig` | `occupation: NonBlankText`、`living_arrangement: NonBlankText`、`home_location: NonBlankText`、`mobility: NonBlankText \| None = None`、`social_style: NonBlankText`、`work_schedule: WorkSchedule \| None = None`、`relationships: Array[Relationship] = Field(default=(), max_length=8)` | 取消无谓 `20`/`30` 字硬截断（由统一 `Role` `800` 汉字预算总体兜底）；校验 `relationships` 中 `person.strip()` 全局唯一，重复时经 `_invalid` 报 `sociology.relationships contains duplicate person names` |
| 18 | `InitialStateConfig` | `location: NonBlankText`、`balance_fen: int = Field(ge=0)`、`energy_kcal: float = Field(ge=0, le=2400, allow_inf_nan=False)`、`sleep_debt_hours: float = Field(ge=0, allow_inf_nan=False)`、`relaxation_need: float = Field(ge=0, le=1, allow_inf_nan=False)`、`social_need: float = Field(ge=0, le=1, allow_inf_nan=False)`、`prior_facts: Array[NonBlankText] = Field(default=(), max_length=12)`、`current_goals: NonBlankText \| None = None` | 仅在 `t = start_time` 生效一次的起点快照；`initial_state.energy_kcal` 超过 `2400` 时由 `environment.py::_persona_reason` 映射为固定原因 `"initial energy exceeds maximum energy"` |

`[physiology].constitution` 钟点禁令正则（置于 `src/worldmock/configuration/inputs/models.py` 顶层私有常量）：

```python
_CONSTITUTION_CLOCK_PATTERNS = (
    re.compile(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b"),
    re.compile(r"(?<!\d)(?:[01]?\d|2[0-4])\s*点(?:半|[0-5]?\d分?)?"),
    re.compile(r"(?:起床|入睡|就寝|睡觉|熬夜)[^\n，。；]{0,10}\d"),
)
```

### 3.3 `RunConfig` v6、`ModelRegistry`、`work_schedule.py`、`environment.py` 与 `warnings.py`

- **`RunConfig` v6（`src/worldmock/configuration/inputs/models.py`）**：
  - `MODEL_STAGES: tuple[str, ...] = ("action", "search", "plan_day", "digest", "content_filter")`
  - `OVERRIDE_MODEL_STAGES: tuple[str, ...] = ("action", "search", "assistant", "plan_day", "digest", "content_filter")`
  - `ModelProfileConfig` 新增字段：`content_filter_validation_max_retries: int = Field(default=3, ge=0, le=5)`（内容过滤协议校验与 Fact Guard 重试预算）。
  - `ModelRoutingConfig` 新增必填字段：`content_filter: NonBlankText`（指向 `[models.*]` 中的配置档键）。
  - `ModelStageOverride` 新增可选字段：`content_filter: NonBlankText | None = None`。
  - `RunConfig`：`schema_version: Literal[6]`；新增可选字段 `world_context: Annotated[str, Field(pattern=r"\S", max_length=600)] | None = None`（仅传给后台 `content_filter`，数字人永远不可见）。
  - `referenced_profile_ids(routing)` 自动经 `MODEL_STAGES` 与 `OVERRIDE_MODEL_STAGES` 收录 `content_filter` 绑定档，享受同等实际服务端元数据核验与凭据隔离。
- **`ModelRegistry`（`src/worldmock/configuration/model/model_registry.py`）**：
  - `ModelStage = Literal["action", "search", "plan_day", "digest", "content_filter"]`；`ModelRegistry.resolve("content_filter", agent_id)` 按 `agent_overrides.<agent_id>.content_filter` 优先、`routing.content_filter` 兜底返回冻结 `ResolvedModelBinding`。
- **`work_schedule.py`（`src/worldmock/configuration/persona/work_schedule.py`）**：
  - 导入 `ISO_WEEKDAYS`（来自 `worldmock.foundation.time.calendar`），完整更新全部五个涉及旧字段/旧键的函数并同步更新模块注释：
    - `shift_on(schedule, day)` 改用 `schedule.weekly.get(ISO_WEEKDAYS[day.weekday()])`；
    - `shift_span(shift, day, zone)` 改读 `shift.start_minutes` 与 `shift.end_minutes`；
    - `break_spans(shift, day, zone)` 改读 `shift.break_ranges`；
    - `day_arrangement(schedule, day, places)` 改传 `_span_text(shift.start_minutes, shift.end_minutes)` 与 `[_span_text(begin, finish) for begin, finish in shift.break_ranges]`；
    - `_exception_note(schedule, day)` 改用 `schedule.weekly.get(ISO_WEEKDAYS[day.weekday()]) is not None`。
- **`environment.py`（`src/worldmock/configuration/inputs/environment.py`）**：
  - 删除 `LEGACY_TEMPLATE_FIELDS` 特判分支与 `_require_card_text_within_budget`，改从 `worldmock.configuration.persona.role` 导入并调用 `require_persona_role_within_budget(persona)`，捕获同源 `RenderBudgetExceededError` 转为 `EnvironmentInputError(relative, "PERSONA_INVALID", str(error))`。
  - `_persona_reason` 将 `item["loc"] == ("initial_state", "energy_kcal") and item["type"] == "less_than_equal"` 映射为 `"initial energy exceeds maximum energy"`。
  - `_resolve_persona_locations` 改读 `persona.sociology.home_location`、`persona.initial_state.location` 与 `persona.sociology.work_schedule.workplace`。
- **`warnings.py`（`src/worldmock/configuration/inputs/warnings.py`）**：
  - 维持两码闭集 `INPUT_WARNING_CODES = ("CONTENT_EMPTY_WITH_MEDIA_TASTES", "LOCATION_NAME_SUSPICIOUS")`。
  - `content_empty_warnings(persona, catalog)` 改扫 `apps = list(persona.psychology.preferences.apps)` 与 `coping = [persona.psychology.adaptations.coping] if _mentions_media_verb(persona.psychology.adaptations.coping) else []`（仍不读 `preferences.content`）；当 `apps or coping` 非空且目录无任何 app 绑定内容时，发出 `details={"apps": apps, "coping": coping}` 与原因 `f"No app has bound content, but the persona mentions media use: apps {_listing(apps)}, coping {_listing(coping)}."`。

---

## 4. 统一静态 `Role`、`人设层`、`记忆层` 与四阶段逐字节共享

### 4.1 `src/worldmock/configuration/persona/role.py` 精确接口、异常归属与形状

删除 `persona_card.py` 与 `persona_text.py` 后，本模块为全仓静态角色编译、汉字计数与预算校验、`MEMORY.md` 头部排版及已知人物提取的**唯一事实来源**（仅依赖标准库与 `worldmock.configuration.inputs.models`，绝不向上导入 `worldmock.agents`；`agents/prompt/narration.py` 直接导入并复导出 `RenderBudgetExceededError` 与 `count_hanzi`，确保全仓同一类对象且零向上依赖）：

| 序号 | 导出符号与签名 | 精确语义与返回值 |
| :---: | --- | --- |
| 1 | `PERSONA_ROLE_HANZI_BUDGET: int = 800` | 统一静态 `Role` 的 CJK 基本区汉字上限，超限纯加载即拒，绝不截断 |
| 2 | `RenderBudgetExceededError(ValueError)` | 静态 `Role` 超出汉字预算的唯一异常类（由 `narration.py` 导入复导出，不再重复定义） |
| 3 | `count_hanzi(text: str) -> int` | 唯一 CJK 基本区汉字计数函数（`\u4e00` 至 `\u9fff`，由 `narration.py` 导入复导出，不再重复定义） |
| 4 | `REPEAT_FATIGUE_TEXTS: Mapping[str, str]`、`FAMILIAR_ATTACHMENT_TEXTS: Mapping[str, str]` | 沿用 `06-agent.md` 原有四档定性中文句表（`none`/`low`/`medium`/`high`），档位名与数值不进提示 |
| 5 | `CLOSENESS_TEXTS: Mapping[str, str]` | Granovetter 三档映射：`{"strong": "很亲近", "moderate": "一般", "weak": "疏远"}` |
| 6 | `compile_persona_role(persona: PersonaConfig) -> dict[str, Any]` | 确定性编译统一静态 `Role` 字典，固定键序见下表；不包含任何物理超参、钟点锚点或内部身份 |
| 7 | `role_hanzi_count(role: Mapping[str, Any]) -> int` | 统计 `{k: v for k, v in role.items() if k != "layer"}` 紧凑序列化（`json.dumps(..., ensure_ascii=False, separators=(",", ":"))`）后的 `count_hanzi` 汉字总数 |
| 8 | `require_persona_role_within_budget(persona: PersonaConfig) -> dict[str, Any]` | 编译并校验 `role_hanzi_count(role) <= PERSONA_ROLE_HANZI_BUDGET`；超出时先记英文错误日志（`_LOGGER.error("Persona role exceeds hanzi budget: %d > %d", count, PERSONA_ROLE_HANZI_BUDGET)`），再抛 `RenderBudgetExceededError(f"persona role render exceeds budget: {count} hanzi > {PERSONA_ROLE_HANZI_BUDGET} (input-side problem, not truncated)")` |
| 9 | `format_role_markdown(role: Mapping[str, Any]) -> tuple[str, ...]` | 生成 `MEMORY.md`「身份」段的紧凑中文行元组（姓名/年龄/职业/居住、非空时附体质与运动、特质、价值观与应对、偏好与口味、非空时附出行习惯、社交风格、非空时附关系），严格控制在 `MEMORY.md` 总预算 `4000` 字余量内 |
| 10 | `known_persons_from_role(role: Mapping[str, Any]) -> tuple[str, ...]` | 返回 `tuple(item["person"] for item in role["sociology"]["relationships"])` |

（不导出无生产调用方的冗余公开函数 `render_persona_role`，确保 `scripts/coverage_gate.py` 公开接口行覆盖率维持 `100%`。）

**可选字段序列化冻结约定（跨配置轨道与智能体轨道唯一口径）**：

- `[physiology].constitution` 与 `[sociology].mobility` 在 `compile_persona_role(persona)` 中**始终作为必填可空键输出**（未配置时输出 JSON `null` / Python `None`，绝不省略键名），保持每层字典键序完全固定。
- `agents/prompt/prompt_schemas.py::PERSONA_LAYER_SCHEMA` 中：
  - `physiology` 为 `_object({"age": {"type": "integer"}, "constitution": _NULLABLE_TEXT})`；
  - `sociology` 为 `_object({"occupation": _TEXT, "living_arrangement": _TEXT, "mobility": _NULLABLE_TEXT, "social_style": _TEXT, "relationships": {"type": "array", "items": _RELATIONSHIP}})`；
  - `closeness` 枚举直接读取 `list(CLOSENESS_TEXTS.values())`，`palate_style` 枚举直接读取 `list(REPEAT_FATIGUE_TEXTS.values())` 与 `list(FAMILIAR_ATTACHMENT_TEXTS.values())`（全部从 `worldmock.configuration.persona.role` 导入，绝不维护字面副本）。

`compile_persona_role(persona)` 固定键序与封闭结构（与 `PERSONA_LAYER_SCHEMA` 一一对应，所有嵌套对象 `additionalProperties: False`）：

```json
{
  "layer": "人设层",
  "name": "林奕聪",
  "physiology": {
    "age": 21,
    "constitution": "春季花粉季易过敏性鼻塞……"
  },
  "psychology": {
    "traits": {
      "openness": "……",
      "conscientiousness": "……",
      "extraversion": "……",
      "agreeableness": "……",
      "neuroticism": "……"
    },
    "adaptations": {
      "values": "……",
      "coping": "……"
    },
    "preferences": {
      "food": ["……"],
      "content": ["……"],
      "apps": ["……"]
    },
    "palate_style": {
      "repeat_fatigue": "连吃两天，只在吃完当晚不想再吃同款……",
      "familiar_attachment": "每回品质都好，吃上四回算常吃……"
    }
  },
  "sociology": {
    "occupation": "……",
    "living_arrangement": "……",
    "mobility": "……",
    "social_style": "……",
    "relationships": [
      {
        "person": "实验室同学",
        "role": "THUIR实验室同门",
        "closeness": "很亲近",
        "channels": ["微信", "飞书"]
      }
    ]
  }
}
```

### 4.2 四阶段逐字节共享与零人设隔离矩阵

| 序号 | 调用阶段 | 注入键名与来源 | 逐字节等价断言与附加项 |
| :---: | --- | --- | --- |
| 1 | `生活决策`（`action`） | `messages[1][0]`（`人设层`），来自 `PersonInputs.persona_role` | 等于 `compile_persona_role(persona)`，通过 `PERSONA_LAYER_SCHEMA` 与 `render_layer_json` 黑名单 |
| 2 | `零点计划`（`plan_day`） | `payload["人设层"]`（`day_plan_inputs.py`） | 等于 `compile_persona_role(persona)`；`_PLAN_KEY_ORDER` 固定前缀依次为 `"人设层"`、`"既往事实"`（`list(persona.initial_state.prior_facts)`）、可选 `"当前阶段目标"`（`current_goals` 非空时写入，为空省略）、`"上班安排"`、`"计划日期"`…… |
| 3 | `日回顾`（`digest` · `day`） | `payload["人设层"]`（`evidence/memory_digest.py::_day_inputs`） | 等于 `compile_persona_role(scope.layer.persona)`（取代旧 `"人物卡片"` 键），置于日回顾输入对象首键 |
| 4 | `个人助手子会话`（`assistant`） | `AssistantTaskSpec.persona_role` -> `assistant_user_message["persona"]` | 等于 `compile_persona_role(persona)`（取代旧 `persona_summary: str`），原样通过 `render_layer_json` 脱敏黑名单校验 |
| 5 | `月回顾` / `年回顾`（`digest` · `month`/`year`） | 无 | 维持零人设注入 |
| 6 | `搜索子会话`（`search`） | 无 | 维持零人设注入 |
| 7 | `MEMORY.md` 身份段 | `PersonInputs.role_markdown` -> `MemoryStep.identity` | 取 `"\n".join(format_role_markdown(role))`，由同一 `role` 字典确定性派生 |

### 4.3 `记忆层` `"既往事实"`、Compaction 保留与系统层定稿文本

- **`记忆层` 结构升级**：
  - `layout.assemble_layer(earliest: str | None, prior_facts: Sequence[str], recent: Mapping[str, Any], today: Sequence[Mapping[str, Any]]) -> dict[str, Any]` 返回键序严格为：`"layer"`、`"可查"`、`"既往事实"`（`list(prior_facts)`）、`"近三天"`、`"今天"`（Compaction 重建时末尾可选附 `"折叠摘要"`）。
  - `memory_layer.py::memory_view(context: LayerContext, store: FootprintStore)` 直接读取 `context.persona.initial_state.prior_facts` 与 `context.persona.sociology.work_schedule`；`_today(context, store, entries, earliest, recent)` 保持现有五个入参不变，在函数内部读取 `context.persona.initial_state.prior_facts` 传给 `assemble_layer(earliest, context.persona.initial_state.prior_facts, recent, [])` 计算固定部分缓存键 `fixed`。
  - `prompt_schemas.py::MEMORY_LAYER_SCHEMA` 新增必填属性 `"既往事实": {"type": "array", "items": _TEXT}`。
  - `prompt_capacity.py::_rebuild_user_layers` 重建 `messages[1]` 时原位保留 `"既往事实": copy.deepcopy(old_memory["既往事实"])`，紧随 `"可查"` 之后、`"近三天"` 之前。
  - `observe.py::_memory_changes` 的静态键比较元组由 `("可查", "近三天")` 更新为 `("可查", "既往事实", "近三天")`（运行期不变，不产生冗余差量）；`ObservationBuilder._body` 同步改用 `clock_window_hours(persona.physiology.lunch_window)` 与 `clock_window_hours(persona.physiology.dinner_window)`（或复用 `meal_windows_by_agent`）。
- **`agents/prompt/life_prompt.py` 系统层逐字变更（保持 `23` 条定序 + 启用助手时末尾追加 `ASSISTANT_SYSTEM_RULE`）**：
  - 下表列出改动的七条规则逐字定稿，其余十六条及 `ASSISTANT_SYSTEM_RULE` 一字不改；智能体轨道与测试与门禁轨道按此表对齐文字与摘要：

| 序号 | 下标 | 逐字定稿文本 |
| :---: | :---: | --- |
| 1 | `rules[0]` | `"人设层写你的生理、心理特质、偏好与社会关系；记忆层写已经过去的事；待办层写暂停活动、个人事务、在途订单和今日计划；工具层用 gate 声明全局门禁（槽位占用、睡眠、在途与待收尾活动）并列出核心常驻对象、动作、固有条件与代价；环境层写身体感觉、位置、天气、气温和工作安排；进度层写此刻还没了结的事：进行中或待收尾的活动、上次决策之后新到的结果与消息、这段停留或路程里查到的答案，以及今天被拒绝的请求。"` |
| 2 | `rules[1]` | 在原 `rules[1]` 开头句「记忆层按饮食、工作、生活三类记已经过去的事。」后立即插入 `"「既往事实」列开跑前已经发生的客观事实，后续实际行动会自然记入「今天」与「近三天」。"`，其余正文保持逐字不变 |
| 3 | `rules[2]` | 将原 `rules[2]` 末句「照人设层的习惯和你现在的想法选。」更新为 `"照人设层的特质、偏好和你现在的想法选。"`，其余保持逐字不变 |
| 4 | `rules[6]` | `"start_side_activity 开始占槽位 2 的活动，填 action、target、detail、prefer 四项，target 始终是名称数组：purchase 是购买，逐份写商品名，同一个名称写两次就是两份，全部商品共用一个购买过程，detail 写 null，prefer 写想用来下单的 app；interact 是用内容 app，数组里只写一个内容 app 名称，有明确目的时在 detail 写简短意图、随便浏览写 null，prefer 写 null。工具层 callable_index 里 goods 汇总当前城市线下门店在售品类，online_goods 按下单 app 汇总线上在售品类与例名；只须查找核心工具层未展出的地点、内容 app 或同城门店商品名与固有条件时用 lookup_targets（零耗时且不留足迹）；想挑线上商品、不确定买什么、想比价选店或找陌生去处时单独调用 search_world，填 query 与 prefer，prefer 照工具层 prefer_apps 写想限定的下单 app 名称，没有想法写 null。"` |
| 5 | `rules[8]` | 将原 `rules[8]` 中「用内容 app 时看到什么由环境选择，打开后放完一条自动接下一条，直到你结束它；没有可接的内容时停下，等你收尾。」替换为 `"用内容 app 时看到什么由环境按你的意图与当前处境筛选：写明 detail 意图时只做匹配的一条后自动停下，随便浏览时按筛选出的短队列顺播直到你结束或队列播完，等你收尾。"`，其余逐字不变 |
| 6 | `rules[18]` | `"日常决定照人设层的特质、偏好与身体感觉，当天特别安排照今日计划；大致钟点只是大概，不会自动提醒。工作安排由环境给出，今日计划不能改变班次。今日计划只是自己的打算，环境不判定做没做完；发现计划里的事在工具层和拒绝原因里都找不到做法时，用 revise_day_plan 把它删掉或换成能做的事。"` |
| 7 | `rules[22]` | 将原 `rules[22]` 中「按人设层 tastes 里 repeat_fatigue 与 familiar_attachment 写的两句」更新为 `"按人设层 psychology.palate_style 里 repeat_fatigue 与 familiar_attachment 写的两句"`，其余逐字不变 |

- **`agents/life_agent.py` 与 `agents/prompt/life_persona.py` 精确接口**：
  - `PersonInputs` 冻结字段改为 `agent_id: int`、`name: str`、`persona_role: dict[str, Any]`、`role_markdown: str`、`has_assistant: bool = False`（移除旧 `persona_card` 与 `persona_card_struct`）。
  - **保持既有两参数签名** `person_inputs(persona: PersonaConfig, *, has_assistant: bool = False) -> PersonInputs`：在 `life_agent.py` 顶层导入 `compile_persona_role` 与 `format_role_markdown`（来自 `worldmock.configuration.persona.role`），函数内编译 `role = compile_persona_role(persona)` 与 `markdown = "\n".join(format_role_markdown(role))` 构造冻结 `PersonInputs`（确保 `runner.py` 及全部既有测试调用方零破坏，且不新增 `DELAYED_IMPORTS`）。
  - `life_persona.persona_layer(role: Mapping[str, Any]) -> dict[str, Any]` 深拷贝并返回 `dict(role)`（移除旧 `card_struct`、`_card_fields`、`_optional_window`）；`life_agent.py::_init_context` 改调 `persona_layer(self.inputs.persona_role)`。
  - **保持既有两参数签名** `life_persona.known_persons(role: Mapping[str, Any], relationship_names: Sequence[str]) -> frozenset[str]`，返回 `frozenset(known_persons_from_role(role)) | frozenset(relationship_names)`；`life_agent.py::_subject_feedback` 仅将 `self.inputs.persona_card_struct` 改为 `self.inputs.persona_role`，保留 `_existing_relationship_names(self.wakeup.observation)` 提取 `row["person"]` 的既有实现。
  - `life_agent.py::_WakeupRunner._boundary_tool_messages(pending_calls)`：当 `len(pending_calls) > 1` 且 `delta.get("ok") is False` 时，向 `pending_calls[:-1]` 发送 `{"ok": False, "result": delta["result"]}`、向 `pending_calls[-1]` 发送完整 `delta`，绝不对已原子拒绝的成组开始伪报 `{"ok": True, "result": {"status": "settled", ...}}`。

---

## 5. 按需内容过滤与重抽机制详细规格（`Recall-K` + `content_filter` + `Fact Guard`）

### 5.1 基础状态与请求契约（归属 `FOUNDATION`，严禁导入引擎或智能体）

- **`src/worldmock/exchange_engine/definitions/constants.py`**：
  - `RULES_VERSION = 12`
  - `CONTENT_FILTER_BATCH_SIZE = 12`
  - `CONTENT_FILTER_MAX_REROLLS = 3`
  - `CONTENT_FILTER_QUEUE_MAX_ITEMS = 5`
- **`src/worldmock/state/model/exchange.py`**：
  - 新增 `CONTENT_FILTER_PURPOSE = "content_filter"`。
- **`src/worldmock/state/interaction/requests.py`**：
  - `StartSideActivityRequest(ToolRequestModel)` 精确定义：
    - `action: Literal[SIDE_ACTIVITY_ACTIONS]`（既有描述不变）
    - `target: list[Annotated[str, Field(pattern=r"\S")]]`（既有描述不变）
    - `detail: Annotated[str, Field(pattern=r"\S")] | None = Field(description="purchase 写 null；interact 打开内容 app 有明确目的时写简短意图，随便浏览写 null。")`
    - `prefer: Annotated[str, Field(pattern=r"\S")] | None`（既有描述不变）
  - `validate_action_arguments`（沿用既有 `_cross_errors(type(self).__name__, problems)` 逐字段定位并记录英文错误日志）：
    - `purchase`：`self.detail is not None` 时追加 `("detail", self.detail, "detail must be null when action is purchase")`；
    - `interact`：`len(self.target) != 1`、`self.prefer is not None` 维持原校验；`self.detail is not None and len(self.detail.strip()) > 200` 时追加 `("detail", self.detail, "detail must be at most 200 characters when action is interact")`。
- **`src/worldmock/state/interaction/content_filter_requests.py`**（新增，纯 `FOUNDATION`）：
  - `CONTENT_FILTER_TOOL = "submit_content_filter"`
  - `SubmitContentFilterRequest(ToolRequestModel)`（**必须继承 `ToolRequestModel`** 以开启 `strict=True`、`extra="forbid"`、`frozen=True` 与 `json_schema_extra=purpose_only_schema()`，防止类 docstring 泄漏至 `deepseek_strict_schema` 顶层 `description`；全部字段必填无默认值）：
    - `selected_ids: list[Annotated[str, Field(pattern=r"\S")]] = Field(description="本批通过筛选并按顺序输出的内容标识列表，没有合格条目时写空列表。")`
    - `mode: Literal["push", "single", "browse", "empty"] = Field(description="本次筛选的模式结论：推送单条、单次打开、顺播短队列或本批无合格内容。")`
    - `reason: Annotated[str, Field(pattern=r"\S")] = Field(description="用简短中文说明筛选或淘汰的主要依据。")`
  - `@model_validator(mode="after")` 校验（所有异常分支必须先经 `worldmock.state.logging._LOGGER.error(...)` 写英文错误日志，再抛 `ValueError`）：
    - `len(set(self.selected_ids)) != len(self.selected_ids)` -> 记日志并抛 `ValueError("selected_ids must not contain duplicates")`；
    - `self.mode == "empty"` 且 `self.selected_ids` 非空 -> 记日志并抛 `ValueError("selected_ids must be empty when mode is empty")`；
    - `self.mode in ("push", "single")` 且 `len(self.selected_ids) != 1` -> 记日志并抛 `ValueError(f"selected_ids must contain exactly one item when mode is {self.mode}")`；
    - `self.mode == "browse"` 且不满足 `1 <= len(self.selected_ids) <= CONTENT_FILTER_QUEUE_MAX_ITEMS` -> 记日志并抛 `ValueError(f"selected_ids must contain 1 to {CONTENT_FILTER_QUEUE_MAX_ITEMS} items when mode is browse")`。
  - `CONTENT_FILTER_MODELS: dict[str, type[ToolRequestModel]] = {CONTENT_FILTER_TOOL: SubmitContentFilterRequest}`。
- **`src/worldmock/state/decisions/content_filter.py`**（新增，纯 `FOUNDATION`）：
  - `ContentFilterCandidate(FrozenModel)`：
    - `content_id: str`、`title: str`、`summary: str`、`duration_seconds: int`、`completed_rounds: int`、`position_seconds: float`、`series_title: str | None = None`、`series_episode: int | None = None`、`repeatable: bool = True`。
  - `ContentFilterTaskSpec(FrozenModel)`：
    - `task_key: str`（`"interact:<action_id>"` 或 `"push:<scheduled_id>"`）、`channel: Literal["app_push", "interact"]`、`agent_id: int`、`app_id: str`、`app_name: str`、`occurred_at: int`（目标 UTC epoch 秒）、`local_date: str`（`"YYYY-MM-DD"`）、`local_clock: str`（`"HH:MM"`）、`location_name: str | None = None`、`in_transit: bool = False`、`wakeup_id: str | None = None`、`action_id: str | None = None`、`scheduled_id: str | None = None`、`intent: str | None = None`、`self_note: str | None = None`、`persona_brief: dict[str, Any]`、`prior_facts: tuple[str, ...] = ()`、`recent_memory: tuple[str, ...] = ()`、`world_context: str | None = None`、`candidate_batches: tuple[tuple[ContentFilterCandidate, ...], ...]`。
  - `ContentFilterOutcome(FrozenModel)`：
    - `task_key: str`、`channel: Literal["app_push", "interact"]`、`agent_id: int`、`app_id: str`、`mode: Literal["push", "single", "browse", "empty"]`、`selected_ids: tuple[str, ...] = ()`、`reason: str`、`batch_index: int = Field(ge=0)`、`evidence_drafts: tuple[Any, ...] = ()`（保持 `Any` 避免引入 `recording_engine` 依赖）。
- **`src/worldmock/state/world/activity.py` & `world.py`**：
  - `WORLD_SCHEMA_VERSION = 22`。
  - `ActivityState` 新增字段：`approved_queue: tuple[str, ...] = ()`、`autoplay_enabled: bool = True`。
  - 校验规则（全部非法分支经 `worldmock.state.logging._LOGGER.error(...)` 记英文错误日志后抛 `ValueError`）：`approved_queue` 每项非空白字符串、无重复且长度 `<= CONTENT_FILTER_QUEUE_MAX_ITEMS`；当 `not self.autoplay_enabled` 且 `self.approved_queue` 非空时拒绝（`ValueError("approved_queue must be empty when autoplay_enabled is false")`）。
- **`src/worldmock/state/identity.py`**：
  - `RUN_MANIFEST_SCHEMA_VERSION = 11`。
  - `StageProfileIdentity` 新增 `content_filter_validation_max_retries: int = Field(default=3, ge=0, le=5)`。
  - `ModelIdentity._check_sha256_stages` 期望键集更新为 `{"action", "search", "content_filter"}`（启用个人助手时为 `{"action", "search", "assistant", "content_filter"}`）。

### 5.2 确定性粗召回与上下文构造模块（`src/worldmock/simulation_engine/activities/content/content_filter_recall.py`）

单源实现确定性 `Recall-K` 分批召回、精简画像与近期记忆摘要构造，天然 `O(1)` 对接过滤模型，不改变任何世界状态：

- **公开数据类与函数签名（全部函数严格 `<= 5` 入参）**：
  - `@dataclass(frozen=True, slots=True) class RecallQuery`：`channel: Literal["app_push", "interact"]`、`seed_key: str`、`intent: str | None = None`、`self_note: str | None = None`。
  - `recall_batches(catalog: Catalog, state: WorldState, request: ContentRequest, query: RecallQuery) -> tuple[tuple[ContentFilterCandidate, ...], ...]`（恰四个入参）。
  - `build_persona_brief(persona: PersonaConfig) -> dict[str, Any]`：返回固定七键紧凑字典：
    - `{"name": persona.name, "age": persona.physiology.age, "occupation": persona.sociology.occupation, "constitution": persona.physiology.constitution, "content_preferences": list(persona.psychology.preferences.content), "apps": list(persona.psychology.preferences.apps), "social_style": persona.sociology.social_style}`（不含任何物理超参或黑名单键，供仿真与运行时轨道构造、智能体轨道原样序列化）。
  - `build_recent_memory(context: EngineContext, agent_id: int, moment: int, max_chars: int = 1200) -> tuple[str, ...]`：权威构造截至 `moment` 的近期记忆摘要（字符总上限 `max_chars = 1200`）：
    - 汇总三部分已提交真实记录（按时间正序排列）：近期已登记日回顾（`days.day_digests(context.store, agent_id, context.store.last_event_seq)` 中最近至多三日各非空类文本，格式化为 `f"{day} [{category}] {text}"`）、当日已发布唤醒条目（`days.published_today(context.inputs, context.store, agent_id, moment, context.store.last_event_seq).entries`，每条格式化为 `f"{entry.clock} [{entry.category}] " + "；".join((*entry.verified, *entry.notes))`），以及序号大于 `published.published` 且发生在当日的已完成内容进度事件（`event_type == "activity_progress"` 且 `event.data.get("content", {}).get("completed") is True`，按目录标题去重格式化为 `f"{clock} [已完成内容] {title}"`，确保前序刚完成的跨应用活动在同次唤醒或随后唤醒立即对 `content_filter` 可见）；
    - 截断规则：从最新条目往前累计字符数至不超过 `max_chars`（`1200`）后恢复正序返回 `tuple[str, ...]`（若单条最新条目本身超过 `max_chars`，仅截断该条至 `max_chars`）。
- **召回筛选与排序规则**：
  - 基底候选取 `eligible_contents(catalog, state, request)` 经 `content_units` 与 `unit_target_episode(unit, agent)` 提取的唯一未耗尽且满足前提的代表集 `target`。
  - 预留排除：调用 `content_select.reserved_content_ids(state, request)`；对 `app_push` 硬排除全部预留内容且硬要求 `target.pushable is True`；对 `interact` 在存在非预留代表集时排除预留且**不限制 `pushable`**（确保删除动态、查日历等 `pushable: false` 功能操作可被召回）。
  - 词面相关性提升（仅 `query.channel == "interact"` 且 `query_text = (query.intent or "").strip() or (query.self_note or "").strip()` 非空时）：提取查询与候选（`title`、`series.title`、`summary`）的 CJK 双字切片（bigram）及小写 ASCII 词元计算命中得分（命中 `title`/`series.title` 权重为 `2`，命中 `summary` 权重为 `1`，长度不少于 `2` 的词元精确出现在 `title` 额外加 `3`）。
  - 确定性随机打散：对每条代表集按独立稳定随机键 `f"{query.seed_key}:{target.content_id}"` 取 `random_stream(state.random_state, key).random()`。
  - 统一升序排序键：`(-lex_score, 0 if position > 0 else 1, 0 if completed_rounds == 0 else 1, rng_score, target.content_id)`。
  - 互不相交切批：截取前 `(1 + CONTENT_FILTER_MAX_REROLLS) * CONTENT_FILTER_BATCH_SIZE = 48` 条，按每批 `CONTENT_FILTER_BATCH_SIZE = 12` 条切为 `1..4` 个互不相交元组，逐条投影为 `ContentFilterCandidate`。
- **同步清理 `content_select.py`**：
  - 保留 `ContentRequest`、`eligible_contents`、`next_episode`、`pinned_push_content`、`opening_duration`、`OpeningDuration`、`representative`、`_rounds`、`_position`，并将原私有 `_reserved_ids` 公开为 `reserved_content_ids(state, request)`（注册至 `test_single_source.py::OWNERS`）。
  - `opening_duration` 仅在 `pinned_push_content` 命中时置 `known_first = True` 并返回该推送余量，其余一律返回 `OpeningDuration(False, min_duration, max_duration)`（不再误报某个未完成条目必先播）。
  - 删除 `select_content`、`select_from_contents`、`autoplay_content`、`_started_series`、`_started`、`_same_unit`、`_unfinished_content`、`_exclude_reserved`、`_unit_round`、`_last_consumed`。

### 5.3 隔离过滤运行器（`src/worldmock/agents/content_filter/`）

新增包 `src/worldmock/agents/content_filter/`，严格遵守 `worldmock.agents` 绝不导入 `runtime` 或 `simulation_engine` 的包边界：

- **`filter_prompt.py`**：
  - `CONTENT_FILTER_SYSTEM_PROMPT: str`：固定中文系统提示，明确四项准入规则（时间一致性、因果前置与防重复、`app_push` vs `interact` 通道语义区分、严格闭集 `submit_content_filter` 工具协议）。
  - `CONTENT_FILTER_TOOL_DESCRIPTION: str = "提交本批通过筛选的内容标识列表与播放模式。"`（纯中文用途句，无禁键与协议词）。
  - `content_filter_tool_definition() -> dict[str, Any]`：基于 `build_tool_schema(CONTENT_FILTER_TOOL, CONTENT_FILTER_TOOL_DESCRIPTION, SubmitContentFilterRequest)`（内部校验 `deepseek_strict_schema(SubmitContentFilterRequest)`）构造唯一工具定义。
  - `content_filter_prompt_sha256() -> str`：规范 JSON `{"system": CONTENT_FILTER_SYSTEM_PROMPT}` 的 SHA-256。
  - `content_filter_tool_schema_sha256() -> str`：规范 JSON `[content_filter_tool_definition()]` 的 SHA-256。
  - `filter_user_payload(task: ContentFilterTaskSpec, batch_index: int) -> dict[str, Any]`：构造单批约 `1.5k` tokens 紧凑输入对象，固定键包含 `channel`、`app_name`、`local_date`、`local_clock`、`location_name`、`in_transit`、`intent`、`self_note`、`persona_brief`、`prior_facts`、`recent_memory`、`world_context`、`batch_index`、`total_batches` 与 `candidates`（当批 `ContentFilterCandidate` 的 JSON 字典列表）。
- **`filter_session.py`**：
  - **`async def run(self, task: ContentFilterTaskSpec, binding: ResolvedModelBinding) -> ContentFilterOutcome`**（异步协程，配合 `await binding.client.call(...)` 与 `RunHost._content_filter_barrier`）：
    - 构造符合 `REQUEST_KEYS` 六键约束的请求字典：`tool_choice = "auto" if binding.profile.thinking else "required"`，`extra_body = {"thinking": {"type": "enabled" if binding.profile.thinking else "disabled"}}`（绝不写 `prompt_cache_key`）。
    - 外层按 `batch_index, batch in enumerate(task.candidate_batches)` 顺序遍历互不相交批次（Reroll）；内层按 `attempt in range(1, binding.profile.content_filter_validation_max_retries + 2)` 做协议与 Fact Guard 重试。
    - 确定性 `call_id`：`interact` 用 `f"{task.action_id}:content-filter:b{batch_index}:attempt:{attempt}"`，`app_push` 用 `f"{task.scheduled_id}:content-filter:b{batch_index}:attempt:{attempt}"`。
    - **精确证据草稿契约（对齐 `SubSessionEvidenceCollector`、`quality.py`、`indexer.py`、`wakeup_inspector.py` 与 `recorded_response_run.py`）**：
      - 每次模型调用通过 `collect_transport_attempts()` 记录配对 `model_request` 与 `model_response` `EventDraft`：
        - `event_id = uuid4().hex`、`occurred_at = 0`（**强制占位 `0`**，严禁填未来 `task.occurred_at`！正常提交时由 `BarrierMerger` / `process_scheduled_events` 覆写为当刻 `staged.current_time`；异常中止时由 `evidence/model.py::record_failed_evidence` 覆写为已提交 `context.state.current_time`，彻底杜绝 `app_push` 提前过滤失败触发 `Event time is out of committed world order`）；
        - `agent_id = task.agent_id`、`wakeup_id = task.wakeup_id`（`interact` 为唤醒 ID，`app_push` 为 `None`）、`action_id = task.action_id`（`app_push` 为 `None`）、`activity_id = None`、`visibility = "system"`、`source_kind = "model"`；
        - `caused_by = []`（`model_request`），`caused_by = [request_event_id]`（配对 `model_response`）；
        - `data` 键精确为 `{"phase": "request" | "response" | "failure", "purpose": CONTENT_FILTER_PURPOSE, "call_id": call_id, "attempt": attempt, "request": wire_request if phase == "request" else None, "response": raw_response_dict | None, "error": error_text | None}`（非 `request` 且有传输重试时附 `"transport_attempts"`；协议纠错响应可附 `"protocol_feedback"`）。
      - 服务调用失败或校验重试耗尽时：先写英文错误日志（`_LOGGER.error(...)`），将已收集 `evidence_drafts` 挂到异常对象 `error.evidence_drafts` 上，再抛出 `ProtocolError("Content filter output validation retries exhausted")`（服务调用异常原样附草稿上抛），严禁静默兜底。
    - 每批响应核验四道关口：工具提取（`foundation.model_feedback.tool_arguments`） -> `SubmitContentFilterRequest` 严格校验 -> **Fact Guard 闭集核验**（全部 `selected_ids` 必须属于当批 `{c.content_id for c in batch}`） -> **通道模式一致性**（`app_push` 只许 `push|empty`；`interact` 只许 `single|browse|empty`，且当 `task.intent is not None` 时严禁 `browse` 仅许 `single|empty`）。
    - 一旦某批返回非 `empty` 即立即返回 `ContentFilterOutcome`；全部批次返回 `empty` 时返回 `mode = "empty"`、`selected_ids = ()` 与全批次证据草稿。

### 5.4 `LifeEngine` 同步门面、`EngineContext` 暂存与 `RunHost` 屏障接线

- **`LifeEngine`（`src/worldmock/simulation_engine/engine.py`）新增三个同步 `def` 门面方法**（不新增 `self` 实例属性，不新增私有方法，严守 `test_layering_acceptance.py` 与 `test_engine_facade_boundary.py`）：
  - `prepare_interact_filters(self, outcomes: Sequence[SandboxOutcome]) -> tuple[ContentFilterTaskSpec, ...]`：委托 `self.barriers.prepare_interact_filters(outcomes)`。按 `agent_id` 升序扫描各 `outcome.action_operations` 中 `tool_name == "start_side_activity"` 且 `request["action"] == "interact"` 的操作；解析目标内容 app 并取出发前停留点 `present_location(state, agent_id)`；仅当 `detail is None` 且命中 `pinned_push_content` 时走钉住直通跳过生成任务；其余按 `seed_key = f"content-filter:{action_id}"` 构造 `RecallQuery(channel="interact", seed_key=f"content-filter:{action_id}", intent=detail, self_note=op.get("note"))` 并调用 `recall_batches(catalog, state, request, query)` 生成 `ContentFilterTaskSpec`（附 `persona_brief = build_persona_brief(persona)`、`prior_facts = tuple(persona.initial_state.prior_facts)`、`recent_memory = build_recent_memory(context, agent_id, state.current_time)` 与 `world_context = context.config.world_context`）。
  - `prepare_push_filters(self, target: datetime) -> tuple[ContentFilterTaskSpec, ...]`：委托 `self.clock.prepare_push_filters(target)`。在 `target_epoch = int(target.timestamp())` 读取到期 `ScheduledKind.APP_PUSH`（按 `(sequence, scheduled_id)` 升序）；对恰在 `target_epoch` 到达的出行活动预先计算到达后的目标停留点与空推送会话，调用模块顶层导入的 `app_push._push_candidates`（已与 `recall_batches` 同口径排除 `reserved_content_ids`）并沿原随机键 `scheduled_id` 确定性选定候选 `app_id`；若候选非空则构造 `RecallQuery(channel="app_push", seed_key=f"content-filter:{event.scheduled_id}:{app_id}")` 调用 `recall_batches(catalog, preview_state, request, query)` 生成 `ContentFilterTaskSpec`（同样完整填充 `local_date`、`local_clock`、`location_name`、`in_transit`、`wakeup_id=None`、`action_id=None`、`scheduled_id=event.scheduled_id`、`persona_brief = build_persona_brief(persona)`、`prior_facts = tuple(persona.initial_state.prior_facts)`、`recent_memory = build_recent_memory(context, event.agent_id, target_epoch)` 与 `world_context = context.config.world_context`）。
  - `stage_content_filters(self, outcomes: Sequence[ContentFilterOutcome]) -> None`：委托 `self.barriers.stage_content_filters(outcomes)`；校验每项 `ContentFilterOutcome` 的 `task_key` 非空、无重复（批内及与当前暂存均不重复），且 `mode` 与 `selected_ids` 自洽（`empty` 必为空、`push`/`single` 必为 `1` 条、`browse` 必为 `1..CONTENT_FILTER_QUEUE_MAX_ITEMS` 条且无重复），任一违规均先记录英文错误日志再抛 `ProtocolError`，通过后写入 `self.context.staged_content_filters[item.task_key] = item`。
  - `record_failed_evidence(self, agent_id: int, wakeup_id: str | None, drafts: Sequence[EventDraft]) -> None`：放宽 `wakeup_id` 为 `str | None`。
- **`EngineContext`（`src/worldmock/simulation_engine/world/context.py`）**：
  - 新增瞬态暂存字段 `staged_content_filters: dict[str, ContentFilterOutcome] = field(default_factory=dict)`，仅作同一步跨屏障暂存，在 `commit_barrier` 与 `advance` 结束后经 `finally` 清空，绝不序列化进 `WorldState`。
- **沙盒预览 vs 权威重放（`start_group.py`、`sandbox.py`、`interact.py`、`merger.py`）**：
  - **严格维持全部函数 `<= 5` 入参**：在不可变数据类 `ToolInvocation`（`src/worldmock/simulation_engine/actions/start_group.py`）末尾新增默认字段 `sandbox_preview: bool = False`，不改变 `execute_invocation`、`execute_start_group`、`ActionHandlers.dispatch`、`StartGroups.dispatch`、`StartGroups._start`、`StartGroups._start_interact` 与 `InteractivityRuntime.start` 任一函数签名。
  - `AgentSandbox`（`sandbox.py`）构造 `ToolInvocation(..., sandbox_preview=True)`：完整执行请求校验、名称解析与 `admission.group_refusal`（含 `app_prerequisite_refusal`），`InteractivityRuntime.start` 检测到 `pending.sandbox_preview is True` 时，若内容 app 准入通过且无钉住推送，仅以首个合格代表集构建丢弃式沙盒 `ActivityState` 使边界工具立刻退出 `AgentLoop`（该沙盒载荷绝不回传给主模型）。
  - `BarrierMerger._op_request`（`merger.py`）构造 `ToolInvocation(..., sandbox_preview=False)` 进行权威重放：
    - 重放单个 `outcome` 前先按 `outcome.action_operations` 提取关联 `staged_content_filters` 的全部证据草稿 `filter_drafts` 并将占位 `occurred_at == 0` 覆写为 `staged.current_time`，确保无论成功还是空结果拒绝，过滤模型证据一律落库。
    - `InteractivityRuntime.start` 对内容 app（`pending.sandbox_preview is False`）：若 `detail is None` 且命中 `pinned_push_content`，直通开始该推送并置 `approved_queue = ()`、`autoplay_enabled = False`；否则弹出 `staged = context.staged_content_filters.pop(f"interact:{pending.action_id}", None)`：
      - 若 `staged is None`：记录英文错误日志并抛 `ProtocolError(f"Missing staged content filter outcome for action {pending.action_id}")`（零静默回退）。
      - 若 `staged.mode == "empty"` 或 `not staged.selected_ids`：记录英文错误日志并抛出专用业务异常 `ContentFilterEmptyError(app.name)`（`BusinessRuleError` 子类，构造时执行 `super().__init__("CONTENT_PREREQUISITE_UNMET")`、`self.app_name = app.name`、`self.public_reason = f"No suitable new content is currently available in {app.name}."`，保证 `guidance.py::rejection_guidance` 准确保留应用级拒绝原因与默认下一步）。
      - 若 `staged.mode in ("single", "browse")`：主线程执行 **Fact Guard 二次核验**，核实 `staged.app_id == app_id` 且全部 `staged.selected_ids` 属于当刻合法代表集（违规先记英文错误日志再抛 `ProtocolError`）；`single` 置 `approved_queue = ()`、`autoplay_enabled = False`；`browse` 置 `approved_queue = tuple(staged.selected_ids[1:])`、`autoplay_enabled = True`。
    - **`StartGroups.dispatch` 与 `BarrierMerger` 协同处理 `ContentFilterEmptyError` 的原子提交语义**：
      - `StartGroups.dispatch`（`start_group.py`）在 `except BusinessRuleError:` 之前新增 `except ContentFilterEmptyError:` 分支，记英文错误日志后**直接原样重抛 `ContentFilterEmptyError`**（绝不包装为普通 `PreconditionError` 触发 `BarrierMerger` 冲突回滚）。
      - `BarrierMerger._replay_agent_ops`（或边界辅助函数）在执行单条边界 `execute_invocation` 或成组 `execute_start_group` 时捕获 `ContentFilterEmptyError`：
        - 保留该次唤醒中在边界操作之前已经重放成功的零耗时控制操作（如 `conclude_activity`、`pause_activity`、`report_status`、`revise_day_plan`）及其对 `staged` 的变更与前序草稿；因 `ActionHandlers.dispatch` 在副本上执行，`staged` 不含任何半成品 `interact` 或成组主活动。
        - 排空失败边界留下的 `self._actions.drain_drafts()`；调用 `group_rejection(failed_invs, refusal_from_error(empty_error), tuple(range(len(failed_invs))))` 构造完整拒绝指引（成组开始自动附加 `GROUP_REJECTION_SUFFIX` 与两条明细），为失败的边界调用（单条或主副两条）写出 `action_requested`、`action_rejected` 与 `action_result(status="rejected", error_code="CONTENT_PREREQUISITE_UNMET")` 草稿，并保留已收集的 `filter_drafts`。
        - 在 `_finish_committed_agent` 中将该人物计入正常提交（非跨人物冲突回滚），原样落盘 `outcome.day_session`（保持 `messages[-1]` 与 `pending_boundary_calls` 严格配对），将 `"rejection_feedback"` 加入 `pending_wake_reasons` 并置 `next_decision_at = staged.current_time`。
      - 下一次同刻唤醒由 `_regular_boundary_delta(context: EngineContext, agent_id: int, day_session: DaySessionState, obs: Mapping[str, Any]) -> dict[str, Any]`（恰四个入参）检测 `"rejection_feedback" in obs.get("wake_reasons", ())` 时，从 `context.store.read_agent_events("action_result", agent_id)` 查取 `occurred_at == context.state.current_time` 且 `status == "rejected"` 的最新结果记录，生成 `{"ok": False, "result": public_result(rejected_event.data, context.inputs), "boundary": _boundary_info(day_session, obs), "changes": layer_changes(day_session.last_observed_layers, obs)}` 经配对 `role: "tool"` 交付给主模型（若成组开始则 `LifeAgent._boundary_tool_messages` 向组内全部挂起调用传递 `ok: False`）。
    - `BarrierMerger.record_failed_evidence(self, agent_id: int, wakeup_id: str | None, drafts: Sequence[EventDraft]) -> None` 放宽 `wakeup_id: str | None`，并守卫 `parts = self._staged_parts.pop(wakeup_id, None) if wakeup_id is not None else None`。
    - `BarrierMerger.commit_barrier` 在 `finally` 块清空 `self._context.staged_content_filters`。
- **`interact.py` 顺播消费 `approved_queue` 与 `activity_validation.py` 核验契约**：
  - 地点内容（`app_id is None`）：保持原 `next_episode` 逻辑不变。
  - 内容 app（`app_id is not None`）：
    - 若 `not activity.autoplay_enabled`：直接返回 `activity`，自然进入 `COMPLETED` 等待收尾（单次目的与钉住推送播完一条即停）。
    - 若 `activity.autoplay_enabled`：沿 `activity.approved_queue` 顺序弹出下一条仍满足当刻前提（按 `present_location(state, activity.agent_id)` 判定停留）、未因 `repeatable: false` 耗尽且未被 `reserved_content_ids` 预留的 `content_id`，经 `_continue` 接续播放（递增 `draw_index`）并同步写回剩余 `approved_queue`；队列耗尽时直接返回 `activity` 等待收尾，绝不盲抽新内容、绝不触发额外模型调用。
  - `activity_validation.py`：`activity.data` 保持既有 `_CONTENT_FIELDS` 键集不变（保留 `draw_index`）；对非内容 app 活动（`kind != INTERACT` 或 `data["app_id"] is None`）要求 `activity.approved_queue == ()` 且 `activity.autoplay_enabled is True`；对内容 app 活动要求 `approved_queue` 中每项 `cid` 均存在于 `catalog.contents` 且满足 `activity.data["app_id"] in catalog.contents[cid].app_ids`（且 `not activity.autoplay_enabled` 时 `approved_queue == ()`），不满足即记英文错误日志并抛 `IntegrityError`。
- **`app_push.py`、`effects.py` 与 `time_advance.py` 接入及无环约束**：
  - **导入图红线**：`world/context.py` 顶层导入了 `app_push.validate_app_pushes`，因此 `app_push.py` 必须仅在 `if TYPE_CHECKING:` 块内导入 `EngineContext`（绝不在运行期导入 `context.py`，防止循环依赖）；`time_advance.py` 在模块顶层导入 `app_push._push_candidates`（无环且避免未登记局部导入）；`effects.py` 保留 `apply_scheduled_effect` 内的既有局部导入 `from worldmock.simulation_engine.scheduling.callbacks.app_push import issue_app_push`（防止 `DELAYED_IMPORTS` 过期）。
  - `_push_candidates(state, catalog, agent_id)` 内部同步调用 `reserved_content_ids(state, ContentRequest(agent_id, app_id, stay))` 排除已预留代表集，确保 `prepare_push_filters`、`recall_batches` 与 `issue_app_push` 三处候选资格完全一致，不会出现有候选应用却无召回批次的失配。
  - `issue_app_push(state, event, context)` 弹出 `staged = context.staged_content_filters.pop(f"push:{event.scheduled_id}", None)` 并返回 `(changed, data, filter_drafts)`，由 `ScheduledOutcome.filter_drafts` 携带并在 `process_scheduled_events` 中将占位 `occurred_at == 0` 覆写为 `state.current_time` 后同事务落库：
    - 若当刻无候选应用：直接返回静默不推 `{"kind": "app_push", "pushed": False, "session_id": session.session_id}`。
    - 若存在候选应用而 `staged is None`：记英文错误日志并抛 `ProtocolError(f"Missing staged content filter outcome for push {event.scheduled_id}")`（零静默回退）。
    - 若 `staged.mode == "empty"` 或 `not staged.selected_ids`：返回静默不推 `{"kind": "app_push", "pushed": False, "session_id": session.session_id}`（`wake = None`）并保留 `staged.evidence_drafts`。
    - 若 `staged.mode == "push"`：主线程执行 **Fact Guard 二次核验**，核实 `staged.app_id in candidates` 且 `staged.selected_ids[0]` 属于 `candidates[staged.app_id]` 的合法 `pushable` 未预留代表集（违规先记英文错误日志再抛 `ProtocolError`），通过后写入 `AppPush` 与 `app_push` 事件。
  - `TimeAdvanceCoordinator.advance` 在 `finally` 块清空 `self.context.staged_content_filters`。
- **`RunHost`（`src/worldmock/runtime/lifecycle/run_host.py`）与 `evidence/model.py`**：
  - `_decision_barrier` 在 `_gather_barrier` 与 `commit_barrier` 之间插入 `prepare_interact_filters` -> `_content_filter_barrier` -> `stage_content_filters`；`_advance` 在 `engine.advance` 前插入 `prepare_push_filters` -> `_content_filter_barrier` -> `stage_content_filters`。
  - `_content_filter_barrier(tasks)` 复用 `_gather_barrier`，通过 `self._registry.resolve("content_filter", task.agent_id)` 并发执行 `ContentFilterRunner().run(task, binding)`，记录传输重试运维日志并在异常时补写现场草稿。
  - `_BarrierJob.wakeup_id`、`RunHost._flush_failed_evidence`、`LifeEngine.record_failed_evidence`、`BarrierMerger.record_failed_evidence` 与 `evidence/model.py::{validate_failed_evidence,record_failed_evidence}` 全链路放宽 `wakeup_id: str | None`，支持 `app_push` 触发的 `content_filter`（`wakeup_id=None`，`occurred_at=0`）在异常退出前无损补写失败证据。
  - `RunHost._persist_committed_memories` 改读 `self._agents[agent_id].role_markdown.strip()`。
- **`runtime/framework/setup.py`、`runtime/lifecycle/runner.py` 与 `activities/assistant/assistant_activity.py`**：
  - `setup.creation_inputs` 改调 `configuration.persona.role`（`compile_persona_role` + `format_role_markdown`），移除 `persona_card` 与 `persona_text` 导入；冻结 `profile` 字典替换键为 `"persona_role": role` 与 `"role_markdown": "\n".join(format_role_markdown(role))`（彻底退役旧 `"persona_card"` 与 `"persona_card_struct"` 键）。
  - `setup.stage_profile_identity` 冻结 `content_filter_validation_max_retries`。
  - `setup.model_identity` 延迟导入 `worldmock.agents.content_filter.filter_prompt`，将 `"content_filter"` 写入 `prompt_sha256s` 与 `tool_schema_sha256s`。
  - `runner.py` 删除 `habit_responses()` 及 `_creation_options` 中的 `"persona_habit_responses"` 键（`_prepare_new_run` 与 `_prepare_resume` 保持既有 `person_inputs(persona, has_assistant=has_assistant)` 调用不变）；`world_setup.py::_run_manifest` 删除 `"persona_habit_responses"`。
  - `assistant_activity.py` 同步更新 `_environment_snapshot` 中餐窗（改用 `clock_window_hours(persona.physiology.lunch_window)` / `clock_window_hours(persona.physiology.dinner_window)` 构造 `felt.MealWindows`）与排班（`persona.sociology.work_schedule`），以及 `build_assistant_task` 填充 `persona_role=compile_persona_role(persona)`。

### 5.5 记录质量、运行查看器、录音重放与行为分析同步

- **`recording_engine/reports/quality.py`**：`schema_version` 升至 `14`；`CALL_CLASSES` 在 `"assistant_session"` 后新增 `"content_filter"`（共十类）；`_call_class` 将 `purpose == CONTENT_FILTER_PURPOSE` 归入 `"content_filter"`。
- **`tools/run_viewer/`**：
  - `models.py`：`CALL_CLASSES` 同步新增 `"content_filter"`。
  - `indexer.py`：`_CACHE_SCHEMA_VERSION = 3`，`_CONTENT_FILTER_PURPOSE = "content_filter"` 写入 `_PURPOSE_CLASS`；`_update_wakeup_on_request` 不增加主唤醒 `turn_count`，不覆盖 `sub_session_kind`。
  - `wakeup_inspector.py`：识别 `purpose == "content_filter"` 为 `("content_filter", "内容过滤重抽")`，在抽屉中归入可折叠子调用区而不混入主行动轮次。
  - `static/views.js` 与 `static/drawer.js`：补充 `content_filter: '内容过滤重抽'` 中文显示标签。
- **`scripts/recorded_response_run.py`**：将 `"content_filter"` 加入 `data_purpose` 分发集合并支持录音匹配核验。
- **`tools/analysis/behavior/workday.py`、`metrics.py`、`memory_pilot.py`**：
  - `workday.py` 改读 `persona.sociology.work_schedule` 与 `persona.sociology.home_location`，删除退场的窗口偏离字段与辅助函数。
  - `metrics.py` 与 `memory_pilot.py` 更新文档注释明确排除 `purpose == "content_filter"` 并对齐 `quality.json` v14 与清单 v11。

---

## 6. 设计文档与操作手册逐章更新计划（文档轨道）

本轨道负责同步更新现行全部设计文档、用户操作手册及入口索引，完成后须通过 `python scripts/build_design_doc.py`、`python scripts/documentation_gate.py` 与 `tests/unit/engineering/test_documentation_gate.py`（全部本地链接与既有锚点无断裂，绝不指向已删除的 `persona_card.py` 或 `persona_text.py`）：

| 序号 | 文件路径 | 必改章节与精确修改内容 |
| :---: | --- | --- |
| 1 | `docs/INDEX.md` | 更新「当前系统设计」表：`模拟引擎` 纳入按需内容过滤（`ContentFilterRunner` / `Recall-K` / `approved_queue`），`人物` 纳入统一静态 `Role`（`800` 汉字预算）与「既往事实」，`配置` 纳入 `content_filter` 路由与可选 `world_context` |
| 2 | `README.md` | 更新「目录结构」中 `agents/` 行，补充 `content_filter/` 隔离过滤子会话 |
| 3 | `docs/design/00-overview.md` | 更新「解决方案」（补充 `ContentFilterRunner` 与 `content_filter` 的 `Fact Guard` 覆盖）；「核心术语」（`app 推送` 纳入 `content_filter`，`工作安排` 指向 `[sociology.work_schedule]`，`动作` 补充 `start_side_activity(interact)` 可选 `detail` 意图）；「数据质量原则」（去卡片措辞，改为统一 `人设层` / `[[sociology.relationships]]` 的 `person`）；重写「算法与工程背书总表」`内容呈现` 行（由已删除的 `select_content`/`autoplay_content` 改为 `Recall-K` + `ContentFilterRunner` + `Reroll` + `Fact Guard` + 钉住推送直通 + 目的性单条 `autoplay_enabled=False` 与 `approved_queue` 零调用顺播）；同步更新「设计决策」`内容提供` 与「设计假设」 |
| 4 | `docs/design/01-architecture.md` | 更新「总体架构」「职责与交接」与 `LifeEngine` 同步门面方法清单（纳入 `prepare_interact_filters`、`prepare_push_filters`、`stage_content_filters`）；更新 `quality.json` 结构版本 `13` -> `14`、`WORLD_SCHEMA_VERSION = 21` -> `22`；模块图与职责表纳入 `configuration/persona/role.py`、`state/decisions/content_filter.py`、`state/interaction/content_filter_requests.py`、`agents/content_filter/` 与 `simulation_engine/activities/content/content_filter_recall.py`；更新「事件驱动的时间推进」（移除无限盲连播表述）、「核心决策」（`Fact Guard`、隔离边界与模型证据用途补充 `content_filter`）及「工程验证」（`recorded_response_run.py` 纳入 `content_filter`） |
| 5 | `docs/design/02-exchange-engine.md` | 严格遵守单源原则（保留「资源与账户」指向 `03-resource-engine.md` 的 `RULES_VERSION` 引用，不在此重复定义版本号），新增三个引擎固定常数 `CONTENT_FILTER_BATCH_SIZE = 12`、`CONTENT_FILTER_MAX_REROLLS = 3`、`CONTENT_FILTER_QUEUE_MAX_ITEMS = 5`；重写「身体共同结算」中餐窗口径（废除「两个有限数、无 0 到 24 检查、对 24 取模」旧表述，改为 `PersonaConfig` v6 `ClockWindow` `"HH:MM"` 且 `00:00 <= start < end <= 24:00`，经 `clock_window_hours` 转小时）；更新人设字段路径为 `[physiology].mass_kg`、`[physiology].{sleep_need_hours,chronotype_midsleep,lunch_window,dinner_window}`、`[psychology.drives].social_need_growth_per_hour` 与 `[psychology.drives]`（原 `tastes`） |
| 6 | `docs/design/03-resource-engine.md` | 更新 `RULES_VERSION = 12` 及拒绝口径（`直接拒绝规则版本 11 及更早的环境包`，保持 `format_version = 9` 不变）；更新「app、内容与候选呈现」中 `pushable` 定义（`pushable: true` 仅门控 `app_push` 粗召回且仍经 `content_filter` 语义过滤；`interact` 粗召回不限 `pushable`；顺播消费 `approved_queue`，地点系列保留 `next_episode`，移除盲连播 `autoplay_content` 口径） |
| 7 | `docs/design/04-simulation-engine.md` | 更新「世界与请求」（`WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`ModelIdentity` 含 `content_filter` 及 Mermaid 屏障流程图补齐 `prepare_interact_filters` / `prepare_push_filters` / `ContentFilterRunner` / `stage_content_filters`）；更新「动作、名称与并行」（`start_side_activity` 四参数含 `detail` 与校验，明确 `detail` 名称解析仅用于 `start_main_activity`，副工具候选为 `action`/`target`/`detail`/`prefer` 四键，清理无限连播理由但保留 `app_id is not None` 随时可暂停与 `ending_phrase`）；重写「出行、内容与搜索」（删除 `{activity_id}:{draw_index}` 随机键，补齐 `BarrierMerger` `ContentFilterEmptyError` 产生 `CONTENT_PREREQUISITE_UNMET`，拆分地点系列 `next_episode` 与内容 app `autoplay_enabled`/`approved_queue`，删去 `autoplay_content` / 另一部系列 / 没看过的独立内容 / `draw_index` 盲抽）；更新「唤醒、日计划与个人事务」（`rejection_feedback` 来源补齐 `ContentFilterEmptyError`、同步日计划与个人助手人设输入）；更新「原子性与恢复」（`ToolInvocation.sandbox_preview`、`layer_changes` 记忆层含 `"既往事实"`、`BarrierMerger.commit_barrier` 处理 `prepare_interact_filters`、`ContentFilterEmptyError` 原子提交、`filter_drafts` 落盘与 `finally` 清空暂存）及 `LifeEngine` 三个新增门面方法 |
| 8 | `docs/design/05-recording-engine.md` | 更新 `WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`quality.json` `schema_version = 14`（保持 `EXPORT_SCHEMA_VERSION = 13`）；更新「证据追加」与「模型证据」（补充 `purpose = "content_filter"`、不写 `prompt_cache_key`、`interact`/`app_push` 两类 `call_id`、`app_push` 允许 `wakeup_id = None`）；更新 `inspect_run.py workday` 说明（删去「与下班、到家时段」）；更新「冻结输入、检查点与分支」（`人物卡片` -> 统一静态 `Role`，`运行清单（v10）` -> `v11`）；更新 `model_usage.by_call_class`（`上述九类` -> `上述十类`，`CALL_CLASSES` 增 `content_filter`）、查看器索引缓存 v3 与抽屉展示、移除盲连播表述；更新「运行比对」（`WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`quality.json` v14、`RunConfig` v6 与 `recorded_response_run.py` 纳入 `content_filter`） |
| 9 | `docs/design/06-agent.md` | 重写「人物身份与画像」（三维本体 + 起点快照、统一静态 `Role` `800` 汉字预算、四阶段逐字节共享、Granovetter 三档亲密度、`palate_style`，明确删除旧 `persona_text.py` 数值窗口中文钟点转换段及 Mermaid/表中的「评估：下班与到家偏离」分支）；更新「提示与工具」（内容 app 时长表改为仅命中 `pinned_push_content` 时写「先放的一条<这条的余量>」、`记忆层` 可变性表/`layer_changes`/形状与上限/日内 Compaction 及其确定性算法五处同步纳入 `"既往事实"`、`环境层` 指向 `[sociology.work_schedule]`、新 `人设层`、`start_side_activity.detail`、系统层七条规则、`ModelIdentity` 纳入 `content_filter`）；更新「回合协议」（删除 `人设层的 identity.name` 改为顶层 `role["name"]`）与「宿主模型协议」（`transport_attempts` 纳入 `content_filter`，`卡片`/`卡片文本` 改为统一静态 `Role` / `format_role_markdown(role)`）；更新「零点计划」「日、月、年回顾」「个人助手子会话」输入表；新增「按需内容过滤与重抽（`ContentFilterRunner`）」小节与 Mermaid 时序/流程图 |
| 10 | `docs/design/07-evaluation.md` | 更新「行为报告」（切换至 `[sociology.work_schedule]` 与 `[sociology].home_location`，删除 `leave_work_window`/`arrive_home_window` 及窗口偏离指标，「卡片」改为「人设层」）；更新「共用的口径」唤醒回合请求（显式排除 `data.purpose == "content_filter"`）；更新 `M7 缓存` 与 `M8 费用`（并列纳入 `content_filter`）；更新 `M9 护栏` 与「分层记忆试点指标」（清单 `v11` 与质量报告 `v14`） |
| 11 | `docs/design/08-configuration.md` | 更新顶层 Mermaid 与「输入组装」（`构造全员人物卡片` -> `编译全员统一静态 Role`）；重写「人物声明」（`PersonaConfig` v6 全部字段、`constitution` 钟点禁令正则、`mon..sun` + `"HH:MM"`、`800` 汉字预算、新错误原因表，并删除退役 `LEGACY_TEMPLATE_FIELDS` 错误原因）；更新「运行配置」「模型配置与凭据」（`schema_version = 6`、Mermaid 与正文更新为「五个常驻必填阶段」/「常驻五阶段」、`ModelStage` 增 `"content_filter"`、指纹阶段集合为 `{action, search, content_filter}` / `{action, search, assistant, content_filter}`、`prompt_cache_key` 排除列表增 `content_filter`、新增 `content_filter_validation_max_retries` 与可选 `world_context`）；更新「校验与输入冻结」（`content_empty_warnings` 扫 `psychology.preferences.apps` 与 `adaptations.coping`）；更新「唯一种子与随机键」（明确删除退役 `{activity_id}:{draw_index}`，写明 `content-filter:{action_id}:{content_id}`、`content-filter:{scheduled_id}:{app_id}:{content_id}` 与 `app_push` 应用抽样键 `scheduled_id`） |
| 12 | `docs/design/09-io-formats.md` | 更新模块清单纳入 `state/interaction/content_filter_requests.py` 与 `CONTENT_FILTER_PURPOSE`（`state/model/exchange.py`）；更新 `WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`；新增 `ActivityState.{approved_queue,autoplay_enabled}` 与 `ContentFilter*` 传输对象定义；更新 `AssistantTaskSpec.persona_role`、`ModelIdentity` 纳入 `"content_filter"`、删除 `persona_habit_responses`；`StageProfileIdentity` 表新增 `content_filter_validation_max_retries: int`（`0..5`，默认 `3`）；更新「输入与模型身份」（`人物卡片`/`结构化卡片与卡片文本` 改为统一静态 `Role`、`compile_persona_role`/`format_role_markdown` 与 `[psychology.drives]`）；更新「提示层的机器形状」中 `记忆层` 由「四个必选键」改为「五个必选键」（新增 `"既往事实"`）与「人物工作区」`MEMORY.md` 身份段；更新「事件与检查点」纳入 `data.purpose = "content_filter"`（含 `app_push` 的 `wakeup_id = None`） |
| 13 | `docs/design/10-runtime.md` | 更新 `RunHost` 屏障流程图、步骤表与 `status.json` `phase` 说明（接入 `prepare_interact_filters` / `prepare_push_filters` / `stage_content_filters` 与并发 `ContentFilterRunner`）；更新 `最新 WorldState v20` -> `WorldState v22`；更新「关闭与模型注册表的寿命」（`model_identity` `v11`，`ModelRegistry.resolve` 消费方增 `ContentFilterRunner`）；更新「运行与恢复」（`人物卡片` -> 统一静态 `Role`，`600 汉字` -> `800 汉字`，`token_stats` 增 `内容过滤重抽（content_filter）`）；更新「原生模型与工具」（`tool_schema_sha256s` 增 `"content_filter"`，共享请求模型增 `CONTENT_FILTER_MODELS`）、`content_filter` `call_id`、失败证据 `wakeup_id = None` 与 `recorded_response_run.py` |
| 14 | `docs/manual/personas.md` | **严格保留既有锚点 `<a name="personas-编写-persona-toml"></a>`**；整篇改写为 `PersonaConfig` v6 完整 TOML 示例与逐栏填写指南（`[physiology]`/`[psychology]`/`[sociology]`/`[initial_state]`、`"HH:MM"`、`mon..sun`、`strong\|moderate\|weak`、`constitution` 禁钟点、`prior_facts` 仅过去式、`800` 汉字上限）；同步更新 `[physiology].mass_kg`、`psychology.drives.repeat_fatigue` 与 `CONTENT_EMPTY_WITH_MEDIA_TASTES` 触发字段（`[psychology.preferences].apps` / `[psychology.adaptations].coping`） |
| 15 | `docs/manual/runtime.md` | 保留既有锚点 `<a name="runtime-编写-config-toml"></a>`；更新 `schema_version = 6`（含旧版 `5` 拒绝）、`人物卡片` -> 统一静态 `Role`、`四个常驻阶段` -> `五个常驻阶段`；两处 `[model_routing]` TOML 示例同步补充 `content_filter`、可选 `world_context` 与 `content_filter_validation_max_retries`；更新 `seed` 说明（含 `content-filter` 粗召回键）、`start_side_activity.detail` 交互说明、`ModelIdentity` v11 及查看器抽屉 `内容过滤重抽（content_filter）` |
| 16 | `docs/manual/resources.md` | 保留既有锚点 `<a name="resources-设计环境数据集"></a>`；三处 `rules_version = 11` 全部更新为 `12`（`format_version = 9` 不变）；全部 v5 人设路径更新至 `[sociology].home_location`、`[initial_state].location`、`[sociology.work_schedule].workplace`、`[psychology.preferences].apps` 与 `CONTENT_EMPTY_WITH_MEDIA_TASTES` 新口径，修正指向 `personas.md` 的旧章节标题引用；重写「手机自动连播与 pushable 的黄金法则」与 Mermaid 图为按需过滤 + 目的性单条与 `approved_queue` 已审短队列契约 |
| 17 | `docs/manual/rules.md` | 更新内容 app 筛选、目的性单次打开与已审短队列规则，以及 `[physiology].{mass_kg,sleep_need_hours}` 字段路径 |
| 18 | `docs/manual/evaluation.md` | 更新 `quality.json` v14（含 `content_filter` 调用类）、两处 `运行清单 v10` -> `v11`、`behavior_metrics_report` 与 `memory_pilot` 排除用途列表增 `content_filter`、清理 `workday` 已退役窗口偏离表述，保持 `EXPORT_SCHEMA_VERSION = 13` |

---

## 7. 五条互斥并行轨道与完整文件变更清单

五条并行实现轨道按路径前缀严格划分、两两交集为空，可由五名实现代理同时执行而无任何文件写冲突：

```mermaid
flowchart LR
    T1["文档轨道：docs/design/** · docs/manual/** · docs/INDEX.md · README.md（18 文件）"]
    T2["配置与状态轨道：foundation/** · resource_engine/** · exchange_engine/** · configuration/** · state/**（19 文件）"]
    T3["智能体轨道：agents/**（10 文件）"]
    T4["仿真与运行时轨道：simulation_engine/** · runtime/** · recording_engine/** · tools/** · scripts/**（45 文件）"]
    T5["测试与门禁轨道：tests/**（87 文件）"]
```

### 7.1 轨道路径互斥证明表

| 序号 | 轨道名称 | 独占路径前缀 | 计划变更文件数 | 与其余四轨道交集 |
| :---: | --- | --- | :---: | :---: |
| 1 | 文档轨道 | `docs/design/**`、`docs/manual/**`、`docs/INDEX.md`、`README.md` | `18` | 空集 |
| 2 | 配置与状态轨道 | `src/worldmock/foundation/**`、`src/worldmock/resource_engine/**`、`src/worldmock/exchange_engine/**`、`src/worldmock/configuration/**`、`src/worldmock/state/**` | `19` | 空集 |
| 3 | 智能体轨道 | `src/worldmock/agents/**` | `10` | 空集 |
| 4 | 仿真与运行时轨道 | `src/worldmock/simulation_engine/**`、`src/worldmock/runtime/**`、`src/worldmock/recording_engine/**`、`tools/**`、`scripts/**` | `45` | 空集 |
| 5 | 测试与门禁轨道 | `tests/**` | `87` | 空集 |

### 7.2 逐文件变更清单

#### 文档轨道（`18` 文件）

| 序号 | 文件路径 | 操作 | 核心职责 |
| :---: | --- | :---: | --- |
| 1 | `docs/INDEX.md` | 修改 | 更新 `模拟引擎`、`人物`、`配置` 模块导览摘要 |
| 2 | `README.md` | 修改 | 目录树 `agents/` 补充 `content_filter/` |
| 3 | `docs/design/00-overview.md` | 修改 | 同步三维本体、统一 `Role` 与按需过滤概述、术语及算法背书表 |
| 4 | `docs/design/01-architecture.md` | 修改 | 更新模块依赖图、新增模块表、`LifeEngine` 门面方法与 v14/v22 版本 |
| 5 | `docs/design/02-exchange-engine.md` | 修改 | 保留单源 `RULES_VERSION` 引用，补充 `CONTENT_FILTER_*` 常数、餐窗 `"HH:MM"` 与新字段路径 |
| 6 | `docs/design/03-resource-engine.md` | 修改 | `rules_version = 12`（拒 `11` 及更早）、`format_version = 9` 不变、重写 `pushable` 口径 |
| 7 | `docs/design/04-simulation-engine.md` | 修改 | `start_side_activity.detail`、Recall-K 过滤与顺播、推送、空结果原子提交、门面方法 |
| 8 | `docs/design/05-recording-engine.md` | 修改 | 清单 v11、世界 v22、质量 v14、`CALL_CLASSES` 十类含 `content_filter`、查看器 v3 与 `workday` 口径 |
| 9 | `docs/design/06-agent.md` | 修改 | 统一静态 `Role`、`记忆层.既往事实`、`opening_duration`、系统层更新、新增 `ContentFilterRunner` 节 |
| 10 | `docs/design/07-evaluation.md` | 修改 | 清理退休窗口偏离、排除 `content_filter`、同步 M7/M8/M9 与清单 v11/质量 v14 |
| 11 | `docs/design/08-configuration.md` | 修改 | `PersonaConfig` v6、`RunConfig` v6、`constitution` 守卫、常驻五阶段、告警与新随机键 |
| 12 | `docs/design/09-io-formats.md` | 修改 | `WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、新状态与传输对象、五键记忆层 |
| 13 | `docs/design/10-runtime.md` | 修改 | `RunHost` 屏障接线、`ContentFilterRunner` 并发调度、世界 v22 与失败补写 |
| 14 | `docs/manual/personas.md` | 修改 | 保留锚点，重写 `PersonaConfig` v6 示例与填写手册 |
| 15 | `docs/manual/runtime.md` | 修改 | 保留锚点，更新 `config.toml` v6 示例、`start_side_activity.detail` 与抽屉说明 |
| 16 | `docs/manual/resources.md` | 修改 | 保留锚点，三处 `rules_version = 12`、v6 路径与按需过滤/顺播说明 |
| 17 | `docs/manual/rules.md` | 修改 | 内容 app 筛选顺播与 `[physiology]` 规则说明 |
| 18 | `docs/manual/evaluation.md` | 修改 | `quality.json` v14、清单 v11、排除 `content_filter` 与 `workday` 使用说明 |

#### 配置与状态轨道（`19` 文件）

| 序号 | 文件路径 | 操作 | 核心职责 |
| :---: | --- | :---: | --- |
| 1 | `src/worldmock/foundation/time/calendar.py` | 修改 | 新增单源 `ISO_WEEKDAYS`、`clock_minutes`（含英文错误日志）与 `clock_window_hours` |
| 2 | `src/worldmock/resource_engine/catalog/models.py` | 修改 | 删除重复字面量 `WEEKDAYS`，改为 `from worldmock.foundation.time.calendar import ISO_WEEKDAYS as WEEKDAYS` |
| 3 | `src/worldmock/exchange_engine/definitions/constants.py` | 修改 | `RULES_VERSION = 12`，新增 `CONTENT_FILTER_BATCH_SIZE = 12`、`CONTENT_FILTER_MAX_REROLLS = 3`、`CONTENT_FILTER_QUEUE_MAX_ITEMS = 5` |
| 4 | `src/worldmock/configuration/inputs/models.py` | 修改 | 定义 `ClockWindow`、`PersonaConfig` v6 全套模型与 `constitution` 正则守卫、`RunConfig` v6 与 `content_filter` 路由/预算/`world_context`（全部自定义校验走 `_invalid`）；删除全部 v5 过时模型与字段 |
| 5 | `src/worldmock/configuration/inputs/environment.py` | 修改 | 切换 `require_persona_role_within_budget` 与同源 `RenderBudgetExceededError`、更新 `_persona_reason`（`initial_state.energy_kcal`）与地点解析路径、删除 `LEGACY_TEMPLATE_FIELDS` 分支 |
| 6 | `src/worldmock/configuration/inputs/warnings.py` | 修改 | `content_empty_warnings` 改扫 `psychology.preferences.apps` 与 `psychology.adaptations.coping` |
| 7 | `src/worldmock/configuration/model/model_registry.py` | 修改 | `ModelStage` 新增 `"content_filter"` |
| 8 | `src/worldmock/configuration/persona/role.py` | 新增 | 唯一拥有 `PERSONA_ROLE_HANZI_BUDGET = 800`、`RenderBudgetExceededError`、`count_hanzi`、`REPEAT_FATIGUE_TEXTS`、`FAMILIAR_ATTACHMENT_TEXTS`、`CLOSENESS_TEXTS`、`compile_persona_role`、`role_hanzi_count`、`require_persona_role_within_budget`、`format_role_markdown`、`known_persons_from_role` |
| 9 | `src/worldmock/configuration/persona/work_schedule.py` | 修改 | `shift_on`、`shift_span`、`break_spans`、`day_arrangement`、`_exception_note` 全面切换 `ISO_WEEKDAYS[day.weekday()]` 与 `shift.{start_minutes,end_minutes,break_ranges}` |
| 10 | `src/worldmock/configuration/persona/persona_card.py` | 删除 | 直接删除退役模块 |
| 11 | `src/worldmock/configuration/persona/persona_text.py` | 删除 | 直接删除退役模块 |
| 12 | `src/worldmock/state/identity.py` | 修改 | `RUN_MANIFEST_SCHEMA_VERSION = 11`；`StageProfileIdentity` 加 `content_filter_validation_max_retries`；`ModelIdentity` 校验必含 `"content_filter"` 指纹 |
| 13 | `src/worldmock/state/world/world.py` | 修改 | `WORLD_SCHEMA_VERSION = 22` |
| 14 | `src/worldmock/state/world/activity.py` | 修改 | `ActivityState` 新增 `approved_queue: tuple[str, ...] = ()` 与 `autoplay_enabled: bool = True` 及带英文错误日志的队列与启停校验 |
| 15 | `src/worldmock/state/decisions/barrier.py` | 修改 | `AssistantTaskSpec.persona_summary: str` 替换为 `persona_role: dict[str, Any]` |
| 16 | `src/worldmock/state/decisions/content_filter.py` | 新增 | 纯 `FOUNDATION` 定义全强类型 `ContentFilterCandidate`、`ContentFilterTaskSpec`、`ContentFilterOutcome` |
| 17 | `src/worldmock/state/interaction/requests.py` | 修改 | `StartSideActivityRequest` 新增必填可空 `detail` 字段与经 `_cross_errors` 上报的 `purchase`/`interact` 校验 |
| 18 | `src/worldmock/state/interaction/content_filter_requests.py` | 新增 | 纯 `FOUNDATION` 定义 `CONTENT_FILTER_TOOL`、`SubmitContentFilterRequest(ToolRequestModel)`（含中文用途字段描述与英文错误日志校验）、`CONTENT_FILTER_MODELS` |
| 19 | `src/worldmock/state/model/exchange.py` | 修改 | 新增 `CONTENT_FILTER_PURPOSE = "content_filter"` |

#### 智能体轨道（`10` 文件）

| 序号 | 文件路径 | 操作 | 核心职责 |
| :---: | --- | :---: | --- |
| 1 | `src/worldmock/agents/life_agent.py` | 修改 | `PersonInputs` 改持 `persona_role` 与 `role_markdown`，保持 `person_inputs(persona, *, has_assistant=False)` 两参签名并内部调用 `role.py`；更新 `_init_context()`、`_subject_feedback()` 及 `_boundary_tool_messages()`（成组拒绝时全员传递 `ok: False`） |
| 2 | `src/worldmock/agents/prompt/narration.py` | 修改 | 删除退役 `PERSONA_CARD_HANZI_BUDGET = 600`；改为从 `worldmock.configuration.persona.role` 导入并复导出唯一 `RenderBudgetExceededError` 与 `count_hanzi`（保留 `FORBIDDEN_OBSERVATION_KEYS` 等黑名单与序列化） |
| 3 | `src/worldmock/agents/prompt/life_persona.py` | 修改 | `persona_layer(role)` 深拷贝返回 `Role`；保持 `known_persons(role, relationship_names) -> frozenset[str]` 复用 `known_persons_from_role`；删除旧卡片辅助函数 |
| 4 | `src/worldmock/agents/prompt/life_prompt.py` | 修改 | 按「`记忆层` `"既往事实"`、Compaction 保留与系统层定稿文本」小节逐字更新 `LIFE_SYSTEM_LAYER["rules"]` 中七条规则（`0, 1, 2, 6, 8, 18, 22`） |
| 5 | `src/worldmock/agents/prompt/prompt_schemas.py` | 修改 | 从 `role.py` 导入枚举常量，更新 `PERSONA_LAYER_SCHEMA` 为统一 `Role` 封闭结构（`constitution` 与 `mobility` 为必填 `_NULLABLE_TEXT`）；`MEMORY_LAYER_SCHEMA` 增加必填 `"既往事实"` |
| 6 | `src/worldmock/agents/prompt/prompt_capacity.py` | 修改 | `_rebuild_user_layers` 在 Compaction 重建时原位保留 `"既往事实"` |
| 7 | `src/worldmock/agents/assistant/assistant_prompt.py` | 修改 | `assistant_user_message` 将 `"persona"` 改为 `copy.deepcopy(task.persona_role)` |
| 8 | `src/worldmock/agents/content_filter/__init__.py` | 新增 | 导出 `CONTENT_FILTER_SYSTEM_PROMPT`、`content_filter_prompt_sha256`、`content_filter_tool_schema_sha256`、`ContentFilterRunner` |
| 9 | `src/worldmock/agents/content_filter/filter_prompt.py` | 新增 | 系统提示词、`CONTENT_FILTER_TOOL_DESCRIPTION`、工具定义、双指纹函数与单批用户载荷构造 |
| 10 | `src/worldmock/agents/content_filter/filter_session.py` | 新增 | `ContentFilterRunner`（`async def run`，Reroll 批次循环、协议校验与 Fact Guard 闭集核验、`occurred_at = 0` 占位草稿、英文错误日志与失败证据透传） |

#### 仿真与运行时轨道（`45` 文件）

| 序号 | 文件路径 | 操作 | 核心职责 |
| :---: | --- | :---: | --- |
| 1 | `src/worldmock/simulation_engine/engine.py` | 修改 | 新增 `prepare_interact_filters`、`prepare_push_filters`、`stage_content_filters` 三个同步委托方法；放宽 `record_failed_evidence` 的 `wakeup_id: str \| None` |
| 2 | `src/worldmock/simulation_engine/world/context.py` | 修改 | 新增瞬态 `staged_content_filters: dict[str, ContentFilterOutcome]` |
| 3 | `src/worldmock/simulation_engine/world/world_setup.py` | 修改 | 改读 `persona.initial_state.balance_fen`；移除 `_run_manifest` 中的 `persona_habit_responses` |
| 4 | `src/worldmock/simulation_engine/world/world_updates.py` | 修改 | `meal_windows_by_agent` 改用 `clock_window_hours(persona.physiology.{lunch_window,dinner_window})` |
| 5 | `src/worldmock/simulation_engine/body/body.py` | 修改 | `initial_body` 改读 `persona.physiology`、`persona.initial_state` 与 `persona.psychology.drives` |
| 6 | `src/worldmock/simulation_engine/body/body_config.py` | 修改 | 改读 `persona.physiology.mass_kg` |
| 7 | `src/worldmock/simulation_engine/body/palate.py` | 修改 | `settle_portion` 接受 `PsychologyDrivesConfig`（读取 `repeat_fatigue` / `familiar_attachment`） |
| 8 | `src/worldmock/simulation_engine/commerce/fulfillment/receipt.py` | 修改 | 传 `persona.psychology.drives` 给 `settle_portion` |
| 9 | `src/worldmock/simulation_engine/observation/memory/layout.py` | 修改 | `assemble_layer(earliest, prior_facts, recent, today)` 在 `"可查"` 后写入 `"既往事实"` |
| 10 | `src/worldmock/simulation_engine/observation/memory/categories.py` | 修改 | 改读 `persona.sociology.work_schedule` |
| 11 | `src/worldmock/simulation_engine/observation/layers/memory_layer.py` | 修改 | `memory_view` 与 `_today`（保持五入参）经 `context.persona` 读取 `initial_state.prior_facts` 与 `sociology.work_schedule` |
| 12 | `src/worldmock/simulation_engine/observation/layers/environment_layer.py` | 修改 | 改读 `persona.sociology.work_schedule` |
| 13 | `src/worldmock/simulation_engine/observation/layers/observe.py` | 修改 | `_memory_changes` 覆盖 `"既往事实"`；`_body` 改用 `clock_window_hours(persona.physiology.{lunch_window,dinner_window})` |
| 14 | `src/worldmock/simulation_engine/observation/targets/tool_layer.py` | 修改 | 复用更新后的 `opening_duration`（仅钉住推送写已知首条余量） |
| 15 | `src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py` | 修改 | 输出 `"人设层": compile_persona_role(persona)`、`"既往事实"`、可选 `"当前阶段目标"`，改读 `persona.sociology.work_schedule` |
| 16 | `src/worldmock/simulation_engine/scheduling/plans/day_planning.py` | 修改 | 更新 `_PLAN_KEY_ORDER`（`"人设层"`、`"既往事实"`、`"当前阶段目标"` 置前）与模板首句措辞 |
| 17 | `src/worldmock/simulation_engine/scheduling/clock/duty_edges.py` | 修改 | 改读 `persona.sociology.work_schedule` |
| 18 | `src/worldmock/simulation_engine/scheduling/clock/effects.py` | 修改 | `ScheduledOutcome` 携带 `filter_drafts`；保留 `apply_scheduled_effect` 既有局部导入并传 `context` 给 `issue_app_push`；`process_scheduled_events` 覆写 `occurred_at` 为 `state.current_time` 并合并过滤证据草稿 |
| 19 | `src/worldmock/simulation_engine/scheduling/clock/time_advance.py` | 修改 | 顶层导入 `app_push._push_candidates`，新增 `prepare_push_filters(target)` 并在 `advance` 的 `finally` 中清理 `staged_content_filters` |
| 20 | `src/worldmock/simulation_engine/scheduling/callbacks/app_push.py` | 修改 | 仅在 `TYPE_CHECKING` 下导入 `EngineContext`；`_push_candidates` 排除 `reserved_content_ids`；`issue_app_push` 消费 `staged_content_filters`、执行 Fact Guard（含英文错误日志与 `ProtocolError`）、处理空结果静默不推且无静默回退 |
| 21 | `src/worldmock/simulation_engine/evidence/memory_digest.py` | 修改 | `_day_inputs` 改用 `"人设层": compile_persona_role(scope.layer.persona)`（月/年保持零人设） |
| 22 | `src/worldmock/simulation_engine/evidence/model.py` | 修改 | `validate_failed_evidence` 与 `record_failed_evidence` 支持 `wakeup_id: str \| None` |
| 23 | `src/worldmock/simulation_engine/activities/lifecycle/activity_validation.py` | 修改 | 保持 `_CONTENT_FIELDS` 不变，核验内容 app `approved_queue` 目录绑定及非内容 app 恒为空队列且 `autoplay_enabled is True` |
| 24 | `src/worldmock/simulation_engine/activities/assistant/assistant_activity.py` | 修改 | `build_assistant_task` 填充 `persona_role=compile_persona_role(persona)`；`_environment_snapshot` 改用 `clock_window_hours(persona.physiology.{lunch_window,dinner_window})` 与 `persona.sociology.work_schedule` |
| 25 | `src/worldmock/simulation_engine/activities/content/content_select.py` | 修改 | 删除盲抽/盲连播与孤立私有函数（含 `_exclude_reserved`、`_unit_round`、`_last_consumed`），公开 `reserved_content_ids`，收紧 `opening_duration` |
| 26 | `src/worldmock/simulation_engine/activities/content/content_filter_recall.py` | 新增 | 实现 `RecallQuery`、词面提升、`recall_batches`、`build_persona_brief` 与 `build_recent_memory`（`<= 1200` 字符） |
| 27 | `src/worldmock/simulation_engine/activities/content/interact.py` | 修改 | 读 `pending.sandbox_preview`；接入 `staged_content_filters`、Fact Guard、`ContentFilterEmptyError`、`approved_queue`/`autoplay_enabled` 零调用顺播、改传 `persona.psychology.drives` |
| 28 | `src/worldmock/simulation_engine/actions/start_group.py` | 修改 | `ToolInvocation` 新增 `sandbox_preview: bool = False`；`StartGroups.dispatch` 透传 `ContentFilterEmptyError` 不包装为 `PreconditionError`；改读 `persona.physiology.{chronotype_midsleep,sleep_need_hours}` |
| 29 | `src/worldmock/simulation_engine/actions/name_resolution.py` | 修改 | `start_items` 传入 `request.detail`；`call_candidate` 按 `item.tool == SIDE_TOOL and option.action == "interact"` 守卫输出 `detail` |
| 30 | `src/worldmock/simulation_engine/actions/dispatcher.py` | 修改 | 核对开始组派发保持原签名（通过 `ToolInvocation.sandbox_preview` 自动透传） |
| 31 | `src/worldmock/simulation_engine/decisions/sandbox.py` | 修改 | 沙盒构造 `ToolInvocation(..., sandbox_preview=True)` 仅做准入校验，不增加函数入参 |
| 32 | `src/worldmock/simulation_engine/decisions/merger.py` | 修改 | 新增 `prepare_interact_filters` 与 `stage_content_filters`；重放覆写 `filter_drafts` `occurred_at`；捕获 `ContentFilterEmptyError` 保留前序控制动作与 `day_session`；升级 `_regular_boundary_delta(context, agent_id, day_session, obs)` 交付拒绝；放宽 `record_failed_evidence` 的 `wakeup_id: str \| None`；`commit_barrier` 结束清空暂存 |
| 33 | `src/worldmock/runtime/framework/setup.py` | 修改 | `creation_inputs` 切换至 `role.py` 并输出 `"persona_role"`/`"role_markdown"`；`stage_profile_identity` 与 `model_identity` 冻结 `content_filter` 参数与双指纹 |
| 34 | `src/worldmock/runtime/lifecycle/runner.py` | 修改 | 删除 `habit_responses()` 与 `persona_habit_responses` 选项（保留既有 `person_inputs(persona, has_assistant=...)` 调用） |
| 35 | `src/worldmock/runtime/lifecycle/run_host.py` | 修改 | 在 `_decision_barrier` 与 `_advance` 接入 `_content_filter_barrier` 并发调度与暂存；放宽 `_BarrierJob.wakeup_id` 与 `_flush_failed_evidence` 为 `str \| None`；`MemoryStep.identity` 改用 `role_markdown` |
| 36 | `src/worldmock/recording_engine/reports/quality.py` | 修改 | `schema_version = 14`，`CALL_CLASSES` 与 `_call_class` 增加 `"content_filter"` |
| 37 | `tools/analysis/behavior/workday.py` | 修改 | 切换 `persona.sociology.{work_schedule,home_location}`，删除退休窗口偏离列与辅助函数 |
| 38 | `tools/analysis/behavior/metrics.py` | 修改 | 注释同步列明排除 `content_filter` 用途请求 |
| 39 | `tools/analysis/memory_pilot.py` | 修改 | 同步注释与版本口径（清单 v11、质量 v14、排除 `content_filter`） |
| 40 | `tools/run_viewer/models.py` | 修改 | `CALL_CLASSES` 新增 `"content_filter"` |
| 41 | `tools/run_viewer/indexer.py` | 修改 | `_CACHE_SCHEMA_VERSION = 3`、新增 `_CONTENT_FILTER_PURPOSE` 索引映射 |
| 42 | `tools/run_viewer/wakeup_inspector.py` | 修改 | 识别并折叠展示 `"content_filter"`（「内容过滤重抽」）子调用 |
| 43 | `tools/run_viewer/static/drawer.js` | 修改 | 抽屉子调用标题映射 `'content_filter'` 为 `'内容过滤重抽'` |
| 44 | `tools/run_viewer/static/views.js` | 修改 | 用量图例映射 `content_filter: '内容过滤重抽'` |
| 45 | `scripts/recorded_response_run.py` | 修改 | 将 `"content_filter"` 纳入录音应答匹配分发 |

#### 测试与门禁轨道（`87` 文件，全部位于 `tests/**`）

| 序号 | 文件分组与路径 | 操作 | 核心职责 |
| :---: | --- | :---: | --- |
| 1 | `tests/fixtures/dataset-environment/{personas/persona_1.toml,config.toml,catalog/manifest.json}`（`3` 文件） | 修改 | 升级为 `PersonaConfig` v6、`RunConfig` v6（配置 `content_filter` 路由）及 `rules_version = 12`（重算 `catalog_content_sha256`） |
| 2 | `tests/fixtures/multi-agent-environment/{personas/persona_1.toml,personas/persona_2.toml,config.toml,catalog/manifest.json}`（`4` 文件） | 修改 | 升级双人人设 v6、配置 v6 与目录清单 `rules_version = 12`（重算摘要） |
| 3 | `tests/fixtures/{dayrun-activity-baseline.json,dayrun-callback-baseline.json,viewer-context.json}`（`3` 文件） | 修改 | 按新系统层、新 `人设层`、`记忆层.既往事实`、`StartSideActivityRequest.detail` 与版本基线确定性刷新 |
| 4 | `tests/{engine_fixture.py,life/persona_inputs.py,life/request_fixtures.py,life/conftest.py,life/environment_runtime.py,profile/conftest.py,integration/host_run_fixtures.py,integration/runtime/current_contract_fixtures.py,unit/evaluation/memory_pilot_fixtures.py}`（`9` 文件） | 修改 | 升级共享夹具与辅助（含 `environment_runtime.py` `act`/`act_group`、`stage_default_content_filters`、`StubContentFilterClient`、`detail` 参数、`"人设层"` 识别与 `"既往事实"`/`"content_filter"` 对齐） |
| 5 | `tests/unit/engineering/{test_import_graph.py,test_engine_facade_boundary.py,test_single_source.py,test_dayrun_baseline.py,test_layering_acceptance.py,test_freeze_rrs_baseline.py,test_compare_runs.py}`（`7` 文件） | 修改 | 更新 `DELAYED_IMPORTS`、`_SYNC_FACADE_METHODS`、`OWNERS`、清单 v11/质量 v14、`rules_version = 12` 与清理 `persona_habit_responses` |
| 6 | `tests/dataset_acceptance.py`（`1` 文件） | 修改 | 移除已退役 `11` 项变异、改写 `15` 项目标迁移变异，并新增覆盖 v6 人设、按需过滤与空结果拒绝的源码变异项 |
| 7 | `tests/unit/` 受影响存量单测（`35` 文件：`test_environment_inputs.py`、`test_environment_engine_admission.py`、`test_input_warnings.py`、`profile/{test_models,test_textgen}.py`、`exchange/test_constants.py`、`catalog/{test_manifest_version,test_multi_city_and_edge_admission}.py`、`life/{test_narration,test_memory_layer_schema,test_memory_layout,test_environment_content,test_autoplay_order,test_content_and_commerce_boundaries,test_work_schedule_boundaries,test_memory_digest_output}.py`、`start_interfaces/{test_persona_and_memory_schemas,test_system_layer_text,test_name_resolution}.py`、`agent_protocol/{test_activity_schema,test_assistant_prompt,test_prompt_capacity_memory,test_presentation_habits,test_tool_description_references}.py`、`agents/{test_life_agent_shape,test_day_session_and_compaction,test_assistant_session}.py`、`runtime/{test_run_host_order,test_decision_round_types}.py`、`footprints/test_quality.py`、`evaluation/test_memory_pilot.py`、`viewer/{test_wakeup_and_context_audit,test_desktop_and_workspace,test_indexer_and_queries,test_wording_and_continuous_use}.py`） | 修改 | 适配 v6 字段、统一 `Role`、`"既往事实"`、`detail`、新系统层摘要、`content_filter` 暂存、清单 v11/质量 v14 与查看器 v3 |
| 8 | `tests/integration/` 与 `tests/system/` 受影响存量测试（`20` 文件：`integration/environment/test_input_negative_contract.py`、`integration/evaluation/test_workload_metrics.py`、`integration/footprints/{test_acs_export,test_assistant_export}.py`、`integration/life/{test_autoplay,test_memory_digest_runtime,test_persona_situation_and_online_goods,test_series_prerequisites_and_repeatable}.py`、`integration/runtime/{test_existing_relationship_subject,test_input_warnings,test_persona_layer_card_only,test_persona_profile,test_run_host}.py`、`integration/start_interfaces/test_sleep_request.py`、`system/environment/test_validation.py`、`system/lifecycle/{test_complete_day_baseline,test_run_manifest,test_multi_agent_assistant_lifecycle,test_multi_agent_search_lifecycle}.py`、`system/viewer/test_viewer_real_runs.py`） | 修改 | 适配 v6 契约、移除旧 `persona_habit_responses` / 窗口偏离断言、接入模拟 `content_filter` 应答、清单 v11 与质量报告 v14 |
| 9 | `tests/unit/profile/test_persona_role_v6.py` | 新增 | 覆盖 `PersonaConfig` v6 边界校验、`clock_minutes`/`clock_window_hours` 正反例、`constitution` 钟点正则正反例、`800` 汉字预算拒绝、`WorkSchedule` `mon..sun`+`"HH:MM"`、`format_role_markdown`、`known_persons_from_role`（覆盖全部新增公开接口与错误分支） |
| 10 | `tests/unit/agents/test_content_filter_session.py` | 新增 | 覆盖 `SubmitContentFilterRequest` 严格 Schema（无顶层 `description`、中文用途描述与全部错误分支）、Recall-K 互不相交切批与词面提升、`build_persona_brief`/`build_recent_memory`、`ContentFilterRunner` Reroll（至多 `4` 批）、Fact Guard 越界 ID 重试、通道模式不匹配拒绝、`occurred_at = 0` 草稿与耗尽抛 `ProtocolError` |
| 11 | `tests/integration/runtime/test_role_four_stage_identity.py` | 新增 | 覆盖 `action`、`plan_day`、`digest(day)`、`assistant` 四阶段逐字节相同 `Role` 断言、`search` 与 `digest(month/year)` 零人设隔离、`记忆层.既往事实` 与 Compaction 保真 |
| 12 | `tests/integration/runtime/test_content_filter_barrier.py` | 新增 | 覆盖 `RunHost` 双向屏障过滤、`stage_content_filters` 非法/重复拒绝、目的性 `detail` 单条停下、休闲浏览 `approved_queue` 零调用顺播、钉住推送直通、`app_push` 空结果静默不推及失败证据（`wakeup_id=None`）无损补写、`interact` 空结果（单条与成组开始）保留前序控制动作与 `day_session` 并经 `role: "tool"` 交付 `ok: False` 拒绝、缺暂存与 Fact Guard 失配 fail-closed 及 `quality.json` v14 `"content_filter"` 计费统计 |
| 13 | `tests/system/lifecycle/test_uid25_six_defects_regression.py` | 新增 | 完整确定性 `uid_25` v6 端到端回归测试，无遗漏覆盖 `PROPOSAL.md`「`uid_25` 实证缺陷汇总」与「`uid_25` 六类故障在新机制下的闭环表现」全部六类故障场景 |

> 注：除上表显式列举的 `87` 个测试文件外，若 `tests/**` 下其余存量测试因依赖共享夹具、版本常量或 `StartSideActivityRequest` 参数变更而受牵连，均由测试与门禁轨道在其独占路径 `tests/**` 内一并同步修复至 `python -m pytest tests` 零跳过全绿。

---

## 8. 工程门禁精确注册表、源码变异、测试辅助与 `uid_25` 回归矩阵

### 8.1 工程门禁精确变更清单

| 序号 | 守卫文件 | 精确增删条目 |
| :---: | --- | --- |
| 1 | `tests/unit/engineering/test_import_graph.py` | `DELAYED_IMPORTS` 删除 `('worldmock.runtime.framework.setup', 'creation_inputs', 'worldmock.configuration.persona.persona_card')` 与 `('worldmock.runtime.framework.setup', 'creation_inputs', 'worldmock.configuration.persona.persona_text')`；新增 `('worldmock.runtime.framework.setup', 'creation_inputs', 'worldmock.configuration.persona.role')` 与 `('worldmock.runtime.framework.setup', 'model_identity', 'worldmock.agents.content_filter.filter_prompt')`；保留 `effects.py::apply_scheduled_effect -> app_push` 既有登记项（`runner.py` 沿用两参 `person_inputs`，无需新增登记；`app_push.py` 仅在 `TYPE_CHECKING` 导入 `EngineContext`、`time_advance.py` 顶层导入 `app_push._push_candidates`） |
| 2 | `tests/unit/engineering/test_engine_facade_boundary.py` | `_SYNC_FACADE_METHODS` 新增 `"prepare_interact_filters": ["self", "outcomes"]`、`"prepare_push_filters": ["self", "target"]`、`"stage_content_filters": ["self", "outcomes"]` |
| 3 | `tests/unit/engineering/test_single_source.py` | `OWNERS` 删除 `persona_card.py`、`persona_text.py` 两条键，删除 `models.py` 下退役旧模型（`LEGACY_TEMPLATE_FIELDS`/`HourWindow`/`Identity`/`HabitDeclaration`/`Tastes`），删除 `content_select.py` 下退役 `'autoplay_content'`；新增/更新登记：`foundation/time/calendar.py` 增 `'ISO_WEEKDAYS'`/`'clock_minutes'`/`'clock_window_hours'`、`constants.py` 增三个 `CONTENT_FILTER_*` 常数、`models.py` 增 `ClockWindow` 及 v6 子模型、`configuration/persona/role.py` 登记全部公开常数/类/函数、`state/model/exchange.py` 增 `'CONTENT_FILTER_PURPOSE'`、`state/interaction/content_filter_requests.py` 登记 `CONTENT_FILTER_TOOL`/`SubmitContentFilterRequest`/`CONTENT_FILTER_MODELS`、`state/decisions/content_filter.py` 登记三个 `ContentFilter*` 模型、`content_select.py` 增 `'reserved_content_ids'`、`content_filter_recall.py` 登记 `RecallQuery`/`recall_batches`/`build_persona_brief`/`build_recent_memory`；`test_wrong_shared_rule_owner_fails` 参数化用例将 `persona_card` 替换为 `def compile_persona_role(persona):\n return {}\n` |
| 4 | `tests/unit/engineering/test_layering_acceptance.py` | 校验 `LifeEngine` 保持原六个实例属性与原两个私有方法，公开方法集合扩展纳入 `prepare_interact_filters`、`prepare_push_filters`、`stage_content_filters` |
| 5 | `tests/unit/engineering/test_freeze_rrs_baseline.py` | `_candidate()` 中 `environment_identity["rules_version"]` 由 `11` 改为 `12`；`test_invalid_current_candidate_is_rejected_before_publication` 的 `old_rules` 分支由 `10` 改为 `11` |
| 6 | `tests/unit/engineering/test_dayrun_baseline.py` | `_case`、`test_behaviour_signature_detects_fingerprint_and_business_changes` 与 `test_behaviour_signature_keeps_every_other_manifest_field` 的 `model_identity.{prompt_sha256s,tool_schema_sha256s}` 补充 `"content_filter"` 键；`manifest["schema_version"]` 改为 `11`、`quality["schema_version"]` 改为 `14` |
| 7 | `tests/unit/agent_protocol/test_tool_description_references.py` | 保持 `_PARAMETER_MODELS` 仅面向主循环原生工具（不混入子会话工具），验证既有 `_FIELD_WORDS[SIDE_TOOL]` 对冻结的 `StartSideActivityRequest.detail` 说明文逐字通过零改；子会话工具 `submit_content_filter` / `SubmitContentFilterRequest` 的严格 Schema 与纯中文用途说明另由 `tests/unit/agents/test_content_filter_session.py` 独立断言 |
| 8 | `tests/unit/engineering/test_style_gate.py` | 自动覆盖全部新增与修改的生产文件（`<= 120` 字符/行、`<= 50` 行/函数、`<= 5` 入参/函数、`<= 2000` 行/文件、全函数中文 docstring） |

### 8.2 源码变异精确清单（`tests/dataset_acceptance.py`）

#### 退役删除的 `11` 项旧变异（目标符号已彻底删除）

| 序号 | 变异名称 | 原目标位置 | 退役原因 |
| :---: | --- | --- | --- |
| 1 | `card_window_rounded_to_half_hour` | `persona_card::_window` | `persona_card.py` 已删除 |
| 2 | `clock_text_without_day_wrap` | `persona_text::hour_text` | `persona_text.py` 已删除 |
| 3 | `evaluation_window_read_off_the_clock` | `workday::_occurrence_seconds` | 窗口偏离评估已删除 |
| 4 | `evaluation_window_only_on_the_event_day` | `workday::_window_minutes` | 窗口偏离评估已删除 |
| 5 | `standalone_item_ends_the_use` | `content_select::autoplay_content` | 盲连播 `autoplay_content` 已删除 |
| 6 | `autoplay_draws_unpushable_content` | `content_select::autoplay_content` | 盲连播 `autoplay_content` 已删除 |
| 7 | `last_episode_ends_the_use` | `content_select::autoplay_content` | 盲连播 `autoplay_content` 已删除 |
| 8 | `reserved_item_autoplays_when_nothing_else_is_left` | `content_select::autoplay_content` | 盲连播 `autoplay_content` 已删除 |
| 9 | `autoplay_draw_keyed_like_the_opening` | `interact::InteractivityRuntime._autoplay` | 盲抽 `{activity_id}:{index}` 随机流已删除 |
| 10 | `replay_inside_a_use` | `content_select::autoplay_content` | 盲连播 `autoplay_content` 已删除 |
| 11 | `midnight_plan_drops_persona_habits` | `day_plan_inputs::_persona` | 旧 `habits` 与 `"日常习惯"` 键已删除 |

#### 目标迁移的 `15` 项既有变异

| 序号 | 变异名称 | 新 `module::symbol` | 新 `original` -> `replacement` | 击杀测试节点 |
| :---: | --- | --- | --- | --- |
| 1 | `missing_card_field_gets_a_default` | `worldmock.configuration.inputs.models::AdaptationsConfig` | `coping: NonBlankText` -> `coping: NonBlankText = "unknown"` | `tests/unit/test_environment_inputs.py::test_each_required_persona_field_is_rejected_when_missing_and_named` |
| 2 | `window_order_unchecked` | `worldmock.configuration.inputs.models::_clock_window` | `start >= end` -> `False` | `tests/unit/test_environment_inputs.py::test_every_window_needs_two_clock_times_with_start_before_end` |
| 3 | `card_text_budget_unchecked_at_load` | `worldmock.configuration.inputs.environment::_load_persona_file` | `require_persona_role_within_budget(persona)` -> `compile_persona_role(persona)` | `tests/unit/test_environment_inputs.py::test_role_over_800_hanzi_is_rejected_at_load` |
| 4 | `age_plausibility_range_restored` | `worldmock.configuration.inputs.models::PhysiologyConfig` | `age: int` -> `age: int = Field(ge=16, le=100)` | `tests/unit/test_environment_inputs.py::test_age_takes_any_integer_the_dataset_writes` |
| 5 | `previous_run_config_version_accepted` | `worldmock.configuration.inputs.models::RunConfig` | `schema_version: Literal[6]` -> `schema_version: Literal[5, 6]` | `tests/unit/test_environment_inputs.py::test_config_schema_version_other_than_current_is_rejected_without_an_old_format_reader` |
| 6 | `previous_run_manifest_version_accepted` | `worldmock.simulation_engine.world.run_identity::require_environment_identity` | `manifest.get("schema_version") == RUN_MANIFEST_SCHEMA_VERSION` -> `manifest.get("schema_version") in (10, 11)` | `tests/integration/runtime/test_environment_identity.py::test_run_whose_stored_manifest_carries_the_previous_structure_number_cannot_be_opened` |
| 7 | `rules_version_still_five` | `worldmock.exchange_engine.definitions.constants::RULES_VERSION` | `RULES_VERSION = 12` -> `RULES_VERSION = 11` | `tests/unit/exchange/test_constants.py::test_fixed_travel_delivery_map_and_push_constants` |
| 8 | `world_schema_version_still_fifteen` | `worldmock.state.world.world::WORLD_SCHEMA_VERSION` | `WORLD_SCHEMA_VERSION = 22` -> `WORLD_SCHEMA_VERSION = 21` | `tests/unit/test_environment_engine_admission.py::test_assistant_call_claims_second_slot_and_allows_in_transit_or_departure` |
| 9 | `side_candidate_without_prefer` | `worldmock.simulation_engine.actions.name_resolution::call_candidate` | `"detail": detail, "prefer": prefer}` -> `"detail": detail}` | `tests/unit/start_interfaces/test_name_resolution.py::test_side_tool_candidates_always_carry_prefer` |
| 10 | `work_shift_breaks_declared_as_a_list` | `worldmock.configuration.inputs.models::WorkShift` | `breaks: Array[ClockWindow] = ()` -> `breaks: list[ClockWindow] = []` | `tests/unit/test_environment_inputs.py::test_persona_and_config_serialize_without_warnings_and_keep_arrays_as_written` |
| 11 | `autoplay_draw_reads_the_start_location` | `worldmock.simulation_engine.activities.content.interact::InteractivityRuntime._autoplay` | `stay = present_location(state, activity.agent_id)` -> `stay = activity.location_id` | `tests/integration/life/test_autoplay.py::test_approved_queue_continuation_checks_present_location` |
| 12 | `persona_fatigue_sentence_swapped` | `worldmock.configuration.persona.role::REPEAT_FATIGUE_TEXTS` | `"medium": "吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好",` -> `"medium": "天天吃也不腻",` | `tests/unit/profile/test_textgen.py::test_every_tier_pair_renders_its_two_sentences` |
| 13 | `previous_persona_version_accepted` | `worldmock.configuration.inputs.models::PersonaConfig` | `schema_version: Literal[6]` -> `schema_version: Literal[5, 6]` | `tests/unit/test_environment_inputs.py::test_old_schema_versions_are_rejected_without_an_old_format_reader` |
| 14 | `taste_level_gets_a_default` | `worldmock.configuration.inputs.models::PsychologyDrivesConfig` | `repeat_fatigue: ReliefLevel` -> `repeat_fatigue: ReliefLevel = "none"` | `tests/unit/test_environment_inputs.py::test_each_required_persona_field_is_rejected_when_missing_and_named` |
| 15 | `taste_level_accepts_any_word` | `worldmock.configuration.inputs.models::PsychologyDrivesConfig` | `familiar_attachment: ReliefLevel` -> `familiar_attachment: str` | `tests/unit/test_environment_inputs.py::test_taste_levels_outside_the_four_are_rejected_with_the_field_named` |

#### 新增有效源码变异清单

| 序号 | 变异名称 | 目标 `module::symbol` | 破坏语义（`original` -> `replacement`） | 击杀测试节点 |
| :---: | --- | --- | --- | --- |
| 1 | `constitution_clock_guard_skipped` | `worldmock.configuration.inputs.models::PhysiologyConfig.validate_constitution` | 跳过 `_CONSTITUTION_CLOCK_PATTERNS` 校验直接返回 `value` | `tests/unit/profile/test_persona_role_v6.py::test_constitution_rejects_clock_times_and_sleep_anchors` |
| 2 | `side_interact_detail_limit_unchecked` | `worldmock.state.interaction.requests::StartSideActivityRequest.validate_action_arguments` | 移除 `len(self.detail.strip()) > 200` 校验分支 | `tests/unit/agent_protocol/test_activity_schema.py::test_side_interact_detail_limits_and_purchase_null` |
| 3 | `recall_lexical_boost_disabled` | `worldmock.simulation_engine.activities.content.content_filter_recall::recall_batches` | 将 `lex_score` 固定置 `0` | `tests/unit/agents/test_content_filter_session.py::test_recall_batches_boosts_matching_intent_and_splits_disjoint_batches` |
| 4 | `recall_push_keeps_reserved_content` | `worldmock.simulation_engine.activities.content.content_filter_recall::recall_batches` | 对 `app_push` 取消 `reserved_content_ids` 硬排除 | `tests/unit/agents/test_content_filter_session.py::test_recall_batches_excludes_reserved_for_app_push` |
| 5 | `content_filter_fact_guard_bypassed` | `worldmock.agents.content_filter.filter_session::ContentFilterRunner._validate_decision` | 跳过 `selected_ids` 属于当批候选闭集的核验 | `tests/unit/agents/test_content_filter_session.py::test_runner_retries_out_of_batch_ids_and_fails_closed` |
| 6 | `single_intent_still_autoplays` | `worldmock.simulation_engine.activities.content.interact::InteractivityRuntime._complete_content` | 忽略 `not activity.autoplay_enabled` 直接尝试顺播 | `tests/integration/runtime/test_content_filter_barrier.py::test_single_intent_interact_stops_without_autoplay` |
| 7 | `empty_filter_rolls_back_control_ops` | `worldmock.simulation_engine.actions.start_group::StartGroups.dispatch` | 删除透传 `ContentFilterEmptyError` 分支使其被包装为冲突回滚 | `tests/integration/runtime/test_content_filter_barrier.py::test_empty_interact_filter_preserves_control_ops_and_day_session` |
| 8 | `quality_misclassifies_content_filter` | `worldmock.recording_engine.reports.quality::_call_class` | 删除 `purpose == CONTENT_FILTER_PURPOSE` 归类分支 | `tests/unit/footprints/test_quality.py::test_quality_classifies_content_filter_calls` |

### 8.3 共享测试辅助与模拟内容过滤客户端契约

- **`tests/life/conftest.py`**：
  - `content_filter_response(mode: str, selected_ids: Sequence[str], reason: str = "符合当前情境。", model: str = "test-model") -> dict`：构造唯一 `submit_content_filter` 提供商形状原始响应。
  - `class StubContentFilterClient`：与 `StubPlanDayClient` / `StubMemoryDigestClient` 风格一致，接收可选 `responses`、`selector: Callable[[dict], tuple[str, list[str], str]] | None` 与 `raises`；默认策略为 `app_push` 取本批首条返回 `mode="push"`、`interact` 在 `intent` 非空时取首条返回 `mode="single"`、`intent` 为空时取本批前 `min(3, len(candidates))` 条返回 `mode="browse"`、无候选时返回 `mode="empty"`。
  - `stage_default_content_filters(engine: LifeEngine, tasks: Sequence[ContentFilterTaskSpec], *, selector=None) -> tuple[ContentFilterOutcome, ...]`：为直接驱动 `LifeEngine` 而不走完整 `RunHost` 的单元/集成测试确定性生成并调用 `engine.stage_content_filters(...)`；`advance_next`、`advance_next_async`、`submit_barrier` 自动在 `advance` / `commit_barrier` 前调用 `prepare_push_filters` / `prepare_interact_filters` + `stage_default_content_filters`。
  - `side_arguments(action, *targets, detail=None, prefer=None)` 与 `use_app(app_name, *, detail=None)` 新增可选 `detail: str | None = None`（输出键含 `"detail": detail`）。
  - `StubMemoryDigestClient.answer(self, payload: dict)` 将 `day = "人物卡片" in payload` 更新为 `day = "人设层" in payload`。
- **`tests/life/environment_runtime.py`**：
  - `act()` 与 `act_group()` 在调用 `engine.commit_barrier([outcome])` 之前自动执行 `tasks = engine.prepare_interact_filters([outcome])` 及 `if tasks: stage_default_content_filters(engine, tasks)`，避免存量单测/集成测试直接调用 `act(engine, ..., use_app(...))` 时因缺暂存抛 `ProtocolError`。
- **`tests/life/request_fixtures.py`**：
  - `side_request(action, *targets, detail=None, prefer=None)` 补全 `"detail": detail`。
- **`tests/integration/host_run_fixtures.py`**：
  - `HostRun._persist_memory` 改读 `self.inputs.role_markdown.strip()`；
  - `HostRun.decide_turns` 在 `commit_barrier([outcome])` 前调用 `prepare_interact_filters` 与 `stage_default_content_filters`；
  - `DayModel.call` 保留 `MAIN_TOOL in tool_names(request)` 断言；多阶段运行夹具（`host_factory` / `ModelRegistry` 路由桩）按阶段名称把 `"content_filter"` 路由至 `StubContentFilterClient`，绝不误派至 `DayModel`。
- **`tests/integration/runtime/current_contract_fixtures.py`**：
  - `decide()` 在 `commit_barrier([outcome])` 前调用 `prepare_interact_filters` 与 `stage_default_content_filters`；
  - `profile()` 及所有消费方改读 `creation_inputs` 的 `"persona_role"` 与 `"role_markdown"`。
- **`tests/unit/evaluation/memory_pilot_fixtures.py`**：
  - `CALL_CLASSES` 在 `"assistant_session"` 后新增 `"content_filter"`（共十类）；
  - `memory_layer(today=(), recent=None, earliest="2026-10-08", prior_facts=())` 新增 `"既往事实": list(prior_facts)`。

### 8.4 `uid_25` 六类实证缺陷确定性端到端回归矩阵（零遗漏，无延后项）

`tests/system/lifecycle/test_uid25_six_defects_regression.py` 使用 `PROPOSAL.md`「重构后的 `persona_25.toml` 完整示例」的完整 `uid_25` v6 人设、包含全部六类故障对应内容的真实结构目录与确定性模拟模型客户端，通过完整 `RunHost` 屏障循环验证全部六条闭环：

| 序号 | 对应故障（`PROPOSAL.md`「`uid_25` 实证缺陷汇总」与「`uid_25` 六类故障在新机制下的闭环表现」） | 构造输入与模拟脚本 | 必须通过的确定性断言 |
| :---: | --- | --- | --- |
| 1 | 低运动画像下高频打球 | `uid_25` `[physiology].constitution` 声明「体育爱好以观赛为主、极少亲自上场」，同时验证 `action`、`plan_day`、`digest(day)`、`assistant` 四阶段请求载荷 | 四阶段 `人设层` 逐字节等于 `compile_persona_role(persona)` 且均完整包含 `constitution` 原文；`人设层` 零钟点锚点；`生活决策` 首帧完整可见低运动画像 |
| 2 | 实验招募未转发先删与重复删二十余次 | `[initial_state].prior_facts` 含「2025-03-05 曾在微信朋友圈转发招募动态」；目录中 `wx-moments-delete-recruit` 显式构造为 **`pushable=True` 且 `repeatable=True`**（准确复现原目录缺陷，确保 `app_push` 可召回且 `unit_target_episode` 在一轮后不自动耗尽，由 `content_filter` 拦截重复删除）；先触发 `app_push` 召回该条目，再由人物以 `detail = "删除实验室招募动态"` 主动打开微信，完成后再次打开微信 | 记忆层首帧含 `"既往事实"` 且 Compaction 后仍保留；`app_push` 经 `content_filter` 识别为主动操作淘汰并 Reroll；主动打开携带 `detail` 时精准返回单条 `[wx-moments-delete-recruit]` 且 `autoplay_enabled == False`、完成后即停；再次打开时 `content_filter` 见 `completed_rounds == 1` 与删除记忆后过滤淘汰，绝不重复删除 |
| 3 | 四月关税连续热榜三月中旬提前逆序 | 模拟日期设在三月中旬与四月上旬两段，知乎目录同时含四月关税热榜与常青回答，`config.toml` 配置简短 `world_context` | 三月中旬 `app_push` 与 `interact` 召回到四月关税热榜时，`content_filter` 收到 `local_date = "2025-03-xx"` 与 `world_context` 后将其淘汰并 Reroll 放行常青回答，数字人完全不可见 `world_context`；至四月上旬放行顺次消费 |
| 4 | 首晨推送五周后打车点 | 首日 `08:00` 整点 `app_push` 粗召回命中主动查询条目 `amap-southeast`（目录标了 `pushable: true`）；独立验证两条分支：存在合格常青推荐的 Reroll 分支与全部批次均为空的静默不推分支 | 两条分支均严禁发出 `amap-southeast` 推送：存在常青推荐时 `content_filter` 在 `channel = "app_push"` 淘汰 `amap-southeast` 并经 Reroll 放行合格推荐；全部批次淘汰为空时落库 `{"kind": "app_push", "pushed": False, ...}` 且 `wake = None`，足迹库完整留存 `purpose = "content_filter"` 证据并在 `quality.json` v14 归入 `content_filter` 类 |
| 5 | 飞书打开一次连刷六条未来日程 | 飞书目录含当周日历与五条清明/月末未来日程（均标 `pushable: true`）；人物以 `detail = "查看本周飞书日历"` 打开飞书；另测休闲刷 B 站（`detail = null`） | 飞书携带 `detail` 时词面提升置顶当周日历，`content_filter` 返回 `mode = "single"` 单条，`ActivityState.autoplay_enabled == False`、`approved_queue == ()`，放完一条即停等待收尾（绝不连播未来日程）；休闲刷 B 站返回 `mode = "browse"` 短队列（`3` 条）并由 `_autoplay` 顺播消费且播放中途零额外 `content_filter` 调用 |
| 6 | 春季鼻塞查药与校医院挂号指南倒置 | 目录含跨应用因果对（小红书 `xhs-loratadine` 与微信 `wx-hospital-guide`）；先在无过敏查药记忆前打开微信触发过滤，再由人物打开小红书消费 `xhs-loratadine` 并经 `advance` 完成且 `conclude_activity` 写入已提交记忆后，再次打开微信触发过滤（同步验证 `build_recent_memory` 读取 `published_today` 与已完成 `activity_progress` 实时投影） | 查药前 `content_filter` 收到 `recent_memory` 无过敏查药记录，淘汰 `wx-hospital-guide`（无他选时微信 `interact` 走干净 `CONTENT_PREREQUISITE_UNMET` 拒绝且保留前序控制动作与 `day_session`，经 `role: "tool"` 回传）；查药完成并进入已提交记忆后，微信 `content_filter` 收到实时更新的 `recent_memory` 放行 `wx-hospital-guide` |

### 8.5 完整放行验证命令

五条轨道合龙后在工作树 `d:\code\WorldMock\.work\persona-harness` 内执行全部放行门禁（零跳过、零 xfail；新增与改动的每个公开函数/方法及其所有异常分支均须由单元测试覆尽，确保 `coverage_gate.py` 报告 `uncovered_public_interfaces == 0`）：

- `python -m pytest tests/unit/engineering`（导入图、门面边界、单源、代码风格、RRS 基线、文档链接与设计构建）
- `python -m pytest tests/unit`
- `python -m pytest tests/integration`
- `python -m pytest tests/system`
- `python -m pytest tests/dataset_acceptance.py`
- `python scripts/build_design_doc.py`
- `python scripts/documentation_gate.py`
- `python scripts/coverage_gate.py`

---

## 9. 下游仓库后续跟进边界（不纳入本工作树改动）

本工作树严格锁定于 `WorldMock` 内部，严禁修改 `d:\code\WorldMock-Dataset`。待 `WorldMock` 合并推送 `main` 后，将在交付报告 `REPORT.md` 中列明以下下游跟进事项交由仓库负责人执行：

- 清理 `WorldMock-Dataset/tools/native_day.py` 中已退役的 `persona_habit_responses` 死引用并同步接入 `content_filter` 路由配置。
- 将 `uid_25` 单个环境包的 `personas/persona_25.toml` 与 `config.toml` 升级至 `schema_version = 6`（`catalog/` 仅刷新 `manifest.json` 的 `rules_version = 12` 与目录摘要，内容目录行零手工改动），执行真实付费复跑验收六类故障清零后再按需推广至其余环境包。
