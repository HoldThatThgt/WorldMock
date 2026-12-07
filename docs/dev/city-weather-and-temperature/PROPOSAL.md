# 分城真实气象与昼夜连续气温提案

- 状态：已冻结。所有者 2026-12-07 确认全部事项按建议采纳；本文记录提案定稿，现行规则以对应模块设计为准
- 关联议题：[Issue #22 分城真实气象与昼夜温度建模](https://github.com/HoldThatThgt/WorldMock/issues/22)
- 基线提交：`3087ad82`（`RULES_VERSION = 9`、环境目录 `format_version = 8`、`WORLD_SCHEMA_VERSION = 20`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`EXPORT_SCHEMA_VERSION = 12`）
- 相关模块设计：[交换引擎](../../design/02-exchange-engine.md)、[资源引擎](../../design/03-resource-engine.md)、[模拟引擎](../../design/04-simulation-engine.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[配置](../../design/08-configuration.md)、[状态与序列化](../../design/09-io-formats.md)
- 证据范围：议题的天气抽样来自 `WorldMock-Dataset/environment/0009-20-person-cluster` 二十名独立用户三十天（`2025-03` 至 `2025-05`）冻结模拟导出，下游需求来自 `LabelKit-DataSet` Issue #10 真实世界感知日志（`perception.jsonl`）分钟级天气与整数摄氏温度提取链路；引擎代码层面的陈述全部按基线提交 `3087ad82` 逐处核对。

## 人物与下游今天看到怎样的天气

今天在 WorldMock 的世界里，天气只是一张用来折减走路和外卖配送速度的五档系数表。每天零点一过，引擎不看城市在哪条纬度、也不看日历是阳春四月还是隆冬腊月，直接用随机数从「晴、多云、小雨、大雨、雪」五种天气里等概率抽一个贴给每座城市。于是人物住三四月的深圳或香港时，平均每隔几天就会在环境层看到一个「雪」字；至于外面到底是零下五度还是二十八度，引擎里完全没有摄氏温度的概念，人物既分不清早晚温差，也没法因为天气冷热调整出门打算或点冷饮热食。

下游数据集同样卡在这个口子上：一方面，如果要把模拟轨迹对齐真实世界感知日志所需的分钟级天气和摄氏温度，模拟随机抽出来的「四月深圳下雪」会和真实历史实况的二十六度迎面相撞，逼着下游自己维护临时气候近似公式；另一方面，正式导出没有独立的气象表，下游想取每日天气就得逐行扫描单人动辄数 GB 的系统事件流——而且因为排程从起始时刻后六十秒开始，起始日当天连一条天气事件都没有写进事件流。

```mermaid
flowchart TD
    RNG["每天零点按随机流 1/5 等概率硬抽五种天气"] --> SNOW["华南春夏季频繁下雪\n如深圳 8 天/月、香港 7 天/月"]
    NOTEMP["全链路无日极值与昼夜连续气温"] --> OBS["人物环境层与子会话只见中文天气名\n无法感知寒暑与早晚温差"]
    SNOW --> PARADOX["下游对齐历史实况出现物理悖论\n四月下雪日 vs 实况 26 ℃"]
    NOTEMP --> PARADOX
    DAY1["排程从 start + 60s 开始\n起始日事件流无 weather 事件"] --> SCAN["下游被迫扫描数 GB events.jsonl\n且仍需自建气候近似公式"]
```

逐处核对基线提交 `3087ad82` 源码，议题定位与补充查出的架构盲点如下：

| 序号 | 议题定位与补充核对项 | 现行代码事实 | 核对结论 |
| :---: | :--- | :--- | :--- |
| 1 | 气象常数表 | [constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py) 的 `WEATHER_FACTORS` 按等概率定义五类天气与速度系数，无城市、季节先验与温度约束 | 属实 |
| 2 | 每日天气生成 | [weather.py](../../../src/worldmock/simulation_engine/scheduling/clock/weather.py) 的 `register_daily_weather` 按 `weather:{city_id}:{date}` 从五种天气均匀抽样，不产生任何温度 | 属实 |
| 3 | 世界状态模型 | [world.py](../../../src/worldmock/state/world/world.py) 的 `WorldState.weather_by_date` 类型锁死为 `dict[str, dict[str, str]]`，且 [effects.py](../../../src/worldmock/simulation_engine/scheduling/clock/effects.py) 与 [context.py](../../../src/worldmock/simulation_engine/world/context.py) 均只按当天读取 | 属实，且若不改变状态归属，跨零点插值在首日十五点后就会因次日尚未登记而缺键 |
| 4 | 人物观察与子会话 | [environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py)、[search_activity.py](../../../src/worldmock/simulation_engine/activities/search/search_activity.py) 与 [assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 只传中文天气名；[observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py) 的环境层差量白名单与 [prompt_schemas.py](../../../src/worldmock/agents/prompt/prompt_schemas.py) 均未含温度键 | 属实，且差量白名单与 Schema 必须同步放行 |
| 5 | 排程起止与事件录制 | [compile.py](../../../src/worldmock/simulation_engine/scheduling/clock/compile.py) 从 `start + 60` 秒起排程，只写本地午夜零点的 `weather` 事件；[environment_events.py](../../../src/worldmock/recording_engine/events/environment_events.py) 对天气事件六个键严格闭集校验 | 属实，且首日与未过午夜的运行在事件流中缺当日天气，事件流也不含前后扩窗日 |
| 6 | 正式导出工件 | [export.py](../../../src/worldmock/recording_engine/export/export.py) 的 `EXPORT_ARTIFACTS` 仅包含六张表，没有独立气象工件 | 属实 |

## 这次改什么，不改什么

这次把「气象真值从哪来」和「任意时刻的气温怎么算」统一收回环境目录视图与确定性规则，同时把变化严格锁在气象输入、气温求值、观察呈现与导出工件四层之内：

- **改的部分**：将 `catalog/weather.jsonl` 纳入可选目录文件集合（`OPTIONAL_CATALOG_FILES`，整表全有或全无）。环境包配置了非空 `catalog/weather.jsonl` 时，采用其固化的分城逐日真实历史天气条件、`日最低气温`与`日最高气温`并通过两级门禁；未配置或零行时，由引擎按公历季节曲线、分城常驻温差与温度门控确定性合成各城逐日气象，彻底消除春夏季降雪和滥用大雨。两条路径在读取端汇入完全同一套 `Catalog` 逐日气象视图与跨零点分段半余弦插值；移除 `WorldState.weather_by_date`；在`环境层`（含日会话差量回执）、`搜索子会话`与`个人助手子会话`同步提供四舍五入后的整数`当前气温`；午夜天气`环境事件`补齐`日最低气温`与`日最高气温`；`正式导出`新增独立轻量的 `weather.jsonl` 主工件表并纳入双向认证。
- **不改的部分**：五种天气枚举与`出行与配送速度系数`表 `WEATHER_FACTORS` 不变；行程出发冻结起终两城较差速度系数、外卖下单冻结同城速度系数的计时计费规则不变；**气温只作为环境观察事实呈现给人物与子会话，不改动身体热量代谢、睡眠、放松需要或社交需要的任何数值公式，也不因气温拒绝任何活动**；运行期零外部网络请求不变。

```mermaid
flowchart LR
    CAT{"catalog/weather.jsonl\n是否在场且非空？"}
    CAT -->|"在场且非空"| GATE["两级准入门禁\n全城连续无断档 + 雪天低温\n+ 覆盖活跃日前后各扩一天"]
    CAT -->|"缺省或零行"| SYNTH["季节曲线 + 分城常驻温差\n+ 温度门控合成每日气象"]
    GATE --> VIEW["Catalog 统一逐日气象视图\ndaily_weather(city_id, local_date)"]
    SYNTH --> VIEW
    VIEW --> PURE["跨零点分段半余弦求值\nLocal 05:00 谷值 ↔ Local 15:00 峰值"]
    PURE --> OBS["人物环境层与日会话差量\n搜索子会话与个人助手子会话\n同步输出 weather + 整数 temperature_c"]
    VIEW --> EVT["午夜环境事件 weather\n记录条件、速度系数与日最低/最高温"]
    VIEW --> EXP["正式导出新增 weather.jsonl\n切出覆盖日前后各扩一天全城气象\n与事件流及冻结环境双向认证"]
```

## 环境目录气象表与整表可选合成排布

`catalog/weather.jsonl` 放入 [identity.py](../../../src/worldmock/resource_engine/catalog/identity.py) 的 `OPTIONAL_CATALOG_FILES`（与 `callbacks.jsonl`、`map.jsonl`、`travel-method.jsonl` 并列）；同时将 `CatalogManifest.format_version` 由 `8` 升至 `9`（扩大允许登记的目录文件闭集）、`RULES_VERSION` 由 `9` 升至 `10`，旧目录文件直接拒绝，不写兼容层。

`catalog/weather.jsonl` 在场且非空时，每行是一个严格 JSON 对象，闭合字段合同如下：

| 序号 | 字段 | 类型与取值域 | 语义与准入约束 |
| :---: | :--- | :--- | :--- |
| 1 | `city_id` | 非空白严格字符串 | 必须属于 `location.jsonl` 已登记城市集合 |
| 2 | `local_date` | 规范 ISO 日期串 `YYYY-MM-DD` | 必须满足往返格式校验且同城日期连续无断档 |
| 3 | `condition` | `"sunny"` / `"cloudy"` / `"light_rain"` / `"heavy_rain"` / `"snow"` | 与现有五种天气枚举闭集一致 |
| 4 | `min_temp_c` | 有限数值（`int` 或 `float`，拒绝布尔、`NaN`、`Inf`） | 当地当日最低摄氏温度，落在地球物理合理域 `[-60.0, 55.0]` |
| 5 | `max_temp_c` | 有限数值（`int` 或 `float`，拒绝布尔、`NaN`、`Inf`） | 当地当日最高摄氏温度，落在 `[-60.0, 55.0]` 且满足 `min_temp_c <= max_temp_c`；当 `condition == "snow"` 时须满足 `min_temp_c <= 2.0` |

整表严格执行**全有或全无**原则，严禁「只配部分城市或部分日期，缺漏处静默回退到合成」：

- **缺省或零行时（确定性合成路径）**：`catalog/weather.jsonl` 不存在或为零字节（零行）时，整份环境启用下述季节曲线与温度门控合成纯函数。配置加载阶段无需窗口覆盖检查（合成函数支持任意公历日求值），手写沙盒环境或临时用 `--stop-time` 调整窗口均无需补写气象表。
- **在场且非空时（严格准入路径）**：由上下两级门禁完整拦截错漏。目录登记门禁在 [admission.py](../../../src/worldmock/resource_engine/registration/admission.py) 执行（`validate_catalog_files` 与 `load_catalog` 共用，不读 `config.toml`），核验全部行按 `(city_id, local_date)` 严格升序无重复、出现的城市集合**精确等于** `location.jsonl` 已登记全部城市、每个城市覆盖完全相同的连续日期闭区间 `[catalog_min_date, catalog_max_date]`、数值范围、`min_temp_c <= max_temp_c` 与雪天低温阈值 `min_temp_c <= 2.0`。配置加载窗口覆盖门禁在 [environment.py](../../../src/worldmock/configuration/inputs/environment.py) 的 `load_environment` 执行，由 `config.toml` 算出活跃覆盖首日 `first_day = local_date(start_time)` 与末日 `last_day = local_date(stop_time - 1s)`，强制要求目录日期闭区间完整包含 `[first_day - 1 day, last_day + 1 day]`（允许目录存更宽超集，同一份冻结目录无需改哈希即可任意 `--stop-time` 缩窗运行）。

真实历史数据集环境包（如 `WorldMock-Dataset`）在自身编译阶段按城市经纬度从历史气象源固化实况至 `catalog/weather.jsonl`，并在数据集仓库发布门禁中要求 `catalog/weather.jsonl` 必须存在且非空；WorldMock 引擎运行期保持百分百离线、零外部网络请求。

### 不配 weather.jsonl 时的分城季节与温度门控合成规则

未配置 `catalog/weather.jsonl`（或文件为零行）时，引擎以 `Catalog` 加载期由运行种子派生的确定性随机根 `random_root = sha256(f"random:{seed}")`、城市标识 `city_id` 与目标本地日期 `local_date` 为纯函数输入生成每日气象（不依赖运行窗口起止时间，任意 `--stop-time` 缩窗都不会改变任何一城任何一天的天气与温度）。

先依据公历年积日 `y`（范围 `[1, 366]`）计算北半球温带季节年周期基线（一月下旬最冷约 `2 ℃`，七月下旬最热约 `28 ℃`）：

$$T_{\text{season}}(d) = 15.0 - 13.0 \cos\!\left(\frac{2\pi (y - 20)}{365}\right)$$

再叠加两项确定性随机量得到当日中枢气温，并按天气日较差与低温门控抽样当日天气条件：

- **分城常驻温差偏移**：由独立随机流 `weather-city:{city_id}` 抽取整次运行恒定的城市温差偏移，范围落在 `[-6.0, +6.0]`（单位 `℃`），使多城市环境在不依赖外部地理经纬度词典的前提下拥有稳定的城际冷暖地域差。
- **分城逐日微扰**：由随机流 `weather:{city_id}:{local_date}` 抽取当日微扰，范围落在 `[-3.0, +3.0]`（单位 `℃`），记当日中枢气温为季节基线、城市常驻偏移与逐日微扰之和。
- **温度门控抽取天气条件与日较差**：五类天气对应的日较差分别取晴 `10.0 ℃`、多云 `7.0 ℃`、小雨 `5.0 ℃`、大雨 `4.0 ℃`、雪 `5.0 ℃`。当日中枢气温不超过 `4.5 ℃` 时（此时降雪日最低温 `T_mean - 2.5 <= 2.0 ℃`，天然满足雪天低温硬约束），按 `{sunny: 0.35, cloudy: 0.35, light_rain: 0.10, snow: 0.20}` 抽取；当日中枢气温高于 `4.5 ℃` 时，`snow` 权重为零（春末夏秋绝不下雪），按 `{sunny: 0.40, cloudy: 0.32, light_rain: 0.20, heavy_rain: 0.08}` 抽取。
- **统一构造日气象条目**：取 `min_temp_c = round(T_mean - A(condition) / 2, 1)` 与 `max_temp_c = round(T_mean + A(condition) / 2, 1)`，夹在地球合理域 `[-60.0, 55.0]` 内，构造与实况路径完全同构的每日气象对象供运行期与导出直接读取。

## 跨零点连续昼夜温度场与单一状态归属

气温求值作为无状态纯函数归属[交换引擎](../../design/02-exchange-engine.md)，由运行期观察、子会话上下文与下游数据集投影共同复用，确保全链路不存在第二套温度公式。

在运行本地时区 `ZoneInfo(timezone)` 下，每个本地日期 `d` 定义两个极值锚点：清晨 `05:00:00` 锚定当日 `min_temp_c(d)`，午后 `15:00:00` 锚定当日 `max_temp_c(d)`。求任意时刻 `t` 的连续温度时，先把 `t` 换算为本地日历日 `d`，定位左右紧邻的两个锚点 `(t_0, T_0)` 与 `(t_1, T_1)`（将锚点本地时刻转换到 UTC 纪元秒以保证跨夏令时依然单调递增）：

| 序号 | 本地时刻所处时段 | 左锚点 `(t_0, T_0)` | 右锚点 `(t_1, T_1)` |
| :---: | :--- | :--- | :--- |
| 1 | `00:00:00 <= local(t) < 05:00:00` | 昨日 `d - 1` 的 `15:00:00` 峰值 `max_temp_c(d - 1)` | 今日 `d` 的 `05:00:00` 谷值 `min_temp_c(d)` |
| 2 | `05:00:00 <= local(t) <= 15:00:00` | 今日 `d` 的 `05:00:00` 谷值 `min_temp_c(d)` | 今日 `d` 的 `15:00:00` 峰值 `max_temp_c(d)` |
| 3 | `15:00:00 < local(t) < 24:00:00` | 今日 `d` 的 `15:00:00` 峰值 `max_temp_c(d)` | 明日 `d + 1` 的 `05:00:00` 谷值 `min_temp_c(d + 1)` |

在区间 `[t_0, t_1]` 上执行分段半余弦插值得到连续摄氏温度，再按标准四舍五入进位得到整数`当前气温`：

$$T_c(t) = \frac{T_0 + T_1}{2} - \frac{T_1 - T_0}{2}\cos\!\left(\pi \cdot \frac{t - t_0}{t_1 - t_0}\right), \qquad t \in [t_0, t_1]$$

$$T_{\text{int}}(t) = \left\lfloor T_c(t) + 0.5 \right\rfloor$$

在 `00:00:00` 跨日瞬间，昨日晚段与今日凌晨段共享同一对相邻锚点 `(昨日 15:00, 今日 05:00)`，温度曲线跨零点一阶连续、零跳变；取整使用明确的 `floor(T_c(t) + 0.5)` 而非 Python 银行家舍入，避免不同语言消费端在 `.5` 边界出现差一度。

### 与议题参考方案不同的地方

- **删除 `WorldState.weather_by_date`，天气与气温由冻结 `环境目录` 单一持有**。议题参考方案建议把 `WorldState.weather_by_date` 升级为承载日最低/最高温。按跨零点插值规则，只要模拟推进到运行首日十五点零一分，求值就必须读取次日清晨五点的日最低温；如果仍沿用午夜逐日登记进 `WorldState`，此时次日条目尚未登记会直接缺键，而把整张表预载进 `WorldState` 又等于把静态输入目录复制一份塞进可变检查点。由于源码中全部读取天气的调用点均已持有 `Catalog`，直接删除 `WorldState.weather_by_date` 与 `register_daily_weather`，让检查点回归轻量并将 `WORLD_SCHEMA_VERSION` 升至 `21`。
- **正式导出的 `weather.jsonl` 按冻结环境（实况目录或冻结种子合成）切片投影，而非扫描 `events.jsonl`**。由于运行首日和未过午夜结束的实验在 `events.jsonl` 里没有当天天气事件，事件流也不包含前后各扩一天锚点日的天气，只有直接从导出包自带的冻结目录与配置种子重算 `[daily_coverage[0] - 1 day, daily_coverage[-1] + 1 day]`，才能保证每一份正式导出都自带完整插值包络且与是否跨过午夜无关。

## 多城市气象与跨城运行规则

多城市环境下（例如 `0009` 中同时涵盖哈尔滨、大连、贵阳、凯里或北京、深圳、香港的多城轨迹），全部城市的气象在数据隔离、人物体感锚定、跨城行程冻结与导出范围上遵守统一契约：

```mermaid
flowchart LR
    subgraph MultiCity["多城市气象并存"]
        C1["城市 A 每日天气与昼夜气温\n实况按各自历史 / 合成按各自偏移与随机流"]
        C2["城市 B 每日天气与昼夜气温\n彼此独立，支持北雪南晴"]
    end

    C1 --> STAY["停留或同城外卖/搜索\n按所在地点所属 city_id 读取"]
    C2 --> STAY

    C1 --> TRIP["跨城出行出发受理\n按 min(出发城系数, 目的城系数) 冻结用时"]
    C2 --> TRIP

    TRIP -->|"在途未到站"| ENROUTE_OBS["主循环环境层：仍显示出发城天气与气温\n个人助手快照：前瞻锚定目的城天气与气温"]
    TRIP -->|"到达目的枢纽提交后"| ARRIVED["主循环环境层切换为目的城天气与气温\n差量回执直接体现跨城温差"]

    C1 --> OUT["午夜环境事件与导出 weather.jsonl\n覆盖目录中全部已登记城市"]
    C2 --> OUT
```

| 序号 | 多城场景 | 天气与气温归属规则 | 原因与可观察效果 |
| :---: | :--- | :--- | :--- |
| 1 | 城际独立性与禁混搭 | 配置 `catalog/weather.jsonl` 时各城按各自实况填报（允许同日北雪南晴），但必须全城配齐；整表不配时各城按 `weather-city:{city_id}` 常驻温差与 `weather:{city_id}:{local_date}` 逐日流彼此独立生成 | 绝不出现整份环境同温或同日齐步下雨，也不允许一城实况、一城合成混搭 |
| 2 | 多人物分处不同城市 | 每名数字人分别按各自 `agent.location_id` 所属 `city_id` 读取当地当日天气与该时刻`当前气温` | 同世界里的北京人物看晴冷、深圳人物看晴暖，互不干扰 |
| 3 | 跨城出行用时冻结 | 沿用 [weather.py](../../../src/worldmock/simulation_engine/scheduling/clock/weather.py) 的 `trip_weather_factor`，出发受理时取出发城与目的城当日速度系数的较小值一次性冻结行程用时 | 只要起终任一城当日雨雪，整趟干线按较差天气减速；途中跨过零点不变更已受理行程 |
| 4 | 跨城在途人物`环境层` | 沿用 [travel.py](../../../src/worldmock/simulation_engine/activities/travel/travel.py)，到达目的枢纽提交前 `agent.location_id` 仍为起点，在途期间`环境层`显示出发城天气与`当前气温`；到达提交后立刻切换为目的城天气与`当前气温` | 到站后下一轮唤醒的差量回执自动报出新城市的天气和温度变化，体现跨城温差 |
| 5 | 跨城在途`个人助手子会话` | 沿用 [assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 的 `resolve_anchor_location`，在途提问时 `environment` 快照直接锚定此行目的城的实时天气与`当前气温` | 数字人坐高铁或航班途中问助手「到了吃什么、去哪逛」，参谋看到的是目的地的冷暖晴雨 |
| 6 | 同城外卖与`搜索子会话` | 外卖仅限同城门店履约、搜索仅限原地停留发起，均只读当前停留城市 | 不会用目的城天气误算出发城外卖延误 |
| 7 | 午夜事件与导出 `weather.jsonl` | 午夜系统事件按升序 `city_id` 每城各写一条；导出的 `weather.jsonl` 包含目录全部已登记城市在扩窗日期内的逐日记录 | 哪怕某人物运行中未去过某座备选城市，导出表与事件流仍完整自洽 |

## 人物观察、子会话、事件录制与正式导出

全部人物决策与参谋视图统一暴露中文天气标签 `weather` 与整数摄氏度 `temperature_c`，并把温度差量纳入日会话增量回执：

| 序号 | 暴露位置 | 新增字段与形状 | 城市与时刻锚点 | 配套改动 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | 人物`环境层` | 紧随 `"weather"` 之后增加 `"temperature_c": int`（如 `18`） | `agent.location_id` 所属 `city_id` 于 `state.current_time`（跨城到达前锚定出发城，到达目的枢纽后切换） | 将 `"temperature_c"` 加入 [observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py) 的 `_environment_changes` 白名单与 [prompt_schemas.py](../../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `ENVIRONMENT_LAYER_SCHEMA`；[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py) 的天气规则句同步写明当前天气与气温均只以环境层为准。因为差量只在温度整数变化时追加于工具返回末尾，连续日会话前缀缓存零失效 |
| 2 | `搜索子会话` | `SearchTaskSpec` 新增 `temperature_c: int` | `activity.location_id` 所属 `city_id` 于 `state.current_time` | 在 [search_activity.py](../../../src/worldmock/simulation_engine/activities/search/search_activity.py)、[barrier.py](../../../src/worldmock/state/decisions/barrier.py) 与 [search_prompt.py](../../../src/worldmock/agents/search/search_prompt.py) 透传 `temperature_c` 供挑选室内外去处或冷热饮食，仍严禁人设、记忆与余额进入子会话 |
| 3 | `个人助手子会话` | `environment_snapshot` 新增 `"temperature_c": int` | 经 `resolve_anchor_location` 解析（停留取当前城，在途取目的城）于 `state.current_time` | [assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 写入温度并由 [assistant_context.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_context.py) 透传至内部搜索上下文 |

在系统事件与正式导出侧，同步保持契约闭环：

- **午夜系统天气事件**：[compile.py](../../../src/worldmock/simulation_engine/scheduling/clock/compile.py) 仍按本地午夜为每个已登记城市排程 `ScheduledKind.WEATHER`（保留原有 `callbacks.jsonl` 中 `event: weather` 回调的触发时序）；[effects.py](../../../src/worldmock/simulation_engine/scheduling/clock/effects.py) 改为从 `context.catalog` 读取该城当日条目，写出闭集字段 `{kind, city_id, local_date, condition, speed_factor, min_temp_c, max_temp_c, scheduled_id}`，[environment_events.py](../../../src/worldmock/recording_engine/events/environment_events.py) 同步校核八字段闭集及物理约束。
- **正式导出独立气象表 `weather.jsonl`**：[export.py](../../../src/worldmock/recording_engine/export/export.py) 将 `EXPORT_SCHEMA_VERSION` 升至 `13`，`EXPORT_ARTIFACTS` 增加 `"weather"` 对应 `weather.jsonl`。每行记录覆盖窗口 `[daily_coverage[0] - 1 day, daily_coverage[-1] + 1 day]` 内**全部已登记城市**，按 `(city_id, local_date)` 升序排列，闭合字段为 `{city_id, local_date, condition, weather_label, speed_factor, min_temp_c, max_temp_c}`。[validation.py](../../../src/worldmock/recording_engine/validation/validation.py) 除校验工件字节 SHA-256 与行数外，直接读取导出包内冻结资产（有非空 `catalog/weather.jsonl` 时读取切片，缺省或零行时由冻结 `location.jsonl` 与冻结 `config.toml` 的 `seed` 调用同一合成纯函数重算）逐行比对，并核对 `events.jsonl` 中每条 `environment_event(kind="weather")` 与之完全一致。

## 落地边界与版本变化

后续确认全部待裁决事项并进入实现时，各设计文档、手册、引擎版本与上下游协同边界如下：

| 序号 | 所属模块或外部仓库 | 计划变更内容 |
| :---: | :--- | :--- |
| 1 | [交换引擎](../../design/02-exchange-engine.md) | 新增跨零点分段半余弦气温插值公式、整数取整规则与物理域常数；保留 `WEATHER_FACTORS` 与出行、配送速度公式不变 |
| 2 | [资源引擎](../../design/03-resource-engine.md) | 升目录格式号为 `9`、规则版本为 `10`；将 `catalog/weather.jsonl` 列为可选文件（整表全有或全无），定义行合同、目录级物理门禁及缺省合成纯函数接口 |
| 3 | [模拟引擎](../../design/04-simulation-engine.md) | 删去按随机流写入 `WorldState` 每日天气的章节；改为从 `Catalog` 只读各城当日天气与当前气温，补齐跨城在途主循环与个人助手锚定差异、午夜天气事件正文、搜索与助手上下文及观察层差量 |
| 4 | [记录引擎](../../design/05-recording-engine.md) | 更新 `weather` 系统事件八字段闭合合同；升级导出版本至 `13`，增加 `weather.jsonl` 工件定义、冻结环境投影及双向认证校验 |
| 5 | [人物](../../design/06-agent.md) | 在`环境层`（含差量白名单）、系统层天气规则与`搜索子会话`/`个人助手子会话`环境快照中加入 `temperature_c` |
| 6 | [配置](../../design/08-configuration.md) | 将随机键说明收口为「仅未配置 `catalog/weather.jsonl` 时用 `weather-city:{city_id}` 与 `weather:{city_id}:{local_date}` 确定性合成」；增加非空目录气象时的配置窗口扩窗加载门禁 |
| 7 | [状态与序列化](../../design/09-io-formats.md) | 升 `WORLD_SCHEMA_VERSION` 至 `21` 并移除 `WorldState.weather_by_date` |
| 8 | [设计环境数据集](../../manual/resources.md)与[规则配置](../../manual/rules.md) | 补充 `catalog/weather.jsonl` 可选填报格式、缺省合成规则与气温插值说明 |
| 9 | 下游仓协同（不在本仓提交内） | `WorldMock-Dataset` 编译管线按真实历史气象写出非空 `catalog/weather.jsonl`（数据集自身门禁强制必填）并升包版本；`LabelKit-DataSet` 删除 `climate.py` 气候近似与 `events.jsonl` 扫表逻辑，改读 `export/weather.jsonl` 并调用同源半余弦插值 |

| 序号 | 契约标识 | 现行版本 | 目标版本 | 变更原因 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `RULES_VERSION` | `9` | `10` | 引入分城气象实况/合成双路径与连续昼夜温度规则 |
| 2 | `CatalogManifest.format_version` | `8` | `9` | 扩大可选目录文件闭集纳入 `catalog/weather.jsonl` |
| 3 | `WORLD_SCHEMA_VERSION` | `20` | `21` | 移除冗余字段 `WorldState.weather_by_date` |
| 4 | `EXPORT_SCHEMA_VERSION` | `12` | `13` | `EXPORT_ARTIFACTS` 新增 `weather.jsonl` |
| 5 | `PersonaConfig` / `RunConfig` / `RUN_MANIFEST_SCHEMA_VERSION` / `quality.json` | `4` / `5` / `10` / `13` | 保持不变 | 人设声明、运行配置、运行清单与质量报告结构未发生字段增删；提示指纹随 `ENVIRONMENT_LAYER_SCHEMA` 与系统层规则句重算 |

## 怎样验收

- **目录准入与物理门禁（配置模式）**：`catalog/weather.jsonl` 非空时，未在清单登记、城市多出或缺少、单城日期断档、城市间日期区间不一致、`min_temp_c > max_temp_c`、越出 `[-60.0, 55.0]` 或降雪日 `min_temp_c > 2.0` 时，均按稳定登记码拒绝；目录包含比运行窗口更宽的连续日期区间时加载通过，缺少首日前一日或末日后一日锚点时在配置加载阶段拒绝。
- **可选缺省与多城合成（未配置模式）**：删除 `catalog/weather.jsonl` 或提供零字节文件时，目录与多城环境正常加载；夏季日期绝不出现 `snow`；不同 `city_id` 因 `weather-city:{city_id}` 与各自逐日流产生独立天气与气温差；用 `--stop-time` 缩短运行窗口不改变任何一日的合成结果。
- **跨零点连续温度曲线**：本地 `05:00` 精确命中当日 `min_temp_c`，`15:00` 精确命中当日 `max_temp_c`；`23:59` 到次日 `00:00` 连续平滑无跳变；`.5` 边界严格按 `floor(T_c(t) + 0.5)` 进位；夏令时正负一小时切换日内插值比例单调落在 `[0, 1]`。
- **多城在途与观察透传**：`环境层`、`搜索子会话`与`个人助手子会话`读取到与锚定城市及当前时刻一致的整数 `temperature_c`；跨城出行在途期间`环境层`保持出发城天气与气温、到达提交后切换为目的城并进差量，而`个人助手子会话`在途即前瞻锚定目的城；同城同日温度不变时差量不重发 `temperature_c`。
- **录制、导出与认证闭环**：午夜 `weather` 系统事件按升序 `city_id` 写出八字段并全量通过校验；无论是否配置 `catalog/weather.jsonl`，首日未过午夜的提前导出与完整三十日导出均输出覆盖全城与前后扩窗日的 `weather.jsonl`，并通过 `validate_export` 与冻结环境及事件流的双向比对，篡改任意温度、天气条件或行数即拒绝。
- **源码变异门禁**：为雪天低温门禁、扩窗覆盖边界、未配置模式多城温差与温度门控、跨零点半余弦锚点、环境层差量白名单与导出 `weather.jsonl` 认证补充有效源码变异用例，确保测试能够杀死对应逻辑退化。

## 裁决结果

所有者 2026-12-07 确认全部边界事项均按建议采纳，以下记录全部裁决结论：

| 序号 | 事项 | 背景与后果 | 选项与代价 | 建议 | 裁决 |
| :---: | :--- | :--- | :--- | :--- | :---: |
| 1 | `catalog/weather.jsonl` 是否允许不配 | 真实数据集需要历史实况，而手写沙盒与最小测试环境不希望每次手工配气象表 | **整表可选，缺省走季节曲线与温度门控合成**：真实包严格校验且不允许半截回退，不配也能开箱跑通多城与昼夜气温且春夏不下雪；代价是引擎增加一套合成纯函数 | 整表可选，缺省走季节曲线与温度门控合成 | **按建议采纳** |
| 2 | 世界状态是否删除 `weather_by_date` | 每日气象已由冻结 `Catalog`（实况表或冻结 `seed` 合成）确定性持有；跨零点插值在 `15:00` 后需读取次日谷值 | **删除，只读冻结 `Catalog`**：符合单一状态归属，无跨日缺键风险，检查点更轻；代价是 `WORLD_SCHEMA_VERSION` 升至 `21` 且检查点 JSON 内不再显式保存天气表。<br>**保留并在建世界时预载窗口切片**：检查点可直接查看全部天气；代价是把可重算的静态天气复制进可变世界状态，违反单一状态归属 | 删除，只读冻结 `Catalog` | **按建议采纳** |
| 3 | 气温是否直接改动身体数值结算 | 议题核心诉求是消除华南降雪并向人物及下游提供真实气温 | **只作环境观察事实，不改身体公式**：范围清晰可控，不引入未经真实模型与文献校准的热量或放松奖惩系数；代价是人物对寒暑的行为调节完全依赖模型理解环境层。<br>**高低温额外增减能量或放松消耗**：物理耦合更深；代价是缺少参数校准依据且扩大规则改动面 | 只作环境观察事实，不改身体公式 | **按建议采纳** |
| 4 | 目录气温数值类型与插值取整规则 | 公开历史气象日极值通常含一位小数，而人物观察与下游 `perception.jsonl` 消费整数摄氏度 | **目录收有限浮点数（`int \| float`），观测与导出按 `floor(T + 0.5)` 取整**：可直接写入真实气象源原始极值而无二次精度损失，明确半值进位规则消除跨语言 `.5` 差异。<br>**目录强制只收整数 `int`**：行模型更窄；代价是数据集编译期先丢失极值小数 | 目录收 `int \| float`，插值按 `floor(T + 0.5)` 取整 | **按建议采纳** |
| 5 | 天气与气温的物理一致性门禁 | 北方三四月真实降雪日（晨雪午晴或雨夹雪）日最低温在零度上下，但午后最高温常回升至 `5 ~ 10 ℃` | **雪天只卡 `min_temp_c <= 2.0 ℃`**：百分百拦截华南春夏季高温下雪，同时兼容北方真实春雪回温实况。<br>**雪天同时卡 `max_temp_c <= 2.0 ℃`**：更严格；代价是真实历史北方春雪实况会被误拒 | 雪天只卡 `min_temp_c <= 2.0 ℃` | **按建议采纳** |
| 6 | 起始日是否补记一条 `weather` 系统事件 | 现行排程从 `start + 60` 秒开始，只在午夜写 `weather` 事件并触发 `event: weather` 回调，导致起始日在 `events.jsonl` 中没有天气记录 | **导出直接读冻结 `Catalog` 投影，`events.jsonl` 保持仅午夜排程**：不动现有回调触发时序，下游已有独立轻量 `weather.jsonl` 覆盖全窗口。<br>**世界初始化时为起始日补写一条 `weather` 事件**：`events.jsonl` 每天都有天气记录；代价是所有含 `event: weather` 回调的环境在启动秒会额外触发一次回调 | 导出读冻结 `Catalog` 投影，`events.jsonl` 保持仅午夜排程 | **按建议采纳** |
| 7 | 正式导出 `weather.jsonl` 是否附带中文标签与速度系数 | `weather.jsonl` 是面向下游的轻量投影表；目录里已有五字段，引擎另有 `WEATHER_LABELS` 与 `WEATHER_FACTORS` | **附带 `weather_label` 与 `speed_factor` 共七字段**：下游不用维护两张枚举映射表即可直接消费和回放计算；代价是多两个可派生字段。<br>**与目录严格同构仅导出五字段**：导出表最简；代价是下游消费时仍需另行映射中文标签和速度系数 | 附带 `weather_label` 与 `speed_factor` | **按建议采纳** |
