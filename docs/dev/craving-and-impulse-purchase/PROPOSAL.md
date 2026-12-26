# 正向渴望蓄能与冲动破例：按人设给出心里惦记与心痒难耐的体感

- **状态**：已获所有者裁决批准并进入实现（2026-12-26 裁决按全部推荐项落地，含 `CatalogManifest.format_version` 升至 `10`）
- **关联议题**：[Issue #28 正向渴望蓄能与冲动破例机制建模：纯负向匮乏稳态叠加推理模型法务式审条款偏置致非餐饮心仪商品与演出票零成交](https://github.com/HoldThatThgt/WorldMock/issues/28)
- **分析基线**：`WorldMock` 当前主线提交 `c9b8fddb`（在议题所引 `598bf4ad` 之上合入了 `#27`，全部结构版本号一致：`RULES_VERSION = 13`、`CatalogManifest.format_version = 9`、`PersonaConfig.schema_version = 6`、`RunConfig.schema_version = 6`、`WORLD_SCHEMA_VERSION = 22`、`RUN_MANIFEST_SCHEMA_VERSION = 11`、`EXPORT_SCHEMA_VERSION = 13`、`quality.json schema_version = 14`；注：`c9b8fddb` 已在 `环境层.balance` 与 `零点计划` 公开当前可用余额，正好作为本方案衡量预算可承受性的前置事实）
- **相关模块设计**：[交换引擎](../../design/02-exchange-engine.md)、[资源引擎](../../design/03-resource-engine.md)、[模拟引擎](../../design/04-simulation-engine.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[配置](../../design/08-configuration.md)、[状态与序列化](../../design/09-io-formats.md)
- **证据范围**：本机已对 `c9b8fddb` 涉及源码及 `WorldMock-Dataset` 两份长周期冻结实跑导出做逐行核查与离线轨迹回放验证——包括议题引用的 `uid_25` 林奕聪 42 天实跑（`20261219T153846Z-cluster-uid25-v6-20261219-full`，`run_id = c22f087052b04b43bd95ba125ad933d4`，初始余额 `5,200` 元、`2,127` 项活动、`163` 笔成交）以及 `#26` 合入后的 `uid_06` 林远 39 天实跑（`20261224T131834Z-cluster-uid06-v6-20261223-full`，初始余额 `1,800` 元、`2,348` 项活动、`139` 笔成交）；参数表已在两份真实活动轨迹上完成离线数值校准，尚未发起计费真实模型重跑。

---

## 1. 人物今天为什么买不下一张心仪门票

在当前的 WorldMock 里，人物买一顿午饭与买一张追了一个月的演出门票，面对的是两条完全不对称的心理回路。

饿了点外卖时，能量池持续下降把饥饿体感一路推到「饿」「很饿」「饿得难受」，持续不适还会额外推高放松需要，口味表也会明确告诉他什么吃腻了、什么常吃顺口，收到外卖立刻补回热量。反过来，当 `uid_25` 林奕聪在 42 天里看了 128 条 KPL 赛事直播、二路解说与场次公告、手握超过 5,000 元可用余额、盼到 4 月 7 日开票日搜出 180 元的《2025KPL春季赛北京主场单场票》时，他在观察层里感受不到任何日积月累的渴望张力——买下这张票在底层只减固定 `0.10` 的放松需要，和免费刷十分钟短视频完全等价；不买也不会带来任何错失代价。

更致命的是，商品目录单行简介只有数十字，天然不可能列出具体对阵战队、检票细则或拆封退改合同。此时搜索子会话与个人助手子会话受防幻觉边界约束，把“目录未展开”直接写成了“关键条件未闭环，建议暂不付款”；主循环的推理模型又把人设里并列的“喜欢 KPL 线下赛舍得买”和“消费前先比清楚条件”当成了严格逻辑与门，于是连刷数轮后主动放弃下单，比赛日当天留在宿舍睡了几段小憩、看了场线上直播。

```mermaid
flowchart TD
    subgraph FoodLoop["餐饮消费回路: 负向匮乏持续施压"]
        F1["能量持续下降 -> 饥饿体感升级 + 持续不适升压"] --> F2["口味表提示吃腻或吃顺口"]
        F2 --> F3["下单外卖收货 -> 立刻补回热量并留核验记录"]
    end

    subgraph GoodsDeadlock["非餐饮心仪消费回路: 单向法务抑制死锁"]
        G1["42 天完播 128 条 KPL 赛事与场次公告 (零正向存量累积)"] --> G2["收货恒减 0.10 放松需要 (与免费刷视频同质且零错失代价)"]
        G2 --> G3["静态商品目录仅 60 字简介 (无完整对阵、卡口表与退改条款)"]
        G3 --> G4["搜索摘要与个人助手越界回复: 关键条件未闭环，建议暂不付款"]
        G4 --> G5["主循环把人设并列习惯执行为严格与门 -> 全票否决下单"]
    end
```

### 1.1 源码与双人物长周期实跑核对

逐条核对 `c9b8fddb` 源码与 `uid_25`、`uid_06` 两份完整实跑的 `activities.jsonl`、`purchases.jsonl` 与时间线后，议题四处定位全部属实，且跨人物普遍存在；同时新查出三处必须随本方案一并收口的工程暗桩：

| 序号 | 核查维度与涉及源码 | 源码与实跑核对事实 | 核查结论 |
| :---: | :--- | :--- | :--- |
| 1 | 商品收货回报扁平与无错失代价（[constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py)、[operators.py](../../../src/worldmock/exchange_engine/commerce/operators.py)、[receipt.py](../../../src/worldmock/simulation_engine/commerce/fulfillment/receipt.py)） | `evaluate_goods_receipt` 对全部 `drink` 与 `goods` 一律返回固定 `GOODS_RELAXATION_RELIEF = 0.10`；跳过购买或错过演出开赛时刻不产生任何放松需要反噬 | **属实** |
| 2 | 跨人物非餐饮可选消费零成交普遍性（`uid_25` 42 天与 `uid_06` 39 天冻结实跑） | `uid_25` 全周期 `163` 单中 `162` 单为餐饮（`141` 食品、`21` 零食），仅 `1` 单 `goods` 是 `1` 元美团外卖券；完播 `128` 条 KPL 与 `53` 条镜头内容、搜索镜头 `14` 次与 KPL 门票 `4` 次全部 `0` 成交。`uid_06` 全周期 `139` 单中除 `13` 单每日回调催买的做饭食材（鸡蛋、时蔬）外，完播 `16` 次 `honeydip` 专辑、聊台球 `37` 次、多次搜出巡演票与台球券，非食材可选商品同样 `0` 成交 | **属实，跨人物普遍存在** |
| 3 | 心理本体缺少消费冲动维度（[models.py](../../../src/worldmock/configuration/inputs/models.py)、[role.py](../../../src/worldmock/configuration/persona/role.py)） | `[psychology.drives]` 仅有社交增长率与饮食两项口味档位；价值观与大五特质只编译为静态文本，无法随线索暴露动态升温以在特定窗口压过日常审慎习惯 | **属实** |
| 4 | 主循环观察与系统层缺少正向渴望体感及认知分辨率规则（[environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py)、[search_projection.py](../../../src/worldmock/simulation_engine/observation/layers/search_projection.py)、[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py)） | 仅饮食侧有 `palate` 清单与短语；非餐饮商品每次唤醒均在同等高认知分辨率下重审交易条款，无“已惦记很久、此刻很想拿下”的心理张力表达 | **属实** |
| 5 | **补充发现**：搜索子会话与个人助手子会话越界劝退（[search_prompt.py](../../../src/worldmock/agents/search/search_prompt.py)、[assistant_prompt.py](../../../src/worldmock/agents/assistant/assistant_prompt.py)、[assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py)） | `uid_25` 4 月 7 日开票日实录中，`search_world` 摘要越界写出「对阵双方、开赛时间、退改条件均未核清，建议暂不付款」；`DeepSeek` 个人助手因 `_environment_snapshot` 未传入 `palate` 与非餐饮渴望状态且不知目录 `summary` 只是概要卡片，直接回复「关键条件尚未闭环，继续暂不付款是稳妥的」 | **新增暗桩，须同步收口** |
| 6 | **补充发现**：目录商品缺少结构化售卖窗口（[catalog/models.py](../../../src/worldmock/resource_engine/catalog/models.py)、[purchase_offers.py](../../../src/worldmock/simulation_engine/commerce/purchase/purchase_offers.py)） | `Location`、`ContentPrerequisite` 与 `MapEdge` 均有 `opens`，唯有 `Goods` 无售卖时效结构；`kpl-ticket-spring` 的“4 月 7 日开票、4 月 13 日开赛”只写在中文 `summary` 散文里，导致 3 月 8 日与 4 月 18 日报价都显示 `可以下单`，引擎既无法确定性判定临期稀缺，也无法在开赛截止后阻断过期购票与结算错失遗憾 | **新增暗桩，须结构化补齐** |
| 7 | **补充发现**：即时票务与快递包裹无 `quality` 字段被收货核验行跳过（[progress_layer.py](../../../src/worldmock/simulation_engine/observation/layers/progress_layer.py)、[entries.py](../../../src/worldmock/simulation_engine/observation/memory/entries.py)、[settled_text.py](../../../src/worldmock/simulation_engine/observation/wording/settled_text.py)） | 现行 `进度层` 与 `记忆层.今天` 仅对含 `quality`（线下到店与外卖）的 `goods_received` 生成收货行，而猫眼/秀动/12306 电子票（`instant: true`）与淘宝/京东快递（`station_pickup`）均不抽品质；若不放行带执念结论的无品质收货行，圆梦体验无法进入当日记忆与零点日记 | **新增暗桩，须打通闭环** |

---

## 2. 这次改什么，不改什么

**心里惦记、心痒难耐与吃腻、吃顺口对偶，作为引擎按人设和经历算出的心理体感，用简短定性中文告诉人物；买不买、何时买、买完怎么评价，始终由人物自己决定。**

引擎绝不替人物硬编码下单，也不放松对搜索子会话与个人助手子会话的防幻觉事实白名单约束。两套体感机制在商品目录上实行**完全正交划分（零重叠）**：

- **口味表（`palate`）管辖域**：维持既有边界不变——饮食三类商品（`meal`、`snack`、`drink`）、食材包商品（`Catalog.kit_goods()`，即重置做饭食材状态的鸡蛋、蔬菜、食材包等）以及供餐的地点内容。
- **执念表（`craving`）管辖域**：其余全部 `category == "goods"` 且不属于 `Catalog.kit_goods()` 的非饮食、非食材包商品（演出与赛事门票、车票房晚、摄影与运动器材、服饰数码、图书配件等）。

```mermaid
flowchart TD
    Persona["人物声明 psychology.drives: 冲动敏感度 (四档必填)"] --> Ledger
    Catalog["商品目录可选声明: 售卖窗口 sale_window 与 线索词 cue_keywords"] --> Ledger

    CueSearch["检索浏览线索: search_world 或 ask_assistant 返回非饮食非食材包商品卡片"] -->|"提交时刻写入"| Ledger["AgentState.craving_table (执念表: 执念存量 + 上次触动时刻)"]
    CueContent["内容完播线索: 完整播完命中商品 cue_keywords 的应用或地点内容"] -->|"提交时刻写入"| Ledger

    Ledger -->|"只读换算净冲动强度 (叠加放松需要与临期窗口，扣除预算阻力)"| EnvGate["起念关口: 环境层 craving 清单 (心里惦记 / 心痒难耐)"]
    Ledger -->|"完结时只读附签 (搜索子会话内部仍零人设零执念隔离)"| CardGate["候选与分辨率关口: goods_rows 附短签 + 系统层破例规则 + 子会话纠偏"]
    Ledger -->|"收货清零或售卖窗口到期未买"| SettleGate["结算关口: 圆梦额外放松缓解 / 错过窗口遗憾增烦闷"]

    SettleGate --> Memory["进度层 + 记忆层今天核验行 (含无品质即时票与快递) -> 零点日记"]
```

**不改的部分**：饮食热量、饮品与普通商品的基础 `0.10` 收货缓解、到店与外卖的品质抽样、`口味表` 规则、搜索子会话零人设零余额零执念隔离、工具数量与参数形状（不新增原生工具，也不在 `config.toml` 增加多余配置旋钮）、唤醒触发词表（心念清单不新增唤醒原因）。

---

## 3. 人设冲动敏感度、目录可选窗口与执念表动力学

### 3.1 人设新增冲动敏感度档位

在 `personas/*.toml` 的 `[psychology.drives]` 新增必填字段 `impulse_sensitivity`（无缺省值），直接复用 [types.py](../../../src/worldmock/exchange_engine/definitions/types.py) 既有的四档 `ReliefLevel`（`none`、`low`、`medium`、`high`），经 [role.py](../../../src/worldmock/configuration/persona/role.py) 编译为统一静态 `Role` 的 `psychology.impulse_style`（不含数字与英文档位名，同步写入工作区 `MEMORY.md` 身份段，计入既有 `4000` 汉字预算）。

与饮食口味档位一样，每一档既对应一句人物开局即能读懂的定性中文话术，也对应一套清晰的动力学参数（脉冲增益系数 $\phi_i$ 与预算阻力系数 $\lambda_i$）：

| 序号 | 档位 | 编译进静态 `Role` 的定性话术（`psychology.impulse_style`） | 占余额 `3.5%` 的限时票（如 180 元 KPL 票） | 占余额 `25%` 的常驻大件（如 1,299 元镜头） |
| :---: | :---: | :--- | :--- | :--- |
| 1 | `none` | 买非刚需的东西一贯冷静克制，看再多相关内容也不会心头一热冲动拍板 | 永不上榜，始终按常规理性评估 | 永不上榜，始终按常规理性评估 |
| 2 | `low` | 对喜欢的物件或活动会放在心上惦记，但花钱很克制，只有惦记很久又赶上快截止且花费不高时才会破例拿下 | 持续追更近两周进入「心里惦记」，唯独蓄满执念又赶上开票临期窗口才冲入「心痒难耐」 | 平常连「心里惦记」都难上榜，绝不冲动剁手 |
| 3 | `medium` | 对长期喜欢的事物会越看越惦记；遇上大件仍会权衡预算缓一缓，但赶上心仪现场窗口或烦闷时碰到负担得起的心头好会爽快拿下 | 追更约五天进入「心里惦记」，开票临期窗口到来直接冲入「心痒难耐」；如 `uid_25` 林奕聪 | 哪怕反复搜索种草满月、处于烦闷期，也稳稳停在「心里惦记」继续比价，不越过「心痒难耐」线 |
| 4 | `high` | 容易被反复刷到的喜爱事物勾起心瘾，越看越心痒；兴头上来或烦闷想解压时，哪怕单价不低也常顺着心意果断拍板 | 追更三天「心里惦记」，四天赶上窗口即「心痒难耐」 | 反复种草后平常「心里惦记」，遇上压力烦闷（`很想放松`）时冲破「心痒难耐」果断剁手 |

### 3.2 商品目录两项可选声明

在 [catalog/models.py](../../../src/worldmock/resource_engine/catalog/models.py) 的 `Goods` 模型新增两项**可选声明**（仅允许 `category == "goods"` 且非 `Catalog.kit_goods()` 商品填写，填在餐饮或食材包上在目录登记期直接拒绝；普通日用品、常驻无主题关联商品全部省略，无需填表）：

| 序号 | 可选字段 | 结构与校验约束 | 作用语义 |
| :---: | :--- | :--- | :--- |
| 1 | `sale_window` | 可选对象 `{"starts"?: "YYYY-MM-DDTHH:MM", "ends"?: "YYYY-MM-DDTHH:MM"}`，省略表示无售卖时效限制；至少填写一端，两端同填时严格满足 `starts < ends`，按运行配置时区求值 | `t < starts` 时搜索与咨询可见并正常累积执念，但购买报价拒绝并显示「`M月D日 HH:MM 开售`」；`starts <= t < ends` 正常可买，且距 `ends` 不超过 `7` 天时令临期窗口指示量 $U_{\text{window}}(k, t) = 1$；`t >= ends` 购买报价拒绝（「已截止售卖」）并在跨过 `ends` 时触发一次未购错失遗憾结算 |
| 2 | `cue_keywords` | 可选非空白字符串元组，默认 `()`（每项长度 `>= 2`，去重，至多 `12` 项） | 人物完整播完（`completed == True`）一条应用或地点内容时，若该内容标题或摘要按不区分大小写子串命中某未过期商品的任一线索词，即为该商品叠加一次内容线索脉冲；如 `kpl-ticket-spring` 填 `["KPL", "DRG", "AG超玩会"]`，`mingjiang-75f2` 填 `["铭匠", "75mm", "75f2"]`，外卖神券与日用百货省略此项，彻底杜绝共享池无关商品误触 |

对于未填写 `cue_keywords` 的普通非饮食非食材包商品，只要人物反复通过 `search_world` 或 `ask_assistant` 主动搜索查看，仍会通过**检索浏览线索**自然建立执念存量。

### 3.3 执念表状态方程、门槛与参数校准

**状态存储形状**：在 [agent.py](../../../src/worldmock/state/world/agent.py) 中为 `AgentState` 新增稀疏映射 `craving_table: CravingTable`（`rows: dict[str, CravingRow]`，键为非饮食非食材包 `goods_id`），每行仅存两个标量：

- `craving_stock: float`（$w_0 \in [0, W_{\max}]$，上次触动或清零后的执念存量）；
- `last_cued_at: int`（$t_0 \ge 0$，上次写入的 UTC 纪元秒）。

**只读惰性换算**：观察、搜索与个人助手卡片投影均只做纯函数读取，绝不写回状态：

$$w_{i,k}(t) = w_0 \cdot 2^{-(t - t_0) / \tau_w}$$

**权威提交写入**：仅在「`search_world` 或 `ask_assistant` 完结返回该非饮食非食材包商品卡片」「完整播完命中 `cue_keywords` 的内容」「商品真实收货」「售卖窗口到期未买」四类提交时刻写入：

- 线索写入（商品未过期、未处于已付款在途状态、且所属 `gain_on_goods` 凭证状态未达上限时）：

$$w_0 \leftarrow \min\!\Bigl(W_{\max},\; w_{i,k}(t) + \phi_i \cdot c_{\text{cue}}\Bigr), \qquad t_0 \leftarrow t$$

- 收货或窗口过期清零：$w_0 \leftarrow 0.0$，$t_0 \leftarrow t$。

**净冲动强度与两档体感判定**：读取时结合当前放松需要 $N_{\text{relax}}(t) \in [0, 1]$、临期窗口指示量 $U_{\text{window}}(k, t) \in \{0, 1\}$、商品单价 $P_k$（分）与人物当前余额 $B(t)$（分）计算净冲动强度：

$$I_{i,k}(t) = w_{i,k}(t) \cdot \bigl(1 + \beta_r N_{\text{relax}}(t) + \beta_u U_{\text{window}}(k, t)\bigr) - \lambda_i \cdot \frac{P_k}{\max(B(t), 1)}$$

并按以下顺序应用三道前置门禁后再切分两档体感：

- **停售、在途与持票抑制**：若已过 `sale_window.ends`、本人已有该商品的已付款在途订单（状态为 `pending`、`arrived` 或 `ready_for_pickup`），或该商品所属 `CallbackState.gain_on_goods` 凭证状态当前已达上限（`callback_states[state] >= cap`），直接返回无体感，绝不在包裹在途或已持票时重复催买。
- **未开售与买不起封顶**：若尚未到 `sale_window.starts` 或当前余额不足以支付单件商品单价（$B(t) < P_k$），禁止进入顶档「心痒难耐」——只要执念存量或净冲动跨过惦记线（未开售看 $I_{i,k}(t) \ge \theta_{\text{mind}}$，买不起看 $w_{i,k}(t) \ge \theta_{\text{mind}}$），封顶为「心里惦记」，既保留真实挂念又杜绝诱导 `INSUFFICIENT_FUNDS` 或未开售拒单。
- **正常可购分档**：$I_{i,k}(t) \ge \theta_{\text{itch}}$ 为 **心痒难耐**（`itching`），$\theta_{\text{mind}} \le I_{i,k}(t) < \theta_{\text{itch}}$ 为 **心里惦记**（`on_mind`），低于 $\theta_{\text{mind}}$ 为无体感。

**建议固定常数表**（唯一维护于 [constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py)，随 `RULES_VERSION` 冻结）：

| 序号 | 常数含义 | 建议取值 | 行为学意义 |
| :---: | :--- | :---: | :--- |
| 1 | 执念存量半衰期 $\tau_w$ | `10` 天（`864000` 秒） | 长期热爱跨周持续蓄能，但停看两三周会自然淡忘 |
| 2 | 执念存量封顶 $W_{\max}$ | `1.85` | 严格低于心痒线 `2.0`：平静且无截止期时单靠记忆存量绝不自动上头，必须叠加临期窗口或烦闷放大因子 |
| 3 | 惦记线 $\theta_{\text{mind}}$ / 心痒线 $\theta_{\text{itch}}$ | `1.0` / `2.0` | 两档清晰分界，与口味表 `1.0` 刻度一致 |
| 4 | 临期窗口视野 `CRAVING_WINDOW_HORIZON_SECONDS` | `7` 天（`604800` 秒） | 4 月 7 日开票距 4 月 13 日开赛恰在 `7` 天内即刻激活；五一音乐节在 3 月提前观望时不误激活，4 月下旬临近再拉升 |
| 5 | 脉冲系数 $\phi_i$（按冲动敏感度四档） | `none: 0.0`、`low: 0.55`、`medium: 1.0`、`high: 1.6` | 控制不同人设种草升温速度 |
| 6 | 预算阻力系数 $\lambda_i$（按冲动敏感度四档） | `none: 5.5`、`low: 5.5`、`medium: 3.2`、`high: 1.0` | 控制理性自我对高占比支出的刹车力度 |
| 7 | 单次搜索/咨询脉冲 $c_{\text{search}}$ 与内容完播脉冲 $c_{\text{content}}$ | `0.35` / `0.12` | `medium` 单次偶遇搜出（`0.35`）绝不上榜，主动反复搜 `3` 次或连续看同主题内容约 `5` 天跨过惦记线 |
| 8 | 烦闷放大系数 $\beta_r$ 与临期稀缺放大系数 $\beta_u$ | `0.35` / `0.50` | 处于「很想放松」（$N_{\text{relax}} \ge 0.6$）放大约 `21%~35%`；进入临期售卖窗口放大 `50%` |
| 9 | 圆梦额外放松缓解（收货叠加在 `0.10` 之后） | `on_mind` 减 `0.12`、`itching` 减 `0.25` | 顶档心愿拿下总计缓解 `0.35`（约抵消 `4.4` 小时清醒烦闷），彻底打破与免费刷视频的同质替代 |
| 10 | 窗口截止错失遗憾烦闷增量 | `0.15` | 惦记商品错过 `sale_window.ends` 仍未购入时结算一次，约相当于额外积攒近 `2` 小时烦闷 |

**五组典型价格与处境的精确数值验证**（饱和存量 $w = 1.85$，除 `none` 恒为 `0`）：

| 序号 | 典型商品与处境 | `none` | `low` | `medium`（如 `uid_25`） | `high` |
| :---: | :--- | :---: | :---: | :---: | :---: |
| 1 | 平静期常驻小配件（49 元 UV 镜，占余额 `0.94%`，$U=0$，$N_{\text{relax}}=0.15$） | `-0.05`（无） | `+1.90`（心里惦记） | `+1.92`（心里惦记） | `+1.94`（心里惦记） |
| 2 | 烦闷期常驻平价爱好（260 元，占余额 `5.0%`，$U=0$，$N_{\text{relax}}=0.65$） | `-0.28`（无） | `+2.00`（`1.996` 心里惦记） | **`+2.11`（心痒难耐）** | **`+2.22`（心痒难耐）** |
| 3 | 平静期开票窗口门票（180 元 KPL 票，占余额 `3.5%`，$U=1$，$N_{\text{relax}}=0.15$） | `-0.19`（无） | **`+2.68`（心痒难耐）** | **`+2.76`（心痒难耐）** | **`+2.84`（心痒难耐）** |
| 4 | 平静期常驻千元大件（1,299 元镜头，占余额 `25%`，$U=0$，$N_{\text{relax}}=0.20$） | `-1.38`（无） | `+0.61`（无） | `+1.18`（心里惦记） | `+1.73`（心里惦记） |
| 5 | 烦闷期常驻千元大件（1,299 元镜头，占余额 `25%`，$U=0$，$N_{\text{relax}}=0.70$） | `-1.38`（无） | `+0.93`（无） | `+1.50`（心里惦记） | **`+2.05`（心痒难耐）** |

按 `uid_25` 典型节奏（每日看 `2` 条 KPL 相关内容，占余额 `3.5%`）：`medium` 第 `5` 天进入「心里惦记」，第 `7` 天若恰在开票窗口期即达「心痒难耐」；`low` 须追更 `12` 天才进「心里惦记」，且无窗口时永不进「心痒难耐」，须攒满 `17` 天又撞上开票窗口才触发破例；`high` 第 `3` 天惦记、第 `4` 天赶上窗口即心痒。

---

## 4. 与议题参考方案不同的关键修正

对照 `c9b8fddb` 源码约束与 `uid_25`、`uid_06` 实跑离线回放，本方案在议题参考公式之上做了六处面向长期架构的收口：

- **只读惰性换算，绝不在观察构建时回写世界状态**：议题未区分读写时机；但 `ObservationBuilder` 在并发屏障的只读快照上运行，读取不得写状态。与 `口味表` 一致，观察与投影只做纯函数衰减换算，写入仅在权威提交时刻发生，保证恢复重放与观察次数无关。
- **冲动敏感度同时调制脉冲增益 $\phi_i$ 与预算阻力 $\lambda_i$，并把封顶设为 $W_{\max} = 1.85 < \theta_{\text{itch}}$**：离线验证表明，若固定 $\lambda$ 而只调 $\phi_i$，当 `medium` 与 `high` 均触顶后净冲动完全重合，高冲动人设在烦闷期也买不下占余额 `25%` 的大件；而若 $W_{\max} \ge 2.0$，平静期的 49 元常驻小配件会仅凭累积次数无端跃入「心痒难耐」。将封顶压在 `1.85` 严格兑现了 Berridge 理论中「记忆痕迹须与状态放大因子相乘才触发行动渴望」的门控性质。
- **采用目录可选 `cue_keywords` 与 `sale_window` 替代共享池盲目分词，并按同凭证状态折叠环境层代表项**：在 `uid_25`（327 件共享池 `goods`）与 `uid_06`（209 件）实跑轨迹上回放双字分词匹配发现，盲目匹配会把首日搜过一次的「美团满减券」借后续日常外卖内容一路刷到封顶，会把「2025KPL」因数字粘连漏配，还会让 `uid_06` 搜出的 5 张台球一小时券独占全部环境层名额挤掉 `honeydip` 巡演票。改为显式可选 `cue_keywords` 与 `sale_window`，并在环境层清单对共享同一 `CallbackState.gain_on_goods` 的替代票券仅展示净冲动最高的一项代表，彻底根除误触与刷屏。
- **补齐未开售、买不起与在途已购三道前置门禁**：余额低于单价或未到开售时刻时最高停在「心里惦记」，不诱导无效拒单；订单已付款在途（如快递途中的 75mm 镜头）或对应单次凭证状态已达上限时暂停心念提示，防止包裹尚在路上就冲动再买第二件。
- **遗憾烦闷仅在售卖窗口截止未买时一次性结算，不对每次比价未买扣罚**：若每次搜索看到候选没立刻下单就加烦闷，人物正常比价观望或先赶路去实验室稍后再买都会遭误罚；改为仅当带 `sale_window.ends` 的已惦记商品跨过截止时刻仍未购入时结算一次 `0.15` 放松需要增量，语义清晰且无误伤。
- **同步治理搜索与个人助手子会话越界劝退，并打通无品质商品的收货核验行**：在 `search_prompt.py` 禁止输出劝买劝退建议，在 `assistant_activity.py` 向个人助手同步可读 `palate` 与 `craving` 并澄清目录 `summary` 为概要卡片，同时在 `progress_layer.py` 与 `entries.py` 放行带执念结论的无品质收货核验句，确保从拍板下单到零点日记全链路畅通。

---

## 5. 三关口非数值传导与子会话协同

以 `uid_25` 林奕聪（`medium`）为例：3 月下旬反复追更 KPL 与搜过一次猫眼后，环境层「心里惦记」挂着《2025KPL春季赛北京主场单场票》与《铭匠AF 75mm F2全画幅镜头》；4 月 7 日开票窗开启后，180 元主场票跃入「心痒难耐」，而 1,299 元镜头仍稳在「心里惦记」；他在猫眼搜出主场票时卡片标着「心痒难耐」，咨询 `DeepSeek` 时助手如实说明目录未列具体对阵但结合他的强烈心意与充裕余额支持果断拿下；付款即刻收到电子票后，收货额外减 `0.25` 放松需要并清空该票存量，当天记忆核验记下「收到2025KPL春季赛北京主场单场票：心心念念好久，总算拿下了」，零点写进日记，4 月 13 日凭 `kpl-pass` 赴电竞馆现场观赛。如果他硬生生拖到 4 月 13 日 15:00 仍未购票，环境会在该刻清零存量、增加 `0.15` 放松需要并写下「错过了2025KPL春季赛北京主场单场票的购买窗口，心里有些遗憾」。

| 序号 | 传导关口与落点 | 人物或子会话所见内容 | 边界与隔离约束 |
| :---: | :--- | :--- | :--- |
| 1 | **起念关口**（[environment_layer.py](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py)、[observe.py](../../../src/worldmock/simulation_engine/observation/layers/observe.py)、[prompt_schemas.py](../../../src/worldmock/agents/prompt/prompt_schemas.py)） | `环境层` 紧随 `palate` 之后新增 `"craving": {"on_mind": [...], "itching": [...]}`，两张名称清单各至多 `3` 项，可为空；按净冲动降序、名称码点升序，同 `gain_on_goods` 凭证状态仅留最高一项代表 | 纳入 `_environment_changes` 差量，仅在清单变化时下发；不新增唤醒原因，不暴露任何存量或分值 |
| 2 | **候选投影与认知分辨率关口**（[search_activity.py](../../../src/worldmock/simulation_engine/activities/search/search_activity.py)、[search_projection.py](../../../src/worldmock/simulation_engine/observation/layers/search_projection.py)、[life_prompt.py](../../../src/worldmock/agents/prompt/life_prompt.py)、[search_prompt.py](../../../src/worldmock/agents/search/search_prompt.py)、[assistant_activity.py](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py)、[assistant_prompt.py](../../../src/worldmock/agents/assistant/assistant_prompt.py)） | `answer_goods_rows` 对非饮食非食材包商品附只读 `"craving"`（`"心里惦记"`、`"心痒难耐"` 或省略）；`系统层` 新增与 `palate` 对偶的心念与降分辨率规则，说明目录 `summary` 只是概要卡片，对「心痒难耐」且可购可承受的目标允许破例直接拍板；`搜索子会话` 禁写劝买劝退付款建议；`个人助手子会话` 的 `environment` 快照同步可读 `palate` 与 `craving` 并明示目录概要属性 | `SearchSessionRunner` 内部工具回执保持零人设、零余额、零执念严格隔离；`goods_rows` 标签只在子会话交卷之后由引擎附加；两类子会话仍严守 Fact Guard 禁止编造任何未登记条款 |
| 3 | **成交圆梦与窗口错失关口**（[receipt.py](../../../src/worldmock/simulation_engine/commerce/fulfillment/receipt.py)、时钟到期结算、[progress_layer.py](../../../src/worldmock/simulation_engine/observation/layers/progress_layer.py)、[entries.py](../../../src/worldmock/simulation_engine/observation/memory/entries.py)、[settled_text.py](../../../src/worldmock/simulation_engine/observation/wording/settled_text.py)、[memory_digest.py](../../../src/worldmock/simulation_engine/evidence/memory_digest.py)） | 收货先结基础 `0.10` 缓解，再按清零前结论结额外缓解（`on_mind` 减 `0.12`、`itching` 减 `0.25`，分录原因 `craving:fulfilled`）并清零存量；有品质收货在品质句后接「，惦记多日，总算到手了」或「，心心念念好久，总算拿下了」，无品质收货（电子票、驿站快递）在有结论时写出「收到〈商品名〉：〈执念半句〉」；窗口到期未买写 `environment_event(kind="craving_expired")`（加 `0.15` 放松需要，分录原因 `craving:missed`）并在进度层与今天条目写出「错过了〈商品名〉的购买窗口，心里有些遗憾」；日回顾模板补半句让圆梦与遗憾照实入日记 | 与 `palate` 共用既有 `rhythm.py::_apply_discomfort_pulse` 最大值基线保护，绝不越界 `[0, 1]`；普通无执念即时商品与快递不新增冗余收货行；窗口到期结算在人物睡眠时不叫醒 |

---

## 6. 落地边界、契约版本演进与验收计划

### 6.1 受影响模块与设计文档清单

| 序号 | 所属模块或外部仓库 | 计划变更职责 |
| :---: | :--- | :--- |
| 1 | [交换引擎](../../design/02-exchange-engine.md) | 新增执念规则纯函数模块（与 [taste.py](../../../src/worldmock/exchange_engine/commerce/taste.py) 对偶），在 [constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py) 冻结全部常数，更新「放松与社交需要」事件性变化清单（加入圆梦缓解与错失遗憾） |
| 2 | [资源引擎](../../design/03-resource-engine.md) | 在 `Goods` 新增可选 `sale_window` 与 `cue_keywords`（禁止填在餐饮或食材包上），登记期校验起止合法性与关键词格式 |
| 3 | [模拟引擎](../../design/04-simulation-engine.md) | 新增执念表读写模块（与 [palate.py](../../../src/worldmock/simulation_engine/body/palate.py) 对偶）；接入 `quote_goods` 售卖窗口门禁、搜索/咨询完结与内容完播写入、`settle_receipt` 圆梦结算与清零、时钟跨过 `sale_window.ends` 错失结算，以及环境层/卡片/个人助手快照投影 |
| 4 | [记录引擎](../../design/05-recording-engine.md) | 非饮食非食材包商品的 `goods_received` 事件与导出 `purchases.jsonl` 收货行新增 `craving` 证据字段；[environment_events.py](../../../src/worldmock/recording_engine/events/environment_events.py) 与 [invariants.py](../../../src/worldmock/recording_engine/validation/invariants.py) 新增 `craving_expired` 校验与收货 `craving` 对账认证 |
| 5 | [人物](../../design/06-agent.md) | `Role` 新增 `psychology.impulse_style`；`环境层` 新增 `craving` 与差量；`goods_rows` 新增可选 `craving` 短语；更新 `系统层`、`搜索子会话`、`个人助手子会话` 与 `日回顾` 提示词；打通带执念结论的无品质收货核验行与 `craving_expired` 条目 |
| 6 | [配置](../../design/08-configuration.md)与[状态与序列化](../../design/09-io-formats.md) | `PersonaConfig` `[psychology.drives]` 新增必填 `impulse_sensitivity`；`AgentState` 新增 `craving_table` 与检查点模型校验 |
| 7 | 用户手册（[personas.md](../../manual/personas.md)、[resources.md](../../manual/resources.md)、[rules.md](../../manual/rules.md)） | 补充冲动敏感度四档填写说明、目录 `sale_window` 与 `cue_keywords` 可选声明方式以及执念规则说明 |
| 8 | 下游 `WorldMock-Dataset` 协同（不在本仓提交内） | 各人物 `personas/*.toml` 升级至 `schema_version = 7` 并补齐 `impulse_sensitivity`；需要限时开票或跨内容蓄能的非饮食 `Goods` 补齐 `sale_window` 与 `cue_keywords` 并重新发布清单 |

### 6.2 契约版本演进矩阵

遵循「结构字段集合、取值闭集或数值规则变化即升号、不写迁移或兼容层」的既有契约：

| 序号 | 契约常数或资产 | 现行版本（`c9b8fddb`） | 目标版本 | 变更原因 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | `RULES_VERSION`（[constants.py](../../../src/worldmock/exchange_engine/definitions/constants.py)） | `13` | `14` | 新增执念动力学与圆梦/错失固定规则常数，接入商品 `sale_window` 准入 |
| 2 | `CatalogManifest.format_version`（[catalog/models.py](../../../src/worldmock/resource_engine/catalog/models.py)） | `9` | `10` | `Goods` 行结构新增可选 `sale_window` 与 `cue_keywords` 字段 |
| 3 | `PersonaConfig.schema_version`（[inputs/models.py](../../../src/worldmock/configuration/inputs/models.py)） | `6` | `7` | `[psychology.drives]` 新增必填 `impulse_sensitivity` |
| 4 | `WORLD_SCHEMA_VERSION`（[world.py](../../../src/worldmock/state/world/world.py)） | `22` | `23` | `AgentState` 新增持久化 `craving_table` 字段 |
| 5 | `EXPORT_SCHEMA_VERSION`（[export.py](../../../src/worldmock/recording_engine/export/export.py)） | `13` | `14` | 收货事件与 `purchases.jsonl` 新增非饮食商品 `craving` 结论，事件闭集新增 `craving_expired` |
| 6 | `RunConfig.schema_version` / `RUN_MANIFEST_SCHEMA_VERSION` / `quality.json schema_version` | `6` / `11` / `14` | **保持不变** | 不新增运行配置键、运行清单字段与质量报告结构；`prompt_sha256s` 随提示与 Schema 自动刷新 |

### 6.3 验收标准

- **四档动力学与只读幂等**：对 `none`、`low`、`medium`、`high` 四档逐项断言行为含义表与五组典型价格场景的精确净冲动和分档；连续只读换算百次不改变状态；沙盒预览、屏障重放与检查点恢复结果逐位一致。
- **正交隔离与零数值泄漏**：验证餐饮与食材包商品只进 `palate`、非餐饮非食材包商品只进 `craving`；验证 `SearchSessionRunner` 全部消息与工具回执不含 `craving` 或人设信息；验证全部人物提示层通过 `enforce_field_blacklist` 校验，零浮点数与档位英文名进入提示。
- **门禁与防重复购买**：验证 `t < sale_window.starts` 时搜索可累积执念但购买被拒且体感封顶「心里惦记」；验证 `t >= sale_window.ends` 时购买被拒且从环境层消失；验证 $B(t) < P_k$ 时绝不标「心痒难耐」；验证快递在途未收货或 `gain_on_goods` 凭证达上限时不重复展示执念提示；验证环境层清单按同 `gain_on_goods` 凭证状态折叠替代票券代表项。
- **圆梦收货与错失遗憾端到端闭环**：离线跑通「内容完播与搜索蓄能 -> 环境层清单 -> 卡片标签 -> 即时电子票与快递收货额外放松缓解及无品质核验句 -> 记忆层今天与日回顾输入」以及「跨过 `sale_window.ends` 未购入 -> `craving_expired` 事件与 `0.15` 烦闷分录 -> 记忆层今天」全链路，并通过 `validate_export` 账本守恒与有效源码变异门禁。
- **全仓回归门禁**：`python -m pytest tests` 与 `python scripts/build_design_doc.py` 全部通过，同步重冻 `tests/fixtures/` 整日基线与查看器样例。
- **真实模型校准验收（须另行授权计费运行）**：在更新 `uid_25` 测试包后验证 4 月 7 日开票窗能够果断购妥 `180` 元 KPL 北京主场单场票并于 4 月 13 日到馆观赛，同时对 `1,299` 元铭匠 75mm 镜头保持「心里惦记」比价克制、不盲目剁手。

---

## 7. 裁决记录

所有者已于 2026-12-26 确认按以下全部推荐项直接开发落地（含 `CatalogManifest.format_version` 升至 `10`、`RULES_VERSION` 升至 `14`、`PersonaConfig.schema_version` 升至 `7`、`WORLD_SCHEMA_VERSION` 升至 `23`、`EXPORT_SCHEMA_VERSION` 升至 `14`；真实模型计费校准运行待代码合并与下游数据集更新后再另行启动）：

| 序号 | 事项 | 背景与后果 | 选项、优点与代价 | 建议 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | 内容消费与非饮食商品的线索关联方式 | `uid_25` 开票前一个月未搜猫眼却看了 128 条 KPL 视频；但共享池含 327 件商品，离线回放证实盲目双字分词会把外卖满减券刷满封顶并漏配「2025KPL」 | **目录非饮食商品选填 `cue_keywords`（叠加全部非饮食商品天然支持搜索/咨询浏览蓄能）**：零误触、零 NLP 脆弱启发式、无需改 `content-catalog.jsonl`，普通商品可全省略；代价是 `CatalogManifest.format_version` 升至 `10`，需为重点票务/器材补 `cue_keywords`。<br>**不改目录字段，仅靠搜索/咨询浏览蓄能**：目录零改动；代价是开票前持续看一个月赛事视频无法累积执念，开票首日存量近乎为零。<br>**不改目录字段，做目录文本自动分词匹配**：无需手工填词；代价是在 20 人共享池内会产生大量无关商品误触与数字粘连漏配 | **目录选填 `cue_keywords` + 搜索/咨询天然蓄能** |
| 2 | 商品稀缺与时效窗口的表达方式 | 现行 `Goods` 无售卖起止字段，4 月 7 日开票、4 月 13 日开赛仅写在中文 `summary` 散文里，导致 3 月 8 日与 4 月 18 日都显示可下单，引擎无法无歧义判定 $U_{\text{window}}$ 与窗口截止 | **在 `Goods` 新增可选 `sale_window`（`starts`、`ends`）并接入 `quote_goods` 准入与到期错失结算**：一举解决未开售误买、临期稀缺加权、过期停售与错失遗憾四项真实世界规则，普通常驻商品全省略；代价是数据集需为限时演出/赛事票补填起止时刻。<br>**不改目录结构，不建时间窗口**：目录零改动；代价是 `U_window` 与窗口错失遗憾无法落地，限时票与常驻商品无法区分紧迫感 | **在 `Goods` 新增可选 `sale_window` 并接入准入与到期结算** |
| 3 | 遗憾烦闷损耗的触发条件 | 议题建议“跨过窗口失效或多次查看仍强行压制未买”结算烦闷增量；但实跑中人物常因先去实验室上班或正常比价观望而未在当次唤醒下单 | **仅在 `sale_window.ends` 窗口截止且存量已达惦记线未买时结算一次**：条件客观无歧义、不误罚正常比价和延迟下单，状态最简单；代价是无截止期的常驻商品压制不买不触发单独遗憾事件（仍通过烦闷自然增长持续放大净冲动）。<br>**每次搜索/咨询看到「心痒难耐」且当轮唤醒未下单即扣增烦闷**：贴合即时自控煎熬；代价是需新增跨唤醒未购追踪状态，人物先通勤稍后再买也会遭误罚 | **仅在 `sale_window.ends` 截止未买时结算一次** |
| 4 | 圆梦缓解与错失损耗取固定分档数额还是连续缩放 | 与 `#21` 口味表遇到同样权衡：人物只看到两档定性文案，不会看到浮点数分值 | **固定分档数额（`on_mind` 减 `0.12`、`itching` 减 `0.25`、错失加 `0.15`）**：与收货半句一一对应，规则直白、易于解释和单测断言，与 `口味表` 完全同构；代价是同档内超出阈值多少不改变放松数额。<br>**按净冲动强度连续线性缩放**：数值更平滑；代价是同一句圆梦文案背后结算数值不同，增加斜率与截断常数 | **固定分档数额** |
| 5 | 个人助手子会话是否同步读取 `palate` 与 `craving` | 实跑显示 `uid_25` 在 4 月 7 日向 `DeepSeek` 求证是否该买 KPL 票时，因助手看不到人物强烈心念且误把目录简略当风险，直接劝退暂不付款 | **同步纳入个人助手 `environment` 快照并在助手提示词澄清目录 `summary` 概要边界**：助手既严守防幻觉底线，又能结合人物心念与余额给出合理参谋（`SearchSessionRunner` 仍维持零人设零体感严格隔离）；代价是个人助手提示指纹与输入快照同步演进。<br>**维持个人助手不读两项体感**：个人助手快照零改动；代价是人物遇犹豫向助手求证时仍可能被法务式劝退 | **同步纳入个人助手 `environment` 快照** |
| 6 | 真实模型校准运行的范围 | 离线推演已完成参数校准，但推理模型对「心痒难耐」短签与系统层破例规则的实际响应强度需要真实计费运行检验 | **先以 `uid_25` 跑开票至比赛日 `7` 天窗口（如 `2025-04-07` 至 `2025-04-14`）验证分化效果，确认后再决定是否跑全周期**：费用低、反馈快，可直接核验 KPL 购票观赛与 75mm 镜头克制分化；代价是需在测试起点或前置短窗口内具备蓄能状态。<br>**直接跑 `uid_25` 42 天完整周期**：覆盖全月自然蓄能闭环；代价是单次计费成本高、调参周期长 | **先跑 `7` 天核心窗口校准（实现完成且获批后再启动计费运行）** |
