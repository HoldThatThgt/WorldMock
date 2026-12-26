<a name="personas-编写-persona-toml"></a>
# 编写 `personas/*.toml`

写好一份数字人声明，关键不在于把故事写长，而在于**把每一条信息放到正确的运行通道里**。环境根的 `personas/` 目录按文件存放一位或多位人物（`personas/*.toml`，至少一份；不再接受根目录旧式 `persona.toml`），每个文件采用 `PersonaConfig` v7，沿横纵两轴切分清晰职责：

- **时间轴（横切）**：把**跨时间不变的三维静态本体**（`[physiology]`、`[psychology]`、`[sociology]`）与**只在模拟起点 `t = start_time` 生效一次的起点快照**（`[initial_state]`）彻底分开。换一个月份、换一笔预算复跑同一个人，只需改 `[initial_state]`，静态本体一行不动。
- **执行轴（纵切）**：数值与结构化字段只驱动物理、味觉、排班与白名单引擎，绝不裸写进静态提示词；定性文字字段确定性编译为一份不超过 `4000` 汉字的统一静态 `Role`，在 `生活决策`、`零点计划`、`日回顾` 与 `个人助手子会话` 四处逐字节共享。

```mermaid
flowchart TD
    FILE["personas/*.toml（schema_version = 7）"]

    subgraph Profile["跨时间不变的三维静态本体（换月份或初值复跑一行不改）"]
        PHY["[physiology] 生理本体：age · constitution + 质量/睡眠/餐窗超参"]
        PSY["[psychology] 心理本体：drives 超参 + traits（大五）+ adaptations + preferences"]
        SOC["[sociology] 社会本体：occupation · living_arrangement · mobility · social_style + home_location · work_schedule · relationships"]
    end

    subgraph Init["[initial_state] 模拟起点快照（仅在 t = start_time 生效一次）"]
        INIT_NUM["起点数值水位：location · balance_fen · energy_kcal · sleep_debt_hours · relaxation_need · social_need"]
        INIT_TXT["起点叙事上下文：prior_facts（客观过去式）· current_goals（个人阶段目标）"]
    end

    subgraph Channels["引擎四条运行通道"]
        HYPER["物理与味觉引擎超参（不裸进静态提示词）"]
        ROLE["统一静态 Role（<= 4000 汉字，四阶段逐字节共享）"]
        MEM["记忆层「既往事实」与零点计划起点（随真实行动自然销账）"]
        WORLD["空间锚点、实时考勤排班与关系白名单"]
    end

    FILE --> Profile
    FILE --> Init
    PHY -->|"mass_kg · chronotype_midsleep · sleep_need_hours · 餐窗"| HYPER
    PHY -->|"age · constitution"| ROLE
    PSY -->|"drives（社交增长、口味与冲动敏感度）"| HYPER
    PSY -->|"traits · adaptations · preferences · palate_style · impulse_style"| ROLE
    SOC -->|"occupation · living_arrangement · mobility · social_style · relationships"| ROLE
    SOC -->|"home_location · work_schedule · relationships[].person"| WORLD
    INIT_NUM --> HYPER
    INIT_TXT --> MEM
```

文件编码铁律：UTF-8 无 BOM、换行只用 LF；顶层键（`schema_version`、`agent_id`、`name`）必须写在所有 `[表头]` 之前；全员 `agent_id` 与去首尾空白后的 `name.strip()` 必须全局唯一；引擎采用 `extra="forbid"`，不补缺省值、不改数字，缺失必填项或夹带旧版字段一律以 `PERSONA_INVALID` 拒绝。完整校验合同见[配置](../design/08-configuration.md#configuration-人物声明)。

---

## 按工作流写好一份人物声明

不要一上来就堆叠大段性格散文。按对象依赖顺序推进，能把返工与预算超限降到最低：

```mermaid
flowchart LR
    S1["先定社会锚点与排班：住处、班次、关系白名单对齐 catalog/"] --> S2["再调生理节律与体重：作息中点、睡长、餐窗与每日饭量"]
    S2 --> S3["再配心理驱力与口味：社交增长率、重样厌倦与熟店依恋"]
    S3 --> S4["写正交定性画像：大五、价值观、应对、偏好各司其职并控在 4000 汉字内"]
    S4 --> S5["最后填起点快照与既往事实，运行 worldmock validate 验真"]
```

### 一份高质量完整范例

下面这份范例遵循**零重复、零虚假物理机制、全称对齐目录、预算宽裕**四项写作原则（经引擎实际编译后的统一静态 `Role` 为 `493` 个汉字，远低于 `4000` 汉字上限）：

```toml
schema_version = 7
agent_id = 1
name = "林奕聪"

# 生理本体：只放跨时间不变的躯体基线与节律超参；constitution 严禁写钟点或睡眠锚句
[physiology]
age = 21
mass_kg = 68.0
chronotype_midsleep = 5.2
sleep_need_hours = 7.0
lunch_window = ["12:00", "13:30"]
dinner_window = ["19:00", "21:00"]
constitution = "春季花粉季易过敏性鼻塞，用药前先查适应症；日常体力活动水平低，体育爱好以观赛为主、极少亲自上场。"

# 心理本体：drives 管数值、口味与冲动档位，其余三张表各写一维定性特质，互不复读
[psychology.drives]
social_need_growth_per_hour = 0.04
repeat_fatigue = "low"
familiar_attachment = "medium"
impulse_sensitivity = "medium"

[psychology.traits]
openness = "高：热衷追踪自然语言处理前沿、时政财经长文与人像定焦镜头"
conscientiousness = "中偏弹性：习惯依赖飞书日历与提前规划兜底重要节点，日常节奏偏随性"
extraversion = "低：内倾克制，偏爱独处沉浸观赛听歌，极少主动发起寒暄"
agreeableness = "中高：乐于配合实验室同门协作互助，熟人沟通语气平和"
neuroticism = "低：情绪平稳，遇陌生决策习惯先搜索比价或咨询个人助手求证"

[psychology.adaptations]
values = "日常外卖精算满减优惠，千元器材反复比价缓付，但愿为核心热爱（线下赛门票）果断买单"
coping = "疲惫或压力大时靠听粤语歌、看电竞二路解说与读知乎深度长回答抽离减压"

[psychology.preferences]
food = ["潮汕牛肉火锅", "校园周边平价外卖", "连锁快餐"]
content = ["KPL电竞与二路解说", "粤语流行歌", "知乎时政财经", "乒乓球赛事复盘", "定焦镜头评测"]
apps = ["哔哩哔哩", "知乎", "QQ音乐", "小红书", "美团外卖", "猫眼"]

# 社会本体：身份背景、出行习惯、社交规范、硬排班与已知人物关系白名单
[sociology]
occupation = "高校本科四年级在读（信息检索实验室科研实习）"
living_arrangement = "北京高校学生公寓集体宿舍，粤闽潮汕亲缘背景"
home_location = "紫荆公寓宿舍"
mobility = "市内休闲偏驾车并留意停车条件，跨省探亲偏铁路出行"
social_style = "社区与朋友圈以点赞收藏表态、极少评论；习惯定期清理未读红点与过期动态"

[sociology.work_schedule]
workplace = "信息检索实验室"
weekly.mon = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.tue = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.wed = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.thu = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
weekly.fri = { starts = "10:30", ends = "18:30", breaks = [["12:00", "13:30"]] }
exceptions = { "2025-04-04" = [] }

[[sociology.relationships]]
person = "实验室同学"
role = "同实验室同门"
closeness = "strong"
channels = ["微信", "飞书"]

[[sociology.relationships]]
person = "助教"
role = "课程与科研学长"
closeness = "weak"
channels = ["微信"]

# 模拟起点快照：仅在 t = start_time 生效一次；prior_facts 只写过去式客观事实，禁写祈使待办
[initial_state]
location = "紫荆公寓宿舍"
balance_fen = 880000
energy_kcal = 2200.0
sleep_debt_hours = 1.5
relaxation_need = 0.45
social_need = 0.30
prior_facts = [
  "2025-03-05 曾在微信朋友圈帮实验室转发对话满意度实验招募动态。",
  "猫眼票夹存有去年总决赛旧票与已购妥的 2025-04-13 春季赛北京主场单场票。",
]
current_goals = "三月下旬推进毕设实验并准备大组会汇报，清明假期择机逛城区公园并决定是否购入定焦镜头。"
```

观察这份范例的结构特点：

- **没有一件事写两遍**：晚睡倾向只由 `chronotype_midsleep = 5.2` 驱动，不写进 `constitution` 或 `coping`；上班钟点只写在 `[sociology.work_schedule]`，不重复抄进 `occupation`；不写引擎不存在的生理设定（例如“喝咖啡导致失眠”）。
- **每个文字槽位直接影响决策**：`constitution` 明确低运动倾向（防止自发高频去球馆打球）；`values` 给出省钱与果断付费的分界；`prior_facts` 用过去式铺垫因果前情，留给运行期真实行为自然闭环。

---

## 全字段速查与运行去向表

| 序号 | 字段路径 | 必填 | 类型与合法约束 | 运行去向 | 填写准则 |
| :---: | --- | :---: | --- | --- | --- |
| 1 | `schema_version` | 是 | 严格整数 `7` | 加载校验 | 固定写 `7`，不兼容旧版 |
| 2 | `agent_id`、`name` | 是 | 正严格整数、非空白文本 | 全程主键与静态 `Role` | 跨文件全局唯一（`name` 按去首尾空白判重） |
| 3 | `[physiology].age` | 是 | 严格整数（不限范围） | 统一静态 `Role` | 写实际生理年龄，不参与物理方程 |
| 4 | `[physiology].mass_kg` | 是 | `0 < 值 ≤ 300` 有限数 | 基础代谢与活动耗能 | 静息每小时耗 `mass_kg` 千卡，直接决定每日饭量 |
| 5 | `[physiology].chronotype_midsleep` | 是 | `0 ≤ 值 < 24` 有限数 | 昼夜困意相位（不进提示） | 自由日一觉的正中时刻，见下文作息校准表 |
| 6 | `[physiology].sleep_need_hours` | 是 | `7 ≤ 值 ≤ 9` 有限数 | 睡眠债账本（不进提示） | 决定醒时欠觉速度与食品利用效率 |
| 7 | `[physiology].lunch_window`、`dinner_window` | 是 | 两项 `"HH:MM"` 数组，`start < end`（终点允许 `"24:00"`） | 餐时饥饿加成（不进提示） | 窗口内且能量低于 `1200` 千卡时饥饿加 `0.15` |
| 8 | `[physiology].constitution` | 否 | 非空白文本（禁钟点正则） | 统一静态 `Role` | 只写过敏、慢性体质与体力运动倾向，禁写钟点 |
| 9 | `[psychology.drives].social_need_growth_per_hour` | 是 | `0.02 ≤ 值 ≤ 0.10` 有限数 | 清醒社交需要增长（不进提示） | `0.02` 极独处、`0.06` 居中、`0.10` 高社交 |
| 10 | `[psychology.drives].repeat_fatigue`、`familiar_attachment`、`impulse_sensitivity` | 是 | `none \| low \| medium \| high` | 口味表、执念表与 `Role.palate_style`/`impulse_style` | 均无缺省值；引擎同步转写为定性中文进 `Role` |
| 11 | `[psychology.traits]` 五因子 | 是 | `openness`、`conscientiousness`、`extraversion`、`agreeableness`、`neuroticism`，均非空白 | 统一静态 `Role` | 建议写成「档位：具体决策倾向」，忌空洞形容词 |
| 12 | `[psychology.adaptations].values`、`coping` | 是 | 均为非空白文本 | 统一静态 `Role` | `values` 写权衡准则；`coping` 写减压动作（含媒体动词参与无内容告警） |
| 13 | `[psychology.preferences].food`、`content`、`apps` | 是 | 非空白文本数组，各至多 `32` 项（允许 `[]`） | 统一静态 `Role` 与 `content_filter` 画像 | 写简短名词短语；`apps` 用目录全称且参与无内容告警 |
| 14 | `[sociology].occupation`、`living_arrangement`、`social_style` | 是 | 均为非空白文本 | 统一静态 `Role` | 分别写职业/学业、居住与地域背景、互动规范；不复写班次钟点 |
| 15 | `[sociology].home_location` | 是 | 目录地点完整 `display_name` | 住处解析、驿站与睡眠引导 | 对应地点须同时标 `is_home: true` 且 `sleepable: true` |
| 16 | `[sociology].mobility` | 否 | 非空白文本 | 统一静态 `Role` | 写市内与城际出行方式倾向，对齐 `travel-method.jsonl` |
| 17 | `[sociology.work_schedule]` | 否 | `workplace` + `weekly.{mon..sun}` + `exceptions` | 环境层 `duty`/`tomorrow`、零点计划与班次分析 | 钟点用 `"HH:MM"`，`breaks` 在班次内升序不重叠；`exceptions` 写单班次或 `[]` |
| 18 | `[[sociology.relationships]]` | 否 | 至多 `8` 条：`person`、`role`、`closeness`、`channels` | 统一静态 `Role` 与关系白名单 | `person` 去空白唯一；`closeness` 取 `strong \| moderate \| weak`；`channels` 写 `1..3` 项 |
| 19 | `[initial_state].location` | 是 | 目录地点完整 `display_name` | 起点位置 | 允许与 `home_location` 不同（如开局在公司或外地酒店） |
| 20 | `[initial_state].balance_fen` | 是 | 非负严格整数（**单位为分**） | 起点资金账户 | `100` 分等于 `1` 元，切勿误按元填写 |
| 21 | `[initial_state].energy_kcal` | 是 | `0 ≤ 值 ≤ 2400` 有限数 | 起点能量池 | 须匹配 `start_time` 时刻；超 `2400` 直接拒收 |
| 22 | `[initial_state].sleep_debt_hours` | 是 | 非负有限数 | 起点睡眠债 | `0.0` 精力充沛；超过 `8.0` 会拖低食品热量利用率 |
| 23 | `[initial_state].relaxation_need`、`social_need` | 是 | `0 ≤ 值 ≤ 1` 有限数 | 起点体感水位 | `< 0.3` 温和、`0.3–0.6` 中等、`≥ 0.6` 强烈 |
| 24 | `[initial_state].prior_facts` | 否 | 至多 `32` 条非空白过去式句子，各条总长不超过 `2400` 字符 | 记忆层「既往事实」与零点计划 | 只写 `t < start_time` 已发生客观事实，严禁祈使待办 |
| 25 | `[initial_state].current_goals` | 否 | 非空白文本 | 仅进零点计划 | 只写人物在起点已知的个人阶段目标，严禁外部突发新闻 |

---

## 数值超参校准指南：作息、饭量、社交与口味

很多人物跑起来「不像设定的人」，根因往往不是文字没写好，而是底层数值超参和人物定位拧着干。下面给出每组超参的直接换算口径。

### 昼夜作息、欠觉与餐窗（`[physiology]`）

WorldMock 采用两过程睡眠模型（`sleep.py`）：清醒时睡眠压力持续上升，入睡与醒来阈值以 `24` 小时周期绕 `chronotype_midsleep` 摆动。设定 `chronotype_midsleep` 最稳的换算公式是：

`chronotype_midsleep = (自由日自然入睡时刻 + 自然睡眠时长 / 2) 对 24 取模`

| 序号 | 作息原型 | 自由日自然睡眠参考 | 推荐 `chronotype_midsleep` | 推荐 `sleep_need_hours` | 运行中呈现的自然节律 |
| :---: | --- | --- | :---: | :---: | --- |
| 1 | 早睡晨型 | `22:30` 至 `06:30`（`8.0` 小时） | `2.5` | `8.0` | `21:30` 后开始「有点乏」，晨起清醒，适合早班或晨练人物 |
| 2 | 常规上班族 | `23:45` 至 `07:15`（`7.5` 小时） | `3.5` 至 `4.0` | `7.5` | 午夜前明显泛困，工作日 `09:00` 上班基本不累债 |
| 3 | 弹性科研 / 晚睡青年 | `01:30` 至 `08:30`（`7.0` 小时） | `5.0` 至 `5.3` | `7.0` 至 `7.5` | 深夜仍清醒专注，若被早班强迫早起则会逐步积累睡眠债并在午后犯困 |
| 4 | 极晚睡夜猫子 | `02:30` 至 `10:00`（`7.5` 小时） | `6.0` 至 `6.5` | `7.5` 至 `8.0` | 凌晨活跃，配合晚班或无固定班次最自然 |

校准睡眠与餐窗时请牢记三条物理联动规律：

- **`sleep_need_hours` 决定欠觉速度，不硬控睡多久**：清醒每小时累积 `sleep_need_hours / (24 - sleep_need_hours)` 小时欠觉，睡一小时补一小时。若想让人物每天睡够不欠觉，把它设成你期望的夜间睡眠时长；若每晚实际睡眠长期短于它，欠觉一旦超过 `8` 小时，食品热量利用效率会下降，人物会越吃越容易饿。此外，入睡前回溯 `24` 小时合计睡不足 `4` 小时，有半数机会触发 `20` 至 `60` 分钟睡过头（详见[理解固定世界规则](rules.md)）。
- **餐窗只给饥饿加分，不强制开饭**：`lunch_window` 与 `dinner_window` 统一写 `"HH:MM"`（例如 `["12:00", "13:30"]`），落在窗口内且能量低于 `1200` 千卡时食欲加 `0.15`。午饭与晚饭窗口不要求互不重叠，按人物习惯或公司午休对齐即可。
- **排班与作息要彼此自洽**：给 `chronotype_midsleep = 5.5` 的夜猫子配 `08:00` 早班会真实复现“天天缺觉、周末补觉”的效果；若不想制造持续缺觉，让上班开始时刻至少比自由日自然醒时刻晚半小时以上。

### 体重、能量上限与每日进食量（`mass_kg`）

静息基础代谢为每小时 `mass_kg` 千卡（全天 `24 × mass_kg` 千卡，睡眠不打折），活动再叠加超出静坐档的强度耗能。欠觉不超过 `8` 小时时，每份 `meal`（或地点 `completion_effects.food: "meal"`）实得 `540` 千卡，每份 `snack` 实得 `180` 千卡；**能量池硬上限为 `2400` 千卡，收货超出上限的部分直接作废**（一次买双份正餐很容易白白溢出）。

| 序号 | 体重 `mass_kg` | 全天静息基耗（千卡） | 叠加日常通勤/活动估算（千卡） | 维持能量大致所需食量（不缺觉口径） |
| :---: | :---: | :---: | :---: | --- |
| 1 | `50.0` | `1200` | `1400` 至 `1550` | 约 `2.5` 至 `3` 份正餐（三餐轻松持平，不宜一次点两份正餐） |
| 2 | `60.0` | `1440` | `1650` 至 `1850` | 约 `3` 份正餐加 `0` 至 `1` 份零食 |
| 3 | `70.0` | `1680` | `1950` 至 `2200` | 约 `3` 份正餐外加 `2` 至 `3` 份零食（或加餐） |
| 4 | `90.0` 以上 | `2160` 以上 | `2400` 以上 | 静息一天几乎抽干整池，若目录缺少高性价比正餐与零食极易频繁饥饿 |

### 社交增长率与饮食重样/熟店矩阵（`[psychology.drives]`）

- **`social_need_growth_per_hour` 决定多久想找人说话**：社交需要低于 `0.3` 为「不想找人」，`0.3` 至 `0.6` 为「想和人说说话」，`0.6` 及以上为「有点孤单」。从 `0.0` 算起，`0.03`（内向独处型）清醒约 `10` 小时才跨过 `0.3`；`0.06`（均衡型）约 `5` 小时；`0.09`（高社交型）约 `3.3` 小时就会产生社交诉求。
- **`repeat_fatigue` 与 `familiar_attachment` 共同刻画食客类型**：二者均为必填（无缺省值），取 `none`、`low`、`medium`、`high` 之一；引擎既用它们算口味衰减半衰期，也自动转写成两句定性中文写入 `Role.psychology.palate_style`（完整原文见[人物](../design/06-agent.md)「人物身份与画像」）。

| 序号 | 食客原型 | `repeat_fatigue` | `familiar_attachment` | 同一份午饭天天点时的行为效果 |
| :---: | --- | :---: | :---: | --- |
| 1 | 死忠守旧客 | `none` | `high` | 从不觉得腻；连续几天品质良好后迅速标成「常吃顺口」并长期保持 |
| 2 | 温和耐吃客 | `low` | `medium` | 连续吃两日只在当晚微腻，可三天里吃两天；常吃品质好的店会养成顺口熟店 |
| 3 | 日常轮换客 | `medium` | `medium` | 连吃两日后隔日即腻，稳定节奏为隔一天换样；长期隔几天吃也会认成顺口熟店 |
| 4 | 喜新尝鲜客 | `high` | `none` | 吃一顿次日就腻，稳定节奏为三天吃一回；任何餐食都不会变成常吃顺口 |

在家做饭同样受 `repeat_fatigue` 约束：用了食材包（`kit`）的饭按食材包识别，换着食材包做不会腻；没用食材包的地点餐按活动标题识别（如「做早餐」「一家人吃午饭」）。如果人物外卖爱换口味、早饭却固定在家做同一标题的饭，需在两头之间取舍，或给家常餐配不同食材包。吃腻和吃顺口只影响体感与微小放松波动（吃腻略增放松需要，顺口略减），引擎绝不拒绝下单也不扣热量。

---

## 定性文本写作法：正交分工、正反例与 `4000` 汉字预算

定性字段最终都会进入提示词。**高质量人设的核心标准是「正交 + 可决策」**：每个槽位只回答一个问题，每句话都能直接引导人物在 WorldMock 的工具与动作之间做出取舍。

### 正交槽位分工与正反例对照表

| 序号 | 字段路径 | 唯一职责（只写什么） | 常见反例（越界、空洞或重复） | 高信息密度正例 |
| :---: | --- | --- | --- | --- |
| 1 | `[physiology].constitution` | 躯体过敏、慢性特征与日常体力活动倾向 | `"熬夜到凌晨两点才睡，早上8点起床；晚饭后喝咖啡会失眠"`（写钟点直接被拒，且咖啡失眠无物理建模） | `"春季花粉季易过敏性鼻塞，用药前先查适应症；日常体力活动少，体育以观赛为主、极少亲自上场。"` |
| 2 | `[psychology.traits].openness` | 好奇范围与尝新边界 | `"比较开放，喜欢新鲜事物"`（空洞形容词，无法落到动作） | `"高：热衷追踪科研前沿与深度时政长文，周末愿探新餐馆与展览"` |
| 3 | `[psychology.traits].conscientiousness` | 守时、排期与收尾习惯 | `"工作认真负责，周一到周五9点到18点上班"`（重复抄班次） | `"中偏弹性：重要节点靠飞书日历兜底，日常不苛求严苛作息表"` |
| 4 | `[psychology.traits].extraversion` | 独处偏好 vs 主动发起社交倾向 | `"性格偏内向"`（缺少行为触发） | `"低：偏爱独处沉浸观赛听歌，不主动约不熟的人，熟人约饭才出门"` |
| 5 | `[psychology.traits].agreeableness` | 面对协作、请求与人情往来的态度 | `"为人友善，人缘不错"` | `"中高：乐于配合同门转发或协助，熟人沟通温和不挑刺"` |
| 6 | `[psychology.traits].neuroticism` | 遇不确定性、延误或压力时的反应方式 | `"偶尔会焦虑"` | `"低：情绪平稳，遇陌生消费或路线先用搜索或个人助手求证再决定"` |
| 7 | `[psychology.adaptations].values` | 钱、时间、便利与品质的权衡规则 | `"消费观理性，该花花该省省"`（无决策分界线） | `"日常外卖精算满减优惠，千元器材比价缓付，但愿为核心热爱演出果断买单"` |
| 8 | `[psychology.adaptations].coping` | 压力大或疲惫时的具体减压路径 | `"爱看哔哩哔哩、知乎、QQ音乐、小红书……"`（整段复抄 `preferences.apps`） | `"疲惫时靠听粤语歌、看电竞二路解说或读知乎深度长文抽离减压"` |
| 9 | `[psychology.preferences]` | 饮食、内容题材、常用应用的简短名词清单 | 写成长段心得体会，或把目录不存在的简称塞进 `apps` | `food = ["川菜", "手冲咖啡"]`、`apps = ["哔哩哔哩", "美团外卖", "微信"]` |
| 10 | `[sociology].occupation` | 职业或学业身份与主业内容 | `"在信息检索实验室从10:30工作到18:30"`（班次已有专门字段） | `"高校本科四年级在读（信息检索实验室科研实习）"` |
| 11 | `[sociology].living_arrangement` | 居住形态与家庭地域文化根源 | `"住在紫荆公寓宿舍"`（只抄了 `home_location`） | `"北京高校学生公寓集体宿舍，粤闽潮汕亲缘背景"` |
| 12 | `[sociology].mobility` | 市内与城际出行偏好 | 把乘车习惯塞进 `social_style` 或 `values` | `"市内通勤偏地铁或步行，雨雪天打车，跨省偏高铁"` |
| 13 | `[sociology].social_style` | 线上社区礼仪与消息处理习惯 | `"和母亲很亲近，常用微信和电话"`（应归 `relationships`） | `"社区以点赞收藏为主极少评论；定期清未读红点并删过期动态"` |
| 14 | `[initial_state].prior_facts` | `t < start_time` 已经发生、影响后续因果的客观事实 | `"记得尽快去微信删掉招募动态！"`（祈使命令会导致连续多日复读） | `"2025-03-05 曾在微信朋友圈帮实验室转发实验招募动态。"` |
| 15 | `[initial_state].current_goals` | 人物在起点本人已知的阶段个人打算 | `"四月上旬将爆发全球关税热榜新闻"`（泄露外部未知突发新闻） | `"三月下旬推进毕设实验并准备大组会汇报，清明择机决定是否购入镜头。"` |

### 三条防回归硬红线

- **`[physiology].constitution` 严禁写钟点**：加载校验器用三条正则拦截显式 `HH:MM`（如 `07:30`）、`N点`（如 `23点半`）与睡眠钟点锚句（如 `熬夜到2点`、`起床 8`），命中即报 `PERSONA_INVALID`；日常无害词（如「平时」「点外卖」「以观赛为主」）不受影响。
- **`[initial_state].prior_facts` 只写客观过去式**：`prior_facts` 会长期留在记忆层的「既往事实」中并在日内 Compaction 时原位保留。如果写成祈使待办（「记得删动态」），人物每天醒来都会重新执行一遍；写成客观过去式（「3 月 5 日曾转发动态」），一旦人物在运行中完成删除，真实经过自动记入「今天」与「近三天」，人物与后台 `content_filter` 都会看到「已删过」，形成一发一删的自然闭环。
- **人物已知目标 vs 外部世界背景严格隔离**：人物在开跑前就知道的个人安排写进可选 `[initial_state].current_goals`（仅传给 `零点计划`）；只有外部世界才知道的历史日期事件背景（例如某月热点新闻时间线）绝不写进人物文件，而是写进 `config.toml` 的可选 `world_context`，仅传给后台 `content_filter`、对数字人全程不可见。

### `[initial_state]` 按开跑时刻校准表

| 序号 | 典型 `start_time` 情境 | `energy_kcal` | `sleep_debt_hours` | `relaxation_need` / `social_need` | 注意事项 |
| :---: | --- | :---: | :---: | :---: | --- |
| 1 | 清晨刚醒未吃早饭（`07:00–08:30`） | `1350.0` 至 `1650.0` | `0.0` 至 `1.0` | `0.15–0.30` / `0.15–0.30` | 醒后很快产生自然早餐需求，不至于饿得发慌 |
| 2 | 本地零点开跑（`00:00`） | `1750.0` 至 `2100.0` | `0.5` 至 `2.0` | `0.30–0.50` / `0.20–0.35` | 晚饭后尚有能量余量，结合 `chronotype_midsleep` 自然入睡 |
| 3 | 傍晚刚下班（`18:00–19:00`） | `1000.0` 至 `1250.0` | `1.0` 至 `2.0` | `0.50–0.65` / `0.30–0.50` | 贴合下班后又饿又想放松的真实状态 |
| 4 | 熬夜赶工后的疲惫起点 | `1100.0` 至 `1400.0` | `3.5` 至 `6.0` | `0.60–0.75` / `0.20–0.40` | 慎超 `8.0`，否则开局即进入低食品利用效率区间 |

`balance_fen` 单位是**分**（`100000` 分 = `1000` 元），开跑前估算整个模拟周期的餐饮、通勤与大件购买总额，避免少写两个零导致首日余额耗尽。

### `4000` 汉字预算精算与分配（`PERSONA_ROLE_HANZI_BUDGET = 4000`）

引擎将静态本体编译为统一静态 `Role` 后，对去除顶层 `"layer"` 键的紧凑 JSON 统计 CJK 基本区汉字（`\u4e00`–`\u9fff`）。超出 `4000` 汉字时 `worldmock validate` 直接以 `PERSONA_INVALID` 拒绝，绝不静默截断；同步放宽的工作区 `MEMORY.md` 视图上限为 `10000` 字符，可无损容纳展开后的身份段与已核验经历。

- **整份 `.toml` 写到四五千字符也完全装得下**：`schema_version`、`agent_id`、TOML 键名与英文标点、`[physiology]` 全部数值与餐窗、`[psychology.drives].social_need_growth_per_hour`、`[sociology].home_location`、整个 `[sociology.work_schedule]` 以及整个 `[initial_state]`（包括最多 `32` 条、各条总长不超过 `2400` 字符的 `prior_facts` 和 `current_goals`）均**完全不占 `4000` 汉字预算（计 `0` 字）**。
- **引擎自动占用的固定开销**：`[psychology.drives]` 的两档口味枚举会渲染进 `Role.psychology.palate_style`，合占 **`16` 至 `62` 个汉字**（`none`+`none` 为 `16` 字，`low`+`low` 为 `62` 字）；每条关系的 `closeness` 占 `2` 至 `3` 字。

| 序号 | 计入预算的区块 | 精炼写法参考（汉字） | 丰满展开参考（汉字） | 写作建议 |
| :---: | --- | :---: | :---: | --- |
| 1 | `name` + `[physiology].constitution` | `30` 至 `60` | `80` 至 `160` | 只写影响活动、饮食或就医决策的躯体特征（同时进入 `content_filter` 精简画像，保持紧凑） |
| 2 | `[psychology.traits]` 五因子 | `130` 至 `200` | `350` 至 `550` | 每因子可写 `1` 至 `3` 句具体决策锚点，清楚刻画偏好与边界 |
| 3 | `[psychology.adaptations]`（`values` + `coping`） | `70` 至 `120` | `180` 至 `300` | `values` 写消费与时间权衡分界，`coping` 写减压动作，不重复抄 app 清单 |
| 4 | `[psychology.preferences]`（`food` / `content` / `apps`） | `50` 至 `95` | `80` 至 `150` | 保持简短名词短语，每数组至多 `32` 项（常用项在前） |
| 5 | `palate_style`（引擎自动生成） | `16` 至 `62` | `16` 至 `62` | 取决于两档口味组合，留足固定开销即可 |
| 6 | `[sociology]` 散文（`occupation` / `living_arrangement` / `mobility` / `social_style`） | `90` 至 `150` | `200` 至 `350` | 不抄 `home_location` 与 `work_schedule` 钟点；`social_style` 也进入 `content_filter` 画像，宜精炼清晰 |
| 7 | `[[sociology.relationships]]` | `40` 至 `110` | `120` 至 `260` | 可完整写足 `3` 至 `8` 位关键人物的角色与联系渠道 |
| 8 | **合计推荐目标** | **`480` 至 `800`** | **`1100` 至 `1700`** | 距 `4000` 硬上限留足缓冲，既充分立体又避免长文稀释实时生理体感 |

---

## 人设与世界目录对齐

人物写得再鲜活，如果和 `catalog/` 脱节，模拟里就会反复撞墙或买不到想吃的东西。动笔前后逐项核对下面五条对齐关系：

- **三处地点必须逐字对齐 `location.jsonl` 的完整显示名**：`[sociology].home_location`、`[initial_state].location` 与 `[sociology.work_schedule].workplace` 在加载时按完整 `display_name` 解析（同名分店写成 `名称（分店标签）`）。且 `home_location` 指向的地点必须同时声明 `is_home: true` 与 `sleepable: true`，否则直接报 `HOME_NOT_SLEEPABLE`。
- **提到下单或内容 app 时写 `app-catalog.jsonl` 的完整 `name`**：加载阶段只对 `preferences.apps` 与 `coping` 做无内容告警扫描，但运行中人物会直接照抄人设里的 app 名去填 `start_side_activity` 或 `search_world` 的 `prefer`。引擎匹配名称时仅抹平空白与英文大小写、不猜简称——目录里叫「美团外卖」，人设里就不要简写成「美团」。
- **区分「可打开的内容 app」「纯下单购物 app」与「个人助手 app」**：没有任何内容行的纯下单购物 app 不能单独打开，切忌在人设里写「睡前打开某纯购物 app 随便逛逛」；想让人物买东西，应写明买什么品类、习惯用哪个 app 下单或先搜索比价（详见[设计环境数据集](resources.md#resources-固定规则怎样落到手机时间线)）。若环境没有任何 app 绑定内容，而人设在 `preferences.apps` 写了应用或在 `coping` 写了含「看、刷、听」等媒体动词的表述（不检查 `preferences.content`），清单会记 `CONTENT_EMPTY_WITH_MEDIA_TASTES` 警告（不阻断运行）。
- **`[[sociology.relationships]]` 的 `person` 是运行期关系白名单**：`person`（去首尾空白唯一）决定人物能对哪些已知人物记录或更新关系看法；未登记在关系表中的人名无法直接通过关系看法校验。每条关系用 Granovetter 三档语义枚举（`strong` -> 「很亲近」、`moderate` -> 「一般」、`weak` -> 「疏远」）配 `1` 至 `3` 项非空白 `channels`（如 `["微信", "飞书"]`）。
- **让饮食、内容与出行偏好在目录里有落点**：`preferences.food` 写的招牌菜系应在 `merchant-catalog.jsonl` 能搜到对应餐食或外卖店；`mobility` 写的出行习惯应对齐 `travel-method.jsonl`；`work_schedule` 班次统一用 `mon..sun` 与 `"HH:MM"`（`breaks` 须落在 `[starts, ends]` 内、升序且不重叠；`exceptions` 按规范 `YYYY-MM-DD` 写单班次或 `[]` 表示整日休假）。

---

## 常见校验错误与排查速查表

运行 `worldmock validate <环境目录>` 时，遇到人物文件拒绝可按报错原因直接定位修改：

| 序号 | 错误码 / 报错特征 | 常见根因 | 直接改法 |
| :---: | --- | --- | --- |
| 1 | `PERSONA_INVALID`：`schema_version: Input should be 7` | 仍在沿用旧版 `schema_version = 6` 或缺失版本号 | 顶层写 `schema_version = 7` 并补齐 `impulse_sensitivity` |
| 2 | `PERSONA_INVALID`：`Extra inputs are not permitted` | 残留旧版平铺字段（如 `wake_window`、`background_story`、`health_habits`、`habits`、`tastes`、`body`、`identity`）或拼错键名 | 删除所有已退役旧键，对照全字段速查表核对拼写 |
| 3 | `PERSONA_INVALID`：`Tuple should have ...` / `Input should be a valid tuple` | TOML 数组元素个数越界（如 `channels` 为空或超 `3` 项、`preferences.*` 超 `32` 项、`prior_facts` 超 `32` 项）或错写成标量字符串 | 在 TOML 中照常写合法数组并控制在条数上限内 |
| 4 | `PERSONA_INVALID`：`constitution must not declare clock times or sleep-clock anchors` | `[physiology].constitution` 中写了 `07:30`、`23点`、`起床 8` 等作息钟点 | 删除钟点表述，改用 `chronotype_midsleep` 与 `sleep_need_hours` 调作息 |
| 5 | `PERSONA_INVALID`：`work_schedule weekly contains an invalid weekday` | 班次星期键仍写旧式 `"0"` 至 `"6"` 或拼写错误 | 改为 `mon`、`tue`、`wed`、`thu`、`fri`、`sat`、`sun` |
| 6 | `PERSONA_INVALID`：`sociology.relationships contains duplicate person names` | 两条关系的 `person` 去首尾空白后重名 | 合并或区分 `person` 称谓 |
| 7 | `PERSONA_INVALID`：`initial energy exceeds maximum energy` | `[initial_state].energy_kcal` 超过 `2400` | 调回 `0` 至 `2400` 区间并匹配 `start_time` |
| 8 | `PERSONA_INVALID`：`persona role render exceeds budget: <N> hanzi > 4000` 或 `prior_facts total length exceeds 2400 characters` | 编译后的统一静态 `Role` 超过 `4000` 个 CJK 汉字，或 `initial_state.prior_facts` 各条总长超过 `2400` 字符 | 按上文预算表精简 `traits`、`adaptations`、重复修饰词或非关键关系，或压实 `prior_facts` 文本总长度 |
| 9 | `PERSONA_LOCATION_UNKNOWN` / `HOME_NOT_SLEEPABLE` | 住处、起点或班次地点与 `location.jsonl` 的 `display_name` 对不上，或住处漏标 `is_home: true` / `sleepable: true` | 补齐完整显示名（分店带中文括号标签），并在目录中给住处同时标 `is_home: true` 与 `sleepable: true` |
| 10 | `CONTENT_EMPTY_WITH_MEDIA_TASTES`（运行清单警告） | 目录零 app 绑定内容，但人设 `preferences.apps` 非空或 `coping` 含媒体动词 | 若有意跑无内容场景可忽略；否则给对应内容 app 补内容或精简 `apps`/`coping` |
