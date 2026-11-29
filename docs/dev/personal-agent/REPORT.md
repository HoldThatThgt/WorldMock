# 数字人个人助手应用与多源上下文问答开发总结报告

本报告记录在独立工作树分支 `feat/personal-agent` 上严格依据 [PROPOSAL.md](PROPOSAL.md) 与冻结工程规格 [SPEC.md](SPEC.md) 完成的设计文档更新、多轨道并行代码实现、单轮审查修复及全量门禁验收结果。

```mermaid
flowchart LR
    Proposal["PROPOSAL.md 心智模型"] --> SpecWF["规格工作流：编制 SPEC.md 与单轮审查修正"]
    SpecWF --> ImplWF["实现工作流：多智能体并行落盘 + 集中测试 + 单轮审查修复"]
    ImplWF --> Gates["全量 6,758 项 Python 测试 · 136 项查看器测试 · 94.95% 分支覆盖率"]
    Gates --> Main["提交并合并推送至 main"]
```

---

## 1. 无人值守时采用的推荐决策

| # | 决策议题 | 采用的推荐方案 | 背景依据与权衡 |
| --- | --- | --- | --- |
| 1 | `AssistantThreadState` 模块归属与轮次计数 | 新建基础状态模块 `state/decisions/assistant_thread.py` 定义 `AssistantTurnRecord` 与含单调 `turn_count` 的 `AssistantThreadState`，由 `barrier.py` 重导出 | 消除 `agent.py` 与 `barrier.py` 之间的潜在循环导入，确保超出十二轮滑窗淘汰最旧轮后对话轮次号依然严格连续递增 |
| 2 | 无栈挂起恢复唤醒载荷字段命名 | 删除单用途旧字段 `AgentWakeupInput.search_result_payload`，直接替换为通用字段 `resume_result_payload`，并在 `SuspendedLoopState` 增加判别字段 `kind: Literal["search", "assistant"]` | 严格遵守零向后兼容与最简实现原则，让搜索与个人助手共用同一条配对 `role: "tool"` 恢复管线 |
| 3 | 等待回复期间穿插外部唤醒的日会话配对保护 | 若等待个人助手回复途中因送达或到站触发常规唤醒并提交了新边界调用，`AgentSandbox.finish_wakeup` 与 `BarrierMerger._finish_committed_agent` 清空已配对消费的旧 `suspended_loop`，待个人助手完成后以常规差量唤醒由进度层带入完整解答与核验卡片 | 严守 `DaySessionState` 工具调用标识配对不变量，无需引入复杂嵌套挂起栈即可支持等待期间自由处理送达或出发 |
| 4 | `ModelRegistry` 个人助手解析接口 | 保留常驻阶段二维 `resolve(stage, agent_id)` 不变，新增强类型 `resolve_assistant(app_id: str, agent_id: int) -> ResolvedModelBinding`，按「人物级覆盖 → 应用级覆盖 → 阶段默认」解析 | 编译期杜绝漏传 `app_id`，对既有常驻阶段调用点保持零侵入，同时复用共享网关连接池 |
| 5 | 个人助手子会话推理开关与前缀缓存隔离 | `AssistantSessionRunner` 开启 `allow_thinking = True`（按所路由模型档 `thinking` 配置启停）且 `prompt_cache_key = None` | 支持绑定推理型个人助手模型开展多源复盘规划，同时完全隔离数字人主循环日会话的前缀缓存键空间 |
| 6 | 标准测试夹具的隐藏模式与启用模式分工 | `dataset-environment` 保持零个人助手应用（覆盖无配置自动隐藏），`multi-agent-environment` 安装 `ChatGPT` 与 `Claude` 并绑定双模型档（覆盖多助手异构路由） | 在零侵入验证隐藏模式原生工具与系统层逐字节不变的同时，提供开箱即用的多人多助手并发测试夹具 |
| 7 | 在途目录城市锚定与可买性说明 | 数字人在途调用个人助手时，`SearchCatalogView` 与 `project_goods_row` 将门店与可达地点锚定至此行目的地所在城市，线上商品保持立即可买，实体门店商品在 `inspect_goods_offers` 中标注 `buyable_in_transit = False` 与在途提示 | 解决在途期间 `present_location` 为空无法评估目的地周边餐饮去处的问题，且避免将到店或外卖商品误标为在途立即可买 |
| 8 | 日回顾模板对 `当时咨询` 的条件注入 | `DigestInputs` 携带 `has_assistant = bool(catalog.assistant_app_ids)`：未安装个人助手时保持原日回顾系统提示逐字不变，安装个人助手时补充 `「当时咨询」` 字段说明 | 对无个人助手环境保持字节级零侵入，同时让启用环境的零点日回顾准确吸收当日参谋问答结论 |
| 9 | 单源提问摘要截断与查看器跨语言同步 | 在 `state/observation/labels.py` 单源定义二十四码点空白折叠与竖线转义截断函数 `prompt_summary`，供今天条目、`display_wording.py` 共用，并在 `run-viewer-wording.js` 保持逐码点同构实现 | 消除跨轨道函数克隆告警，防止长提问撑破时间线表格或今天条目字数预算 |

---

## 2. 双工作流单轮审查与修复闭环

| # | 工作流阶段 | 单轮审查发现的核心问题与当场修复 |
| --- | --- | --- |
| 1 | **规格工作流（`SPEC.md` 编制 + 单轮审查修正）** | 修正今天条目核验短句标点以逐字对齐提案 `咨询〈应用名〉〈问题摘要〉：已获答`；补齐 `prompt_schemas.py` 跨轨道机器 Schema 与 `has_assistant` 函数签名；将 `prompt_summary` 下沉至 `labels.py` 消除单源门禁风险；补录 `business_feedback.py` 及受影响的既有测试文件，确认全仓六个并行实施轨道文件集合完全互斥 |
| 2 | **实现工作流（多智能体并行落盘 + 集中测试 + 单轮审查修复）** | 修复 `search_catalog._next_open_label` 在途检查未营业门店时对时段字符串与整数分钟直接比较的缺陷并重冻双候选自然日基线；补齐 `tests/data_paths.py` 的 `MULTI_AGENT_ENVIRONMENT_ROOT` 常量及查看器 `assistant_session` 规则来源元数据；修平新建规则单测中的屏障推进循环与异常断言，补齐全部新增公开校验接口的覆盖用例 |

---

## 3. 交付范围与全量门禁验证结果

本次变更严格遵循「先修订模块设计正文，再修改源码与测试」及零向后兼容原则，同步升级 `RULES_VERSION = 8`、`CatalogManifest.format_version = 8`、`RunConfig.schema_version = 5`、`WORLD_SCHEMA_VERSION = 19`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`EXPORT_SCHEMA_VERSION = 11` 与 `quality.json schema_version = 13`（保留 `PersonaConfig.schema_version = 3`），零延后项完成全部契约交付：

| # | 门禁与测试层级 | 实测结果 | 验收标准 |
| --- | --- | --- | --- |
| 1 | 文档断链与设计构建（`documentation_gate.py` / `build_design_doc.py`） | `PASSED: 0 problems`；成功生成 `.work/docs/design/worldmock-design.html`（491,669 字符） | 零断链、零重复锚点、构建成功 |
| 2 | 单元测试（`pytest tests/unit`） | `4,504` 项全部通过（`0 failed / 0 errors / 0 skipped`） | 全部通过且零跳过 |
| 3 | 集成测试（`pytest tests/integration`） | `1,745` 项全部通过（`0 failed / 0 errors / 0 skipped`） | 全部通过且零跳过 |
| 4 | 系统测试与源码变异测试（`pytest tests/system`，含 `345` 项变异检查） | `509` 项全部通过（`0 failed / 0 errors / 0 skipped`） | 全部通过且新增个人助手变异全部被杀死 |
| 5 | 运行查看器跨语言测试（`node --test tests/system/viewer/*.test.cjs`） | `136` 项全部通过（`0 failed`） | Python 与 JS 显示写法及子会话轨迹一致 |
| 6 | 分支覆盖率与公开接口覆盖率（`scripts/coverage_gate.py`） | 分支覆盖率 **`94.95%`**（`6,508 / 6,854`）；未覆盖公开接口数 **`0`** | 分支覆盖率 `>= 85.0%` 且未覆盖公开接口为 `0` |
| 7 | 双候选自然日基线（`scripts/freeze_rrs_baseline.py`） | `dayrun-activity-baseline.json` 与 `dayrun-callback-baseline.json` 经独立双进程候选一致性核验发布 | 双候选逐项相等并通过系统基线回归 |

---

## 4. 总结

WorldMock 现已完整支持以 `role = "assistant"` 在环境目录中安装一个或多个个人助手应用（如 ChatGPT、Claude），按人物与应用路由异构模型档，并在未安装个人助手的环境中自动隐藏相关工具与提示规则保持零侵入。数字人可在原地停留或出行在途随时通过副槽位 `ask_assistant` 发起单轮或多轮跨日追问，个人助手子会话基于轻量处境快照与六个只读工具调阅本人记忆、四大领域数字足迹及实时环境目录，经混合式事实守卫核验推荐编号并投影权威报价卡片后恢复至数字人日会话继续决策，全链路模型交互与应用使用区间均已沉淀至标准导出工件与运行查看器。
