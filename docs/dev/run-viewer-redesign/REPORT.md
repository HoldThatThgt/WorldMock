# 运行查看器（`python -m tools.run_viewer`）重设计 · 交付记录

[开发规格](SPEC.md)列出包结构、只读适配、目录外增量观察索引、HTTP 接口契约、前端交互与验收门禁；[提案](PROPOSAL.md)保留心智模型与承载形态取舍。本次无人值守在独立工作树中完成，规格与实现各走一个工作流并各做一遍四视角审查与单轮修正，已合入 `main`。

## 使用者现在得到什么

用户直接在仓库根执行 `python -m tools.run_viewer <目录>`，即可在本地浏览器只读打开任意`运行目录`（包含正在运行中的模拟，无需先执行导出）或`导出目录`，对源目录零写入且不阻塞运行宿主写入事务：

- **长跨度多尺度演化工作台**：顶栏共享时间窗口（`全程`、`月`、`周`、`日`、`6小时`、`1小时`）与全局缩略导航带同步驱动多人物可折叠四子轨（`城市与地点停留`、`主槽位`/`副槽位`活动与`连续使用`链、`唤醒`与异常标记、带饥饿警戒底色及 Min-Max 包络降采样的身体/余额/胃口曲线），数周至数月跨度下极端波谷与异常钉不会被均值抹平。
- **唤醒与日会话一键穿透排查**：点击时间轴条块、曲线波峰、拒绝热点、回顾引用或事件行，即在右侧常驻检查抽屉原地展开该次 `唤醒` 的当刻客观处境、`工具层.gate`、当轮边界 `role: "tool"` 增量推理流、双路径思考原文、业务拒绝高亮以及原地内嵌的`搜索子会话`/`个人助手子会话` `Fact Guard` 卡片，并支持一键切入完整七层切片、`expand_tool_layer` 下钻与前后输入对照审计。
- **长程记忆、消费胃口与受控只读 SQL**：同屏提供 `年、月、日回顾` 与 `今日计划`/`个人事务` 对照、全量分页账户流水（含准确 `balance_after_fen`、门店品质、配送天气延误与`胃口结论`时序）、按调用类别分列的模型缓存趋势与拒绝错因榜，以及受 `set_authorizer` 与超时中断保护的 `index`/`run` 双目标只读 SQL 控制台。
- **单源写法与彻底清理**：查看器直接经 `tools/run_viewer/wording_adapter.py` 调用唯一 Python 实现 `display_wording.py` 并保持缺名容错；旧版 `tools/run-viewer*`、`sql.js` CDN 逻辑与 `.cjs` 替身回归已全部删除，核心包 `src/worldmock/` 与 `runtime_code_sha256` 保持零改动。

## 过程

```mermaid
flowchart LR
    P["冻结提案 PROPOSAL.md"] --> S["规格工作流：三路地图测绘 -> 起草 SPEC.md -> 四视角审查一遍 -> 修正一遍"]
    S --> I["实现工作流：五轨道并行实施与旧文件清理 -> 集中测试与门禁 -> 四视角审查一遍 -> 修正与终验"]
    I --> M["提交、合入 main、推送"]
```

| 序号 | 环节 | 结果 |
| --- | --- | --- |
| 1 | 规格审查与修正 | 共收 22 条意见（21 项独立问题），全部有效问题在单轮内修正并保持与提案零漂移：对齐 `meso`/`micro` 缩放阈值、补充快捷键与双击聚焦和`悬停分录`细节、补齐 `expand_tool_layer` 展开与 `action_outcome` 状态闭集、修正 `errand_reminded` 抽取来源与 `location_stays.entry_kind` 取值、完善 `docs/design/05-recording-engine.md` 与测试矩阵并去除临时未对齐表述 |
| 2 | 五轨道并行实施与集中集成 | Track A 至 Track E 按互不相交文件集一次性并行完成；集中测试阶段快速修复 9 处跨轨道对接与测试夹具对齐（`ViewerCatalog` 导入路径、`open_cache_ro` 行工厂、拆分测试文件内退役词字面量、对齐 `BODY_CONSTANTS` 与 `action_result`/`errand_reminded` 真实载荷、`viewer_frontend.test.mjs` 导出接口对齐、实时并发压测时间窗及工作树 `.venv` 联结），未改任何引擎源码 |
| 3 | 实现审查与单轮修正 | 共收 27 条意见（23 项独立问题）：采纳并修复 25 项（覆盖全部 21 个有效独立问题），包含缓存目录 containment 校验、静态资源 `%00` 拦截、`/api/event/<seq>` 与 `Content-Length` 严格 ASCII 数字校验、`POST /api/sql` 引号/注释感知多语句校验及 BLOB/超时异常映射、子会话 `tool_response` 回填、前端 `MEMORY.md` 数组形态渲染与状态保留、单次完整审计与全局开关解耦及 `window` 事件清理；拒绝 2 项越界建议（禁止修改 `src/worldmock/runtime/monitoring/status.py`；`docs/design/06-agent.md` 历史段落不在本次修改范围） |
| 4 | 最终全量门禁 | 在最终提交工作树上执行完整三层测试与门禁，一次全绿通过 |

## 门禁

| 序号 | 门禁 | 结果 |
| --- | --- | --- |
| 1 | 全部测试（`tests/unit`、`tests/integration`、`tests/system`，release 档） | 7,088 项通过（单元 4,715、集成 1,811、系统 562），0 失败、0 错误、0 跳过 |
| 2 | 分支覆盖率与公开接口覆盖率（`scripts/coverage_gate.py`） | 分支覆盖率 95.05%（要求不低于 85%），未覆盖公开接口 0 个 |
| 3 | 查看器专属单元与系统测试（含真实 `node --test` ES Module 测试） | 覆盖 `display-wording-cases.json`、`viewer-context.json`、缓存 containment、Min-Max 极值、LOD 三档、只读 SQL 双重防写、真实运行与导出零写入、并发盯盘零锁冲突、30 天尺度与前端模块全测试 |
| 4 | 代码风格与边界守卫 | `tools/run_viewer/**/*.py` 全部通过 AST 风格检查（单行不超过 120 字符、单文件不超过 2000 行、含装饰器函数不超过 50 行且不超过 5 入参、中文 Doxygen 注释、异常分支英文错误日志）；全套旧 `tools/run-viewer*`、`*.cjs` 与 `test_run_viewer.py` 已确认删除 |
| 5 | 文档门禁与设计构建 | `scripts/documentation_gate.py` 返回 0 个问题；`scripts/build_design_doc.py` 成功生成 `.work/docs/design/worldmock-design.html` |
| 6 | 引擎代码身份零扰动 | `src/worldmock/`、`pyproject.toml`、`uv.lock`、`requirements/`、`scripts/compare_runs.py` 均零改动；`runtime_code_sha256` 维持基线值 `5a630ab140a2baaa0a9ad35955daa3e33e7114487a914a4ca585ac0128adcf29` 不变 |

## 无人值守时采用的决定

| 序号 | 决定主题 | 采用的处理与依据 |
| --- | --- | --- |
| 1 | 目录外缓存默认路径与失效指纹 | 默认落盘于 `.work/viewer-cache/<run_id>-<source_kind>-<path_sha256_12>.sqlite`（支持 `--cache-dir` 覆盖，并拒绝落入源目录内部）；每次同步核对五元组前缀指纹，不匹配即重建，确保源目录绝对零写入 |
| 2 | 清理 `node:sqlite` 探针 | 移除只为旧 `sql.js` 替身存在的 `_NODE_SQLITE_PROBE`、`node_sqlite_available` 与工作流 `libatomic1` 安装步，改为轻量 `node_available` 探针以支撑 `@pytest.mark.requires_node` 对前端 ES Module 的真实 `node --test` 回归 |
| 3 | 复用 `display_wording.py` 与缺名容错 | 保持核心包 `display_wording.py` 零改动，在 `tools/run_viewer/wording_adapter.py` 以容错字典包装 `DisplayNames`（缺失素材或未登记身份输出「名称缺失（身份）」并按单键记一次英文错误日志），确保四处写法同源且查看器容错 |
| 4 | 只读 SQL 控制台双重防写守卫 | 文本守卫（忽略注释与引号后仅放行单条 `SELECT / WITH / EXPLAIN`）叠加 SQLite `?mode=ro`、`PRAGMA query_only=ON`、`set_authorizer` 白名单、`set_progress_handler` 超时中断及 `200` 行截断上限；`导出目录` 禁止选择 `run` 目标 |
| 5 | 查看器代码风格门禁落点 | 保持全仓原有生产根 `["src/worldmock", "tools/analysis"]` 不变，在 `tests/unit/viewer/test_viewer_code_style.py` 对 `tools/run_viewer/**/*.py` 强制执行同口径 AST 风格与异常日志门禁 |
| 6 | 实时盯盘增量同步方式 | 仅对活性为 `running` 或 `waiting_for_model` 的`运行目录`默认激活实时同步，前端每 `2500 ms` 串行轮询 `GET /api/meta?sync=1` 并在水位前进时刷新当前视口，不持长读锁 |
