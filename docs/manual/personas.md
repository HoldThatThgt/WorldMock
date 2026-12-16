<a name="personas-编写-persona-toml"></a>
# 编写 `personas/*.toml`

环境根的 `personas/` 目录按文件名存放一位或多位数字人声明（`personas/*.toml`，至少一份）；引擎不再接受根目录旧式 `persona.toml`。每个文件采用 `PersonaConfig` v6，沿横轴严格切分**跨时间不变的三维静态本体**（`[physiology]` 生理、`[psychology]` 心理、`[sociology]` 社会）与**仅在模拟起点 `t = start_time` 生效一次的起点快照**（`[initial_state]`）。

引擎严格按表加载、不调用模型，也不替你补缺省值或改数字；三维静态本体由引擎确定性编译为唯一静态 `Role`（汉字预算上限 `800` 汉字），在 `生活决策`、`零点计划`、`日回顾` 与 `个人助手子会话` 四处逐字节共享。所有人物文件的 `agent_id` 以及去除首尾空白后的 `name.strip()` 必须全局唯一；标了必填的字段缺一个、写错类型或出现任何已退役旧字段，`worldmock validate` 就以 `PERSONA_INVALID` 拒绝，并指出具体文件（如 `personas/persona_1.toml`）与字段路径。
数组字段条数不对或写成了别的类型时，原因里的英文说明是 `Tuple should have …` 或 `Input should be a valid tuple`；`personas/*.toml` 和 `config.toml` 里照旧写 TOML 数组。
字段的完整校验规则见[配置](../design/08-configuration.md#configuration-人物声明)。

## 一份完整的例子

```toml
schema_version = 6
agent_id = 1
name = "林悦"

# 生理本体（跨时间不变；constitution 严禁写钟点或睡眠锚句）
[physiology]
age = 32
mass_kg = 55.0
chronotype_midsleep = 3.75
sleep_need_hours = 7.5
lunch_window = ["12:00", "13:00"]
dinner_window = ["19:00", "20:00"]
constitution = "平时每周慢跑三次，体能良好；晚饭后不喝咖啡，否则难以入睡。"

# 心理本体（跨时间不变：动力学超参、大五特质、价值观与压力应对、领域偏好）
[psychology.drives]
social_need_growth_per_hour = 0.06
repeat_fatigue = "medium"
familiar_attachment = "medium"

[psychology.traits]
openness = "中高：乐于尝试新餐馆和纪录片，对产品设计案例保持好奇"
conscientiousness = "高：工作有条理，习惯提前规划日程与购物清单"
extraversion = "中：熟人面前健谈，面对陌生人偏克制"
agreeableness = "中高：合作温和，照顾伴侣与老友感受"
neuroticism = "低偏中：平时情绪平稳，项目赶期时容易紧绷"

[psychology.adaptations]
values = "日常通勤与餐食注重性价比与效率，愿意为喜欢的模型和线下演出付费"
coping = "下班后靠慢跑和拼高达模型抽离减压，睡前刷长视频放松"

[psychology.preferences]
food = ["川菜", "面食", "手冲咖啡"]
content = ["悬疑剧", "纪录片", "产品案例分析"]
apps = ["哔哩哔哩", "美团外卖", "微信"]

# 社会本体（跨时间不变：身份背景、出行习惯、社交规范、制度排班、关系网络）
[sociology]
occupation = "互联网公司产品经理"
living_arrangement = "与伴侣合租公司附近两居室"
home_location = "家"
mobility = "日常通勤偏公共交通或步行，周末郊游视天气打车"
social_style = "熟人圈互动频繁，不主动约不熟的人，社区以点赞收藏为主"

[sociology.work_schedule]
workplace = "公司"
weekly.mon = { starts = "09:00", ends = "18:00", breaks = [["12:00", "13:00"]] }
weekly.tue = { starts = "09:00", ends = "18:00", breaks = [["12:00", "13:00"]] }
weekly.wed = { starts = "09:00", ends = "18:00", breaks = [["12:00", "13:00"]] }
weekly.thu = { starts = "09:00", ends = "18:00", breaks = [["12:00", "13:00"]] }
weekly.fri = { starts = "09:00", ends = "18:00", breaks = [["12:00", "13:00"]] }
exceptions = {}

[[sociology.relationships]]
person = "母亲"
role = "家人"
closeness = "strong"
channels = ["电话", "微信"]

[[sociology.relationships]]
person = "老周"
role = "老友"
closeness = "moderate"
channels = ["微信", "见面"]

# 模拟起点快照（仅在 t = start_time 生效一次；prior_facts 只写开跑前客观事实）
[initial_state]
location = "家"
balance_fen = 200000
energy_kcal = 1800.0
sleep_debt_hours = 0.0
relaxation_need = 0.2
social_need = 0.2
prior_facts = [
  "开跑前一天已把本周产品评审文档发给研发团队。",
  "家里玄关放着上周网购的高达拼装盒，尚未拆封。",
]
current_goals = "本周完成新版本评审并抽空约老周吃顿饭，周末去公园慢跑。"
```

TOML 要求顶层的键写在所有表之前，所以 `schema_version`、`agent_id`、`name` 放在 `[physiology]` 上面。
文件用 UTF-8、不带 BOM、换行只用 LF。

## 每一栏填什么

| 栏 | 必填 | 怎么填 | 谁在用 |
| --- | --- | --- | --- |
| `schema_version` | 是 | 写 `6` | 加载校验 |
| `agent_id`、`name` | 是 | 全局唯一正整数、全局唯一非空白姓名 | 全程主键与静态 `Role` 顶层 `name` |
| `[physiology].age` | 是 | 严格整数，不限范围 | 统一静态 `Role` |
| `[physiology].mass_kg` | 是 | 大于 `0` 且不超过 `300` 的有限数（公斤） | 基础代谢与活动热量消耗 |
| `[physiology].chronotype_midsleep` | 是 | 不上班的日子里一觉的正中是几点（`0 ≤ 值 < 24`） | 昼夜困意相位（不进提示） |
| `[physiology].sleep_need_hours` | 是 | `7` 到 `9` 之间的有限数，写每日基础睡眠需要 | 欠觉公式（不进提示） |
| `[physiology].lunch_window`、`dinner_window` | 是 | 两项 `"HH:MM"` 字符串数组，如 `["12:00", "13:00"]`，满足 `00:00 ≤ start < end ≤ 24:00` | 饭点饥饿加成（不进提示） |
| `[physiology].constitution` | 否 | 躯体过敏、慢性特征与体力活动倾向；**严禁写任何钟点或睡眠锚句** | 统一静态 `Role` |
| `[psychology.drives].social_need_growth_per_hour` | 是 | `0.02` 到 `0.10`；越大越容易想找人说话，`0.06` 居中 | 社交需要增长（不进提示） |
| `[psychology.drives].repeat_fatigue`、`familiar_attachment` | 是 | 各写 `none`、`low`、`medium`、`high` 之一（无缺省值） | 口味表动力学，并在静态 `Role` 渲染为 `psychology.palate_style` 两句定性中文 |
| `[psychology.traits]` 五因子 | 是 | `openness`、`conscientiousness`、`extraversion`、`agreeableness`、`neuroticism` 五项非空白定性描述 | 统一静态 `Role` |
| `[psychology.adaptations].values`、`coping` | 是 | 消费与生活价值观、压力应对方式（均为非空白文字） | 统一静态 `Role`；`coping` 含媒体动词时参与无内容告警检查 |
| `[psychology.preferences].food`、`content`、`apps` | 是 | 非空白文字数组，各自至多 `8` 项（允许写 `[]`） | 统一静态 `Role`；`apps` 参与无内容告警检查 |
| `[sociology].occupation`、`living_arrangement`、`social_style` | 是 | 职业学业身份、居住与地域背景、人际与社区互动规范（不设单字段硬字数截断） | 统一静态 `Role` |
| `[sociology].home_location` | 是 | 目录中实际地点的完整显示名；须标 `is_home: true` 且 `sleepable: true` | 住处解析、驿站与睡眠引导 |
| `[sociology].mobility` | 否 | 市内与城际出行方式习惯 | 统一静态 `Role` |
| `[sociology.work_schedule]` | 否 | `workplace` 写完整地点显示名；`weekly` 用 `mon..sun` 写班次；`exceptions` 按 ISO 日期写班次或 `[]` | 环境层 `duty`/`tomorrow`、零点计划「上班安排」与班次分析 |
| `[[sociology.relationships]]` | 否 | 至多 `8` 项；每项写全局唯一 `person`、`role`、`closeness`（`strong \| moderate \| weak`）与 `channels`（`1..3` 项） | 统一静态 `Role` 与已知人物关系白名单 |
| `[initial_state].location` | 是 | `t = start_time` 起点地点的完整显示名，可与 `home_location` 不同 | 世界初始化 |
| `[initial_state].balance_fen` | 是 | 非负整数分 | 起点账户余额 |
| `[initial_state].energy_kcal` | 是 | `0` 到 `2400` 的有限数（超过 `2400` 报 `initial energy exceeds maximum energy`） | 起点能量 |
| `[initial_state].sleep_debt_hours` | 是 | 非负有限数 | 起点欠觉 |
| `[initial_state].relaxation_need`、`social_need` | 是 | `0` 到 `1` 的有限数 | 起点需要水位 |
| `[initial_state].prior_facts` | 否 | 至多 `12` 条非空白过去式事实（`t < start_time`） | 记忆层「既往事实」与零点计划 |
| `[initial_state].current_goals` | 否 | 人物在起点已知的当下阶段个人目标（不写外部未知突发新闻） | 仅进零点计划 |

不要添加上表之外的任意未知字段（包括旧版平铺人设字段、静态钟点锚点或多人 `agents` 数组）；任何未知字段都会被 `extra="forbid"` 直接拒绝。多人环境请在 `personas/` 下为每位人物各建一个 `.toml` 文件。

## 餐窗、班次与起点快照

- **统一 `"HH:MM"` 与 `mon` 至 `sun`**：`[physiology].lunch_window`、`dinner_window` 与 `[sociology.work_schedule]` 的 `starts`、`ends`、`breaks` 全部使用规范 ASCII `"HH:MM"`（`00:00 ≤ start < end ≤ 24:00`，其中 `"24:00"` 只作结束时刻），班次星期键使用 `mon`、`tue`、`wed`、`thu`、`fri`、`sat`、`sun`（不再使用小数小时或 `"0"` 至 `"6"`）。午饭与晚饭时段不要求互不重叠；同一班次内的 `breaks` 须严格落在 `[starts, ends]` 内、升序且不重叠。
- **作息由物理睡眠模型自然驱动，不在静态文本里写钟点**：旧版五个静态钟点窗口已经彻底废除，`[physiology].constitution` 也会被钟点禁令正则拦下（写 `7:30`、`23点半`、`起床 8` 这类作息钟点都会报 `PERSONA_INVALID`，日常散文如「平时」「点外卖」「以观赛为主」不受影响）。`[physiology].sleep_need_hours` 不决定人物每晚睡多久，只决定欠觉累积速度，见[理解固定世界规则](rules.md)。
- **`[initial_state].prior_facts` 只写客观过去式事实**：把模拟开始之前已经发生且影响后续因果的客观事实写进 `prior_facts`（例如「3 月 5 日曾在朋友圈转发实验室招募动态」），严禁写成永久待办祈使句（「记得去删掉」）。它们会稳定留在记忆层的「既往事实」中，一旦人物在运行中完成对应动作，真实经过会自然记入「今天」和「近三天」形成闭环销账。如果人物在开跑时有已知的近期阶段打算，可以写在可选的 `[initial_state].current_goals` 里供零点计划参考，不要把人物尚未得知的未来突发新闻提前写进去。

## 偏好、关系与口味

每个关系写在 `[[sociology.relationships]]` 里，包含 `person`（去首尾空白全局唯一）、`role`、`closeness` 与 `channels`。亲密度使用三档语义枚举：`strong` 渲染为「很亲近」、`moderate` 渲染为「一般」、`weak` 渲染为「疏远」。联系渠道写 `1` 至 `3` 项非空白文字（例如「电话」「微信」「飞书」「见面」），引擎原样保留。

在 `[psychology.preferences].apps`、`[psychology.adaptations].values` 或 `coping` 里提到用来下单或搜索的 app 时，app 名称要与环境 `app-catalog.jsonl` 里的 `name` 一字不差：只有全角半角、括号写法和空白的差别会被抹平，大小写不同或写简称都对不上。目录里叫「美团外卖」，人设里就不要简写成「美团」。

不要在人设里写「打开某购物 app 看看」：没有登记内容的纯下单购物 app 不能单独打开。想让人物买东西，就写买什么、习惯用哪个 app；想让人物先比价再买，人物会自动通过 `search_world` 搜一搜。这两条背后的规则见[设计环境数据集](resources.md#resources-固定规则怎样落到手机时间线)。

`[psychology.preferences]` 的三个数组分别是爱吃的食物、喜欢看的内容题材和常用 app。当环境里没有任何 app 绑定内容，而人物在 `[psychology.preferences].apps` 写了常用 app，或在 `[psychology.adaptations].coping` 里写了带「看、刷、听」等媒体动词的表述时（不检查 `preferences.content`），运行清单会记一条 `CONTENT_EMPTY_WITH_MEDIA_TASTES` 警告，运行照常进行。

`[psychology.drives]` 里有两个必填的口味档位（无缺省值）：`repeat_fatigue`（重样厌倦度）控制同一样东西吃多了多快觉得腻，`familiar_attachment`（熟店依恋度）控制同一样东西多快吃成常吃顺口。各写 `none`、`low`、`medium`、`high` 之一，写别的词时 `worldmock validate` 以 `PERSONA_INVALID` 拒绝，原因是 `psychology.drives.repeat_fatigue: Input should be 'none', 'low', 'medium' or 'high'`。引擎会把所填两档转成两句定性中文放进统一静态 `Role` 的 `psychology.palate_style`，各档完整措辞见[人物](../design/06-agent.md)「人物身份与画像」。

两个档位合起来决定人物是哪类吃客。同一份午饭天天点，三类人会这样：

| 哪类人 | 重样厌倦度 | 熟店依恋度 | 同一份午饭天天点，会发生什么 |
| --- | :---: | :---: | --- |
| 死忠守旧客 | `none` | `high` | 从不觉得腻；第三天起这一样标成「常吃顺口」，一直顺口下去 |
| 日常轮换客 | `medium` | `medium` | 第三天午饭前就觉得腻，这天换别的，第四天就不腻了；改成每三天吃一回、吃上四五周之后，吃完第二天腻，再过一天又标回「常吃顺口」 |
| 喜新尝鲜客 | `high` | `none` | 第二天就腻；任何东西都不会变成常吃的 |

如果人物一腻就不吃这一样、不腻了再吃，稳定下来的节奏是：低档三天里吃两天，中档隔一天吃一回，高档三天吃一回。腻和顺口只是体感：引擎不拒绝下单，不少给热量，吃不吃、换不换由人物自己定；吃到腻的那一份略增放松需要，吃到顺口的那一份略减，数额见[交换引擎](../design/02-exchange-engine.md)「吃腻与吃顺口」。同一家店换着样点也会慢慢腻，只是比同一样东西慢。

重样厌倦度同时管外卖和家里的饭。在家做饭用了食材包的，按那份食材包认，换着食材包做不会腻；没用食材包的饭按那件事的标题认，例如「做早餐」「一家人吃午饭」。天天在家吃同一顿的人会这样：

| 重样厌倦度 | 照旧天天吃 | 一腻就不在家吃这一顿 |
| :---: | --- | --- |
| 低 | 第五天起几乎顿顿是腻着吃的 | 三天里在家吃两天 |
| 中 | 第三天起 | 隔一天在家吃一回 |
| 高 | 第二天起 | 三天在家吃一回 |

一个外卖上爱换口味、早饭却天天在家吃的人，两个档位表达不出来，只能在两头里取一头。

三维静态本体编译出的统一静态 `Role`（去除顶层 `"layer"` 键后的紧凑 JSON）总计不能超过 **`800` 个汉字**（CJK 基本区 `\u4e00`–`\u9fff`）；`psychology.palate_style` 的两句定性话也计入其中。超出时 `worldmock validate` 以 `PERSONA_INVALID` 拒绝并报出实际汉字数（`persona role render exceeds budget: <汉字数> hanzi > 800 (input-side problem, not truncated)`），引擎绝不静默截断；遇到超限时精简特质、价值观或关系描述即可。

## 体重决定每天吃几顿

`[physiology].mass_kg` 决定人物的消耗：什么都不做每小时消耗 `mass_kg` 千卡，一天的基础消耗是 `24 × mass_kg` 千卡，活动再按强度加上超出静坐的部分。欠觉不超过 8 小时时，一件食品实得 540 千卡，一件零食实得 180 千卡；用一天的消耗除以它们，就能估出人物一天要吃几顿。55 公斤的人一日三餐基本持平，70 公斤的人三餐之外还要约三件零食。
能量池上限是 2400 千卡，饥饿阈值对所有体重相同；一次买两份时，收货后超过 2400 的部分作废。
在地点做完一件 `completion_effects.food` 写了 `meal` 的事，与收到一件食品等量，欠觉不超过 8 小时时实得 540 千卡；写了 `snack` 的与收到一件零食等量。估算一天吃几顿时把它们算进去。
体重接近 100 公斤时，静息一天就耗尽整个能量池。
