# 三维人设、Agent Harness 编排与按需内容过滤 · 交付记录

[开发规格](SPEC.md)列出精确契约、五条互斥轨道与验收矩阵；[冻结提案](PROPOSAL.md)保留了 `uid_25` 问题实证、理论构念与设计裁决的来源。本次任务在隔离工作树 `d:\code\WorldMock\.work\persona-harness`（分支 `feat/persona-harness`）内以无人值守方式完成，规格与实现各执行一个工作流、各完成一轮多视角评审与一轮修正，随后合入 `main` 并推送至远端。

## 人物与宿主现在如何运作

- **三维静态本体与起点快照解耦（`PersonaConfig` v6）**：人物声明按生物（`[physiology]`）、心理（`[psychology.{drives,traits,adaptations,preferences}]`）、社会（`[sociology]` 与可选 `[sociology.work_schedule]`、`[[sociology.relationships]]`）与仅在 `t = start_time` 生效一次的模拟起点快照（`[initial_state]`）建表。全部五个静态钟点锚点与重叠习惯字段已直接删除，餐窗与班次统一使用 `"HH:MM"` 与 `mon..sun`，`constitution` 经钟点禁令正则守卫绝不混入起床入睡钟点。
- **统一静态 `Role` 与四阶段逐字节共享**：`configuration/persona/role.py` 作为唯一事实来源编译静态 `人设层`（预算 `PERSONA_ROLE_HANZI_BUDGET = 800` 汉字，加载期超限即拒、绝不静默截断）。`生活决策`、`零点计划`、`日回顾` 与 `个人助手子会话` 逐字节共享同一份 `Role`，`月回顾`/`年回顾` 与 `搜索子会话` 维持零人设隔离。`[initial_state].prior_facts` 垫底进入 `记忆层`（紧随 `可查` 之后并在日内 Compaction 原位保留）与 `零点计划`，可选 `current_goals` 仅注入 `零点计划`。
- **按需小批量内容过滤与重抽（`Recall-K` + `content_filter` + `Reroll` + `Fact Guard`）**：冻结目录 `CatalogManifest.format_version = 9` 零改动，原盲抽 `select_content` 与盲连播 `autoplay_content` 已彻底删除。到期 `app_push` 与主动打开内容应用 `interact` 触发时，宿主先在主线程确定性粗召回每批至多 `12` 条候选（含 `interact.detail` 词面提升与最多 `4` 批互不相交切分），经隔离无状态 `ContentFilterRunner` 对照当前日期时刻、通道模式、人物意图、近期记忆与可选 `world_context` 过滤并在整批淘汰时沿同流重抽（最多 `3` 轮），主线程再执行 `Fact Guard` 闭集二次核验后原子落盘。钉住推送走零调用直通，目的性单次打开置 `autoplay_enabled = false` 放完即停，休闲刷流将剩余已审短队列持久化在 `ActivityState.approved_queue` 供 `_autoplay` 零调用顺播，重抽耗尽时 `app_push` 静默不推、`interact` 提交干净的 `CONTENT_PREREQUISITE_UNMET` 业务拒绝且保留前序控制动作与 `day_session`。

```mermaid
flowchart LR
    P["冻结提案 PROPOSAL.md"] --> S["规格工作流：起草 SPEC.md -> 四视角并行评审（42 项）-> 一轮修正定稿"]
    S --> I["实现工作流：五条互斥轨道并行落地 -> 统一基线刷新与全量门禁 -> 四视角并行评审（38 项）-> 一轮修正与最终门禁"]
    I --> M["提交特性分支、安全合入 main、推送远端"]
```

## 执行过程摘要

| 序号 | 环节 | 实际执行结果 |
| :---: | --- | --- |
| 1 | 工作树与提案归档 | 基于 `f364816f` 创建隔离工作树与分支 `feat/persona-harness`，逐字节归档 `PROPOSAL.md`，主仓根未提交改动保持原样 |
| 2 | 规格工作流 | 起草完整 `SPEC.md`，四视角并行评审共提出 `42` 项具体意见（覆盖单源 `ISO_WEEKDAYS`、`work_schedule.py` 全五处迁移、内容过滤空结果原子提交、`26` 项既有与新增变异、以及 `uid_25` 场景权威数据源），全部 `42` 项在一轮内吸收并通过格式、Mermaid 与路径互斥检查 |
| 3 | 五条互斥并行实现轨道 | 文档轨道（`18` 文件）、配置与状态轨道（`19` 文件，含删除 `persona_card.py`/`persona_text.py`）、智能体轨道（`10` 文件）、仿真与运行时轨道（`45` 文件）与测试与门禁轨道（含升级夹具与五套新增测试模块）互不重叠并行落盘，轨道内未重复跑测试 |
| 4 | 统一基线刷新与全量门禁 | 集中刷新目录清单摘要、双候选确定性重冻 `dayrun-activity-baseline.json` 与 `dayrun-callback-baseline.json`、刷新查看器样例 `viewer-context.json`，并跑通全量测试、变异、覆盖率与文档门禁 |
| 5 | 实现评审与最终门禁 | 四视角并行代码评审共提出 `38` 项细节意见（含日志完整性、测试边界与设计文档精确表述），一轮全部吸收（`0` 项拒绝），重冻基线后最终全量门禁一次性通过 |

## 最终门禁结果

| 序号 | 门禁项 | 实测结果 |
| :---: | --- | --- |
| 1 | 全量测试（`python -m pytest tests`） | `7,095` 项通过、`0` 失败、`0` 错误、`0` 跳过（单元 `4,672` + 集成 `1,836` + 系统 `587`） |
| 2 | 分支覆盖率与公开接口覆盖（`scripts/coverage_gate.py`） | 分支覆盖率 `94.98%`（`6,856 / 7,218`，阈值 `>= 85.0%`）；未覆盖公开接口 `0` 个 |
| 3 | 源码变异台账（`tests/dataset_acceptance.py`） | `401 / 401` 全部击杀通过（退役 `11` 项旧变异、迁移 `15` 项既有变异、新增核心规则变异） |
| 4 | `uid_25` 六类实证缺陷回归（`test_uid25_six_defects_regression.py`） | `6 / 6` 全通过（低运动体质四阶段可见、招募动态先发后删且不复删、四月关税日期过滤与 `world_context` 隔离、首晨推送剔除打车点及静默分支、飞书单次 `detail` 不连播与 B 站短队列顺播、小红书查药到微信校医院跨应用实时记忆因果） |
| 5 | 查看器前端脚本测试（`node --test`） | `9 / 9` 全部通过，缓存版本升至 `v3`，抽屉与图表纳入 `内容过滤重抽（content_filter）` |
| 6 | 文档门禁与设计说明书构建 | `scripts/documentation_gate.py` `0` 问题；`scripts/build_design_doc.py` 构建成功 |
| 7 | 工程结构与风格守卫 | 导入图与无环守卫、同步门面边界、单一归宿、代码风格（行宽/函数长/入参/中文 Doxygen 注释）与整日 RRS 双候选基线全通过 |

契约版本推进（零向后兼容、零迁移脚本、零兼容层）：`PersonaConfig.schema_version` `5 -> 6`、`RunConfig.schema_version` `5 -> 6`、`RULES_VERSION` `11 -> 12`、`RUN_MANIFEST_SCHEMA_VERSION` `10 -> 11`、`WORLD_SCHEMA_VERSION` `21 -> 22`、`quality.json` `schema_version` `13 -> 14`；`CatalogManifest.format_version` 维持 `9`、`EXPORT_SCHEMA_VERSION` 维持 `13`。

## 无人值守时采用的决定

| 序号 | 决策主题 | 背景与权衡 | 采纳方案与落点 |
| :---: | --- | --- | --- |
| 1 | 主动打开内容应用意图输入（`PROPOSAL.md` 待裁决事项） | 打开内容应用需区分「休闲刷信息流」与「明确单次操作」，以便粗召回做词面提升且单次目的不连播；备选仅靠 `self_note` 信号偏弱 | 采纳推荐方案：在 `StartSideActivityRequest` 增加必填可空 `detail` 字段（`purchase` 必为 `null`，`interact` 允许 `null` 或去首尾空白 `1..200` 字符），同步更新 `name_resolution.py::call_candidate` 与 `LIFE_SYSTEM_LAYER` |
| 2 | 粗召回批大小与最大重抽轮数归属（`PROPOSAL.md` 待裁决事项） | 需确定单批召回宽度与重抽上限；暴露为 `config.toml` 配置会增加冗余调参面并破坏全网实验口径一致 | 采纳推荐方案：冻结为引擎常量 `CONTENT_FILTER_BATCH_SIZE = 12`、`CONTENT_FILTER_MAX_REROLLS = 3`、`CONTENT_FILTER_QUEUE_MAX_ITEMS = 5`（`exchange_engine/definitions/constants.py`，绑定 `RULES_VERSION = 12`），不新增配置项 |
| 3 | 端到端验证先行范围（`PROPOSAL.md` 待裁决事项） | 需避免未验证前一次性重刷下游全部历史旧包，遵循先跑通最小端到端闭环原则 | 采纳推荐方案：在 `WorldMock` 内完整交付引擎、文档、测试夹具与 `uid_25` 六类缺陷端到端回归测试后合并推送 `main`；不改写下游 `WorldMock-Dataset`，将 `uid_25` 单个环境包升级与真实付费运行交由仓库负责人跟进 |
| 4 | `quality.json`、查看器与录音重放同步 | 新增 `content_filter` 模型调用用途后，质量统计、查看器索引与录音重放均需准确归类而不混入主唤醒轮次 | 将 `quality.json` `schema_version` 由 `13` 升至 `14`（`CALL_CLASSES` 增 `"content_filter"`），查看器缓存升至 `v3` 并展示「内容过滤重抽」，同步更新 `scripts/recorded_response_run.py` |
| 5 | `ModelIdentity` 冻结内容过滤指纹 | `content_filter` 的系统提示、工具定义与校验重试上限直接影响模拟轨迹，须随运行清单冻结以保证可复现性 | 在 `RUN_MANIFEST_SCHEMA_VERSION = 11` 下将 `"content_filter"` 纳入 `ModelIdentity.{prompt_sha256s,tool_schema_sha256s}`，在 `StageProfileIdentity` 冻结 `content_filter_validation_max_retries`（默认 `3`，范围 `0..5`） |
| 6 | `[physiology].constitution` 钟点禁令正则 | 提案禁止在静态体质中写睡眠钟点，但日常中文常含「平时」「点外卖」等无害字词 | 加载校验采用三条精确正则拒绝显式 `HH:MM`、`N点` 钟点与睡眠钟点锚句，不误拦普通散文 |
| 7 | `content_filter` 重抽耗尽后空结果处理 | 全部批次均无合格内容时既不能静默强推错乱条目，也不能造成已受理开始活动缺失或破坏 `day_session` 配对 | `app_push` 静默落库 `{"kind": "app_push", "pushed": False, ...}` 且 `wake = None`；`interact` 经 `ContentFilterEmptyError` 走干净原子提交写入 `CONTENT_PREREQUISITE_UNMET` 拒绝，保留前序控制动作与 `day_session`，立即唤醒并经 `role: "tool"` 交付拒绝（两路均同事务保存 `content_filter` 证据） |

## 还要所有者做的事

以下两项属于下游 `WorldMock-Dataset` 仓库与真实计费验证边界，未纳入本次 `WorldMock` 工作树改动：

- **清理下游死引用并适配运行配置**：在 `d:\code\WorldMock-Dataset\tools\native_day.py` 中移除已随 `RUN_MANIFEST_SCHEMA_VERSION = 11` 退役的 `persona_habit_responses` 引用，并按 `RunConfig` v6 补充 `content_filter` 路由支持。
- **升级 `uid_25` 单个环境包并执行真实计费复跑**：将 `uid_25` 的 `personas/persona_25.toml` 与 `config.toml` 升级至 `schema_version = 6`（配置 `content_filter` 轻量模型档与可选 `world_context`），刷新 `catalog/manifest.json` 的 `rules_version = 12` 与目录摘要（`content-catalog.jsonl` 内容行零手工改动），在真实模型上复跑验收六类故障清零后再按需扩展至其余环境包。
