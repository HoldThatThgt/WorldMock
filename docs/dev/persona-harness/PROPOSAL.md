# 基于生物—心理—社会三维人设、Agent Harness 上下文编排与按需内容过滤的模拟架构提案

- **状态**：提案修订版（待裁决，未修改代码、设计文档或数据集）
- **分析基线**：`WorldMock` 仓库提交 `f364816f`（`RULES_VERSION = 11`、`CatalogManifest.format_version = 9`、`PersonaConfig.schema_version = 5`、`RunConfig.schema_version = 5`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`WORLD_SCHEMA_VERSION = 21`）；`WorldMock-Dataset` 仓库提交 `0803b35a`
- **问题实证**：[persona_25.toml](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/users/uid_25/package/personas/persona_25.toml)、[content-catalog.jsonl](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/users/uid_25/package/catalog/content-catalog.jsonl)（`473` 条内容，其中 `425` 条应用内容、`409` 条 `pushable: true`）、[fidelity.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/fidelity.py#L38-L60)、[linkage.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/linkage.py#L156-L188)、[temporal_gates.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/temporal_gates.py)、[20261213T214342Z-cluster-uid25-configured-v21-r2](file:///d:/code/WorldMock-Dataset/execution/20261213T214342Z-cluster-uid25-configured-v21-r2)
- **相关设计基线与历史裁决**：[00-overview.md](file:///d:/code/WorldMock/docs/design/00-overview.md)、[02-exchange-engine.md](file:///d:/code/WorldMock/docs/design/02-exchange-engine.md)、[06-agent.md](file:///d:/code/WorldMock/docs/design/06-agent.md)、[08-configuration.md](file:///d:/code/WorldMock/docs/design/08-configuration.md)、[09-io-formats.md](file:///d:/code/WorldMock/docs/design/09-io-formats.md)、[RULING-2026-10-11-persona-card.md](file:///d:/code/WorldMock/docs/dev/environment-contract-revision/RULING-2026-10-11-persona-card.md)

---

## 1. 背景与根因诊断：杂乱人设、上下文割裂与静态打包脚本失灵

在 `uid_25` 连续多轮模拟中，即便环境包反复经历多版构建脚本修补并在 `background_story` 里标明了事件周日期范围，开跑首日与次日依然发生大面积抢跑、乱推与因果倒置。结合双仓源码与多版构建管线演化史，根因可以归结为互相耦合的结构性病灶：

- **人设字段缺乏学科边界，且混淆了静态本体与起点初值**：现行 `PersonaConfig`（`schema_version = 5`）包含 `28` 个顶层键（展开嵌套表共 `43` 个叶字段），按历史修补顺序不断叠加，字段命名无法对应人物的清晰维度——光是「晚睡靠闹钟兜底」同时散落在 `chronotype_midsleep`、`bedtime_window`、`health_habits`、`habits`、`coping` 五处；「刷知乎热榜」同样在五处重复书写；开跑第零秒的临时初值与跨时间不变的人物特质平铺混排。趁当前环境包规模尚可控、无需迁就全部旧包时一次性确立长期稳定契约，才能避免后续字段彻底膨胀锁死。
- **规划层与执行层违背 Agent Harness 分层**：`零点计划`（[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L104-L122)）读 `background_story`、`health_habits`、`social_style`，却看不到 `coping` 与 `relationships`；`生活决策`（[life_persona.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_persona.py#L29-L86)）只看机械拼接的 `人物卡片`，看不到 `health_habits`、`social_style` 与开跑前事实——直接导致 `uid_25` 在「运动以看球为主、实操少」的设定下高频打乒乓球。
- **手写 Python 正则打包脚本无法承担语义过滤，而零点全表编排又无法扩展到百 GB 语料库**：`0009` 构建管线（[normalize.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/normalize.py)、[fidelity.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/fidelity.py)、[linkage.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/linkage.py)、[temporal_gates.py](file:///d:/code/WorldMock-Dataset/environment/0009-20-person-cluster/pipeline/temporal_gates.py)）已膨胀至近四千行硬编码关键词与特判补丁，仍频繁误判——静态单日锁因模拟轨迹自然漂移导致断流，一刀切解锁并批量打 `pushable: true` 又导致首日推送五周后打车点、连播六条未来飞书日程、提前一个月逆序抽走四月关税热榜、未转发先删招募动态二十余次。反过来，若改在每日零点把全量内容目录一次性塞进后台大模型做全局编排，当未来语料库扩展至几十上百 GB 时同样会因上下文长度限制彻底失效。

```mermaid
flowchart LR
    subgraph PersonaBug["人设侧：28 顶层键 / 43 叶字段杂乱重复"]
        P["现行 persona.toml：health_habits · habits · coping · social_style 边界重叠且混排初值"]
        PL["零点计划：缺应对与关系"]
        ACT["生活决策：缺健康运动习惯、社交风格与开跑前事实"]
        P --> PL
        P --> ACT
    end

    subgraph EnvBug["环境过滤侧：静态正则失灵 + 全局编排不可扩展"]
        REGEX["近四千行 Python 正则打包脚本：打地鼠式补丁，无法理解因果与主动动作语义"]
        SCALE["未来百 GB 级环境语料：既不可能人工手标，也不可能在零点全量塞进模型上下文"]
        BLIND["运行期 app_push / content_select / autoplay 仅按静态标记盲抽盲推"]
        REGEX --> BLIND
        SCALE --> BLIND
    end

    ACT --> FAIL["模拟失守：执行层违背人设、首日乱推未来内容、未转发先删除、打开飞书连刷六条"]
    BLIND --> FAIL
```

### 1.1 `uid_25` 实证缺陷汇总（`20261213T214342Z-cluster-uid25-configured-v21-r2`）

| 序号 | 失守案例 | 实测故障现象 | 对应机制根因 |
| --- | --- | --- | --- |
| 1 | 低运动画像下高频打球 | `uid_25` 明确设定「运动以看球为主、实操少」，仍自发前往气膜馆打球十余次 | `health_habits` 仅传给 `零点计划`，未进入白天 `生活决策` 的 `人设层` |
| 2 | 实验招募先转发后删除 | 开跑首日即反复触发 `wx-moments-delete-recruit`（删除二十余次），次日才转发招募 | 正则脚本未识别「删除自己动态」是依赖前序转发的一次性用户主动动作，反将其标为 `pushable: true` 与 `repeatable: true` |
| 3 | 四月关税连续热榜提前逆序 | 设计在四月上旬逐日演进的黄金下跌、A股涨停、加征关税三条知乎热榜在三月中旬逆序抽完 | 打包脚本清除了日期前提，运行期知乎抽样不核验当前日期与前序热榜消费史 |
| 4 | 首晨睡眠中推送五周后打车点 | 开跑首日 `08:00` 推送 `amap-southeast`（查询清华东南门打车上下客点） | 浏览器查询主动动作被误标为可推送内容，`issue_app_push` 无语义过滤直接推送 |
| 5 | 飞书打开一次连刷六条未来日程 | 开跑首日 `10:43` 打开一次飞书，`autoplay_content` 十五分钟内连播六条，提前耗尽月末大组会与清明前日程 | 功能性单次查日历未与被动信息流区分，`autoplay` 对所有可推送条目无脑连播 |
| 6 | 春季鼻塞查药与校医院指南倒置 | 首日醒来即在微信抽中 `wx-hospital-guide`，八天后才在小红书查 `xhs-loratadine` | 跨应用因果前提在现行 `format_version = 9` 中无表达手段，运行期抽样不结合当前记忆 |

---

## 2. 人设领域建模：生物—心理—社会三维静态本体与起点状态快照（`schema_version = 6`）

为了确保 `personas/*.toml` 长期稳定不再反复重构，必须先回答学术界如何对模拟人建模，并做到 **与论文经典构念严格一一对应、绝不生造同义词替换全仓既有术语**：

- **为何不照搬纯访谈文本路线**：Stanford *Generative Agent Simulations of 1,000 People*（Park et al., 2024）直接把约 `6,500` 词深度访谈逐字稿注入上下文，适用于无物理躯体、无经济账本、无空间交通的问卷与博弈实验；但 `WorldMock` 运行连续时间的能量代谢、睡眠双过程、味觉饱腹、复式账本与城市路网，既需要精确量化参数驱动物理方程，又受限于多阶段共享的 `800` 汉字静态 `Role` 预算，且长访谈夹杂过时待办会直接复发议题 `#24` 连续多日复读故障。
- **采用具身社会模拟标准双轴切分**：综合 **George Engel（1977）生物—心理—社会模型**、**Dan McAdams（1995/2013）人格三层架构**（**Costa & McCrae 大五人格 OCEAN**、**Schwartz 价值观**、**Lazarus 压力应对**）、生理动力学（**Kleiber/MET 代谢**、**Borbély 双过程睡眠**、**Roenneberg MCTQ**、**胃饥饿素餐时夹带**）、动机与享乐适应（**SDT 自我决定论**、**Rolls 感官特定饱腹感**、**Zajonc 单纯曝光效应**）、社会结构理论（**Bourdieu 资本与惯习**、**Hägerstrand 时间地理学**、**Goffman 拟剧论**、**Granovetter 强弱连带**）以及具身模拟架构（EMNLP **Humanoid Agents**, Wang et al. 2023；清华 **AgentSociety**, 2025），在横轴彻底切开 **「跨时间不变的人物本体（Profile）」** 与 **「仅在 `t = start_time` 生效一次的模拟起点快照（Initial State）」**，在纵轴按论文二级构念严格一一建表，并完整沿用全仓既有的 `work_schedule`、`coping`、`occupation`、`living_arrangement`、`social_style`、`relationships` 术语。

```mermaid
flowchart TD
    ROOT["personas/*.toml（schema_version = 6）"]

    subgraph Profile["跨时间不变的人物本体 Profile（换任意月份或实验初值复跑均逐字不变）"]
        subgraph PHY["生理维度 physiology（Engel 生物层）"]
            PHY_BASE["躯体基线（Kleiber · Engel）：age · mass_kg · constitution"]
            PHY_CIRC["昼夜与进食节律（Borbély · MCTQ · Ghrelin）：chronotype_midsleep · sleep_need_hours · lunch_window · dinner_window"]
        end

        subgraph PSY["心理维度 psychology（McAdams 人格框架 + SDT · Rolls · Zajonc）"]
            PSY_DRV["动力学参数 drives：social_need_growth_per_hour · repeat_fatigue · familiar_attachment"]
            PSY_OCEAN["特质层 traits（大五 OCEAN 五因子一一对应）：openness · conscientiousness · extraversion · agreeableness · neuroticism"]
            PSY_ADP["特征适应层 adaptations（Schwartz · Lazarus）：values · coping"]
            PSY_PREF["领域品味层 preferences：food · content · apps"]
        end

        subgraph SOC["社会维度 sociology（Bourdieu · Hägerstrand · Goffman · Granovetter）"]
            SOC_POS["社会身份与空间互动：occupation · living_arrangement · home_location · mobility · social_style"]
            SOC_WORK["制度考勤约束 work_schedule（可选）：workplace · weekly · exceptions"]
            SOC_REL["社会关系网络 relationships：person · role · closeness · channels"]
        end
    end

    subgraph Init["模拟起点快照 initial_state（仅在 t = start_time 生效一次）"]
        INIT_NUM["起点物理与资金水位：location · balance_fen · energy_kcal · sleep_debt_hours · relaxation_need · social_need"]
        INIT_MEM["起点自传记忆与当下阶段目标（McAdams 叙事层初值）：prior_facts · current_goals"]
    end

    ROOT --> Profile
    ROOT --> Init
```

### 2.1 四大顶层区块的理论边界与防回归约束

> [!IMPORTANT]
> **吸取历史议题 `#24` 与审阅教训的硬约束**：
> - **跨时间不变性与起点初值彻底解耦**：所有 `initial_*` 水位与开跑前事实收敛至独立 `[initial_state]`；换不同起始日期或反事实预算复跑同一人物时，`[physiology]`、`[psychology]`、`[sociology]` 一行不改。
> - **绝不在静态体质里写起床入睡钟点**：`[physiology].constitution` 只写躯体过敏/慢性特征与日常体力活动倾向（如「花粉鼻炎、极少上场打球」），所有钟点节律只归 `[physiology]` 量化超参；同时彻底退役旧 `PersonaCard` 遗留的全部五个静态钟点锚点（`wake_window`、`leave_home_window`、`bedtime_window`、`leave_work_window`、`arrive_home_window`），避免静态文本钟点与实时睡眠体感或 `work_schedule` 冲突。
> - **绝不写无法销账的静态待办命令**：议题 `#24`（提交 `f364816f`）已删除连续 `44/44` 天复读的静态 `situation.busy_this_week`。因此 `[initial_state].prior_facts` **严格只写 `t < start_time` 已经发生过的客观过去式事实**（如「3月5日曾在朋友圈发过招募动态」），严禁写成祈使句（「记得去删掉」）；一旦模拟人在运行中完成删除动作，真实经历自动进入 `记忆层`（「3月10日 已删除招募动态」），形成一发一删的自然闭环。人物本人已知的当下阶段个人安排另放于可选 `[initial_state].current_goals`（仅给 `零点计划` 对照昨日真实经历排期，不放外部未知突发新闻）。

| 序号 | 顶层区块 | 对应论文理论构念与演化属性 | 宿主引擎超参（不裸写进静态文本） | 定性语义槽位（进统一静态 `Role` 或初始 `Context`） |
| --- | --- | --- | --- | --- |
| 1 | **`[physiology]` 生理本体** | Engel 生物层：人体测量、双过程睡眠与餐时节律（跨时间不变） | `mass_kg`、`chronotype_midsleep`、`sleep_need_hours`、`lunch_window`、`dinner_window`（餐窗统一 `"HH:MM"`） | `age`（生理年龄）、可选 `constitution`（仅写躯体过敏/慢性特征与体力运动倾向，禁写睡眠钟点） |
| 2 | **`[psychology]` 心理本体** | McAdams 人格框架 + SDT / Rolls / Zajonc：按四个正交子表分离数值与定性特质（跨时间不变） | `[psychology.drives]`：`social_need_growth_per_hour`、`repeat_fatigue`、`familiar_attachment` | `[psychology.traits]`（大五 OCEAN 五键：`openness` / `conscientiousness` / `extraversion` / `agreeableness` / `neuroticism`）；`[psychology.adaptations]`（`values` / `coping`）；`[psychology.preferences]`（`food` / `content` / `apps`） |
| 3 | **`[sociology]` 社会本体** | Bourdieu · Hägerstrand · Goffman · Granovetter：社会身份、出行习惯、互动规范、制度排班与关系网（跨时间不变） | `home_location`、可选 `[sociology.work_schedule]`（`workplace` / `weekly` 用 `mon..sun` + `"HH:MM"` / `exceptions`）、`[[sociology.relationships]]`（`person` / `role` / `closeness` = `strong \| moderate \| weak` / `channels`，`person` 自动作关系白名单） | `occupation`（职业学业身份）、`living_arrangement`（居住形态与地域家庭背景）、可选 `mobility`（市内与城际出行方式习惯）、`social_style`（人际与社区互动规范） |
| 4 | **`[initial_state]` 模拟起点快照** | 动力系统初值 `x(t0)` + McAdams 叙事层起点状态（仅在 `t = start_time` 生效一次） | `location`、`balance_fen`、`energy_kcal`、`sleep_debt_hours`、`relaxation_need`、`social_need` | 可选 `prior_facts`（严格限 `t < start_time` 客观过去式事实，进 `记忆层` 起点与 `零点计划` 自然销账）；可选 `current_goals`（人物在起点已知的阶段个人目标，仅进 `零点计划`，不含人物未知的突发世界新闻） |

### 2.2 现行 `28` 顶层键（`43` 叶字段）到 `schema_version = 6` 完整映射表

下表对 [models.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/models.py#L41-L185) 全部字段逐一核对源码真实消费方与新结构归属（精确区分「引擎计算」「提示展示」与「离线评估」）：

| 序号 | 现行字段（`schema_version = 5`） | 现行真实消费方（源码核实） | 新结构归属（`schema_version = 6`） | 等效与清理说明 |
| --- | --- | --- | --- | --- |
| 1 | `schema_version`、`agent_id`、`name` | 全引擎主键、账本与日志 | 顶层 `schema_version = 6`、`agent_id`、`name` | 直接升级契约，零向后兼容 |
| 2 | `body.mass_kg` | [body_config.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body_config.py#L29-L34) | `[physiology].mass_kg` | 消除单用途嵌套 `[body]`，归位跨时间不变的生理硬件参数 |
| 3 | `body.initial_energy_kcal`、`body.initial_sleep_debt_hours` | [body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py#L185-L195) | `[initial_state].energy_kcal`、`[initial_state].sleep_debt_hours` | 剥离至起点状态快照，不再污染静态生理本体 |
| 4 | `chronotype_midsleep`、`sleep_need_hours` | [body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py#L185-L195)、[sleep.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/sleep.py)、[sleep_plan.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/sleep_plan.py) | `[physiology].chronotype_midsleep`、`[physiology].sleep_need_hours` | 归入 Borbély 双过程睡眠模型 |
| 5 | `lunch_window`、`dinner_window` | [body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py#L243-L247)（`BoundaryClock.meal_windows`）与 [day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L116-L119) | `[physiology].lunch_window`、`[physiology].dinner_window`（改为 `"HH:MM"`） | 统一采用目录同款 `"HH:MM"` 写法，告别 `18.75` 小数小时 |
| 6 | `health_habits` | 仅入 `零点计划`（[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L114)） | `[physiology].constitution` | 进入全阶段统一 `人设层`，根治执行层无视「少打球」的问题 |
| 7 | `wake_window`、`leave_home_window`、`bedtime_window` | 零物理计算，仅作静态文本锚点展示 | **删除**（不再手写静态钟点锚点） | 昼夜作息由 `[physiology]` 睡眠双过程经生理体感自然驱动，杜绝静态文本与实时困意打架 |
| 8 | `initial_relaxation_need`、`initial_social_need` | [world_setup.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/world/world_setup.py#L64-L74)、[body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py#L194) | `[initial_state].relaxation_need`、`[initial_state].social_need` | 剥离至起点状态快照，与跨时间不变的心理本体解耦 |
| 9 | `social_need_growth_per_hour`、`tastes.repeat_fatigue`、`tastes.familiar_attachment` | [body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py#L195)、[taste.py](file:///d:/code/WorldMock/src/worldmock/exchange_engine/commerce/taste.py)、[palate.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/palate.py) | `[psychology.drives]` 同名字段 | 归拢全部心理动力学与享乐适应数值/枚举参数，不与文本特质混排 |
| 10 | `coping`、`habits[].trigger / response / time_window` | `coping` 仅入 `人物卡片`；`habits` 入卡片、计划与清单残留字段 [09-io-formats.md](file:///d:/code/WorldMock/docs/design/09-io-formats.md#L137) `persona_habit_responses`（`src/` 运行期已无消费者） | 拆解归位至 `[psychology.traits]`（大五 OCEAN 五因子，如尽责性承载时间管理与闹钟兜底）与 `[psychology.adaptations]`（`values`、`coping`）；随清单升版删除 `persona_habit_responses` | 消除 `coping` / `habits` / `tastes` 重叠；同步清理 [runner.py](file:///d:/code/WorldMock/src/worldmock/runtime/lifecycle/runner.py#L441-L444) 与 [native_day.py](file:///d:/code/WorldMock-Dataset/tools/native_day.py#L429) |
| 11 | `tastes.content_genres`、`tastes.food_preferences`、`tastes.media` | 渲染入卡片与 [warnings.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/warnings.py#L60-L77) | `[psychology.preferences]`（`food` / `content` / `apps`） | 保持紧凑结构化品味表，[warnings.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/warnings.py#L60-L77) 改扫 `psychology.preferences` |
| 12 | `identity.age` | [persona_text.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_text.py#L77-L85)、[life_persona.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_persona.py#L67) | `[physiology].age` | 归位生物躯体年龄，保留整数校验 |
| 13 | `identity.occupation`、`identity.living_arrangement` | [persona_text.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_text.py#L77-L85)、[life_persona.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_persona.py#L67-L68) | `[sociology].occupation`、`[sociology].living_arrangement` | 沿用全仓既有字段名，归入社会位置与居住/地域文化背景，取消无谓 `20` 字硬截断 |
| 14 | `initial_balance_fen`、`initial_location` | [world_setup.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/world/world_setup.py#L48-L70) | `[initial_state].balance_fen`、`[initial_state].location` | 归位 `t = start_time` 起点资金与初始位置快照 |
| 15 | `home_location`、`social_style` | [environment.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/environment.py#L327)、[tool_layer.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/observation/targets/tool_layer.py#L179)、[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L115) | `[sociology].home_location`、`[sociology].social_style`，并补齐可选 `[sociology].mobility` | `social_style` 进入全阶段统一 `人设层`；出行习惯归位 `mobility`，不再错塞进人际规范 |
| 16 | `relationships[]`（`name_or_appellation` / `role` / `intimacy` / `channels`） | [life_agent.py](file:///d:/code/WorldMock/src/worldmock/agents/life_agent.py#L321) 校验关系名；[persona_text.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_text.py#L87-L95) 将 `0..30` 映为四档 | `[[sociology.relationships]]`（`person` / `role` / `closeness` / `channels`） | 沿用 `relationships` 命名；引擎直接从 `person` 提取关系白名单；用 Granovetter 三档语义枚举（`strong \| moderate \| weak`）取代 `0..30` 伪精确整数 |
| 17 | `work_schedule`（`workplace` / `weekly` / `exceptions`） | [work_schedule.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/work_schedule.py)、[environment_layer.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/observation/layers/environment_layer.py#L41-L52)、[assistant_activity.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/activities/assistant/assistant_activity.py#L322-L323) | 可选 `[sociology.work_schedule]`（改用 `mon..sun` + `"HH:MM"`） | 沿用 `work_schedule` 命名，归位制度考勤约束，彻底消除 `630` 分钟与 `"0".."6"` 星期写法 |
| 18 | `leave_work_window`、`arrive_home_window` | [life_persona.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_persona.py#L71-L72)、[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L117-L118) 与离线评估 [workday.py](file:///d:/code/WorldMock/tools/analysis/behavior/workday.py#L86-L87) | **删除**（随旧人物卡片钟点锚点一同退役） | [workday.py](file:///d:/code/WorldMock/tools/analysis/behavior/workday.py#L371) 已直接基于 `work_schedule` 班次终点计算 `leave_vs_shift_end_minutes`、`asleep_at_shift_start/end`、`absence_seconds` 与 `early_leave_seconds`，同步退役遗留 `leave_vs_window_minutes` / `arrive_home_vs_window_minutes`，不让离线评估窗口污染人设本体 |
| 19 | `background_story` | 仅入 `零点计划`（[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py#L111)） | 拆分为 `[initial_state].prior_facts`（开跑前客观事实，进 `记忆层` 与 `零点计划`）与可选 `[initial_state].current_goals`（人物在起点已知的阶段个人目标，仅进 `零点计划`）；**外部突发新闻彻底剥离出人设表** | 开跑前事实补齐执行层前因后果且可随行动自然销账；人物不再提前知道外部突发新闻 |

---

## 3. Agent Harness 上下文编排与全生命周期注入时机

三维本体与起点快照解决了「文件里怎么稳定且一一对应地建模一个人」，而 Agent Harness 编排层决定 **宿主在模拟时钟的哪一刻、通过哪一条通道把哪些信息装入模型上下文，并确保全天 `前缀缓存` 命中且规划与执行不再撕裂**。

### 3.1 领域本体与起点快照到 Agent Harness 四通道的正交映射

```mermaid
flowchart TD
    subgraph Ontology["领域定义平面：personas/*.toml（schema_version = 6）"]
        PHY["生理本体 physiology：age · constitution + 代谢/睡眠/餐窗超参"]
        PSY["心理本体 psychology：drives 超参 + traits（大五 OCEAN）+ adaptations（values · coping）+ preferences"]
        SOC["社会本体 sociology：occupation · living_arrangement · mobility · social_style + home_location · work_schedule · relationships"]
        INIT["模拟起点快照 initial_state：location · balance_fen · energy_kcal · sleep_debt_hours · relaxation_need · social_need + prior_facts · current_goals"]
    end

    subgraph Harness["Agent Harness 四通道编排平面"]
        ROLE["角色基座 Role：统一静态人设层（<= 800 汉字，全运行期逐字节不变）"]
        HYPER["宿主运行时超参 Runtime Hyperparameters：仅驱动 Body / Sleep / Palate / Ledger（绝不裸注入静态提示词）"]
        CTX["演进上下文 Context：initial_state.prior_facts 垫底 + 零点近三天回顾 + 日内今天差量（自然闭环销账）"]
        ENV["动态执行环境 Environment：唤醒时刻实时投影位置/天气/排班/体感/口味 + 按需过滤后的真实内容与推送"]
    end

    PHY -->|"age · constitution"| ROLE
    PHY -->|"代谢/睡眠/餐窗超参"| HYPER
    PSY -->|"traits · adaptations · preferences 与口味定性句"| ROLE
    PSY -->|"drives 驱力与感官适应参数"| HYPER
    SOC -->|"occupation · living_arrangement · mobility · social_style · relationships"| ROLE
    SOC -->|"home_location"| HYPER
    SOC -->|"work_schedule 与 relationships.person 白名单"| ENV
    INIT -->|"起点物理/心理/资金初值"| HYPER
    INIT -->|"prior_facts（及 current_goals 仅进零点计划）"| CTX
    HYPER -->|"物理与味觉引擎实时演算"| ENV
```

- **角色基座（`Role`）**：由 `[physiology]`（`age`、`constitution`）、`[psychology]`（`traits` 大五五因子、`adaptations` 的 `values` 与 `coping`、`preferences` 及由 `psychology.drives.repeat_fatigue` / `familiar_attachment` 派生的两句口味定性句）与 `[sociology]`（`occupation`、`living_arrangement`、`mobility`、`social_style`、`relationships`）确定性编译，总预算显式定为 **`PERSONA_ROLE_HANZI_BUDGET = 800` 汉字**（取代旧 `600` 汉字上限，启动纯加载时严格校验，绝不静默截断）。`生活决策`、`零点计划`、`日回顾`、`个人助手子会话` **逐字节共享同一份 `Role`**。
- **宿主运行时超参（`Runtime Hyperparameters`）**：类比 Agent Harness 的 `context_window` 与 `max_output_tokens`，涵盖 `[physiology]` 物理节律参数、`[psychology.drives]` 动力学参数、`[sociology].home_location` 与 `[initial_state]` 起点数值水位，仅驱动底层物理、睡眠、味觉、账本引擎，**绝不以原始数值或文本钟点锚点裸写进静态 `Role`**。
- **演进上下文（`Context`）**：`[initial_state].prior_facts` 作为 `t < start_time` 的既有客观历史垫底于 `记忆层`（紧随 `可查` 之后）；`近三天` 仅在零点 `日回顾` 更新；`今天` 随日内每次唤醒提交经 `role: "tool"` 差量追加，新发生的完成动作自然闭环销账；可选 `[initial_state].current_goals` 仅在零点注入 `零点计划`。
- **动态执行环境（`Environment`）**：每次唤醒实时投影地理位置、实时天气气温、在班与明日排班（来自 `[sociology.work_schedule]` 的 `duty` / `tomorrow`）、实时生理与吃腻体感（`body` / `palate`）、账本余额、顶层门禁 `工具层.gate`，以及由按需后台过滤器筛选后落定的真实内容与推送。

### 3.2 `日会话` 消息布局、增量差量与 `前缀缓存`（Prefix Cache）协同机制

严格延续并强化 [06-agent.md](file:///d:/code/WorldMock/docs/design/06-agent.md#L61-L75) 的 `DaySessionState` 缓存工程设计，确保整日由静到动、只追加不改前缀：

```mermaid
flowchart LR
    subgraph Prefix["整日逐字节锁定区（命中 prompt_cache_key 前缀缓存）"]
        TOOLS["恒定工具与思考：11 或 12 个原生工具定义 + 恒定 thinking"]
        SYS["messages[0] system：整场恒定的系统层（23 或 24 条规则）"]
        U_ROLE["messages[1] 头部：人设层（统一 Role，整场运行不变）"]
        U_CTX["messages[1] 中前部：记忆层（可查 + initial_state.prior_facts + 零点近三天，日内不变）"]
        U_DYN["messages[1] 尾部：开场快照（待办层 + 工具层 + 环境层 + 进度层）"]
        TOOLS --> SYS --> U_ROLE --> U_CTX --> U_DYN
    end

    subgraph Delta["日内只追加差量区（严禁插入额外的 role:user 消息）"]
        T1["沙盒内零耗时回合：lookup_targets / search_memory / conclude_activity 即时返回 tool 差量"]
        T2["跨唤醒与子会话恢复：追加配对 role:tool 差量（今天_append · changes · events_append）"]
        T1 --> T2
    end

    subgraph Boundary["容量与跨日边界"]
        COMP["日内 Compaction（达 compact_trigger_tokens）：重建 messages[1]，头部人设层与历史基线原位保留"]
        MID["本地 00:00 跨日重置：执行 digest 与 plan_day，置 day_session = None（保留 assistant_threads）"]
    end

    Prefix --> Delta
    Delta -->|"触发阈值"| COMP
    Delta -->|"跨越午夜"| MID
```

### 3.3 全生命周期上下文注入时序与调用阶段矩阵

```mermaid
sequenceDiagram
    participant Config as persona.toml 与 config.toml
    participant Host as WorldMock 宿主与物理引擎
    participant Mid as 零点后台 digest / plan_day
    participant Life as 生活决策 日会话
    participant Filter as 按需内容过滤模型 content_filter
    participant Sub as 个人助手与搜索子会话

    Config->>Host: 启动纯加载：校验三维本体、起点快照与 800 汉字预算，初始化 Body / Sleep / Palate / Ledger
    Host->>Host: 确定性编译统一静态 Role（整场运行逐字节冻结）

    loop 每个模拟自然日
        Host->>Mid: 零点触发 日回顾 digest（统一 Role + 昨日核验足迹）与 零点计划 plan_day（统一 Role + prior_facts + current_goals + 当日排班）
        Mid-->>Host: 提交昨日回顾（更新近三天）与当日计划 DayPlan

        Host->>Life: 日会话首帧固定前缀：系统层 + messages[1]（人设层 -> 记忆层 -> 待办 -> 工具 -> 环境 -> 进度）
        loop 日内每次唤醒与事件边界
            opt 到期应用推送 app_push 或 人物打开内容应用 interact
                Host->>Host: 确定性粗召回 K 条候选（结合可选意图词与随机流）
                Host->>Filter: 隔离轻量调用（约 1.5k tokens）：当前日期时刻 + 通道模式 + 近期记忆 + K 条候选
                Filter-->>Host: 返回合格单条推送或本轮连播短队列（不合格则沿随机流 Reroll 下一批 K 条）
                Host->>Host: 经事实守卫核验真实 content_id 并同步提交世界状态与事件
            end
            Host->>Life: 追加配对 role:tool 差量消息（今天_append · 环境/工具 changes · 推送与活动结果）
            Life-->>Host: 沙盒内只读/控制调用，或提交新活动与关系看法（按 relationships.person 校验）
            opt 发起 search_world 或 ask_assistant 挂起
                Host->>Sub: 搜索子会话零人设仅传 SearchCatalogView；个人助手传统一 Role + 跨日历史 + 实时环境快照
                Sub-->>Host: 经事实守卫结算结果并经配对 role:tool 恢复原日会话
            end
        end
        Host->>Host: 达阈值时执行日内 Compaction；跨本地 00:00 重置 day_session = None
    end
```

| 序号 | 模型调用阶段 | 注入的 Harness 通道 | 消费的源数据 | 精确触发与填充时机 | 缓存与隔离原则 |
| --- | --- | --- | --- | --- | --- |
| 1 | `生活决策`（`action`） | `Role` + `Context` + `Environment` | 统一静态 `人设层`；`initial_state.prior_facts` + `近三天` + `今天`；物理/味觉/排班实时投影与可用工具 | 每日首唤醒建 `[system, init_user]` 固定前缀；后续唤醒与子会话恢复只追加 `role: "tool"` 差量 | 全天命中 `prompt_cache_key`；原始超参永不裸写进静态人设 |
| 2 | `零点计划`（`plan_day`） | `Role` + `Context` + 当日 `Environment` | 与 `生活决策` **逐字节相同**的静态 `人设层`；`initial_state.prior_facts` + 可选 `initial_state.current_goals` + 昨日经历与未结订单；当日 `[sociology.work_schedule]` 排班 | 每日本地 `00:00` 在 `日回顾` 完成后单次调用 | 规划与执行人设 100% 同源；人物不提前知道外部突发新闻 |
| 3 | `日回顾`（`digest` · `day`） | `Role` + 当日核验事实 | 与 `生活决策` **逐字节相同**的静态 `人设层`；当日按饮食/工作/生活归类的真实已提交事件 | 跨本地零点对昨日足迹单次调用 | 统一人物视角沉淀回顾，供次日 `近三天` 使用 |
| 4 | `月回顾` / `年回顾`（`digest` · `month/year`） | 仅下级回顾（**零人设注入**） | 对应月份或年份的已登记下级回顾文本 | 跨月、跨年零点触发 | 严格隔离静态人设 |
| 5 | `个人助手子会话`（`assistant`） | `Role` + 跨日对话 + 实时 `Environment` | 与 `生活决策` **逐字节相同**的静态 `人设层`；`assistant_threads`；实时位置、余额、排班、待办与只读工具 | `ask_assistant` 到期结算时刻调用，结果经 `tool` 差量回传 `日会话` | 隔离长对话不污染主 `日会话`，同时人格背景零偏差 |
| 6 | `搜索子会话`（`search`） | 仅搜索意图与只读目录（**零人设注入**） | 搜索请求词与隔离 `SearchCatalogView` | `search_world` 到期结算时刻调用，结果经 `tool` 差量回传 `日会话` | 隔离人设偏置，保证客观报价与同城检索准确 |
| 7 | `内容过滤重抽`（`content_filter`，新增） | 独立无状态轻量调用（**不污染主会话**） | 当前本地日期时刻、通道模式（被动推送 vs 主动打开+意图）、精简画像、截至当刻近期记忆摘要、可选简短 `world_context`、当批粗召回的 `K` 条候选 | 仅在到期 `app_push` 与发起 `内容应用` `interact` 时按需触发；播放连播队列中途零调用 | 恒定 `O(1)` 短上下文（约 `1.5k` tokens），支持路由至轻量高速模型档，100% 过 `Fact Guard` |

---

## 4. 面向百 GB 级环境的按需内容过滤与重抽机制（Recall-K + LLM Filter/Reroll）

当环境内容库从几百条扩展到几十上百 GB（百万级真实/合成社交媒体帖子、视频、热榜与日程）时，**任何依赖「人工逐条标门禁」「手写 Python 正则脚本」或「每日零点把全库塞进大模型上下文」的方案都会在规模化下彻底失灵**。

借鉴工业界大规模信息流推荐系统的 **「确定性粗召回 + 轻量模型精排过滤」两阶段范式**，并直接对齐 `WorldMock` 现有 [run_host.py](file:///d:/code/WorldMock/src/worldmock/runtime/lifecycle/run_host.py#L197-L230) 中 `SearchSessionRunner` 的异步隔离屏障架构，本提案在 **内容消费与推送触发的瞬间** 执行按需小批量过滤与重抽：

```mermaid
flowchart LR
    TRIG["触发点：到期 app_push 或 人物打开内容应用 interact（含可选意图）"] --> RECALL["粗召回层（确定性 O(1)/索引）：按随机流与可选意图词从目录/海量库取 K=12 条候选"]
    RECALL --> JUDGE["后台隔离轻量模型 content_filter（约 1.5k tokens）：核验当前日期 · 因果历史 · 推送/主动语义 · 防重复"]
    JUDGE --> CHECK{"本批存在合格内容？"}
    CHECK -->|"否，且重抽次数 < max_rerolls"| REROLL["沿同一确定性随机流拉取下一批不重复的 K 条重新过滤"]
    REROLL --> JUDGE
    CHECK -->|"否，已达重抽上限"| EMPTY["app_push 本轮静默不推；主动打开返回暂无契合新内容，绝不强塞错乱内容"]
    CHECK -->|"是"| GUARD["事实守卫 Fact Guard：核验返回 ID 严格属于本批 K 个真实 content_id 闭集"]
    GUARD --> COMMIT["主线程同步提交：app_push 落单条推送；主动打开若为单次目的只给 1 条不连播，若为休闲刷流给 3 至 5 条已审短队列供 autoplay 零调用顺播"]
```

### 4.1 关键机制设计

- **恒定 `O(1)` 上下文，天然扩展至百 GB 语料库**：无论底层语料是 `473` 条 JSONL 还是 `500 GB` 的分片数据库/全文检索索引，粗召回层每次只提取 `K = 12` 条紧凑候选（每条仅含 `content_id`、标题、摘要、历史已完成轮数，整批约 `800` tokens），加上当前日期时刻、精简画像与近期记忆摘要，单次过滤调用总输入稳定控制在 **`1.5k` tokens 以内**，可路由至极快且低成本的小模型档（`[model_routing].content_filter`）。
- **实时精确到秒的因果防错与防重复**：与「零点只算一次」不同，按需过滤直接读取**截至当前这一秒**的真实记忆与候选条目的 `completed_rounds`——哪怕模拟人上午刚转发实验室招募、下午就打开微信，过滤模型也能实时看到上午已转发的记录；一旦删除动作完成（`completed_rounds >= 1`），后续任何一次召回看到「一次性删动态已完成」都会直接过滤掉，绝不重演重复删除二十余次。
- **按通道语义彻底切分「被动推送」与「主动操作」**：
  - **`应用推送` 模式（`app_push`）**：提示词明确要求只放行「外部平台会主动推送给用户的时效信息或常青推荐」（如热榜新闻、开播通知、日程临近提醒、日常视频）；凡属「删除自己动态」「查询打车上下客点」「设置一次性闹钟」「查看订单票夹」等用户主动发起的操作，无论目录里历史 `pushable` 标成什么，一律直接过滤并触发 Reroll。
  - **`主动打开应用` 模式（`interact`）**：结合人物当次打开应用的目的（可选 `detail` 意图词或当轮自述意图）：
    - **目的性单次操作**（如「删掉朋友圈招募动态」「查本周飞书日历」）：粗召回层先用轻量词面/全文索引把高相关条目置顶进 `K` 条候选，模型过滤层核验前置因果成立后**仅返回单条 `[target_id]` 且不附带连播队列**——做完即自然停下等人物收尾，根治打开一次飞书连刷六条日程的问题。
    - **休闲刷信息流**（如「夜里刷会 B 站/知乎放松」）：模型过滤层从本批 `K` 条中筛除错时、因果未达及主动操作类条目，一次性返回 **`1` 至 `5` 条有序已审短队列** 挂在当次 `ActivityState` 上；后续 [interact.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/activities/content/interact.py#L185-L218) 的 `_autoplay` 直接顺着已审队列播完即止，**播放中途零额外模型调用**。
- **可选极简外部世界背景（`world_context`）**：若某次模拟包含强历史日期绑定的热点（如四月关税事件），可在 `config.toml` 提供几行可选 `world_context` 传给 `content_filter`（数字人不可见）；不写时模型依然可凭条目自身日期语义与当前模拟日期完成过滤。
- **确定性检查点与严格失败边界**：所有过滤结果经 `Fact Guard` 核验必须严格落在当次粗召回的 `K` 个 `content_id` 闭集内；校验失败走协议重试，耗尽按引擎失败即失败原则抛 `ProtocolError`（不静默兜底强推不合格内容）；最终选中的 `content_id` 与短连播队列随事件与 `ActivityState` 原子写入 SQLite 检查点，主 `日会话` 上下文零污染、`前缀缓存` 100% 不受干扰。

### 4.2 四种环境过滤路线横向对比

| 序号 | 评估维度 | Python 正则打包脚本（现状） | 零点全量世界编排（已淘汰） | 离线构建期全量打标 | **消费/推送时按需召回 + 模型过滤重抽（本方案）** |
| --- | --- | --- | --- | --- | --- |
| 1 | 百 GB 级海量语料扩展性 | **极差**：正则与特判随语料规模爆炸失控 | **不可行**：`O(N)` 全库塞不进上下文窗口 | **差**：每次更新海量库都要全库重标且受静态死日期制约 | **极佳**：恒定 `O(1)` 上下文（约 `1.5k` tokens），语料 500 GB 也不涨开销 |
| 2 | 人工与脚本维护成本 | **极高**：近四千行打地鼠脚本，每换一批人就翻车 | 低 | 中（需维护离线编译与目录新契约） | **极低**：`catalog/` 维持 `format_version = 9` 零改动，原始语料直接可用 |
| 3 | 秒级动态因果（如同日先发后删、反事实漂移） | **做不到**（跨应用与动态时间漂移全失效） | 仅能隔日生效，同日内先发后删管不住 | 静态死日期无法适应轨迹漂移与反事实分支 | **实时精确到秒**：每次触发直接核验截至当刻真实记忆与消费轮数 |
| 4 | 主 `日会话` `前缀缓存` 影响 | 无影响 | 无影响 | 无影响 | **零污染**：独立异步隔离调用，可路由至廉价高速小模型，播放连播队列中途零调用 |
| 5 | 单次打开应用精准命中与防乱连播 | 盲抽 + 无脑连播 6 条 | 仍无法解决打开应用乱抽 | 需额外改工具层 | **一次闭环**：单次目的返回 1 条不连播，休闲刷流返回已审短队列 |

---

## 5. `uid_25` 重构前后完整对照示例

### 5.1 重构前后综合对比

| 序号 | 维度 | 现行实现（`schema_version = 5` + 正则脚本） | 本提案（三维本体 + 起点快照 `schema_version = 6` + Harness 编排 + 按需过滤重抽） |
| --- | --- | --- | --- |
| 1 | `persona_25.toml` 清晰度与长期稳定性 | 145 行、`28` 顶层键 / `43` 叶字段，五处重复写熬夜与知乎，本体与初值混排 | 约 70 行、三维静态本体（生理 / 心理 / 社会）与起点状态快照解耦，严格一一对应大五与人文社科构念，换月份复跑本体零改动 |
| 2 | 上下文一致性与缓存 | 规划与执行各看一半人设；静态作息文本与物理睡眠引擎打架 | 全阶段逐字节共享统一 `Role`（`<= 800` 汉字）；超参绝不裸写进静态文本；`日会话` 吃满 `前缀缓存` |
| 3 | `content-catalog.jsonl` 维护量 | `473` 条内容需靠近四千行脚本打补丁仍频繁翻车 | **零行修改**：`catalog/` 原封不动，消费与推送时按需召回 `K = 12` 条由 `content_filter` 实时过滤重抽 |
| 4 | 未来扩展至百 GB 语料 | 正则脚本与人工配置彻底崩溃 | 粗召回换接全文/向量索引即可无缝扩展，过滤模型始终只看 `K` 条 |

### 5.2 重构后的 `persona_25.toml` 完整示例（`schema_version = 6`）

```toml
schema_version = 6
agent_id = 25
name = "林奕聪"

# 生理本体（跨时间不变：躯体基线、双过程睡眠节律、进食节律；constitution 严禁写睡眠钟点）
[physiology]
age = 21
mass_kg = 68.0
chronotype_midsleep = 5.2
sleep_need_hours = 7.0
lunch_window = ["12:00", "13:30"]
dinner_window = ["19:00", "21:00"]
constitution = "春季花粉季易过敏性鼻塞，用药前先查适应症；日常体力活动水平低，体育爱好以观赛为主、极少亲自上场。"

# 心理本体（跨时间不变：动力学参数、大五特质、价值观与压力应对、领域品味）
[psychology.drives]
social_need_growth_per_hour = 0.04
repeat_fatigue = "low"
familiar_attachment = "medium"

[psychology.traits]
openness = "高：热衷追踪NLP幻觉检测前沿、时政财经深度分析与摄影定焦器材"
conscientiousness = "中偏弹性：作息偏晚，依赖飞书日历与成串设置一次性闹钟兜底日程"
extraversion = "低：内倾克制，偏爱独处沉浸看赛听歌"
agreeableness = "中高：乐于配合实验室同门转发招募，熟人互动温和"
neuroticism = "低：情绪平稳，遇不确定事项习惯先检索长文或问智能助手求证"

[psychology.adaptations]
values = "日常外卖精算神券膨胀凑满减，千元器材反复比价缓付，但愿为核心热爱（KPL线下门票）果断买单"
coping = "夜间靠循环粤语流行歌与看KPL直播及二路解说抽离减压；压力大时刷知乎热榜读完长回答"

[psychology.preferences]
food = ["潮汕牛肉火锅", "校园周边平价外卖", "连锁快餐"]
content = ["KPL电竞与二路解说", "粤语流行（Dear Jane、张天赋、陈奕迅）", "知乎时政财经", "WTT乒乓球赛事与技术帖", "人像定焦镜头"]
apps = ["哔哩哔哩", "知乎", "QQ音乐", "小红书", "美团", "猫眼"]

# 社会本体（跨时间不变：社会身份、居住背景、空间出行、互动规范、制度排班、关系网络）
[sociology]
occupation = "清华大学本科四年级在读（THUIR实验室NLP科研）"
living_arrangement = "北京高校学生公寓集体宿舍，粤闽潮汕亲缘背景"
home_location = "紫荆公寓宿舍"
mobility = "市内休闲偏自驾并提前查停车与限行，跨省探亲偏铁路12306比价"
social_style = "朋友圈与社区以点赞投币表态、极少评论；定期清消息红点并删过期动态，常借微信音乐状态轻量表达"

[sociology.work_schedule]
workplace = "THUIR实验室"
weekly.mon = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.tue = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.wed = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.thu = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.fri = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
exceptions = { "2025-04-04" = [], "2025-04-14" = [] }

[[sociology.relationships]]
person = "实验室同学"
role = "THUIR实验室同门"
closeness = "strong"
channels = ["微信", "飞书"]

[[sociology.relationships]]
person = "助教"
role = "课程与科研学长"
closeness = "weak"
channels = ["微信"]

# 模拟起点快照（仅在 t = start_time 生效一次：初始水位、开跑前客观事实、当下阶段目标；严禁写永久待办指令或未来突发新闻）
[initial_state]
location = "紫荆公寓宿舍"
balance_fen = 880000
energy_kcal = 2200.0
sleep_debt_hours = 1.5
relaxation_need = 0.45
social_need = 0.30
prior_facts = [
  "2025-03-05 曾在微信朋友圈帮THUIR实验室转发大语言模型对话满意度实验招募动态。",
  "猫眼票夹存有2024年KPL总决赛旧票与已购妥的2025-04-13 KPL春季赛北京主场单场票。",
  "开跑前已在淘宝与12306检索比价过铭匠75mm F2镜头、UV镜及粤闽南下探亲兼逛福建土楼路线。",
]
current_goals = "春季学期毕设与实验室科研并行：三月下旬准备毕设汇报与大组会，清明假期择机逛城区公园并决定是否购入镜头，四月十三日赴主场看KPL线下赛。"
```

### 5.3 `uid_25` 六类故障在新机制下的闭环表现

| 序号 | 原故障场景 | 新机制触发路径与处理结果 |
| --- | --- | --- |
| 1 | 高频去气膜馆打乒乓球 | `[physiology].constitution` 进入全阶段统一的静态 `Role`，白天 `生活决策` 明确知道「以观赛为主、极少亲自上场」，不再违背人设高频打球 |
| 2 | 实验招募未转发先删 & 重复删 23 次 | 开跑前 `[initial_state].prior_facts` 写明 `03-05` 已转发；首日被 `app_push` 召回到删动态时，`content_filter` 识别其为主动操作直接过滤 Reroll；当人物主动去微信删动态时返回单条不连播并写入记忆，之后再次召回见 `completed_rounds >= 1` 与删除记忆即永久过滤 |
| 3 | 四月关税热榜三月中旬逆序提前消费 | 三月知乎推送或打开召回到「4月美股重挫黄金下跌 / 加征关税84%」时，`content_filter` 对照当前模拟日期 `2025-03-xx` 直接剔除并 Reroll 常青知乎回答；至四月上旬再按日期与已读历史顺次放行 |
| 4 | 首日 `08:00` 睡梦中推送五周后打车点 | `issue_app_push` 粗召回命中 `amap-southeast` 时，`content_filter` 识别「查询打车上下客点」属用户主动查询而非平台推送，立即剔除并 Reroll 合格推荐内容 |
| 5 | 打开一次飞书 15 分钟连播六条未来日程 | 人物主动查飞书日历时，`content_filter` 识别为单次功能查阅且剔除未到期的清明日程，仅返回当周日历 `1` 条、不挂连播队列，查完即停 |
| 6 | 鼻塞查药与校医院挂号指南倒置 | 未有鼻塞发作或查氯雷他定记忆前，`content_filter` 不主动推送高强因果承接的校医院挂号指南；待花粉季查药记忆产生后再自然放行 |

---

## 6. 影响模块、契约演进与待裁决事项

### 6.1 契约版本演进（零向后兼容，直接删除旧代码）

遵循「不保留向后兼容、不写兼容层、不写迁移脚本、不写静默兜底」原则，一次性推进版本并清理过时实现：

| 序号 | 契约常数与源码位置 | 变更前 | 变更后 | 同步删除的过时代码与字段 |
| --- | --- | --- | --- | --- |
| 1 | `PersonaConfig.schema_version`（[models.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/models.py#L157)） | `5` | `6` | 删除 `BodyInitialConfig`、`Identity`、`HabitDeclaration`、`Tastes`、五个静态钟点窗口、[persona_card.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_card.py)、[persona_text.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_text.py) |
| 2 | `RunConfig.schema_version`（[models.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/models.py#L333)） | `5` | `6` | `MODEL_STAGES` 增加 `"content_filter"`；增加可选 `world_context` 与校验重试预算 |
| 3 | `CatalogManifest.format_version`（[models.py](file:///d:/code/WorldMock/src/worldmock/resource_engine/catalog/models.py#L67)） | `9` | **保持 `9` 不变** | 冻结目录格式零改动，无需在百 GB 级目录上人工打标 |
| 4 | `RULES_VERSION`（[constants.py](file:///d:/code/WorldMock/src/worldmock/exchange_engine/definitions/constants.py#L7)） | `11` | `12` | 标记统一 `Role`（`800` 汉字预算）与按需内容过滤重抽规则生效 |
| 5 | `RUN_MANIFEST_SCHEMA_VERSION`（[identity.py](file:///d:/code/WorldMock/src/worldmock/state/identity.py#L21)） | `10` | `11` | 清理已退役相关度排序遗留的 `persona_habit_responses`（[runner.py](file:///d:/code/WorldMock/src/worldmock/runtime/lifecycle/runner.py#L441-L444) 与 [native_day.py](file:///d:/code/WorldMock-Dataset/tools/native_day.py#L429)） |
| 6 | `WORLD_SCHEMA_VERSION`（[world.py](file:///d:/code/WorldMock/src/worldmock/state/world/world.py#L22)） | `21` | `22` | 在应用 `ActivityState` 持久化本轮已审连播短队列，保证 `_autoplay` 零调用且检查点恢复逐字节一致 |

### 6.2 受影响模块清单

| 序号 | 所属仓库 | 模块路径 | 改动职责 |
| --- | --- | --- | --- |
| 1 | `WorldMock` | [models.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/models.py)、[environment.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/environment.py)、[warnings.py](file:///d:/code/WorldMock/src/worldmock/configuration/inputs/warnings.py) | 定义 `PersonaConfig`（`schema_version = 6`：三维本体 + `[initial_state]`）与 `RunConfig`（`schema_version = 6`，含 `content_filter` 路由与可选 `world_context`）；校验统一静态 `Role` 不超 `800` 汉字；更新媒体告警扫描至 `psychology.preferences` |
| 2 | `WorldMock` | [persona_card.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_card.py)、[persona_text.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/persona_text.py)、[work_schedule.py](file:///d:/code/WorldMock/src/worldmock/configuration/persona/work_schedule.py) | 删除 `persona_card.py` 与 `persona_text.py`；更新 `work_schedule.py` 读取 `[sociology.work_schedule]` 的 `mon..sun` 与 `"HH:MM"` |
| 3 | `WorldMock` | [life_agent.py](file:///d:/code/WorldMock/src/worldmock/agents/life_agent.py)、[life_persona.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_persona.py)、[life_prompt.py](file:///d:/code/WorldMock/src/worldmock/agents/prompt/life_prompt.py)、[setup.py](file:///d:/code/WorldMock/src/worldmock/runtime/framework/setup.py) | 从三维本体确定性装配全阶段共享的静态 `人设层`；关系看法白名单直接读取 `[[sociology.relationships]]` 的 `person` 列表；保持 `DaySessionState` 前缀缓存布局 |
| 4 | `WorldMock` | [memory_layer.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/observation/layers/memory_layer.py)、[day_plan_inputs.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py)、[memory_digest.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/evidence/memory_digest.py)、[assistant_activity.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) | 四阶段逐字节共享同一静态 `Role`；`记忆层` 注入 `[initial_state].prior_facts`；`零点计划` 注入 `prior_facts` 与可选 `current_goals` |
| 5 | `WorldMock` | [world_setup.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/world/world_setup.py)、[body.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body.py)、[body_config.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/body/body_config.py)、[environment_layer.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/observation/layers/environment_layer.py)、[workday.py](file:///d:/code/WorldMock/tools/analysis/behavior/workday.py) | 切换至 `[physiology]`、`[psychology.drives]`、`[sociology]` 与 `[initial_state]` 读取路径；`workday.py` 保留基于 `[sociology.work_schedule]` 的 `leave_vs_shift_end_minutes` 等考勤指标，移除遗留 `leave_vs_window_minutes` / `arrive_home_vs_window_minutes` 窗口偏离列 |
| 6 | `WorldMock` | [run_host.py](file:///d:/code/WorldMock/src/worldmock/runtime/lifecycle/run_host.py)、[content_select.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/activities/content/content_select.py)、[interact.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/activities/content/interact.py)、[app_push.py](file:///d:/code/WorldMock/src/worldmock/simulation_engine/scheduling/callbacks/app_push.py) 及新增隔离 `content_filter` 会话模块 | 在 `RunHost` 异步屏障层接入按需粗召回 `K` 条 + `content_filter` 模型过滤与 Reroll 闭环，经 `Fact Guard` 核验后把单条推送或本轮已审连播短队列同步提交至 `LifeEngine` |
| 7 | `WorldMock` | [04-simulation-engine.md](file:///d:/code/WorldMock/docs/design/04-simulation-engine.md)、[06-agent.md](file:///d:/code/WorldMock/docs/design/06-agent.md)、[08-configuration.md](file:///d:/code/WorldMock/docs/design/08-configuration.md)、[09-io-formats.md](file:///d:/code/WorldMock/docs/design/09-io-formats.md) 及测试夹具 | 同步更新模块设计文档与测试夹具 |
| 8 | `WorldMock-Dataset` | [native_day.py](file:///d:/code/WorldMock-Dataset/tools/native_day.py) 与授权验证环境包（如先改 `uid_25` 端到端验证） | 移除 `persona_habit_responses` 死引用；升级人设表至 `schema_version = 6` 并在 `config.toml` 配置 `content_filter` 路由（**`catalog/` 目录无需手工改动**） |

---

### 6.3 需要您裁决的设计事项

进入正式开发规格（`WorldMock/docs/dev/` 归档）与编码实现前，请确认以下落地边界：

#### 主动打开内容应用时的意图输入方式
- **前因后果**：人物打开微信或浏览器时，可能是「随手刷信息流」，也可能是「带着明确目的去删某条动态或查某张票」。粗召回层和模型过滤层需要知道人物此刻的目的，才能在百 GB 级语料里把目标动作精准捞进 `K = 12` 条候选并单条返回不连播。
- **选项对比**：
  - **推荐选项：为 `内容应用` 的 `interact` 动作开放可选简短 `detail` 意图短语（闲逛传 `null`，有明确目的时填如 `"删除实验室招募动态"`）** — 优点：意图信号显式精准，粗召回可直接做关键词/索引命中提升，且一眼区分「休闲刷流」与「单次目的操作」；缺点：需小幅更新 `interact` 参数说明与工具校验单测。
  - **备选选项：维持 `detail = null` 不改工具签名，由引擎自动截取人物当轮回复正文 `self_note` 与最近目标作为过滤上下文** — 优点：主循环工具定义零改动；缺点：`self_note` 在某些回合可能为空或偏泛，粗召回阶段难以精准构造检索词。

#### 粗召回批次大小与最大 Reroll 轮数的归属
- **前因后果**：按需过滤需要确定每批粗召回条数（建议 `K = 12`）与最大重抽轮数（建议 `R = 3`）。[08-configuration.md](file:///d:/code/WorldMock/docs/design/08-configuration.md#L173) 遵循「运行常数随代码身份冻结，不增加多余配置层」原则。
- **选项对比**：
  - **推荐选项：作为引擎固定规则常数（`CONTENT_FILTER_BATCH_SIZE = 12`、`CONTENT_FILTER_MAX_REROLLS = 3`），随 `RULES_VERSION` 冻结** — 优点：不给 `config.toml` 增加多此一举的调参负担，实验口径全网一致；缺点：若需调大单批条数须改引擎常数。
  - **备选选项：暴露为 `config.toml` 可选配置键** — 优点：不同规模环境包可自由调节召回宽度；缺点：增加配置面复杂度与校验分支。

#### 端到端验证的先行改造范围
- **前因后果**：本次重构涉及 `PersonaConfig` 与 `RunConfig` 升至 `schema_version = 6`，不需要为了验证架构一次性重刷数据仓里全部历史旧包。
- **选项对比**：
  - **推荐选项：在 `WorldMock` 完成引擎与核心测试闭环后，先仅升级 `uid_25` 单个环境包并跑通完整复跑对比，验收通过后再按需扩展其他环境包** — 优点：严格遵循「先跑通最小的端到端版本」，以最小成本用 `uid_25` 真实长周期运行直接对比六类历史故障是否全部消除；缺点：其余旧包在未升级前暂用原检出运行。
  - **备选选项：同步将 `0009-20-person-cluster` 全部二十人包与老五人包一次性批量升级至 `schema_version = 6`** — 优点：全仓包格式立即完全统一；缺点：初期改造成本成倍放大，若 `uid_25` 实测发现细微调优项还需二次全量返工。
